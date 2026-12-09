"""Trigger contributes monitoring and dispatch evidence to unified job status."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from tests.helpers.trigger import make_request
from vaultkeep.application import Observation
from vaultkeep.cli import main
from vaultkeep.cli.status import collect_status
from vaultkeep.config.identity import JobIdentity
from vaultkeep.trigger.config import load_config
from vaultkeep.trigger.models import (
    AttemptOutcome,
    InstanceState,
    LaunchRecord,
    ObservationRecord,
    Receipt,
    utc_now,
)
from vaultkeep.trigger.service import InstalledService, service_name
from vaultkeep.trigger.status import _monitor_started_at, _monitor_status
from vaultkeep.trigger.systemd import UnitState


@pytest.fixture
def selected_job(tmp_path, valid_config, store, monkeypatch):
    valid_config["application"] = {
        "name": "electrum",
        "data_dir": str(tmp_path / "wallet"),
        "matcher": {"entrypoints": [{"kind": "script", "value": "/opt/electrum/run"}]},
    }
    valid_config["trigger"] = {"enabled": True}
    valid_config["schedule"] = {"enabled": False}
    path = tmp_path / "app.yaml"
    path.write_text(json.dumps(valid_config))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "backup-state"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr("vaultkeep.trigger.status.state_root", lambda _scope: store.root)
    monkeypatch.setattr("vaultkeep.trigger.status._monitor_status", lambda _scope: "running")
    session = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    monkeypatch.setattr("vaultkeep.trigger.status._monitor_started_at", lambda _scope: session)
    monkeypatch.setattr(
        "vaultkeep.trigger.status.RealSystemdController.unit_state", lambda *_: None
    )
    config = load_config(path)
    instance = config.instances[0]
    state = InstanceState(
        instance_id="app",
        last_monitor_update=utc_now(),
        config_fingerprint=instance.fingerprint(),
        last_observation=ObservationRecord(Observation.RUNNING, utc_now()),
        armed=True,
    )
    store.write_instance(state)
    return path, config, state


def report(path):
    return collect_status(path, user_mode=True, runtime_params={})


@pytest.mark.parametrize(
    "stage,expected",
    [
        ("running", "RUNNING"),
        ("confirming", "CONFIRMING STOP"),
        ("stopped", "HAS STOPPED"),
        ("unseen", "NOT RUNNING"),
    ],
)
def test_application_detection_and_confirmed_shutdown(selected_job, store, stage, expected):
    path, config, state = selected_job
    if stage != "running":
        state.last_observation = ObservationRecord(Observation.STOPPED, utc_now())
    if stage == "confirming":
        state.candidate_since = state.last_observation.observed_at
    if stage == "stopped":
        request = make_request(config.instances[0])
        state.armed = False
        state.latest_request_id = request.request_id
        state.pending_request = replace(request, attempt_id="")
        state.last_observation = ObservationRecord(Observation.STOPPED, utc_now())
    if stage == "unseen":
        state.armed = False
    store.write_instance(state)
    data = report(path)
    assert data["trigger"]["application"] == expected
    assert data["trigger"]["monitor"] == "RUNNING"
    assert data["backup"]["activity"] == "IDLE"
    assert data["backup"]["previous"] is None


@pytest.mark.parametrize("observation", [Observation.RUNNING, Observation.STOPPED])
@pytest.mark.parametrize(
    "problem",
    [
        "stale",
        "old_session",
        "future",
        "stopped",
        "ambiguous",
        "unavailable",
        "changed_config",
        "missing_session",
        "missing_observation",
        "stale_observation",
        "future_observation",
    ],
)
def test_unreliable_monitoring_cannot_claim_application_state(
    selected_job, store, monkeypatch, problem, observation
):
    path, _config, state = selected_job
    state.last_observation = ObservationRecord(observation, utc_now())
    state.armed = observation is Observation.RUNNING
    if problem == "stale":
        state.last_monitor_update = "2000-01-01T00:00:00Z"
    elif problem == "future":
        state.last_monitor_update = "2999-01-01T00:00:00Z"
    elif problem == "old_session":
        state.last_observation = ObservationRecord(
            observation, (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        )
        session = utc_now()
        monkeypatch.setattr("vaultkeep.trigger.status._monitor_started_at", lambda _: session)
        state.last_monitor_update = utc_now()
    elif problem == "missing_session":
        monkeypatch.setattr("vaultkeep.trigger.status._monitor_started_at", lambda _: None)
    elif problem == "missing_observation":
        state.last_observation = None
    elif problem == "stale_observation":
        state.last_observation = ObservationRecord(observation, "2000-01-01T00:00:00Z")
    elif problem == "future_observation":
        state.last_observation = ObservationRecord(observation, "2999-01-01T00:00:00Z")
    elif problem == "stopped":
        monkeypatch.setattr("vaultkeep.trigger.status._monitor_status", lambda _: "stopped")
    elif problem == "changed_config":
        state.config_fingerprint = "other"
    else:
        state.last_observation = ObservationRecord(
            Observation.AMBIGUOUS if problem == "ambiguous" else Observation.INSPECTION_UNAVAILABLE,
            utc_now(),
        )
    store.write_instance(state)
    trigger = report(path)["trigger"]
    assert trigger["application"] == "UNKNOWN"
    if problem in ("old_session", "missing_observation", "stale_observation", "future_observation"):
        assert trigger["monitor"] == "RUNNING"


@pytest.mark.parametrize(
    "worker,expected",
    [
        (UnitState("loaded", "failed", "failed"), "FAILED"),
        (UnitState("not-found", "inactive", "dead"), "NOT INSTALLED"),
        (UnitState("loaded", "activating", "start"), "STARTING"),
    ],
)
def test_monitor_health_is_independent_of_backup_status(
    selected_job, monkeypatch, worker, expected
):
    path, _, _ = selected_job
    if worker.load_state == "loaded":
        installed = InstalledService(
            service_name(path), JobIdentity(path, "app", {}), "", {}, False
        )
        monkeypatch.setattr("vaultkeep.trigger.status.find_service", lambda _: installed)
    monkeypatch.setattr("vaultkeep.trigger.status._monitor_status", lambda _: "stopped")
    monkeypatch.setattr(
        "vaultkeep.trigger.status.RealSystemdController.unit_state", lambda *_: worker
    )
    data = report(path)
    assert data["trigger"]["monitor"] == expected
    assert data["backup"]["previous"] is None


@pytest.mark.parametrize(
    "outcome", [AttemptOutcome.BLOCKED, AttemptOutcome.DEFERRED, AttemptOutcome.OUTCOME_UNKNOWN]
)
def test_dispatch_outcomes_are_never_backup_results(selected_job, store, outcome):
    path, config, state = selected_job
    request = make_request(config.instances[0])
    store.write_request(request)
    state.attempt_summaries = [
        {
            "attempt_id": request.attempt_id,
            "request_id": request.request_id,
            "outcome": outcome.value,
        }
    ]
    store.write_instance(state)
    data = report(path)
    assert data["backup"]["previous"] is None
    assert data["trigger"]["diagnostics"] or data["trigger"]["issues"]
    assert "previous" not in data["trigger"]


@pytest.mark.parametrize("outcome", [AttemptOutcome.OUTCOME_UNKNOWN, AttemptOutcome.RESULT_UNKNOWN])
def test_unknown_outcome_warns_until_a_later_trigger_attempt_succeeds(
    selected_job, store, capsys, outcome
):
    from vaultkeep.backup.execution import Execution
    from vaultkeep.backup.paths import user_workflow_paths

    path, config, state = selected_job
    earlier = make_request(config.instances[0])
    later = make_request(config.instances[0])
    recorded_at = "2026-11-04T21:04:21+00:00"
    state.attempt_summaries = [
        {
            "attempt_id": earlier.attempt_id,
            "request_id": earlier.request_id,
            "outcome": outcome.value,
            "recorded_at": recorded_at,
        }
    ]
    store.write_instance(state)
    with Execution(user_workflow_paths(), config.job_id, config.scope) as active:
        active.complete("created")

    data = report(path)
    assert data["backup"]["activity"] == "IDLE"
    assert data["backup"]["previous"]["result"] == "SUCCESS"
    trigger = data["trigger"]
    assert trigger["monitor"] == "RUNNING"
    assert trigger["dispatch"] == "IDLE"
    assert trigger["health"] == "WARNING"
    (issue,) = trigger["issues"]
    assert "attempt_id" not in issue and "recorded_at" not in issue
    assert "unknown outcome" in issue["message"]

    args = ["--no-color", "--user", "--config", str(path), "status", "--verbose"]
    assert main(args) == 0
    human = " ".join(capsys.readouterr().out.split())
    assert "Health WARNING" in human
    assert "Latest Trigger attempt UNKNOWN" in human
    assert f"Issue {issue['message']}" in human
    assert f"Reason {issue['reason']}" in human
    assert f"Attempt {earlier.attempt_id}" in human
    assert "Recorded 2026-11-" in human
    assert "do not replay" not in human

    assert main([*args, "--json"]) == 0
    (verbose_issue,) = json.loads(capsys.readouterr().out)["trigger"]["issues"]
    assert verbose_issue == {**issue, "attempt_id": earlier.attempt_id, "recorded_at": recorded_at}

    state.attempt_summaries.append(
        {
            "attempt_id": later.attempt_id,
            "request_id": later.request_id,
            "outcome": AttemptOutcome.CREATED.value,
        }
    )
    store.write_instance(state)
    trigger = report(path)["trigger"]
    assert trigger["health"] == "OK"
    assert trigger["latest_attempt"] == "SUCCESS"
    assert trigger["issues"] == []
    assert store.read_instance("app").attempt_summaries[0]["outcome"] == outcome.value


def test_unassociated_launch_is_dispatch_activity_without_running_backup(selected_job, store):
    path, config, state = selected_job
    request = make_request(config.instances[0])
    store.write_request(request)
    store.write_launch(LaunchRecord(request.attempt_id, "worker.service", utc_now()))
    result = report(path)
    assert result["trigger"]["dispatch"] == "ACTIVE"
    assert result["trigger"]["active_attempt_id"] == request.attempt_id
    assert result["backup"]["activity"] == "IDLE"
    assert store.read_instance("app") == state


def test_completed_receipt_does_not_reconcile_or_invent_backup_history(selected_job, store):
    path, config, state = selected_job
    request = make_request(config.instances[0])
    store.write_request(request)
    state.active_attempt_id = request.attempt_id
    state.active_request_id = request.request_id
    store.write_instance(state)
    store.write_receipt(
        Receipt(
            request.attempt_id,
            request.request_id,
            "app",
            AttemptOutcome.CREATED,
            utc_now(),
            utc_now(),
            1.0,
        )
    )
    result = report(path)
    assert result["trigger"]["dispatch"] == "AWAITING RECONCILIATION"
    assert result["backup"]["previous"] is None
    assert store.read_instance("app").active_attempt_id == request.attempt_id


@pytest.mark.parametrize("kind", ["state", "blocked", "attempt", "ownership"])
def test_corrupt_evidence_preserves_uncertainty_and_is_read_only(selected_job, store, kind):
    path, config, _state = selected_job
    if kind == "state":
        store.instance_path("app").write_text("{corrupt")
    elif kind == "blocked":
        store.blocked_dir.mkdir(exist_ok=True)
        store.blocked_path("app").write_text("{corrupt")
    else:
        request = make_request(config.instances[0])
        store.write_request(request)
        store.write_launch(LaunchRecord(request.attempt_id, "worker.service", utc_now()))
        if kind == "attempt":
            store.request_path(request.attempt_id).write_text("{corrupt")
        else:
            store.write_receipt(
                Receipt(
                    request.attempt_id,
                    "wrong-request",
                    "app",
                    AttemptOutcome.CREATED,
                    utc_now(),
                    utc_now(),
                    1.0,
                )
            )
    before = {
        p: (p.read_bytes(), p.stat().st_mtime_ns) for p in store.root.rglob("*") if p.is_file()
    }
    result = report(path)
    assert result["trigger"]["dispatch"] == "UNKNOWN"
    assert result["trigger"]["read_error"]
    assert {
        p: (p.read_bytes(), p.stat().st_mtime_ns) for p in store.root.rglob("*") if p.is_file()
    } == before


def test_human_and_json_use_the_same_interpretation(selected_job, capsys):
    path, _, _ = selected_job
    args = ["--user", "--config", str(path), "status"]
    assert main(args) == 0
    human = " ".join(capsys.readouterr().out.split())
    assert main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["trigger"]["application"] == "RUNNING"
    assert "Application RUNNING (observed" in human
    assert "Monitor RUNNING (updated" in human
    assert "Previous attempt" not in human and "Earlier unresolved" not in human
    assert "Schedule" not in human


def test_monitor_probe_and_session_timestamp_are_read_only(tmp_path, monkeypatch):
    import fcntl

    path = tmp_path / "monitor.lock"
    monkeypatch.setattr("vaultkeep.trigger.status.monitor_lock_path", lambda _: path)
    assert _monitor_status(None) == "stopped"

    assert not path.exists()
    with path.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = path.stat().st_mtime_ns
        assert _monitor_status(None) == "running"
        assert _monitor_started_at(None)
        assert path.stat().st_mtime_ns == before
    assert _monitor_status(None) == "stopped"


def test_parameter_defaults_and_overrides_select_the_same_backup_namespace(selected_job):
    from vaultkeep.backup.execution import Execution
    from vaultkeep.backup.paths import user_workflow_paths
    from vaultkeep.state.identity import job_identity_hash

    path, _, _ = selected_job
    raw = json.loads(path.read_text())
    raw["destination"]["root"] += "/{repo}"
    raw["trigger"]["params"] = {"repo": "one"}
    path.write_text(json.dumps(raw))
    identity = job_identity_hash(path, "app", runtime_params={"repo": "one"})
    with Execution(user_workflow_paths(), "app", identity) as active:
        active.complete("created")
    assert report(path)["backup"]["previous"]["result"] == "SUCCESS"
    other = collect_status(path, user_mode=True, runtime_params={"repo": "two"})
    assert other["backup"]["previous"] is None


@pytest.mark.parametrize("scheduled", [False, True])
def test_unused_trigger_placeholder_is_omitted_without_systemd_probes(
    selected_job, store, monkeypatch, scheduled
):
    path, _, _ = selected_job
    raw = json.loads(path.read_text())
    raw["trigger"] = {"enabled": False}
    raw["schedule"] = (
        {"enabled": True, "interval": "daily", "at": "21:00"} if scheduled else {"enabled": False}
    )
    path.write_text(json.dumps(raw))
    store.instance_path("app").unlink()
    monkeypatch.setattr(
        "vaultkeep.trigger.service._systemctl",
        lambda *_: pytest.fail("unused trigger cannot require manager discovery"),
    )
    monkeypatch.setattr("vaultkeep.trigger.status._monitor_status", lambda _: "stopped")
    monkeypatch.setattr(
        "vaultkeep.trigger.status.RealSystemdController.unit_state",
        lambda *_: pytest.fail("unused trigger cannot require a service query"),
    )
    monkeypatch.setattr(
        "vaultkeep.schedule.status.unit_properties",
        lambda *_args, **_kwargs: {"LoadState": "not-found"},
    )
    result = report(path)
    assert "trigger" not in result
    assert ("schedule" in result) == scheduled


def test_orphan_dispatch_evidence_is_visible_with_a_disabled_placeholder(selected_job, store):
    path, config, _ = selected_job
    request = make_request(config.instances[0])
    store.write_request(request)
    store.write_launch(LaunchRecord(request.attempt_id, "worker.service", utc_now()))
    store.instance_path("app").unlink()
    raw = json.loads(path.read_text())
    raw["trigger"] = {"enabled": False}
    path.write_text(json.dumps(raw))
    result = report(path)
    assert result["trigger"]["active_attempt_id"] == request.attempt_id
    assert result["trigger"]["dispatch"] == "ACTIVE"


def test_missing_shutdown_request_does_not_hide_stopped_observation(selected_job, store):
    path, _, state = selected_job
    state.last_observation = ObservationRecord(Observation.STOPPED, utc_now())
    state.armed = False
    state.latest_request_id = "unavailable-request"
    store.write_instance(state)
    trigger = report(path)["trigger"]
    assert trigger["application"] == "NOT RUNNING"
    assert trigger["application_detail"] == ""


@pytest.mark.parametrize("location", ["pending", "active", "summary"])
@pytest.mark.parametrize("confirmation", ["historical", "current"])
@pytest.mark.parametrize("latest", [None, "", "request"])
def test_stopped_observation_with_retained_requests(
    selected_job, store, location, confirmation, latest
):
    path, config, state = selected_job
    request = make_request(config.instances[0])
    if confirmation == "historical":
        previous_session = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        request = replace(request, created_at=previous_session, confirmed_at=previous_session)
    store.write_request(request)
    state.armed = False
    state.latest_request_id = request.request_id if latest == "request" else latest
    if location == "pending":
        state.pending_request = replace(request, attempt_id="")
    elif location == "active":
        state.active_attempt_id = request.attempt_id
        state.active_request_id = request.request_id
    else:
        state.attempt_summaries = [
            {
                "attempt_id": request.attempt_id,
                "request_id": request.request_id,
                "outcome": AttemptOutcome.CREATED.value,
            }
        ]
    state.last_observation = ObservationRecord(Observation.STOPPED, utc_now())
    store.write_instance(state)
    before = store.instance_path(state.instance_id).read_bytes()

    trigger = report(path)["trigger"]

    expected = "HAS STOPPED" if confirmation == "current" and latest == "request" else "NOT RUNNING"
    assert trigger["application"] == expected
    if location == "summary":
        assert "safety" not in trigger
    assert store.instance_path(state.instance_id).read_bytes() == before


@pytest.mark.parametrize("armed", [False, True])
def test_shutdown_confirmation_takes_precedence_over_historical_request(selected_job, store, armed):
    path, config, state = selected_job
    previous_session = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    request = replace(make_request(config.instances[0]), confirmed_at=previous_session)
    state.pending_request = replace(request, attempt_id="")
    state.latest_request_id = request.request_id
    state.armed = armed
    state.candidate_since = utc_now()
    state.last_observation = ObservationRecord(Observation.STOPPED, utc_now())
    store.write_instance(state)

    assert report(path)["trigger"]["application"] == "CONFIRMING STOP"
