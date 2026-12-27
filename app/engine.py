"""The order state machine. Synchronous, deterministic, no I/O. Task C."""

from __future__ import annotations

from datetime import datetime

from app.domain import Intent, SessionState, StepResult
from app.menu import Menu


def step(menu: Menu, state: SessionState, intent: Intent, now: datetime) -> StepResult:
    """Never mutates `state`. The returned reply already has its text rendered."""
    raise NotImplementedError
