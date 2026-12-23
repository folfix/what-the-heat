"""Longer heat pump cycles: rests between the runs, and runs long enough to be worth their start.

A heat pump starts again as soon as its water falls below its target, which with a buffer
half full of warm water is only minutes after it stopped. And it stops as soon as its water is
a little above its target, which at a low target is as soon as its shortest run allows. In mild
weather it then runs for a few minutes at a time, a hundred times a day, and the first minutes
of each run make little heat.

So two things are done with its target, both by a few kelvin:

- The rest. Once it has stopped because its water was warm enough, it is asked for cooler
  water: the band below what the circuits need. It rests until its own water falls below that,
  and starts by itself.
- The lift. A run warms the buffer by at least the swing, counted from the water it started
  with. After a deep rest that is about what the circuits need anyway. After a short rest it is
  more, so once the water has reached the target, the heat pump is asked for warmer water and
  goes on. The swing is learned from the runs themselves: it grows after a run too short to be
  worth its start, and shrinks after a long one, since warmer water costs electricity as well.

The rooms come first: while a circuit is short of warm water or a room that decides its water
falls behind its target with its valve open, the heat pump rests only until its water falls to
what the circuits need, never below it. Every target asked for is an ordinary one, so if Home
Assistant stops, the heat pump just keeps the buffer a few kelvin warmer or cooler.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# The water counts as warm enough this close below the target, in kelvin.
_REACHED = 0.5


@dataclass(frozen=True)
class CycleConfig:
    """How long the heat pump rests and runs."""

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
    # How much a run warms the water, from where it started: the value learning starts from, and
    # its limits. The water is never made warmer than the full target by more than max_lift.
    swing: float = 4.0
    min_swing: float = 2.0
    max_swing: float = 8.0
    max_lift: float = 6.0
    # The swing grows after a run shorter than this, and shrinks after a longer one than that.
    # In between, a longer run would save about as much on starts as the warmer water costs.
    short_run_s: float = 15 * 60.0
    long_run_s: float = 35 * 60.0
    swing_up: float = 1.0
    swing_down: float = 0.5
    # After hot water the compressor still runs for a moment with hot water at its sensor, which
    # neither ends a rest nor means that the buffer is warm.
    after_away_s: float = 2 * 60.0


class CycleEvent(Enum):
    """What has just happened, for the measurements."""

    RESTED = "rested"  # a rest has begun
    RESTARTED = "restarted"  # the heat pump ended the rest by itself
    GIVEN_UP = "given_up"  # the rooms needed heat, so the water may not cool below their need


class CycleKeeper:
    """Decides how far from the full target the heat pump's own target is."""

    def __init__(self, config: CycleConfig | None = None, resting: bool = False, swing: float | None = None) -> None:
        self._config = config or CycleConfig()
        self._resting = resting
        self._shallow = False  # this rest keeps the water at what the circuits need
        swing = self._config.swing if swing is None else swing
        self._swing = max(self._config.min_swing, min(self._config.max_swing, swing))
        self._lift = 0.0  # how far above the full target this run may warm the water
        self._run_s = 0.0
        # The water this run started with, None unless it has been followed since its start.
        self._start_water: float | None = None
        self._standing_water: float | None = None
        self._limited = False  # the highest allowed temperature kept this run from its swing
        self._interrupted = False  # hot water or a defrost came in between, so its length says nothing
        self._since_reached_s: float | None = None
        self._unknown_s = 0.0
        self._away_run_s = 0.0
        self._was_away = False

    @property
    def config(self) -> CycleConfig:
        """Return the settings."""
        return self._config

    @property
    def resting(self) -> bool:
        """Return whether the heat pump rests."""
        return self._resting

    @property
    def shallow(self) -> bool:
        """Return whether this rest ends as soon as the water falls to what the circuits need."""
        return self._resting and self._shallow

    @property
    def swing(self) -> float:
        """Return how much a run warms the water, as learned so far."""
        return self._swing

    @property
    def lifting(self) -> bool:
        """Return whether the run goes on past the full target, to warm the buffer."""
        return not self._resting and self._lift > 0

    @property
    def offset(self) -> float:
        """Return what to add to the full target now."""
        if self._resting:
            return 0.0 if self._shallow else -self._config.band
        return self._lift

    def _forget_run(self) -> None:
        self._run_s = 0.0
        self._lift = 0.0
        self._start_water = None
        self._limited = self._interrupted = False
        self._since_reached_s = None

    def _follow_run(self, step_s: float, water: float | None, target: float, highest: float | None) -> None:
        config = self._config
        self._run_s += step_s
        if water is not None and water >= target - _REACHED:
            self._since_reached_s = 0.0
        elif self._since_reached_s is not None:
            self._since_reached_s += step_s
        # Not before the water has got there: a heat pump that is behind would only work harder.
        if self._since_reached_s is None or self._start_water is None:
            return
        top = min(self._start_water + self._swing, target + config.max_lift)
        self._limited = highest is not None and top > highest
        self._lift = max(0.0, (highest if self._limited else top) - target)

    def _learn(self) -> None:
        config = self._config
        if self._start_water is None or self._interrupted:
            return
        if self._run_s < config.short_run_s and not self._limited:
            self._swing = min(config.max_swing, self._swing + config.swing_up)
        elif self._run_s > config.long_run_s:
            self._swing = max(config.min_swing, self._swing - config.swing_down)

    def step(
        self,
        step_s: float,
        compressor: bool | None,
        water: float | None,
        target: float | None,
        allowed: bool,
        needed: bool,
        away: bool = False,
        highest: float | None = None,
    ) -> CycleEvent | None:
        """Advance by one step, and return what has happened.

        `compressor` is whether the compressor runs and `water` the heat pump's own water, each
        None while unknown, and `target` the full temperature. `allowed` is False while the
        heat pump is not heating for the circuits, `needed` True while the rooms need all the
        heat they can get, and `away` while it heats hot water or defrosts. A rest or a run
        goes on after that, since the buffer stays as warm as it was. `highest` is the highest
        temperature that may be asked for.
        """
        config = self._config
        if not allowed or target is None:
            self._resting = self._shallow = False
            self._forget_run()
            return None
        self._unknown_s = self._unknown_s + step_s if compressor is None else 0.0
        if away:
            self._interrupted = True
            self._was_away, self._away_run_s = True, 0.0
            return None
        if self._was_away:
            self._away_run_s += step_s
            if compressor and self._away_run_s < config.after_away_s:
                return None
            self._was_away = False
        if self._resting:
            if needed and not self._shallow:
                self._shallow = True
                return CycleEvent.GIVEN_UP
            overdue = water is not None and water < target + self.offset - config.overdue
            if compressor or overdue or self._unknown_s >= config.unknown_s:
                self._resting = self._shallow = False
                self._forget_run()
                if compressor:
                    self._start_water = self._standing_water
                return CycleEvent.RESTARTED
            if compressor is False:
                self._standing_water = water
            return None
        if compressor:
            if self._run_s == 0.0 and self._start_water is None:
                self._start_water = self._standing_water
                self._interrupted = False
            self._standing_water = None
            self._follow_run(step_s, water, target, highest)
            return None
        if compressor is None:
            return None
        # It stands still. Whether it has just stopped with its water warm enough is judged once.
        warm = self._since_reached_s is not None and self._since_reached_s <= config.reached_within_s
        stopped_warm = warm and self._run_s >= config.min_run_s
        if stopped_warm:
            self._learn()
        self._forget_run()
        self._standing_water = water
        if not stopped_warm:
            return None
        self._resting, self._shallow = True, needed
        return CycleEvent.GIVEN_UP if needed else CycleEvent.RESTED
