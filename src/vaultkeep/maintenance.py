"""Recognize generated systemd units during explicit job management."""

from __future__ import annotations

import re
import shlex
from pathlib import Path


def command_selection(content: str, *, monitor: bool, user: bool) -> tuple[Path, dict[str, str]]:
    """Decode only the literal argument forms written by Vaultkeep's renderers."""
    from vaultkeep.installation import installation_path

    commands = [line[10:] for line in content.splitlines() if line.startswith("ExecStart=")]
    commands = [command for command in commands if command]
    if len(commands) != 1 or "\\\n" in content:
        raise ValueError("managed service requires exactly one literal ExecStart")
    raw = commands[0]
    # Generated units escape literal systemd expansions as %% and $$. Refuse
    # custom specifiers, environment substitutions and C-style escapes.
    words = shlex.split(raw)
    if (
        any(re.search(r"(?<!%)%(?!%)", word) for word in words)
        or any(re.search(r"(?<!\$)\$(?!\$)", word) for word in words[1:])
        or re.search(r"(?<!\\)(?:\\\\)*\\x", raw)
    ):
        raise ValueError("custom systemd expansions require manual review")
    argv = [
        word.replace("%%", "%") if index == 0 else word.replace("%%", "%").replace("$$", "$")
        for index, word in enumerate(words)
    ]
    # Older releases generated the default executable even with a custom layout.
    executables = {"/usr/local/bin/vaultkeep", str(installation_path("VAULTKEEP_BIN_LINK"))}
    if not argv or argv.pop(0) not in executables:
        raise ValueError("unexpected managed service executable")
    if user and (not argv or argv.pop(0) != "--user"):
        raise ValueError("user service requires --user")
    # Before the unified CLI, per-job monitors placed 'trigger' before options.
    if monitor and argv and argv[0] == "trigger":
        argv.pop(0)
        suffix = ["monitor"]
    else:
        suffix = ["trigger", "monitor"] if monitor else ["run"]
    if len(argv) < 2 or argv.pop(0) != "--config":
        raise ValueError("managed service requires its original --config")
    config = Path(argv.pop(0))
    if not config.is_absolute():
        raise ValueError("managed service configuration must be absolute")
    params: dict[str, str] = {}
    while argv and argv[0] == "--param":
        if len(argv) < 2 or "=" not in argv[1]:
            raise ValueError("invalid managed service parameter")
        key, value = argv[1].split("=", 1)
        if key in params:
            raise ValueError("duplicate managed service parameter")
        params[key] = value
        del argv[:2]
    if monitor and len(argv) == len(suffix) + 2 and argv[: len(suffix)] == suffix:
        if argv[-2] != "--expected-identity" or re.fullmatch(r"[0-9a-f]{16}", argv[-1]) is None:
            raise ValueError("invalid installed Trigger execution identity")
        argv = argv[:-2]
    if argv != suffix:
        raise ValueError("custom managed service arguments require manual review")
    return config, params


def require_generated(
    original: str, rendered: str, *, variable: tuple[str, ...], path: Path | None = None
) -> None:
    """Permit regenerated values, but refuse extra or edited service directives."""

    def normalize(content: str) -> list[str]:
        return [
            line.split("=", 1)[0] + "=<generated>"
            if any(line.startswith(key + "=") for key in variable)
            else line
            for line in content.splitlines()
        ]

    if normalize(original) != normalize(rendered):
        resource = f": {path}" if path is not None else ""
        raise ValueError(f"locally modified managed unit requires review{resource}")
