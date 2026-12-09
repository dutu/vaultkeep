"""Job inventory uses the selected scope and installed execution selections."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from vaultkeep.cli import jobs, main
from vaultkeep.config.identity import JobIdentity
from vaultkeep.errors import TimerError
from vaultkeep.schedule import TimerManager
from vaultkeep.trigger.models import InstanceState, utc_now
from vaultkeep.trigger.service import InstalledService, service_name
from vaultkeep.trigger.state import StateStore


@pytest.mark.parametrize("user_mode", [False, True])
def test_jobs_list_scope_and_timer_selections(
    user_mode, monkeypatch, tmp_path, valid_config, capsys
):
    user_config = tmp_path / "user"
    root_config = tmp_path / "root"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_config))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "user-state"))
    monkeypatch.setenv("VAULTKEEP_CONFIG_ROOT", str(root_config))
    monkeypatch.setenv("VAULTKEEP_VAR_ROOT", str(tmp_path / "root-state"))
    monkeypatch.setenv("VAULTKEEP_SYSTEMD_ROOT", str(tmp_path / "system"))

    def owner(mode):
        assert mode == user_mode
        return (0, 0)

    monkeypatch.setattr(jobs, "runtime_owner", owner)
    manager = TimerManager(user_mode=user_mode)
    folder = manager.paths.jobs_root
    folder.mkdir(parents=True)

    def write_job(name, *, folder=folder, scheduled=False, template=False):
        config = deepcopy(valid_config)
        config["job"]["id"] = name
        config["schedule"]["enabled"] = scheduled
        if template:
            config["destination"]["name_template"] += "-{repo}"
        path = folder / f"{name}.yaml"
        path.write_text(json.dumps(config))
        return path

    manual = write_job("manual")
    schedule = write_job("scheduled", scheduled=True, template=True)
    write_job("uninstalled", scheduled=True)
    write_job("template", template=True)
    (folder / "invalid.yaml").write_text("[")
    (folder / "ignored.yaml.example").write_text("[")
    other_scope = root_config / "jobs" if user_mode else user_config / "vaultkeep/jobs"
    other_scope.mkdir(parents=True)
    write_job("outside", folder=other_scope)

    registry = {}
    for repo in ("nas-a", "nas-b"):
        params = {"repo": repo}
        instance = manager._instance_id(schedule, "scheduled", params)
        service = manager._service_drop_in_path(instance)
        service.parent.mkdir(parents=True, exist_ok=True)
        service.write_text(manager._service_content(schedule, instance, params))
        registry[instance] = str(manager._timer_drop_in_path(instance))
    manager.paths.registry_path.parent.mkdir(parents=True)
    manager.paths.registry_path.write_text(json.dumps({"instances": registry}))

    def timer(unit, *, user_mode):
        assert user_mode == manager.user_mode
        if unit == "vaultkeep@uninstalled.timer":
            return {
                "LoadState": "not-found" if user_mode else "loaded",
                "ActiveState": "inactive",
                "UnitFileState": "disabled" if user_mode else "static",
            }
        assert unit.removesuffix(".timer").removeprefix("vaultkeep@") in registry
        if "nas-b" in unit:
            raise TimerError("timer manager unavailable for this instance")
        return {
            "LoadState": "loaded",
            "ActiveState": "active",
            "UnitFileState": "enabled",
            "NextElapseUSecRealtime": "Wed 2026-12-09 11:30:00 EET",
        }

    running = JobIdentity(schedule, "scheduled", {"repo": "nas-a"})
    monkeypatch.setattr("vaultkeep.schedule.status.unit_properties", timer)
    monkeypatch.setattr(
        jobs,
        "backup_status",
        lambda paths, name, scope: {"activity": "RUNNING" if scope == running.scope else "IDLE"},
    )
    args = ["--user"] if user_mode else []
    assert main([*args, "jobs", "list"]) == 15
    plain = capsys.readouterr()
    assert str(manual) not in plain.out
    assert "Saved parameters" not in plain.out
    assert "nas-a" not in plain.out and "nas-b" not in plain.out

    assert main([*args, "jobs", "list", "--verbose"]) == 15
    result = capsys.readouterr()
    lines = result.out.splitlines()
    assert lines[2].split() == [
        "Job",
        "Automation",
        "Automation",
        "state",
        "Health",
        "Backup",
        "Next",
        "run",
    ]
    assert next(line for line in lines if line.startswith("manual")).split()[1:5] == [
        "Manual",
        "—",
        "—",
        "IDLE",
    ]
    assert "NEEDS PARAMETERS" in result.out and "Invalid configuration" in result.out
    assert next(line for line in lines if line.startswith("uninstalled")).split() == [
        "uninstalled",
        "Schedule",
        "NOT",
        "INSTALLED",
        "—",
        "IDLE",
        "—",
    ]
    assert "outside" not in result.out and "ignored" not in result.out
    row_a = next(index - 1 for index, line in enumerate(lines) if "--param repo=nas-a" in line)
    assert lines[row_a].startswith("scheduled") and "ACTIVE" in lines[row_a]
    assert "RUNNING" in lines[row_a]
    assert "Wed 2026-12-09 11:30:00 EET" in lines[row_a]
    assert str(schedule) in lines[row_a + 1] and "--param repo=nas-a" in lines[row_a + 1]
    row_b = next(index - 1 for index, line in enumerate(lines) if "--param repo=nas-b" in line)
    assert "UNKNOWN" in lines[row_b] and "--param repo=nas-b" in lines[row_b + 1]
    assert "timer manager unavailable for this instance" in result.err


def test_jobs_list_uses_installed_trigger_selection(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    manager = TimerManager(user_mode=True)
    path = manager.paths.jobs_root / "app.yml"
    path.parent.mkdir(parents=True)
    path.write_text("[")  # The installed selection survives broken YAML.
    unit = "vaultkeep-trigger@app.service"
    manager.paths.units_root.mkdir(parents=True)
    (manager.paths.units_root / unit).touch()
    identity = JobIdentity(path, "app", {"repo": "saved"})
    service = InstalledService(
        unit,
        identity,
        "",
        {"ActiveState": "active", "SubState": "running", "UnitFileState": "enabled"},
        False,
    )

    def find(source):
        assert source == path
        return service

    def backup(_paths, job_id, scope):
        assert (job_id, scope) == (identity.job_id, identity.scope)
        return {"activity": "IDLE"}

    monkeypatch.setattr(jobs, "find_service", find)
    monkeypatch.setattr(jobs, "backup_status", backup)
    monkeypatch.setattr("vaultkeep.trigger.status.state_root", lambda _: tmp_path / "trigger-state")
    assert main(["--user", "jobs", "list", "--verbose"]) == 0
    result = capsys.readouterr()
    assert "Trigger" in result.out and "ACTIVE" in result.out and "On app shutdown" in result.out
    assert str(path) in result.out and "--param repo=saved" in result.out
    assert result.err == ""


def test_jobs_list_and_status_share_current_trigger_warning(
    monkeypatch, tmp_path, valid_config, capsys
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    path = TimerManager(user_mode=True).paths.jobs_root / "app.yaml"
    path.parent.mkdir(parents=True)
    valid_config["schedule"] = {"enabled": False}
    valid_config["trigger"] = {"enabled": True}
    valid_config["application"] = {
        "name": "electrum",
        "data_dir": str(tmp_path / "wallet"),
        "matcher": {"entrypoints": [{"kind": "script", "value": "/opt/electrum/run"}]},
    }
    path.write_text(json.dumps(valid_config))
    identity = JobIdentity(path, "app", {})
    installed = InstalledService(
        "vaultkeep-trigger@app.service",
        identity,
        "",
        {"ActiveState": "active", "SubState": "running", "UnitFileState": "enabled"},
        False,
    )
    store = StateStore(tmp_path / "trigger-state")
    monkeypatch.setattr(jobs, "find_service", lambda _: installed)
    monkeypatch.setattr("vaultkeep.trigger.status.find_service", lambda _: installed)
    monkeypatch.setattr("vaultkeep.trigger.status.state_root", lambda _: store.root)
    monkeypatch.setattr("vaultkeep.trigger.status._monitor_status", lambda _: "running")
    monkeypatch.setattr(
        "vaultkeep.trigger.status._monitor_started_at", lambda _: "2000-01-01T00:00:00Z"
    )

    state = InstanceState(instance_id="app", last_monitor_update=utc_now())
    for outcome, expected_health in (("outcome_unknown", "WARNING"), ("created", "OK")):
        state.attempt_summaries.append(
            {"attempt_id": outcome, "request_id": outcome, "outcome": outcome}
        )
        store.write_instance(state)
        assert main(["--user", "--config", str(path), "status", "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["trigger"]["health"] == expected_health

        assert main(["--user", "jobs", "list", "--verbose"]) == 0
        result = capsys.readouterr()
        row = next(line for line in result.out.splitlines() if line.startswith("app"))
        assert row.split() == [
            "app",
            "Trigger",
            "ACTIVE",
            expected_health,
            "IDLE",
            "On",
            "app",
            "shutdown",
        ]
        assert (
            "Issue: The latest Trigger backup attempt has an unknown outcome" in result.out
        ) == (outcome == "outcome_unknown")
        assert result.err == ""


@pytest.mark.parametrize("outcome", [None, "created", "outcome_unknown"])
def test_jobs_list_and_trigger_disable_agree_when_monitor_is_absent(
    monkeypatch, tmp_path, valid_config, capsys, outcome
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    path = TimerManager(user_mode=True).paths.jobs_root / "app.yaml"
    path.parent.mkdir(parents=True)
    valid_config["schedule"] = {"enabled": False}
    valid_config["trigger"] = {"enabled": True}
    valid_config["application"] = {
        "name": "electrum",
        "data_dir": str(tmp_path / "wallet"),
        "matcher": {"entrypoints": [{"kind": "script", "value": "/opt/electrum/run"}]},
    }
    path.write_text(json.dumps(valid_config))
    unit = service_name(path)
    store = StateStore(tmp_path / "trigger-state")
    monkeypatch.setattr("vaultkeep.trigger.status.state_root", lambda _: store.root)
    monkeypatch.setattr(
        "vaultkeep.trigger.service._systemctl",
        lambda *args: f"{unit} disabled\n" if args[0] == "list-unit-files" else "",
    )

    def inspect(name, *, user_mode):
        assert name == unit and user_mode
        return {"LoadState": "not-found", "ActiveState": "inactive", "SubState": "dead"}

    monkeypatch.setattr("vaultkeep.schedule.status.unit_properties", inspect)
    state = InstanceState(instance_id="app")
    if outcome is not None:
        state.attempt_summaries.append(
            {"attempt_id": "attempt", "request_id": "request", "outcome": outcome}
        )
    store.write_instance(state)

    assert main(["--user", "jobs", "list", "--verbose"]) == 0
    report = capsys.readouterr()
    row = next(line for line in report.out.splitlines() if line.startswith("app"))
    health = "WARNING" if outcome == "outcome_unknown" else "—"
    assert row.split() == ["app", "Trigger", "NOT", "INSTALLED", health, "IDLE", "—"]
    assert (
        "Issue: Trigger recovery records exist, but the monitor service is missing." in report.out
    ) == (health == "WARNING")
    assert report.err == ""

    assert main(["--user", "--config", str(path), "trigger", "disable"]) == 2
    assert f"managed monitor service not found: {unit}" in capsys.readouterr().err


@pytest.mark.parametrize("option", [("--config", "some.yaml"), ("--param", "repo=nas-a")])
def test_jobs_list_rejects_job_selection(option):
    with pytest.raises(SystemExit) as error:
        main(["--user", *option, "jobs", "list"])
    assert error.value.code == 2
