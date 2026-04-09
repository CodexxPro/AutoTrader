from __future__ import annotations

from enum import Enum


class BotState(str, Enum):
    IDLE = "idle"
    SCANNING = "scanning"
    ENTRY_PENDING = "entry_pending"
    POSITION_OPEN = "position_open"
    EXIT_PENDING = "exit_pending"
    COOLDOWN = "cooldown"
    HALTED = "halted"


class StateTransitionError(RuntimeError):
    pass


class BotStateMachine:
    _ALLOWED: dict[BotState, set[BotState]] = {
        BotState.IDLE: {BotState.SCANNING, BotState.HALTED},
        BotState.SCANNING: {BotState.ENTRY_PENDING, BotState.COOLDOWN, BotState.HALTED, BotState.IDLE},
        BotState.ENTRY_PENDING: {BotState.POSITION_OPEN, BotState.COOLDOWN, BotState.HALTED, BotState.SCANNING},
        BotState.POSITION_OPEN: {BotState.EXIT_PENDING, BotState.COOLDOWN, BotState.HALTED},
        BotState.EXIT_PENDING: {BotState.COOLDOWN, BotState.HALTED, BotState.POSITION_OPEN},
        BotState.COOLDOWN: {BotState.SCANNING, BotState.IDLE, BotState.HALTED},
        BotState.HALTED: set(),
    }

    def __init__(self) -> None:
        self.state = BotState.IDLE

    def transition(self, new_state: BotState) -> None:
        if new_state == self.state:
            return
        allowed = self._ALLOWED.get(self.state, set())
        if new_state not in allowed:
            raise StateTransitionError(f"illegal transition: {self.state.value} -> {new_state.value}")
        self.state = new_state

    @property
    def halted(self) -> bool:
        return self.state == BotState.HALTED
