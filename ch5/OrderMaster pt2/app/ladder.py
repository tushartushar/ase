"""Which rung of the refund allocation ladder is active (specs 004, 006).

What each rung *is* lives in app/rungs.py; this module only decides which one
is active. Rungs are identified by name. Their order, bottom to top, comes from
rungs.LADDER alone, and it ranks how much the agent participates:

    4 agent       the agent decides and the system pays at once
    3 recommend   the agent recommends; a human reviewer decides
    2 rules       fixed rules decide and the system pays at once
    1 kill switch nothing automated decides; a human reviewer decides

ORDERMASTER_ASSESSOR sets the configured rung on every read: unset selects
"rules"; otherwise the rung whose config_values contains the value; and any
unknown value selects the bottom rung (fail closed).

A runtime override can only lower the active rung. It lives in this process
only, and a restart clears it. Moving 3 -> 2 is an intended capacity fallback
(004 spec Clarifications, ladder order).
"""

from __future__ import annotations

import os
import threading
from enum import IntEnum
from typing import Optional

from app import rungs


class UpwardOverrideRefused(Exception):
    """An override may only lower the rung (spec 004 FR-016)."""


_lock = threading.Lock()
_override: Optional[str] = None  # a rung name


def _names() -> list[str]:
    return [p.name for p in rungs.LADDER]  # read at call time, bottom to top


def position(name: str) -> int:
    """1 for the bottom rung. Used for "up"/"down" and for the review API's integer."""
    return _names().index(name) + 1


def configured_name() -> str:
    value = os.environ.get("ORDERMASTER_ASSESSOR")
    if value is None:
        return "rules"
    for policy in rungs.LADDER:
        if value in policy.config_values:
            return policy.name
    return rungs.LADDER[0].name


def _active(override: Optional[str]) -> str:
    configured = configured_name()
    if override is None or position(configured) <= position(override):
        return configured
    return override


def active_name() -> str:
    return _active(_override)


def active_policy() -> rungs.RungPolicy:
    """The rung a request runs on. Read once per request (004 research R2)."""
    name = active_name()
    return next(p for p in rungs.LADDER if p.name == name)


def set_override_name(target: str) -> None:
    """Lower the active rung to `target`. Equal to the active rung: no change."""
    global _override
    with _lock:
        active = _active(_override)
        if position(target) > position(active):
            raise UpwardOverrideRefused(f"{target} is above the active rung {active}")
        if position(target) < position(active):
            _override = target


def clear_override() -> None:
    """What a restart does. Used by tests."""
    global _override
    with _lock:
        _override = None


def report() -> dict:
    override = _override
    return {"active": _active(override), "configured": configured_name(), "override": override}


# ---------------------------------------------------------------------------
# Compatibility: the enum view of the default ladder (004 callers and tests).
# Production code uses the name-based functions above, so a rung added to
# rungs.LADDER later (which has no member here) still works everywhere.
# ---------------------------------------------------------------------------

Rung = IntEnum("Rung", {p.name.upper(): i for i, p in enumerate(rungs.LADDER, 1)})
NAMES: dict[Rung, str] = {rung: rung.name.lower() for rung in Rung}
BY_NAME: dict[str, Rung] = {name: rung for rung, name in NAMES.items()}


def configured_rung() -> Rung:
    return BY_NAME[configured_name()]


def active_rung() -> Rung:
    return BY_NAME[active_name()]


def set_override(target: Rung) -> None:
    set_override_name(NAMES[target])
