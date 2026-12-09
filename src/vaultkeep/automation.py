"""Shared administrative decisions for stopping backup automation."""


def stop_refusal(
    *,
    force: bool,
    blocker: str | None = None,
    pending: str | None = None,
    unknown_outcome: str | None = None,
    allow_force: bool = True,
) -> str | None:
    if blocker:
        return blocker
    if force and allow_force:
        return None
    if pending:
        hint = "\nUse --force to cancel pending work and proceed." if allow_force else ""
        return pending + hint
    if unknown_outcome:
        return (
            "the latest backup attempt has an unknown outcome.\n"
            f"{unknown_outcome}\nUse --force to proceed despite this condition."
        )
    return None
