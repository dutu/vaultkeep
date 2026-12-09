"""Read-only inventory of backup jobs in the selected scope."""

from __future__ import annotations

import shlex
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vaultkeep.application import runtime_owner
from vaultkeep.backup.paths import WorkflowPaths, user_workflow_paths
from vaultkeep.backup.status import backup_status
from vaultkeep.cli.output import Console, format_table
from vaultkeep.config import load_config
from vaultkeep.config.identity import JobIdentity
from vaultkeep.config.models import JobConfig
from vaultkeep.diagnostics import concise
from vaultkeep.errors import ConfigurationError, StateError, TimerError
from vaultkeep.schedule import TimerManager
from vaultkeep.schedule.status import timer_status
from vaultkeep.trigger.errors import TriggerError
from vaultkeep.trigger.service import find_service, units_root
from vaultkeep.trigger.status import job_trigger_status, recovery_status, trigger_health
from vaultkeep.validation import prepare_config

_EMPTY = "—"
_MONITOR_STATES = {
    "active": "ACTIVE",
    "inactive": "STOPPED",
    "failed": "FAILED",
    "activating": "STARTING",
    "deactivating": "STOPPING",
}


@dataclass(frozen=True)
class JobRow:
    name: str
    automation: str
    state: str
    identity: JobIdentity | None = None
    next_run: str = _EMPTY
    saved: bool = False
    health: str = _EMPTY
    issues: tuple[str, ...] = ()


def list_jobs(*, user_mode: bool, verbose: bool, output: Console) -> int:
    runtime_owner(user_mode)
    manager = TimerManager(user_mode=user_mode)
    jobs_dir = manager.paths.jobs_root
    try:
        files = sorted(
            path
            for path in jobs_dir.iterdir()
            if path.suffix in (".yaml", ".yml") and path.is_file()
        )
    except FileNotFoundError:
        files = []
    except OSError as error:
        raise StateError(f"Cannot list jobs in {jobs_dir}: {error}") from error
    if not files:
        output.print(f"No jobs found in {jobs_dir}.")
        return 0

    warnings: list[str] = []
    timers = _saved_timers(manager, warnings)
    paths = user_workflow_paths() if user_mode else WorkflowPaths()
    monitors_present = user_mode and any(units_root().glob("vaultkeep-trigger@*.service"))
    rows = []
    details = []
    for path in files:
        source = path.resolve()
        try:
            config = load_config(source)
        except ConfigurationError:
            config = None
        for job in _job_rows(
            source, config, manager, timers.get(source, {}), monitors_present, warnings
        ):
            activity = "UNKNOWN"
            health = job.health
            issues = list(job.issues)
            if job.identity is not None:
                status = backup_status(paths, job.identity.job_id, job.identity.scope)
                activity = status["activity"]
                if status.get("read_error"):
                    warnings.extend(f"{job.name}: {message}" for message in status["diagnostics"])
                    if health != "WARNING":
                        health = "UNKNOWN"
                    issues.extend(status["diagnostics"])
            if config is None:
                health = "WARNING" if health in ("OK", _EMPTY) else health
                issues.append("The job configuration could not be loaded.")
            rows.append((job.name, job.automation, job.state, health, activity, job.next_run))
            detail = []
            if verbose or config is None:
                label = str(source)
                detail.append(f"YAML: {shlex.quote(label) if label.isprintable() else repr(label)}")
            if config is None:
                detail.append("Invalid configuration")
            if verbose:
                params = job.identity.params if job.saved and job.identity else {}
                args = shlex.join(
                    [
                        arg
                        for key, value in sorted(params.items())
                        for arg in ("--param", f"{key}={value}")
                    ]
                )
                detail.append(f"Saved parameters: {args or _EMPTY}")
            detail_lines = ["  " + "   ".join(detail)] if detail else []
            if verbose:
                detail_lines.extend(f"  Issue: {concise(issue)}" for issue in dict.fromkeys(issues))
            details.append(detail_lines)

    output.heading("Jobs")
    for line in format_table(
        ("Job", "Automation", "Automation state", "Health", "Backup", "Next run"),
        rows,
        stream=sys.stdout,
        details=details,
    ):
        output.print(line)
    for warning in warnings:
        output.print(warning, level="WARNING", file=sys.stderr)
    return 15 if warnings else 0


def _saved_timers(manager: TimerManager, warnings: list[str]) -> dict[Path, dict[str, JobIdentity]]:
    selections: dict[Path, dict[str, JobIdentity]] = defaultdict(dict)
    try:
        registry = manager._registry()
    except TimerError as error:
        warnings.append(str(error))
        return selections
    for instance, path in sorted(registry.items()):
        try:
            source, params = manager._registered_selection(instance, path)
            if manager._instance_id(source, source.stem, params) != instance:
                raise TimerError(f"Saved parameters or YAML path do not match {instance}")
        except (ConfigurationError, TimerError, OSError) as error:
            warnings.append(f"{instance}: {error}")
        else:
            selections[source][instance] = JobIdentity(source, source.stem, params)
    return selections


def _job_rows(
    path: Path,
    config: JobConfig | None,
    manager: TimerManager,
    timers: dict[str, JobIdentity],
    monitors_present: bool,
    warnings: list[str],
) -> Iterator[JobRow]:
    name = config.job.id if config is not None else path.name
    scheduled = config is not None and config.schedule.enabled
    triggered = config is not None and config.trigger.enabled
    params = config.trigger.params if config is not None and triggered else {}
    prepared = None
    default_identity = None
    selection_state = "INVALID"
    selection_issues: tuple[str, ...] = ()
    if config is not None:
        try:
            prepared = prepare_config(
                config, config_path=path, runtime_params=params, allow_disabled_retention=True
            )
        except ConfigurationError as error:
            selection_issues = tuple(issue.message for issue in error.issues)
            if all(issue.code == "param_missing" for issue in error.issues):
                selection_state = "NEEDS PARAMETERS"
        else:
            default_identity = JobIdentity(path, name, params)

    if scheduled and not timers:
        if default_identity is None:
            yield JobRow(
                name, "Schedule", selection_state, health="WARNING", issues=selection_issues
            )
        else:
            yield _timer_row(manager, name, default_identity, warnings, enabled=True, saved=False)
    for instance, identity in timers.items():
        yield _timer_row(manager, instance, identity, warnings, enabled=scheduled, saved=True)

    if manager.user_mode and (triggered or monitors_present):
        try:
            installed = find_service(path)
        except (TriggerError, OSError) as error:
            warnings.append(f"{name}: {error}")
            yield JobRow(
                name, "Trigger", "UNKNOWN", default_identity, health="UNKNOWN", issues=(str(error),)
            )
            return
        trigger: dict[str, Any] | None
        if installed is None and triggered and default_identity is not None:
            trigger = recovery_status(default_identity, installation_checked=True)
        elif (
            installed is not None
            and prepared is not None
            and "trigger" in prepared.model_fields_set
        ):
            trigger = job_trigger_status(prepared, path, params, installed=installed)
        elif installed is not None:
            trigger = recovery_status(path, installed=installed)
        else:
            trigger = None
        health = trigger_health(trigger) if trigger is not None else _EMPTY
        issues: list[str] = []
        if trigger is not None:
            issues.extend(
                f"{issue['message']}. {issue['reason']}" for issue in trigger.get("issues", ())
            )
            if health in ("WARNING", "UNKNOWN"):
                issues.extend(trigger["diagnostics"])
        if trigger is not None and trigger.get("read_error"):
            warnings.extend(f"{name}: {message}" for message in trigger["diagnostics"])
        if installed is not None:
            values = installed.values
            state = (
                "RESTARTING"
                if values["SubState"] == "auto-restart"
                else _MONITOR_STATES.get(values["ActiveState"], "UNKNOWN")
            )
            if health == "WARNING" and trigger is not None:
                issue = {
                    "FAILED": "The Trigger monitor service failed.",
                    "RESTARTING": "The Trigger monitor service is restarting.",
                    "STOPPED": "The Trigger monitor service is stopped while Trigger is enabled.",
                }.get(trigger["monitor"])
                if issue:
                    issues.append(issue)
                if not issues:
                    issues.append("Trigger dispatch is blocked.")
            yield JobRow(
                installed.identity.job_id,
                "Trigger",
                state,
                installed.identity,
                "On app shutdown" if state == "ACTIVE" else _EMPTY,
                True,
                health=health,
                issues=tuple(issues),
            )
            return
        if triggered:
            yield JobRow(
                name,
                "Trigger",
                "NOT INSTALLED",
                default_identity,
                health="WARNING" if selection_issues else _EMPTY if health == "OK" else health,
                issues=tuple(issues) or selection_issues,
            )
            return
    if triggered:
        state = "NOT INSTALLED" if manager.user_mode else "USER MODE REQUIRED"
        yield JobRow(name, "Trigger", state, default_identity)
    elif not timers and not scheduled:
        automation = "Manual" if config is not None else _EMPTY
        yield JobRow(
            name,
            automation,
            _EMPTY if default_identity else selection_state,
            default_identity,
            health="WARNING" if selection_issues else _EMPTY,
            issues=selection_issues,
        )


def _timer_row(
    manager: TimerManager,
    instance: str,
    identity: JobIdentity,
    warnings: list[str],
    *,
    enabled: bool,
    saved: bool,
) -> JobRow:
    status = timer_status(manager, instance, enabled=enabled)
    if status.get("read_error"):
        warnings.extend(f"{instance}: {message}" for message in status["diagnostics"])
    state = "ACTIVE" if status["health"] == "RUNNING" else status["health"]
    if state == "STOPPED" and not (status["installed"] or status["timer_enabled"]):
        state = "NOT INSTALLED"
    issues = list(status["diagnostics"])
    if state == "FAILED":
        issues.append("The Schedule timer failed.")
    elif state == "BLOCKED":
        issues.append("The Schedule timer is masked or its unit file is invalid.")
    elif state == "NOT INSTALLED" and saved:
        issues.append("The saved Schedule selection refers to a missing timer.")
    health = "UNKNOWN" if status.get("read_error") else "WARNING" if issues else "OK"
    if state == "NOT INSTALLED" and health == "OK":
        health = _EMPTY
    return JobRow(
        identity.job_id,
        "Schedule",
        state,
        identity,
        (status["next_execution"] or _EMPTY) if state == "ACTIVE" else _EMPTY,
        saved,
        health=health,
        issues=tuple(issues),
    )
