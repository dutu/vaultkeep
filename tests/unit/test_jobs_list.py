"""Job inventory uses the selected scope and installed execution selections."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from vaultkeep.cli import jobs, main
from vaultkeep.config.identity import JobIdentity
from vaultkeep.errors import TimerError
from vaultkeep.schedule import TimerManager
from vaultkeep.trigger.service import InstalledService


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
    assert lines[2].split() == ["Job", "Automation", "Automation", "state", "Backup", "Next", "run"]
    assert next(line for line in lines if line.startswith("manual")).split()[1:4] == [
        "Manual",
        "—",
        "IDLE",
    ]
    assert "NEEDS PARAMETERS" in result.out and "Invalid configuration" in result.out
    assert "NOT INSTALLED" in next(line for line in lines if line.startswith("uninstalled"))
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
        unit, identity, "", {"ActiveState": "active", "SubState": "running"}, False
    )

    def find(source):
        assert source == path
        return service

    def backup(_paths, job_id, scope):
        assert (job_id, scope) == (identity.job_id, identity.scope)
        return {"activity": "IDLE"}

    monkeypatch.setattr(jobs, "find_service", find)
    monkeypatch.setattr(jobs, "backup_status", backup)
    assert main(["--user", "jobs", "list", "--verbose"]) == 0
    result = capsys.readouterr()
    assert "Trigger" in result.out and "ACTIVE" in result.out and "On app shutdown" in result.out
    assert str(path) in result.out and "--param repo=saved" in result.out
    assert result.err == ""


@pytest.mark.parametrize("option", [("--config", "some.yaml"), ("--param", "repo=nas-a")])
def test_jobs_list_rejects_job_selection(option):
    with pytest.raises(SystemExit) as error:
        main(["--user", *option, "jobs", "list"])
    assert error.value.code == 2
