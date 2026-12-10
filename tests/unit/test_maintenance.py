"""Deployment locks protect commands during installer maintenance."""

from __future__ import annotations

import fcntl
import os
import subprocess
import sys

import pytest

from vaultkeep.cli import main
from vaultkeep.errors import LockError
from vaultkeep.locking import deployment_lock


def test_deployment_lock_prevents_code_replacement_during_a_command(tmp_path, monkeypatch):
    monkeypatch.setenv("VAULTKEEP_INSTALL_PREFIX", str(tmp_path))
    path = tmp_path / "maintenance.lock"
    path.touch()
    with deployment_lock(), path.open("rb") as installer, pytest.raises(BlockingIOError):
        fcntl.flock(installer.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    with path.open("rb") as installer:
        fcntl.flock(installer.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(LockError, match="in progress"), deployment_lock():
            pytest.fail("must not enter during maintenance")
    with deployment_lock():
        pass


@pytest.mark.parametrize("command,code", [("run", 10), ("verify", 10), ("trigger", 3)])
def test_cli_blocks_backup_and_trigger_during_maintenance(tmp_path, monkeypatch, command, code):
    monkeypatch.setenv("VAULTKEEP_INSTALL_PREFIX", str(tmp_path))
    path = tmp_path / "maintenance.lock"
    path.touch()
    args = ["--user", "--config", "/unused.yaml", command]
    if command == "trigger":
        args.append("monitor")
    with path.open("rb") as installer:
        fcntl.flock(installer.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert main(args) == code
        assert main(["--version"]) == 0


def test_installed_entry_point_checks_maintenance_before_loading_backup_code(tmp_path):
    path = tmp_path / "maintenance.lock"
    path.touch()
    script = (
        "import sys; from vaultkeep.cli import main; "
        "assert 'vaultkeep.backup.workflow' not in sys.modules; "
        "code = main(['--config', '/unused.yaml', 'run']); "
        "assert 'vaultkeep.backup.workflow' not in sys.modules; raise SystemExit(code)"
    )
    with path.open("rb") as installer:
        fcntl.flock(installer.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(
            [sys.executable, "-I", "-c", script],
            env={**os.environ, "VAULTKEEP_INSTALL_PREFIX": str(tmp_path)},
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    assert result.returncode == 10, result.stderr
    assert "installation/update is in progress" in result.stderr


def test_missing_lock_allows_development_but_symlink_lock_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("VAULTKEEP_INSTALL_PREFIX", str(tmp_path))
    with deployment_lock():
        pass
    (tmp_path / "maintenance.lock").symlink_to(tmp_path / "missing")
    with pytest.raises(LockError, match="Cannot open"), deployment_lock():
        pass
