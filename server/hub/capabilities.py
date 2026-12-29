"""Known terminal device capabilities and task kinds."""

from __future__ import annotations

KNOWN_CAPABILITIES = ("dsh.run", "shell.exec")
TASK_CAPABILITIES = KNOWN_CAPABILITIES


class CapabilityError(ValueError):
    pass


def normalize_capabilities(values: list[str] | None) -> list[str]:
    """Deduplicate capability names and reject anything outside the allowlist."""
    items = list(
        dict.fromkeys(
            str(value).strip() for value in (values or []) if str(value).strip()
        )
    )
    unsupported = [item for item in items if item not in KNOWN_CAPABILITIES]
    if unsupported:
        raise CapabilityError(f"Unsupported capabilities: {', '.join(unsupported)}")
    return items


def usable_scopes(capabilities: list[str] | None) -> list[str]:
    """Return the subset of stored capabilities that can be put in device tokens."""
    return [item for item in (capabilities or []) if item in KNOWN_CAPABILITIES]
