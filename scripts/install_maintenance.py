"""Pause and resume existing automation for install.sh (stdlib only)."""

from __future__ import annotations

import codecs
import json
import os
import pwd
import re
import subprocess
import sys
import traceback
from pathlib import Path

from install_support import (
    Layout,
    absent_unit,
    activity,
    check_trigger_command,
    exception_summary,
    execute,
    fail,
    issue,
    manager_command,
    properties,
    report_error,
    user_managers,
)

PATTERNS = ("vaultkeep@*.timer", "vaultkeep-trigger.service", "vaultkeep-trigger@*.service")


def launcher_resource(spec: dict, unit: str) -> str:
    return f"User '{spec['account'] or 'root'}', unit '{unit}'"


def environment_value(value: str) -> str:
    """Decode systemctl's literal ANSI-C shell quoting without evaluating a shell.

    See systemctl(1), show-environment. systemd emits octal byte escapes for
    nonprinting bytes and backslash escapes for quotes/backslashes.
    """
    if value.startswith("$'") and value.endswith("'"):
        raw = value[2:-1]
        if not re.fullmatch(r"(?:[^'\\]|\\(?:[abfnrtv\\'\"]|[0-7]{3}))*", raw):
            fail("unrecognized manager environment escaping")
        return os.fsdecode(codecs.escape_decode(os.fsencode(raw))[0])
    return "" if value == '""' else value


def save(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(path)


def account_spec(account: str | None, uid: int | None, layout: Layout) -> dict:
    command = ["systemctl"]
    env = {}
    root = layout.service.parent
    if account is not None:
        home = Path(pwd.getpwnam(account).pw_dir)
        command = manager_command(account, uid)
        env["HOME"] = str(home)
        # Match the running manager's unit and job-lock locations.
        exported = execute([*command, "show-environment"])
        for line in exported.splitlines():
            key, separator, value = line.partition("=")
            if separator and key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                value = environment_value(value)
                if not value:
                    continue
                if not Path(value).is_absolute() or any(
                    ord(char) < 32 or ord(char) == 127 for char in value
                ):
                    fail(f"{account}: non-absolute {key} requires review")
                env[key] = value
        root = Path(env.get("XDG_CONFIG_HOME", str(home / ".config"))) / "systemd/user"
    return {
        "account": account,
        "uid": uid,
        "command": command,
        "env": env,
        "unit_roots": [str(root)],
        "active": [],
        "states": {},
    }


def inventory(layout: Layout) -> dict:
    specs = [account_spec(None, None, layout)]
    specs.extend(account_spec(account, uid, layout) for account, uid in user_managers())
    # A user without a manager can still have a foreground operation using
    # the default job-lock directory.
    accounts = {spec["account"] for spec in specs}
    for entry in pwd.getpwall():
        home = Path(entry.pw_dir)
        if entry.pw_name not in accounts and (home / ".cache/vaultkeep/locks").is_dir():
            specs.append(
                {
                    "account": entry.pw_name,
                    "uid": None,
                    "command": None,
                    "env": {"HOME": str(home)},
                    "active": [],
                    "states": {},
                }
            )
    for spec in specs:
        command = spec["command"]
        if command is None:
            continue
        loaded = execute(
            [*command, "list-units", "--all", "--plain", "--no-legend", "--no-pager", *PATTERNS]
        )
        names = set()
        for line in loaded.splitlines():
            fields = line.split()
            if not fields:
                continue
            unit = fields[0]
            if unit in ("vaultkeep@.timer", "vaultkeep-trigger@.service"):
                continue
            if (
                (unit.startswith("vaultkeep@") and unit.endswith(".timer"))
                or (unit.startswith("vaultkeep-trigger@") and unit.endswith(".service"))
                or unit == "vaultkeep-trigger.service"
            ):
                names.add(unit)
            elif unit.startswith("vaultkeep@") or unit.startswith("vaultkeep-trigger-exec@"):
                # Some managers return a superset; activity() checks workers.
                continue
            else:
                fail(
                    issue(
                        f"User '{spec['account'] or 'root'}'",
                        f"Unexpected unit in systemd inventory: {line}",
                    )
                )
        for unit in sorted(names):
            state = properties(command, unit)
            # Only launchers that need to be stopped require ownership evidence.
            if state["ActiveState"] in ("inactive", "failed"):
                continue
            if state["LoadState"] != "loaded":
                fail(
                    issue(
                        launcher_resource(spec, unit),
                        f"Cannot resolve launcher definition: LoadState={state['LoadState']}; "
                        "review systemctl cat and the installed unit file.",
                    )
                )
            if state["UnitFileState"] not in (
                "enabled",
                "enabled-runtime",
                "disabled",
                "static",
                "indirect",
                "linked",
                "linked-runtime",
            ):
                fail(
                    issue(
                        launcher_resource(spec, unit),
                        f"Unexpected systemd UnitFileState: {state['UnitFileState']!r}; "
                        "review launcher enablement.",
                    )
                )
            fragment = Path(state["FragmentPath"])
            try:
                if not fragment.is_absolute() or fragment.is_symlink() or not fragment.is_file():
                    fail("Launcher fragment must be an absolute, regular unit file.")
                if unit.startswith("vaultkeep-trigger"):
                    if unit == "vaultkeep-trigger.service":
                        fail(
                            "Legacy standalone monitor requires migration to a per-job monitor; "
                            "review the unit with systemctl cat before maintenance."
                        )
                    if spec["account"] is None:
                        fail(
                            "Per-job Trigger monitors require a user manager; review systemctl cat "
                            "and reinstall the monitor as its owning user."
                        )
                    if fragment.name != unit or not fragment.read_text().startswith(
                        f"# Managed by Vaultkeep: {unit}\n"
                    ):
                        fail("Monitor unit identity or Vaultkeep ownership marker does not match.")
                    if state.get("DropInPaths") or fragment.with_name(unit + ".d").exists():
                        fail(
                            "Monitor has local overrides; review systemctl cat before maintenance."
                        )
                    check_trigger_command(state, unit, layout.bin, spec["account"] or "root")
                elif spec["account"] is None:
                    if fragment != layout.timer:
                        fail("Core timer fragment differs from the installed Vaultkeep template.")
                elif fragment.name != unit or not fragment.read_text().startswith(
                    "[Unit]\nDescription=Vaultkeep user backup timer "
                ):
                    fail("User timer identity or generated Vaultkeep definition does not match.")
                if str(fragment.parent) not in spec["unit_roots"]:
                    fail("Launcher is outside the manager's configured unit root.")
            except (ValueError, OSError) as error:
                fail(issue(launcher_resource(spec, unit), exception_summary(error)))
            spec["states"][unit] = state["UnitFileState"]
            # Also pause launchers that are starting or restarting.
            spec["active"].append(unit)
    return {"accounts": specs}


def pause(path: Path, layout: Layout) -> None:
    document = inventory(layout)
    check_activity(layout, document)
    # Persist the full resume list before the first stop (including signals).
    save(path, document)
    for spec in document["accounts"]:
        for unit in spec["active"]:
            execute([*spec["command"], "stop", unit])


def check_activity(layout: Layout, document: dict | None = None) -> None:
    activity(layout, True, False, ["core", "trigger"], launchers=document or inventory(layout))


def check_paused(path: Path) -> None:
    document = json.loads(path.read_text())
    for spec in document["accounts"]:
        for unit, enabled in spec["states"].items():
            state = properties(spec["command"], unit)
            if absent_unit(state):
                continue
            if state["UnitFileState"] != enabled or state["ActiveState"] not in (
                "inactive",
                "failed",
            ):
                fail(
                    issue(
                        launcher_resource(spec, unit),
                        "Launcher state changed during maintenance: "
                        f"{state['ActiveState']}/{state.get('SubState', '<missing>')}, "
                        f"UnitFileState={state['UnitFileState']} "
                        f"(expected {enabled}, inactive or failed).",
                    )
                )


def resume(path: Path) -> None:
    document = json.loads(path.read_text())
    errors = []
    for spec in document["accounts"]:
        for unit in spec["active"]:
            try:
                state = properties(spec["command"], unit)
                if absent_unit(state):
                    continue
                if state["UnitFileState"] != spec["states"][unit]:
                    fail(
                        issue(
                            launcher_resource(spec, unit),
                            "Enablement changed during maintenance: "
                            f"UnitFileState={state['UnitFileState']} "
                            f"(expected {spec['states'][unit]}).",
                        )
                    )
                execute([*spec["command"], "start", unit])
                # A monitor can exit after startup while reading its job. Its
                # subsequent health is outside the deployment transaction.
                if unit.endswith(".service"):
                    continue
                state = properties(spec["command"], unit)
                if not absent_unit(state) and state["ActiveState"] != "active":
                    fail(
                        issue(
                            launcher_resource(spec, unit),
                            "Launcher did not resume: systemd state "
                            f"{state['ActiveState']}/{state.get('SubState', '<missing>')}.",
                        )
                    )
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                traceback.print_exc(file=sys.stderr)
                summary = exception_summary(error)
                errors.append(
                    summary
                    if summary.startswith("Issue: ")
                    else issue(launcher_resource(spec, unit), summary)
                )
    if errors:
        fail("\n".join(errors))


def main() -> None:
    action, *args = sys.argv[1:]
    if action == "check-activity":
        check_activity(Layout())
        return
    (journal,) = args
    path = Path(journal)
    if action == "pause":
        pause(path, Layout())
    elif action == "check-paused":
        check_paused(path)
    elif action == "resume":
        resume(path)
    else:
        fail(f"unknown maintenance operation: {action}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        traceback.print_exc(file=sys.stderr)
        report_error(exception_summary(error))
        raise SystemExit(1) from None
