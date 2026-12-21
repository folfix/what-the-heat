"""Longer heat pump cycles: rests that keep the heat pump from starting again too soon.

A heat pump starts again as soon as its water falls below its target, which with a buffer
half full of warm water is only minutes after it stopped. In mild weather it then runs for a
few minutes at a time, a hundred times a day, and its first minutes make little heat.

So once it has stopped because its water was warm enough, it is asked for water a few kelvin
cooler than the circuits need: the band. It rests until its own water falls below that, and
starts by itself. As soon as it runs, it is asked for the full temperature again. The lowered
target is an ordinary one, so if Home Assistant stops during a rest, the heat pump just keeps
the buffer a little cooler.

The rooms come first: no rest starts, and a running one ends, while a circuit is short of
warm water or a room that decides its water falls behind its target with its valve open.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# The water counts as warm enough this close below the target, in kelvin.
_REACHED = 0.5


@dataclass(frozen=True)
class CycleConfig:
    """How long the heat pump rests."""

    # How far below the full target the heat pump's own water may fall during a rest.
    band: float = 5.0
    # A stop follows warm enough water when the water was that warm this recently.
    reached_within_s: float = 5 * 60.0
    # A shorter run, such as the end of heating hot water, has not warmed the buffer.
    min_run_s: float = 2 * 60.0
    # Without the compressor's state for this long, the rest ends.
    unknown_s: float = 5 * 60.0
    # Water this far below the lowered target means the heat pump did not start by itself.
    overdue: float = 1.5


class CycleEvent(Enum):
    """What has just happened, for the measurements."""

    RESTED = "rested"  # a rest has begun
    RESTARTED = "restarted"  # the heat pump ended the rest by itself
    GIVEN_UP = "given_up"  # the rooms needed heat, so a rest ended early or did not begin


class CycleKeeper:
    """Decides whether the heat pump rests."""

    def __init__(self, config: CycleConfig | None = None, resting: bool = False) -> None:
        self._config = config or CycleConfig()
        self._resting = resting
        self._run_s = 0.0
        self._since_reached_s: float | None = None
        self._unknown_s = 0.0

    @property
    def config(self) -> CycleConfig:
        """Return the settings."""
        return self._config

    @property
    def resting(self) -> bool:
        """Return whether the heat pump rests."""
        return self._resting

    def _forget_run(self) -> None:
        self._run_s = 0.0
        self._since_reached_s = None

    def step(
        self,
        step_s: float,
        compressor: bool | None,
        water: float | None,
        target: float | None,
        allowed: bool,
        needed: bool,
    ) -> CycleEvent | None:
        """Advance by one step, and return what has happened.

        `compressor` is whether the compressor runs and `water` the heat pump's own water, each
        None while unknown, and `target` the full temperature. `allowed` is False while the
        heat pump is not heating for the circuits, and `needed` True while the rooms need all
        the heat they can get.
        """
        config = self._config
        if not allowed or target is None:
            self._resting = False
            self._forget_run()
            return None
        self._unknown_s = self._unknown_s + step_s if compressor is None else 0.0
        if self._resting:
            overdue = water is not None and water < target - config.band - config.overdue
            if needed:
                self._resting = False
                return CycleEvent.GIVEN_UP
            if compressor or overdue or self._unknown_s >= config.unknown_s:
                self._resting = False
                self._forget_run()
                return CycleEvent.RESTARTED
            return None
        if compressor:
            self._run_s += step_s
            if water is not None and water >= target - _REACHED:
                self._since_reached_s = 0.0
            elif self._since_reached_s is not None:
                self._since_reached_s += step_s
            return None
        if compressor is None:
            return None
        # It stands still. Whether it has just stopped with its water warm enough is judged once.
        warm = self._since_reached_s is not None and self._since_reached_s <= config.reached_within_s
        stopped_warm = warm and self._run_s >= config.min_run_s
        self._forget_run()
        if not stopped_warm:
            return None
        if needed:
            return CycleEvent.GIVEN_UP
        self._resting = True
        return CycleEvent.RESTED
