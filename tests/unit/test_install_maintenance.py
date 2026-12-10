"""Root/user launcher lifecycle and privilege boundaries of installer maintenance."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def helper(monkeypatch):
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location(
        "install_maintenance", scripts / "install_maintenance.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.pwd, "getpwall", lambda: [])
    return module


def test_empty_system_and_user_launcher_inventories_can_pause_and_resume(
    helper, monkeypatch, tmp_path
):
    monkeypatch.setattr(helper, "user_managers", lambda: [("alice", 1000)])
    monkeypatch.setattr(
        helper.pwd, "getpwnam", lambda account: SimpleNamespace(pw_dir=str(tmp_path / account))
    )
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        assert "show-environment" in argv or "list-units" in argv
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(helper.subprocess, "run", run)
    layout = SimpleNamespace(service=tmp_path / "system/vaultkeep@.service")
    journal = tmp_path / "journal.json"
    monkeypatch.setattr(helper, "check_activity", lambda *args: None)

    helper.pause(journal, layout)
    helper.resume(journal)

    specs = json.loads(journal.read_text())["accounts"]
    assert [spec["account"] for spec in specs] == [None, "alice"]
    assert all(spec["active"] == [] and spec["states"] == {} for spec in specs)
    listings = [argv for argv in calls if "list-units" in argv]
    assert len(listings) == 2
    assert listings[0][0] == "systemctl"
    assert listings[1][:3] == ["runuser", "-u", "alice"]


def test_user_launchers_preserve_all_activity_enablement_combinations(
    helper, monkeypatch, tmp_path
):
    root = tmp_path / "user-units"
    root.mkdir()
    units = [f"vaultkeep-trigger@job-{index}.service" for index in range(4)]
    states = {}
    for index, unit in enumerate(units):
        path = root / unit
        path.write_text(f"# Managed by Vaultkeep: {unit}\n")
        states[unit] = {
            "LoadState": "loaded",
            "ActiveState": "active" if index % 2 == 0 else "inactive",
            "SubState": "running" if index % 2 == 0 else "dead",
            "FragmentPath": str(path),
            "DropInPaths": "",
            "ExecStart": "{ path=/usr/local/bin/vaultkeep ; argv[]=/usr/local/bin/vaultkeep "
            "--user --config /jobs/app.yaml trigger monitor ; ignore_errors=no ; }",
            "UnitFileState": "enabled-runtime" if index < 2 else "disabled",
        }
    monkeypatch.setattr(helper, "user_managers", lambda: [("alice", 1000)])
    monkeypatch.setattr(
        helper,
        "account_spec",
        lambda account, uid, layout: {
            "account": account,
            "uid": uid,
            "command": ["user"] if account else ["root"],
            "unit_roots": [str(root)],
            "active": [],
            "states": {},
        },
    )
    monkeypatch.setattr(helper, "properties", lambda command, unit: dict(states[unit]))
    journal = tmp_path / "journal.json"
    actions = []

    def execute(argv, **kwargs):
        if argv[1] == "list-units":
            return "\n".join(f"{unit} loaded" for unit in units) if argv[0] == "user" else ""
        action, unit = argv[1:]
        # Resume metadata must be durable before the first stop.
        assert json.loads(journal.read_text())["accounts"][1]["active"] == [units[0], units[2]]
        actions.append((action, unit))
        states[unit]["ActiveState"] = "active" if action == "start" else "inactive"
        return ""

    monkeypatch.setattr(helper, "execute", execute)
    monkeypatch.setattr(helper, "check_activity", lambda *args: None)
    layout = SimpleNamespace(
        timer=tmp_path / "vaultkeep@.timer", bin=Path("/usr/local/bin/vaultkeep")
    )
    helper.pause(journal, layout)
    assert actions == [("stop", units[0]), ("stop", units[2])]
    helper.resume(journal)
    assert actions[2:] == [("start", units[0]), ("start", units[2])]
    assert [states[unit]["UnitFileState"] for unit in units] == [
        "enabled-runtime",
        "enabled-runtime",
        "disabled",
        "disabled",
    ]


def test_resume_attempts_remaining_user_units_after_a_failure(helper, monkeypatch, tmp_path):
    journal = tmp_path / "journal.json"
    units = ["vaultkeep@a.timer", "vaultkeep@b.timer"]
    journal.write_text(
        json.dumps(
            {
                "accounts": [
                    {
                        "account": "alice",
                        "command": ["user"],
                        "active": units,
                        "states": dict.fromkeys(units, "disabled"),
                    }
                ]
            }
        )
    )
    monkeypatch.setattr(
        helper,
        "properties",
        lambda *args: {
            "UnitFileState": "disabled",
            "ActiveState": "active",
        },
    )
    calls = []

    def execute(argv):
        calls.append(argv[-1])
        if argv[-1] == units[0]:
            raise ValueError("user manager rejected start")
        return ""

    monkeypatch.setattr(helper, "execute", execute)
    with pytest.raises(ValueError, match=r"alice.*a\.timer"):
        helper.resume(journal)
    assert calls == units
    assert journal.exists()


@pytest.mark.parametrize(
    "encoded,expected",
    [
        ("/home/alice/.config", "/home/alice/.config"),
        ("$'/home/alice/config with spaces'", "/home/alice/config with spaces"),
        (r"$'/home/alice/it\'s literal'", "/home/alice/it's literal"),
        (r"$'/home/alice/a\\b'", "/home/alice/a\\b"),
        ("$'/home/alice/é$(touch /tmp/unused)'", "/home/alice/é$(touch /tmp/unused)"),
        ('""', ""),
    ],
)
def test_xdg_environment_shell_quoting_is_decoded_as_data(helper, encoded, expected):
    assert helper.environment_value(encoded) == expected


@pytest.mark.parametrize(
    "changed,reason",
    [
        ({"LoadState": "masked"}, "Cannot resolve launcher definition: LoadState=masked"),
        ({"UnitFileState": "masked"}, "Unexpected systemd UnitFileState: 'masked'"),
    ],
)
def test_launcher_refusal_reports_account_unit_and_actual_states(
    helper, monkeypatch, tmp_path, changed, reason
):
    unit = "vaultkeep-trigger@Bisq_sd0-srv_backups-633490673caaf382.service"
    specs = [{"account": "bisquser", "command": ["user"]}]
    monkeypatch.setattr(helper, "account_spec", lambda *args: specs[0])
    monkeypatch.setattr(helper, "user_managers", lambda: [])
    monkeypatch.setattr(helper, "execute", lambda *a, **kw: f"{unit} loaded\n")
    state = {
        "LoadState": "loaded",
        "ActiveState": "active",
        "SubState": "running",
        "UnitFileState": "enabled",
        **changed,
    }
    monkeypatch.setattr(helper, "properties", lambda *args: state)

    with pytest.raises(ValueError) as caught:
        helper.pause(tmp_path / "journal.json", None)

    message = str(caught.value)
    assert message.startswith(f"Issue: User 'bisquser', unit '{unit}'\n       ")
    assert reason in message
    assert len(message.splitlines()) == 2
    assert "ERROR:" not in message and "inconclusive" not in message
    assert not (tmp_path / "journal.json").exists()


@pytest.fixture
def managed_monitor(helper, monkeypatch, tmp_path, valid_config, system_execution):
    """Disposable managed files with simulated service manager and execution scope."""
    import importlib

    from vaultkeep.trigger.config import load_config
    from vaultkeep.trigger.service import render_service, service_name

    support = importlib.import_module("install_support")
    home = tmp_path / "alice"
    root = home / ".config/systemd/user"
    root.mkdir(parents=True)
    jobs = home / ".config/vaultkeep/jobs"
    jobs.mkdir(parents=True)
    config = jobs / "app.yaml"
    valid_config["application"] = {
        "name": "bisq",
        "data_dir": str(home),
        "matcher": {"entrypoints": [{"kind": "script", "value": "/opt/bisq"}]},
    }
    valid_config["trigger"] = {"enabled": True}
    config.write_text(json.dumps(valid_config))
    trigger = load_config(config)
    unit = service_name(trigger)
    fragment = root / unit
    fragment.write_text(render_service(trigger))
    raw_command = next(
        line[10:] for line in fragment.read_text().splitlines() if line.startswith("ExecStart=")
    )
    states = {
        unit: {
            "LoadState": "loaded",
            "ActiveState": "active",
            "SubState": "running",
            "FragmentPath": str(fragment),
            "DropInPaths": "",
            "UnitFileState": "enabled",
            "ExecStart": (
                f"{{ path=/usr/local/bin/vaultkeep ; argv[]={raw_command} ; ignore_errors=no ; }}"
            ),
            "Type": "simple",
            "Restart": "on-failure",
            "UMask": "0077",
            "MainPID": "99999999",
            "ControlPID": "0",
        }
    }
    entry = SimpleNamespace(pw_dir=str(home), pw_name="alice")
    original = helper.pwd.getpwnam
    monkeypatch.setattr(
        helper.pwd, "getpwnam", lambda name: entry if name == "alice" else original(name)
    )
    monkeypatch.setattr(helper, "user_managers", lambda: [("alice", 1000)])
    calls = []

    def execute(argv, **kwargs):
        calls.append(argv)
        if "show-environment" in argv:
            return ""
        if "list-jobs" in argv:
            return ""
        if "list-units" in argv:
            return (
                "\n".join(
                    f"{name} loaded {state['ActiveState']} {state['SubState']}"
                    for name, state in states.items()
                )
                if "--user" in argv
                else ""
            )
        if "stop" in argv or "start" in argv:
            state = states[argv[-1]]
            action = "start" if "start" in argv else "stop"
            state.update(
                ActiveState="active" if action == "start" else "inactive",
                SubState="running" if action == "start" else "dead",
            )
            return ""
        pytest.fail(f"unexpected command: {argv}")

    absent = {
        "LoadState": "not-found",
        "ActiveState": "inactive",
        "SubState": "dead",
        "FragmentPath": "",
        "DropInPaths": "",
        "ExecStart": "",
        "UnitFileState": "",
    }
    for module in (helper, support):
        monkeypatch.setattr(module, "execute", execute)
        monkeypatch.setattr(
            module, "properties", lambda command, name: dict(states.get(name, absent))
        )
    layout = SimpleNamespace(
        service=tmp_path / "system/vaultkeep@.service",
        timer=tmp_path / "system/vaultkeep@.timer",
        bin=Path("/usr/local/bin/vaultkeep"),
        manifest=tmp_path / "manifest",
        var=tmp_path / "var",
    )
    return SimpleNamespace(
        layout=layout,
        unit=unit,
        states=states,
        fragment=fragment,
        calls=calls,
    )


@pytest.mark.parametrize(
    "active,sub",
    [
        ("active", "running"),
        ("activating", "auto-restart"),
        ("failed", "failed"),
        ("inactive", "dead"),
        ("activating", "start"),
        ("deactivating", "stop-sigterm"),
    ],
)
def test_inventory_records_launchers_that_need_pausing(helper, managed_monitor, active, sub):
    job = managed_monitor
    job.states[job.unit].update(ActiveState=active, SubState=sub)
    spec = helper.inventory(job.layout)["accounts"][1]
    if active in ("inactive", "failed"):
        assert spec["states"] == {} and spec["active"] == []
    else:
        assert spec["states"] == {job.unit: "enabled"} and spec["active"] == [job.unit]


@pytest.mark.parametrize("enabled", ["enabled", "enabled-runtime", "disabled"])
@pytest.mark.parametrize(
    "active,sub",
    [
        ("active", "running"),
        ("activating", "auto-restart"),
        ("failed", "failed"),
        ("inactive", "dead"),
    ],
)
def test_monitor_pause_resume_preserves_enablement_and_runtime_intent(
    helper, managed_monitor, tmp_path, enabled, active, sub
):
    job = managed_monitor
    job.states[job.unit].update(
        ActiveState=active,
        SubState=sub,
        UnitFileState=enabled,
        MainPID="99999999" if active == "active" else "0",
    )
    journal = tmp_path / "journal.json"
    helper.pause(journal, job.layout)
    helper.resume(journal)
    actions = [call for call in job.calls if "start" in call or "stop" in call]
    assert [call[-2] for call in actions] == (
        ["stop", "start"] if active in ("active", "activating") else []
    )
    assert job.states[job.unit]["UnitFileState"] == enabled


@pytest.mark.parametrize(
    "problem,reason",
    [
        ("marker", "ownership marker"),
        ("override", "local overrides"),
        ("executable", "ExecStart executable"),
        ("arguments", "ExecStart arguments"),
        ("location", "configured unit root"),
        ("identity", "unit identity"),
    ],
)
def test_foreign_or_malformed_launcher_is_rejected_without_mutation(
    helper, managed_monitor, tmp_path, problem, reason
):
    job = managed_monitor
    state = job.states[job.unit]
    if problem == "marker":
        job.fragment.write_text("# foreign\n")
    elif problem == "override":
        state["DropInPaths"] = "/override.conf"
    elif problem == "executable":
        state["ExecStart"] = state["ExecStart"].replace("/usr/local/bin/vaultkeep", "/bin/foreign")
    elif problem == "arguments":
        state["ExecStart"] = state["ExecStart"].replace("trigger monitor", "run")
    else:
        path = tmp_path / (job.unit if problem == "location" else "wrong.service")
        path.write_bytes(job.fragment.read_bytes())
        state["FragmentPath"] = str(path)
    before = job.fragment.read_bytes()
    with pytest.raises(ValueError, match=reason) as caught:
        helper.pause(tmp_path / "journal.json", job.layout)
    assert job.unit in str(caught.value)
    assert job.fragment.read_bytes() == before
    assert not any("stop" in call for call in job.calls)


@pytest.mark.parametrize("problem", ["backup", "transition", "pid", "lock"])
def test_restarting_monitor_cannot_hide_protected_or_unknown_activity(
    helper, managed_monitor, tmp_path, problem
):
    import fcntl

    job = managed_monitor
    state = job.states[job.unit]
    state.update(ActiveState="activating", SubState="auto-restart", MainPID="0")
    if problem == "backup":
        job.states["vaultkeep@app.service"] = {
            **state,
            "ActiveState": "active",
            "SubState": "running",
        }
        reason = "protected backup/worker activity"
    elif problem == "transition":
        state["SubState"] = "start-post"
        reason = "Cannot establish safe monitor activity"
    elif problem == "pid":
        del state["MainPID"]
        reason = "MainPID is missing or invalid"
    else:
        job.layout.var.mkdir()
        locks = job.layout.var / "locks"
        locks.mkdir()
        reason = "held runtime/job lock"
    with (tmp_path / "backup.lock" if problem != "lock" else locks / "backup.lock").open(
        "w"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match=reason):
            helper.pause(tmp_path / "journal.json", job.layout)
    assert not (tmp_path / "journal.json").exists()
    assert not any("stop" in call for call in job.calls)


def test_legacy_monitor_launcher_order_is_identified(helper, managed_monitor):
    job = managed_monitor
    state = job.states[job.unit]
    state["ExecStart"] = state["ExecStart"].replace("--user --config", "--user trigger --config")
    state["ExecStart"] = state["ExecStart"].replace(" trigger monitor", " monitor")
    assert helper.inventory(job.layout)["accounts"][1]["states"] == {job.unit: "enabled"}


def test_missing_monitor_after_pause_is_ignored(helper, managed_monitor, tmp_path):
    job = managed_monitor
    journal = tmp_path / "journal.json"
    helper.pause(journal, job.layout)
    del job.states[job.unit]
    job.fragment.unlink()

    helper.check_paused(journal)
    helper.resume(journal)

    assert any("stop" in call for call in job.calls)
    assert not any("start" in call for call in job.calls)


def test_disabled_unloaded_monitor_is_left_alone(helper, managed_monitor, monkeypatch):
    job = managed_monitor
    job.states[job.unit].update(ActiveState="inactive", SubState="dead", UnitFileState="disabled")
    execute = helper.execute
    monkeypatch.setattr(
        helper, "execute", lambda argv, **kw: "" if "list-units" in argv else execute(argv, **kw)
    )
    spec = helper.inventory(job.layout)["accounts"][1]
    assert spec["states"] == {} and spec["active"] == []
