"""Systemd schedule rendering and timer-instance management for Debian hosts."""

from __future__ import annotations

import builtins
import errno
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from vaultkeep.application import runtime_owner
from vaultkeep.automation import stop_refusal
from vaultkeep.backup.paths import WorkflowPaths, user_workflow_paths
from vaultkeep.backup.status import latest_backup_under_lock
from vaultkeep.backup.workflow import validate_prepared_job
from vaultkeep.config import (
    JobConfig,
    load_config,
    parse_runtime_parameters,
)
from vaultkeep.config.identity import JobIdentity, load_job_identity
from vaultkeep.errors import ConfigurationError, LockError, TimerError
from vaultkeep.installation import installation_path, systemd_argument
from vaultkeep.locking import JobLock, job_lock_path
from vaultkeep.maintenance import command_selection, require_generated
from vaultkeep.validation import prepare_job, validate_template_semantics

_WEEKDAYS = {
    "monday": "Mon",
    "tuesday": "Tue",
    "wednesday": "Wed",
    "thursday": "Thu",
    "friday": "Fri",
    "saturday": "Sat",
    "sunday": "Sun",
}
_SYSTEMD_VERSION = re.compile(r"systemd\s+(\d+)")
_UNINSTALLED_PARAMETERS = "no installed parameter selection; use schedule install with --param"

SERVICE_TEMPLATE = """[Unit]
Description=Vaultkeep backup job %i
Wants=network-online.target
After=network-online.target
ConditionPathExists=/etc/vaultkeep/jobs/%i.yaml

[Service]
Type=oneshot
ExecStart=/usr/local/bin/vaultkeep --config /etc/vaultkeep/jobs/%i.yaml run
User=root
Group=root
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
LimitCORE=0
KillMode=control-group
TimeoutStopSec=5min
"""

TIMER_TEMPLATE = """[Unit]
Description=Vaultkeep backup timer %i

[Timer]
Unit=vaultkeep@%i.service
AccuracySec=1us
Persistent=true

[Install]
WantedBy=timers.target
"""


@dataclass(frozen=True, slots=True)
class RenderedSchedule:
    """The complete generated timer behavior for one validated job."""

    on_calendar: str
    randomized_delay_seconds: int
    fixed_random_delay: bool
    persistent: bool

    def drop_in(self) -> str:
        """Render the owned instance drop-in."""
        fixed = "yes" if self.fixed_random_delay else "no"
        persistent = "true" if self.persistent else "false"
        return (
            "[Timer]\n"
            "OnCalendar=\n"
            f"OnCalendar={self.on_calendar}\n"
            f"RandomizedDelaySec={self.randomized_delay_seconds}s\n"
            f"FixedRandomDelay={fixed}\n"
            "AccuracySec=1us\n"
            f"Persistent={persistent}\n"
        )


@dataclass(frozen=True, slots=True)
class TimerPaths:
    """Filesystem locations used by the timer manager."""

    jobs_root: Path = field(
        default_factory=lambda: installation_path("VAULTKEEP_CONFIG_ROOT") / "jobs"
    )
    units_root: Path = field(default_factory=lambda: installation_path("VAULTKEEP_SYSTEMD_ROOT"))
    registry_path: Path = field(
        default_factory=lambda: installation_path("VAULTKEEP_VAR_ROOT") / "systemd-instances.json"
    )


@dataclass(frozen=True, slots=True)
class _SyncChange:
    action: str
    instance: str
    timer_content: str | None = None
    service_content: str | None = None


def user_timer_paths() -> TimerPaths:
    """Return per-user job, unit, and registry paths for systemd user timers."""
    config_base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    state_base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return TimerPaths(
        jobs_root=config_base / "vaultkeep" / "jobs",
        units_root=config_base / "systemd" / "user",
        registry_path=state_base / "vaultkeep" / "systemd-instances.json",
    )


def render_schedule(config: JobConfig) -> RenderedSchedule:
    """Render the validated local-time systemd calendar schedule for a job."""
    schedule = config.schedule
    if not schedule.enabled:
        raise TimerError("Schedule is disabled")
    if schedule.interval is None:
        raise TimerError("Enabled schedules require interval")
    if schedule.at is not None:
        time_value = schedule.at
    elif schedule.window is not None:
        time_value = schedule.window.split("-", maxsplit=1)[0]
    else:
        raise TimerError("Schedule requires at or window")
    hour, minute = time_value.split(":", maxsplit=1)
    if schedule.interval == "hourly":
        on_calendar = f"*-*-* *:{minute}:00"
    elif schedule.interval == "daily":
        on_calendar = f"*-*-* {hour}:{minute}:00"
    elif schedule.interval == "weekly":
        on_calendar = f"{_WEEKDAYS[str(schedule.day).lower()]} *-*-* {hour}:{minute}:00"
    else:
        if not isinstance(schedule.day, int):
            raise TimerError("Monthly schedule requires a numeric day")
        on_calendar = f"*-*-{schedule.day:02d} {hour}:{minute}:00"
    delay = _window_duration(schedule.window) if schedule.window is not None else 0
    return RenderedSchedule(on_calendar, delay, schedule.window is not None, schedule.persistent)


def _window_duration(window: str) -> int:
    start, end = window.split("-", maxsplit=1)
    return (_minutes(end) - _minutes(start)) * 60


def _minutes(value: str) -> int:
    hour, minute = value.split(":", maxsplit=1)
    return int(hour) * 60 + int(minute)


class TimerManager:
    """Manage only Vaultkeep-owned systemd timer instance drop-ins."""

    def __init__(self, paths: TimerPaths | None = None, *, user_mode: bool = False) -> None:
        self.user_mode = user_mode
        self.paths = paths or (user_timer_paths() if user_mode else TimerPaths())

    def require_environment(self) -> None:
        """Require the root-owned systemd environment promised by the v1 CLI."""
        if not self.user_mode:
            geteuid = getattr(os, "geteuid", None)
            if not callable(geteuid) or geteuid() != 0:
                raise TimerError("Timer management requires root")
        if not Path("/run/systemd/system").is_dir():
            raise TimerError("Timer management requires systemd as the active system manager")
        if shutil.which("systemctl") is None or shutil.which("systemd-analyze") is None:
            raise TimerError("Timer management requires systemctl and systemd-analyze")
        command = (
            ("systemctl", "--user", "--version") if self.user_mode else ("systemctl", "--version")
        )
        version = self._run(command)
        match = _SYSTEMD_VERSION.search(version)
        if match is None or int(match.group(1)) < 247:
            raise TimerError("Timer management requires systemd version 247 or newer")

    def install(
        self, config_path: Path, *, runtime_params: Mapping[str, str] | None = None
    ) -> tuple[str, str]:
        """Install the schedule and return its timer and backup service names."""
        _, instance = self._install_or_update(
            config_path, runtime_params=runtime_params, install=True
        )
        return self._unit(instance), f"vaultkeep@{instance}.service"

    def update(
        self, config_path: Path, *, runtime_params: Mapping[str, str] | None = None
    ) -> RenderedSchedule:
        rendered, _ = self._install_or_update(
            config_path, runtime_params=runtime_params, install=False
        )
        return rendered

    def _install_or_update(
        self,
        config_path: Path,
        *,
        runtime_params: Mapping[str, str] | None,
        install: bool,
    ) -> tuple[RenderedSchedule, str]:
        parameters = dict(runtime_params or {})
        config = self._load_managed(config_path, require_enabled=True, runtime_params=parameters)
        rendered = render_schedule(config)
        instance = self._instance_id(config_path, config.job.id, parameters)
        change = _SyncChange(
            "create" if install else "update",
            instance,
            self._timer_content(instance, rendered),
            self._service_content(config_path, instance, parameters),
        )
        self._validate_change(change, rendered)
        self._apply_sync([change], operation="installation" if install else "update")
        return rendered, instance

    def _validate_change(self, change: _SyncChange, rendered: RenderedSchedule) -> None:
        """Check the generated calendar and staged units before replacing live files."""
        self._run(("systemd-analyze", "calendar", rendered.on_calendar))
        try:
            with tempfile.TemporaryDirectory(prefix="vaultkeep-schedule-") as directory:
                root = Path(directory)
                timer = root / self._unit(change.instance)
                service = timer.with_suffix(".service")
                if self.user_mode:
                    timer.write_text(change.timer_content or "", encoding="utf-8")
                    service.write_text(change.service_content or "", encoding="utf-8")
                else:
                    for unit in (timer, service):
                        template = self.paths.units_root / f"vaultkeep@{unit.suffix}"
                        unit.write_bytes(template.read_bytes())
                    drop_in = root / f"{timer.name}.d" / "schedule.conf"
                    drop_in.parent.mkdir()
                    drop_in.write_text(change.timer_content or "", encoding="utf-8")
                    if change.service_content is not None:
                        override = root / f"{service.name}.d" / "override.conf"
                        override.parent.mkdir()
                        override.write_text(change.service_content, encoding="utf-8")
                prefix = ("systemd-analyze", "--user") if self.user_mode else ("systemd-analyze",)
                self._run((*prefix, "--man=no", "verify", str(timer), str(service)))
        except OSError as error:
            raise TimerError(f"Cannot stage timer validation: {error}") from error

    def disable(
        self,
        config_path: Path,
        *,
        runtime_params: Mapping[str, str] | None = None,
        force: bool = False,
    ) -> bool:
        """Stop and disable the timer, returning False if it is absent."""
        return self._stop_managed(config_path, runtime_params, remove=False, force=force)

    def _stop_managed(
        self,
        config_path: Path,
        runtime_params: Mapping[str, str] | None,
        *,
        remove: bool,
        force: bool,
    ) -> bool:
        parameters = dict(runtime_params or {})
        resolved = self._managed_path(config_path)
        runtime_owner(self.user_mode, config_path=resolved)
        identity = load_job_identity(resolved, runtime_params=parameters)
        if identity.job_id != resolved.stem:
            raise TimerError("Timer configuration filename must match job.id")
        instance = self._instance_id(resolved, identity.job_id, identity.params)
        try:
            values = self.inspect_instance(resolved, instance, identity.params)
        except (OSError, UnicodeError) as error:
            raise TimerError(
                f"Cannot verify managed timer {self._unit(instance)}: {error}; "
                "review its installed files and ownership registry"
            ) from error
        if values["LoadState"] == "not-found":
            return False
        action = "remove" if remove else "disable"
        with self._stop_lock(identity):
            self._check_stop(instance, identity, action=action, force=force)
            self._stop_timer(instance, identity, action=action, force=force)
            if remove:
                self._set_sync_file(self._timer_drop_in_path(instance), None)
                self._set_sync_file(self._service_drop_in_path(instance), None)
                self._daemon_reload()
                self._unregister(instance)
        return True

    def _workflow_paths(self) -> WorkflowPaths:
        return user_workflow_paths() if self.user_mode else WorkflowPaths()

    @contextmanager
    def _stop_lock(self, identity: JobIdentity) -> Iterator[None]:
        lock = JobLock(
            job_lock_path(
                root=self._workflow_paths().lock_root,
                job_id=identity.job_id,
                identity_hash=identity.scope,
            )
        )
        try:
            lock.acquire()
        except (LockError, OSError) as error:
            raise TimerError(f"Cannot manage Schedule for {identity.job_id}: {error}") from error
        try:
            yield
        finally:
            lock.release()

    def _check_stop(
        self, instance: str, identity: JobIdentity, *, action: str, force: bool
    ) -> str | None:
        from vaultkeep.schedule.status import service_execution

        try:
            activity, job, service = service_execution(self, instance)
        except TimerError as error:
            raise TimerError(f"Cannot {action} Schedule {instance}: {error}") from error
        blocker = "the backup service is active." if activity == "RUNNING" else None
        if job:
            owned_service = self._service_drop_in_path(instance)
            fragment = (
                owned_service if self.user_mode else self.paths.units_root / "vaultkeep@.service"
            )
            drop_ins = str(owned_service) if not self.user_mode and owned_service.is_file() else ""
            if (
                service.get("FragmentPath") != str(fragment)
                or service.get("DropInPaths") != drop_ins
                or service.get("NeedDaemonReload") != "no"
                or not self._service_matches_job(
                    owned_service if self.user_mode or drop_ins else fragment,
                    identity,
                    instance,
                    template=not self.user_mode and not drop_ins,
                )
            ):
                blocker = "the backup service ownership is unverified."
        previous = latest_backup_under_lock(self._workflow_paths(), identity.job_id, identity.scope)
        refusal = stop_refusal(
            force=force,
            blocker=blocker,
            pending="the backup service has a pending start." if job else None,
            unknown_outcome=(
                previous.get("reason") or "Backup completion could not be verified."
                if previous and previous["result"] == "UNKNOWN"
                else None
            ),
        )
        if refusal:
            raise TimerError(f"Cannot {action} Schedule {instance}: {refusal}")
        return job

    def _service_matches_job(
        self, path: Path, identity: JobIdentity, instance: str, *, template: bool
    ) -> bool:
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                return False
            content = path.read_text(encoding="utf-8")
            if template:
                # Expand only the shared template's instance specifier.
                content = re.sub(r"(?<!%)%i", instance, content)
            source, parameters = command_selection(content, monitor=False, user=self.user_mode)
            return source.resolve() == identity.source_path and parameters == identity.params
        except (OSError, UnicodeError, ValueError):
            return False

    def _stop_timer(
        self, instance: str, identity: JobIdentity, *, action: str, force: bool
    ) -> None:
        self._systemctl("disable", "--now", self._unit(instance))
        job = self._check_stop(instance, identity, action=action, force=force)
        if job is not None:
            self._systemctl("cancel", job)
            if self._check_stop(instance, identity, action=action, force=force) is not None:
                raise TimerError(f"Cannot {action} Schedule {instance}: a start is still pending.")
        self._systemctl("clean", "--what=state", self._unit(instance))

    def inspect_instance(
        self, config_path: Path, instance: str, parameters: Mapping[str, str]
    ) -> dict[str, str]:
        """Verify registered timer ownership and its effective systemd unit."""
        from vaultkeep.schedule.status import unit_properties

        timer = self._timer_drop_in_path(instance)
        service = self._service_drop_in_path(instance)
        registry = self._registry()
        values = unit_properties(self._unit(instance), user_mode=self.user_mode)
        if (
            instance not in registry
            and not timer.exists()
            and not timer.is_symlink()
            and not service.exists()
            and not service.is_symlink()
            and values["LoadState"] == "not-found"
        ):
            return values
        if registry.get(instance) != str(timer):
            raise TimerError(f"Cannot verify timer ownership registry for {self._unit(instance)}")
        expected_uid = os.geteuid() if self.user_mode else 0
        owned_files = [timer]
        if self.user_mode or parameters or service.exists() or service.is_symlink():
            owned_files.append(service)
        if not self.user_mode:
            owned_files.append(self.paths.units_root / "vaultkeep@.timer")
        for path in owned_files:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != expected_uid:
                raise TimerError(f"Not a regular timer file owned by the requested user: {path}")
        try:
            require_generated(
                timer.read_text(encoding="utf-8"),
                self._timer_content(instance, RenderedSchedule("", 0, False, False)),
                variable=("OnCalendar", "RandomizedDelaySec", "FixedRandomDelay", "Persistent"),
            )
            if not self.user_mode:
                require_generated(
                    owned_files[-1].read_text(encoding="utf-8"), TIMER_TEMPLATE, variable=()
                )
        except (UnicodeError, ValueError) as error:
            raise TimerError(f"Cannot verify managed timer {timer}: {error}") from error
        if self.user_mode or parameters or service.exists() or service.is_symlink():
            try:
                source, saved = command_selection(
                    service.read_text(encoding="utf-8"), monitor=False, user=self.user_mode
                )
            except (OSError, UnicodeError, ValueError) as error:
                raise TimerError(f"Cannot verify timer command {service}: {error}") from error
            if source.resolve() != config_path.resolve() or saved != parameters:
                raise TimerError("Timer command conflicts with the requested job identity")
        fragment = timer if self.user_mode else self.paths.units_root / "vaultkeep@.timer"
        expected_drop_ins = "" if self.user_mode else str(timer)
        if (
            values.get("FragmentPath") != str(fragment)
            or values.get("DropInPaths") != expected_drop_ins
            or values.get("NeedDaemonReload") != "no"
        ):
            raise TimerError(
                f"Effective timer ownership is unverified: {self._unit(instance)}; "
                "review systemctl cat and local overrides"
            )
        return values

    def remove(
        self,
        config_path: Path,
        *,
        runtime_params: Mapping[str, str] | None = None,
        force: bool = False,
    ) -> bool:
        """Remove the timer and return whether it was installed."""
        self._load_managed(config_path, require_enabled=False, runtime_params=runtime_params)
        return self._stop_managed(config_path, runtime_params, remove=True, force=force)

    def next(self, config_path: Path, *, runtime_params: Mapping[str, str] | None = None) -> str:
        parameters = dict(runtime_params or {})
        config = self._load_managed(config_path, require_enabled=False, runtime_params=parameters)
        instance = self._instance_id(config_path, config.job.id, parameters)
        if not self._timer_drop_in_path(instance).is_file():
            raise TimerError(f"Timer is not installed: {self._unit(instance)}")
        return self._systemctl(
            "show", "--property=NextElapseUSecRealtime", "--value", self._unit(instance)
        ).strip()

    def installation_status(
        self, config_path: Path, *, job_id: str, runtime_params: Mapping[str, str] | None = None
    ) -> tuple[str, bool]:
        """Inspect managed files for a prepared job without resolving identity again."""
        runtime_owner(self.user_mode, config_path=config_path)
        config_path = self._managed_path(config_path)
        parameters = dict(runtime_params or {})
        instance = self._instance_id(config_path, job_id, parameters)
        installed = self._timer_drop_in_path(instance).is_file()
        if self.user_mode or parameters:
            installed = installed and self._service_drop_in_path(instance).is_file()
        return self._unit(instance), installed

    def validate_calendar(self, config: JobConfig) -> RenderedSchedule:
        """Check a prepared job's calendar without repeating job validation."""
        runtime_owner(self.user_mode)
        rendered = render_schedule(config)
        self._run(("systemd-analyze", "calendar", rendered.on_calendar))
        return rendered

    def sync(self, *, dry_run: bool = False, force: bool = False) -> tuple[str, ...]:
        """Plan the whole synchronization, then apply it with rollback on failure."""
        planned: list[str] = []
        changes: list[_SyncChange] = []
        deleted: dict[str, JobIdentity] = {}
        stop_targets: dict[str, JobIdentity] = {}
        for config_path, config, parameters in self._managed_jobs(deleted=deleted):
            if parameters is None:
                planned.append(f"skip {config.job.id}: {_UNINSTALLED_PARAMETERS}")
                continue
            instance = self._instance_id(config_path, config.job.id, parameters)
            action = "update" if self._timer_drop_in_path(instance).is_file() else "create"
            if not config.schedule.enabled:
                action = "disable"
                stop_targets[instance] = JobIdentity(config_path, config.job.id, parameters)
            planned.append(f"{action} {instance}")
            changes.append(
                _SyncChange(
                    action,
                    instance,
                    self._timer_content(instance, render_schedule(config))
                    if config.schedule.enabled
                    else None,
                    self._service_content(config_path, instance, parameters)
                    if config.schedule.enabled
                    else None,
                )
            )
        for instance in deleted:
            planned.append(f"remove {instance}")
            changes.append(_SyncChange("remove", instance))
        if not dry_run and changes:
            self._apply_sync(changes, stop_targets=stop_targets | deleted, force=force)
        return tuple(planned)

    def _apply_sync(
        self,
        changes: list[_SyncChange],
        *,
        operation: str = "synchronization",
        stop_targets: Mapping[str, JobIdentity] | None = None,
        force: bool = False,
    ) -> None:
        registry = self._registry()
        files = {self.paths.registry_path}
        for change in changes:
            files.update(
                (
                    self._timer_drop_in_path(change.instance),
                    self._service_drop_in_path(change.instance),
                )
            )
        snapshots: dict[Path, tuple[bytes, int] | None] = {}
        states: dict[str, tuple[bool, bool]] = {}
        try:
            for path in sorted(files):
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    snapshots[path] = None
                    continue
                if not stat.S_ISREG(info.st_mode):
                    raise TimerError(f"Not a regular managed timer file: {path}")
                snapshots[path] = (path.read_bytes(), stat.S_IMODE(info.st_mode))
            for change in changes:
                enabled = self._is_enabled(change.instance)
                active = self._systemctl("is-active", self._unit(change.instance), check=False)
                states[change.instance] = (enabled, active.strip() == "active")
        except OSError as error:
            raise TimerError(f"Cannot snapshot schedules before sync: {error}") from error

        stopping: dict[str, JobIdentity] = {}
        with ExitStack() as locks:
            for change in changes:
                instance = change.instance
                if change.action not in ("disable", "remove"):
                    continue
                if (
                    instance not in registry
                    and not self._timer_drop_in_path(instance).is_file()
                    and not any(states[instance])
                ):
                    continue
                if instance not in registry or stop_targets is None:
                    raise TimerError(
                        f"Cannot verify timer ownership registry for {self._unit(instance)}"
                    )
                identity = stop_targets[instance]
                locks.enter_context(self._stop_lock(identity))
                self._check_stop(instance, identity, action=change.action, force=force)
                stopping[instance] = identity
            self._commit_sync(
                changes, registry, snapshots, states, stopping, operation, force=force
            )

    def _commit_sync(
        self,
        changes: list[_SyncChange],
        registry: dict[str, str],
        snapshots: dict[Path, tuple[bytes, int] | None],
        states: dict[str, tuple[bool, bool]],
        stopping: Mapping[str, JobIdentity],
        operation: str,
        *,
        force: bool,
    ) -> None:
        touched: dict[str, tuple[bool, bool]] = {}
        try:
            for change in changes:
                instance = change.instance
                touched[instance] = states[instance]
                if change.action in ("disable", "remove"):
                    if instance in stopping:
                        self._stop_timer(
                            instance, stopping[instance], action=change.action, force=force
                        )
                    if change.action == "remove":
                        self._set_sync_file(self._timer_drop_in_path(instance), None)
                        self._set_sync_file(self._service_drop_in_path(instance), None)
                        self._daemon_reload()
                        registry.pop(instance)
                    continue
                self._set_sync_file(self._timer_drop_in_path(instance), change.timer_content)
                self._set_sync_file(self._service_drop_in_path(instance), change.service_content)
                self._daemon_reload()
                if change.action == "create":
                    self._systemctl("enable", "--now", self._unit(instance))
                elif states[instance][0]:
                    self._systemctl("restart", self._unit(instance))
                registry[instance] = str(self._timer_drop_in_path(instance))
            if any(change.action != "disable" for change in changes):
                self.paths.registry_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                _write_registry(self.paths.registry_path, registry)
        except (Exception, KeyboardInterrupt) as error:
            errors = self._rollback_sync(snapshots, touched)
            detail = f"; rollback incomplete: {'; '.join(errors)}" if errors else "; rolled back"
            reason = "interrupted" if isinstance(error, KeyboardInterrupt) else str(error)
            raise TimerError(f"Schedule {operation} failed: {reason}{detail}") from error

    def _set_sync_file(self, path: Path, content: str | None) -> None:
        if content is not None:
            path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            _atomic_write(path, content, mode=0o644)
        else:
            path.unlink(missing_ok=True)
            if not self.user_mode:
                try:
                    path.parent.rmdir()
                except OSError as error:
                    if error.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
                        raise

    def _rollback_sync(
        self,
        snapshots: dict[Path, tuple[bytes, int] | None],
        states: dict[str, tuple[bool, bool]],
    ) -> list[str]:
        errors: list[str] = []

        def attempt(
            operation: Callable[..., object], *arguments: object, **keywords: object
        ) -> None:
            try:
                operation(*arguments, **keywords)
            except (OSError, TimerError) as error:
                errors.append(str(error))

        for instance, (enabled, active) in states.items():
            if self._timer_drop_in_path(instance).is_file() or enabled or active:
                attempt(self._systemctl, "stop", self._unit(instance))
                # Remove new enablement links while the unit file still exists.
                if not enabled:
                    attempt(self._systemctl, "disable", self._unit(instance))
        for path, snapshot in snapshots.items():
            if snapshot is None:
                if path == self.paths.registry_path:
                    attempt(path.unlink, missing_ok=True)
                else:
                    attempt(self._set_sync_file, path, None)
            else:
                content, mode = snapshot
                attempt(path.parent.mkdir, mode=0o755, parents=True, exist_ok=True)
                attempt(_atomic_write, path, content, mode=mode)
        attempt(self._daemon_reload)
        for instance, (enabled, active) in states.items():
            if enabled:
                attempt(self._systemctl, "enable", self._unit(instance))
            if active:
                attempt(self._systemctl, "restart", self._unit(instance))
        return errors

    def list(self) -> tuple[str, ...]:
        result: list[str] = []
        for config_path, config, parameters in self._managed_jobs():
            if parameters is None:
                result.append(f"skip {config.job.id}: {_UNINSTALLED_PARAMETERS}")
                continue
            instance = self._instance_id(config_path, config.job.id, parameters)
            installed = self._timer_drop_in_path(instance).is_file()
            if self.user_mode or parameters:
                installed = installed and self._service_drop_in_path(instance).is_file()
            values = self._timer_properties(instance)
            active = values.get("ActiveState", "inactive")
            next_trigger = values.get("NextElapseUSecRealtime", "")
            if not next_trigger or next_trigger in ("0", "infinity"):
                next_trigger = "n/a"
            timer_enabled = values.get("UnitFileState") in ("enabled", "enabled-runtime")
            drift = timer_enabled != config.schedule.enabled
            if config.schedule.enabled:
                drift |= not installed or values["LoadState"] != "loaded"
                drift |= not self._matches_file(
                    self._timer_drop_in_path(instance),
                    self._timer_content(instance, render_schedule(config)),
                )
            if (
                self._timer_drop_in_path(instance).is_file()
                or self._service_drop_in_path(instance).exists()
            ):
                drift |= not self._matches_file(
                    self._service_drop_in_path(instance),
                    self._service_content(config_path, instance, parameters),
                )
            if not config.schedule.enabled and active == "active":
                drift = True
            result.append(
                f"{instance}: enabled={config.schedule.enabled} installed={installed} "
                f"active={active} next={next_trigger} drift={drift}"
            )
        return tuple(result)

    def _timer_properties(self, instance: str) -> dict[str, str]:
        output = self._systemctl(
            "show",
            "--property=LoadState,ActiveState,UnitFileState,NextElapseUSecRealtime",
            self._unit(instance),
            check=False,
        )
        values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        if not values.get("LoadState") or (
            values["LoadState"] != "not-found"
            and any(not values.get(key) for key in ("ActiveState", "UnitFileState"))
        ):
            raise TimerError(f"Cannot inspect {self._unit(instance)}: incomplete systemd response")
        return values

    @staticmethod
    def _matches_file(path: Path, content: str | None) -> bool:
        if content is None:
            return not (path.exists() or path.is_symlink())
        try:
            return path.read_bytes() == content.encode("utf-8")
        except FileNotFoundError:
            return False

    def validate_all(self) -> tuple[str, ...]:
        """Validate every managed job without writing files or changing systemd state."""
        validated: list[str] = []
        for config_path, config, parameters in self._managed_jobs():
            if parameters is None:
                validated.append(f"skip {config.job.id}: {_UNINSTALLED_PARAMETERS}")
                continue
            instance = self._instance_id(config_path, config.job.id, parameters)
            if not config.schedule.enabled:
                validated.append(f"valid disabled {instance}")
                continue
            rendered = render_schedule(config)
            self._run(("systemd-analyze", "calendar", rendered.on_calendar))
            validated.append(f"valid {instance}: {rendered.on_calendar}")
        return tuple(validated)

    def _managed_jobs(
        self, *, deleted: dict[str, JobIdentity] | None = None
    ) -> builtins.list[tuple[Path, JobConfig, dict[str, str] | None]]:
        """Resolve all saved selections before any bulk operation changes timers."""
        runtime_owner(self.user_mode)
        registry = self._registry()
        templates = {
            path.resolve(): self._load_template(path)
            for path in sorted(self.paths.jobs_root.glob("*.yaml"))
        }
        selections: dict[Path, list[dict[str, str]]] = {}
        for instance, timer_path in sorted(registry.items()):
            config_path, parameters = self._registered_selection(instance, timer_path)
            if config_path not in templates:
                if (
                    deleted is not None
                    and config_path.parent == self.paths.jobs_root.resolve()
                    and config_path.suffix == ".yaml"
                    and not config_path.exists()
                    and not config_path.is_symlink()
                    and self._instance_id(config_path, config_path.stem, parameters) == instance
                ):
                    deleted[instance] = JobIdentity(config_path, config_path.stem, parameters)
                    continue
                raise TimerError(
                    f"Registered timer configuration is not a managed job: {config_path}"
                )
            config = templates[config_path]
            if self._instance_id(config_path, config.job.id, parameters) != instance:
                raise TimerError(f"Saved parameters do not match timer instance: {instance}")
            selections.setdefault(config_path, []).append(parameters)

        jobs: builtins.list[tuple[Path, JobConfig, dict[str, str] | None]] = []
        for config_path, template in templates.items():
            for parameters in selections.get(config_path, [{}]):
                try:
                    config, _application = prepare_job(
                        template,
                        user_mode=self.user_mode,
                        config_path=config_path,
                        runtime_params=parameters,
                    )
                except ConfigurationError as error:
                    if config_path in selections or any(
                        issue.code != "param_missing" for issue in error.issues
                    ):
                        raise
                    # Missing values defer runtime validation, but other detectable
                    # template errors must still fail preflight.
                    validate_template_semantics(template, config_path=config_path)
                    jobs.append((config_path, template, None))
                else:
                    jobs.append((config_path, config, parameters))
        return jobs

    def _registered_selection(self, instance: str, timer_path: str) -> tuple[Path, dict[str, str]]:
        if timer_path != str(self._timer_drop_in_path(instance)):
            raise TimerError(f"Timer ownership registry path does not match instance: {instance}")
        service_path = self._service_drop_in_path(instance)
        if not self.user_mode and not service_path.exists():
            # The root service template uses %i.yaml unless it has an override.
            return (self.paths.jobs_root / f"{instance}.yaml").resolve(), {}
        try:
            config_path, parameters = command_selection(
                service_path.read_text(encoding="utf-8"), monitor=False, user=self.user_mode
            )
        except (OSError, ValueError) as error:
            raise TimerError(
                f"Cannot read timer parameter selection {service_path}: {error}"
            ) from error
        return config_path.resolve(), parse_runtime_parameters(
            [f"{key}={value}" for key, value in parameters.items()]
        )

    def _load_template(self, config_path: Path) -> JobConfig:
        resolved = self._managed_path(config_path)
        runtime_owner(self.user_mode, config_path=resolved)
        config = load_config(resolved)
        if config.job.id != resolved.stem:
            raise TimerError("Timer configuration filename must match job.id")
        return config

    def _managed_path(self, config_path: Path) -> Path:
        resolved = config_path.resolve()
        jobs_root = self.paths.jobs_root.resolve()
        if resolved.parent != jobs_root or resolved.suffix != ".yaml":
            raise TimerError(f"Timer configuration must be directly below {jobs_root}: {resolved}")
        return resolved

    def _load_managed(
        self,
        config_path: Path,
        *,
        require_enabled: bool,
        runtime_params: Mapping[str, str] | None = None,
    ) -> JobConfig:
        parameters = dict(runtime_params or {})
        config, application = prepare_job(
            self._load_template(config_path),
            user_mode=self.user_mode,
            config_path=config_path.resolve(),
            runtime_params=parameters,
        )
        if require_enabled and not config.schedule.enabled:
            raise TimerError("Timer installation requires schedule.enabled: true")
        if require_enabled:
            validate_prepared_job(config, application, config_path=config_path.resolve())
        return config

    def _unit(self, instance: str) -> str:
        return f"vaultkeep@{instance}.timer"

    def _timer_drop_in_path(self, instance: str) -> Path:
        if self.user_mode:
            return self.paths.units_root / f"vaultkeep@{instance}.timer"
        return self.paths.units_root / f"vaultkeep@{instance}.timer.d" / "schedule.conf"

    def _service_drop_in_path(self, instance: str) -> Path:
        if self.user_mode:
            return self.paths.units_root / f"vaultkeep@{instance}.service"
        return self.paths.units_root / f"vaultkeep@{instance}.service.d" / "override.conf"

    def _timer_content(self, instance: str, rendered: RenderedSchedule) -> str:
        if self.user_mode:
            content = (
                "[Unit]\n"
                f"Description=Vaultkeep user backup timer {instance}\n\n"
                "[Timer]\n"
                f"Unit=vaultkeep@{instance}.service\n"
                f"OnCalendar={rendered.on_calendar}\n"
                f"RandomizedDelaySec={rendered.randomized_delay_seconds}s\n"
                f"FixedRandomDelay={'yes' if rendered.fixed_random_delay else 'no'}\n"
                "AccuracySec=1us\n"
                f"Persistent={'true' if rendered.persistent else 'false'}\n\n"
                "[Install]\n"
                "WantedBy=timers.target\n"
            )
        else:
            content = rendered.drop_in()
        return content

    def _service_content(
        self, config_path: Path, instance: str, runtime_params: Mapping[str, str]
    ) -> str | None:
        resolved = config_path.resolve()
        arguments = [str(installation_path("VAULTKEEP_BIN_LINK"))]
        if self.user_mode:
            arguments.append("--user")
        arguments.extend(("--config", str(resolved)))
        for key, value in sorted(runtime_params.items()):
            arguments.extend(("--param", f"{key}={value}"))
        arguments.append("run")
        try:
            command = " ".join(
                systemd_argument(argument, executable=index == 0)
                for index, argument in enumerate(arguments)
            )
        except ValueError as error:
            raise TimerError(str(error)) from error
        condition = str(resolved).replace("%", "%%")
        if self.user_mode:
            # PrivateTmp implicitly enables PrivateUsers in a user manager,
            # hiding root ownership from hook and other runtime safety checks.
            content = (
                "[Unit]\n"
                f"Description=Vaultkeep user backup job {instance}\n"
                f"ConditionPathExists={condition}\n\n"
                "[Service]\n"
                "Type=oneshot\n"
                f"ExecStart={command}\n"
                "UMask=0077\n"
                "LimitCORE=0\n"
                "KillMode=control-group\n"
                "TimeoutStopSec=5min\n"
            )
            return content
        if not runtime_params:
            return None
        content = (
            "[Unit]\n"
            "ConditionPathExists=\n"
            f"ConditionPathExists={condition}\n\n"
            "[Service]\n"
            "ExecStart=\n"
            f"ExecStart={command}\n"
        )
        return content

    def _registry(self) -> dict[str, str]:
        if not self.paths.registry_path.exists():
            return {}
        try:
            document = json.loads(self.paths.registry_path.read_text(encoding="utf-8"))
            if document == {}:  # Empty registry written by older installers.
                return {}
            instances = document["instances"]
            if not isinstance(instances, dict) or any(
                not isinstance(instance, str)
                or re.fullmatch(r"[A-Za-z0-9_-]+", instance) is None
                or not isinstance(path, str)
                for instance, path in instances.items()
            ):
                raise ValueError("instances must map valid instance names to timer paths")
            return dict(instances)
        except (OSError, KeyError, TypeError, ValueError) as error:
            raise TimerError(f"Invalid timer ownership registry: {error}") from error

    def _unregister(self, instance: str) -> None:
        registry = self._registry()
        registry.pop(instance, None)
        self.paths.registry_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_registry(self.paths.registry_path, registry)

    def _is_enabled(self, instance: str) -> bool:
        return self._systemctl("is-enabled", self._unit(instance), check=False).strip() == "enabled"

    def _instance_id(
        self, config_path: Path, job_id: str, runtime_params: Mapping[str, str]
    ) -> str:
        if not runtime_params:
            return job_id
        payload = json.dumps(
            {
                "config": str(config_path.resolve()),
                "job": job_id,
                "params": dict(sorted(runtime_params.items())),
            },
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        import hashlib

        suffix = hashlib.sha256(payload.encode("ascii")).hexdigest()[:16]
        summary_parts = [
            f"{_sanitize_instance_part(key)}-{_sanitize_instance_part(value)}"
            for key, value in sorted(runtime_params.items())
        ]
        summary = "--".join(summary_parts)
        if len(summary) > 80:
            summary = summary[:80].rstrip("-")
        return f"{job_id}--{summary}--{suffix}"

    def _daemon_reload(self) -> None:
        self._systemctl("daemon-reload")

    def _systemctl(self, *arguments: str, check: bool = True) -> str:
        prefix = ("systemctl", "--user") if self.user_mode else ("systemctl",)
        return self._run((*prefix, *arguments), check=check)

    def _run(self, command: tuple[str, ...], *, check: bool = True) -> str:
        try:
            completed = subprocess.run(command, check=False, capture_output=True, text=True)
        except OSError as error:
            raise TimerError(f"Cannot run {' '.join(command)}: {error}") from error
        if check and completed.returncode != 0:
            raise TimerError(f"{' '.join(command)} failed: {completed.stderr.strip()}")
        return completed.stdout


def _atomic_write(path: Path, content: str | bytes, *, mode: int) -> None:
    with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(content.encode("utf-8") if isinstance(content, str) else content)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise TimerError(f"Cannot write timer file {path}: {error}") from error


def _write_registry(path: Path, instances: dict[str, str]) -> None:
    payload = json.dumps({"version": 1, "instances": instances}, sort_keys=True, indent=2) + "\n"
    _atomic_write(path, payload, mode=0o600)


def _sanitize_instance_part(value: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")
    return sanitized or "value"
