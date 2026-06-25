"""
Bias Engine — M15 Bias State Machine + CHoCH/MSS Detector

LOCKED RULES:
- Bullish: HH + HL sequence
- Bearish: LH + LL sequence
- Bias determined from M15 candle CLOSES only — wicks do not count
- CHoCH (Change of Character) flips bias, confirmed on M15 close only
- M1 is never used for CHoCH confirmation
- NEUTRAL is the initial state before enough candles exist. No signals fire while NEUTRAL.
"""

import logging
import sys
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.candle_fetcher import Candle
from core.swing_mapper import SwingMapper, SwingPoint, SwingType, SwingLabel

logger = logging.getLogger(__name__)


class Bias(Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


@dataclass
class ChochEvent:
    """A confirmed Change of Character — the candle that flipped the bias."""
    candle: Candle
    from_bias: Bias
    to_bias: Bias
    triggering_swing: SwingPoint

    def __repr__(self) -> str:
        return (
            f"CHoCH  {self.from_bias.value} → {self.to_bias.value}  "
            f"@ {self.candle.time.strftime('%Y-%m-%d %H:%M')} UTC  "
            f"(triggered by {self.triggering_swing.label.value} at {self.triggering_swing.price:.2f})"
        )


@dataclass
class BiasState:
    """Current bias and the swing history that produced it."""
    bias: Bias = Bias.NEUTRAL
    last_swing_high: Optional[SwingPoint] = None
    last_swing_low: Optional[SwingPoint] = None
    choch_history: List[ChochEvent] = field(default_factory=list)


class BiasEngine:
    """
    Runs the M15 bias state machine over a sequence of closed candles.

    Usage:
        engine = BiasEngine()
        state = engine.evaluate(m15_candles)
        print(state.bias)             # Bias.BULLISH / BEARISH / NEUTRAL
        print(state.choch_history)    # list of every flip that occurred

    Call evaluate() with the full candle history each time — the engine is
    stateless between calls by design. This keeps it simple to test against
    historical data: feed it candles[0:i] for increasing i and watch the
    bias evolve exactly as it would have live.
    """

    def __init__(self, swing_mapper: Optional[SwingMapper] = None):
        self.swing_mapper = swing_mapper or SwingMapper()

    def evaluate(self, candles: List[Candle]) -> BiasState:
        """
        Run the full bias state machine over the given M15 candles.

        Returns the final BiasState, including the complete CHoCH history
        observed across the sequence.
        """
        swings = self.swing_mapper.find_swings(candles)

        if not swings:
            return BiasState(bias=Bias.NEUTRAL)

        state = BiasState(bias=Bias.NEUTRAL)

        for swing in swings:
            self._process_swing(swing, state)

        return state

    # ------------------------------------------------------------------
    # Internal — state machine transitions
    # ------------------------------------------------------------------

    def _process_swing(self, swing: SwingPoint, state: BiasState) -> None:
        """
        Feed one swing point into the state machine, updating `state` in place.
        """
        if swing.swing_type == SwingType.HIGH:
            state.last_swing_high = swing
        else:
            state.last_swing_low = swing

        if state.bias == Bias.NEUTRAL:
            self._try_establish_initial_bias(state)
            return

        if state.bias == Bias.BULLISH:
            self._check_bullish_continuation_or_flip(swing, state)
        elif state.bias == Bias.BEARISH:
            self._check_bearish_continuation_or_flip(swing, state)

    def _try_establish_initial_bias(self, state: BiasState) -> None:
        """
        NEUTRAL → BULLISH/BEARISH transition.
        Requires at least one classified HH+HL pair (bullish) or LH+LL pair
        (bearish) — UNCLASSIFIED swings (the very first of their type) don't
        count, since there's nothing to compare them against yet.
        """
        high = state.last_swing_high
        low = state.last_swing_low

        if high is None or low is None:
            return  # not enough data yet — stay NEUTRAL

        if high.label == SwingLabel.HH and low.label == SwingLabel.HL:
            logger.info("Initial bias established: BULLISH (HH=%.2f, HL=%.2f)", high.price, low.price)
            state.bias = Bias.BULLISH
        elif high.label == SwingLabel.LH and low.label == SwingLabel.LL:
            logger.info("Initial bias established: BEARISH (LH=%.2f, LL=%.2f)", high.price, low.price)
            state.bias = Bias.BEARISH
        # Otherwise: mixed signals (e.g. HH but LL) — stay NEUTRAL until structure clarifies

    def _check_bullish_continuation_or_flip(self, swing: SwingPoint, state: BiasState) -> None:
        """
        While BULLISH: maintain on HH+HL continuation.
        Flip to BEARISH on CHoCH — a LH or LL that breaks the bullish structure.

        CHoCH definition here: a swing LOW labeled LL (breaks below the prior
        higher low) is the clearest bullish structure break — price has now
        made a lower low, invalidating the HH/HL sequence.
        A swing HIGH labeled LH on its own is a warning sign but not yet a
        confirmed CHoCH per the locked spec (CHoCH = structure break on M15
        close) — we treat the LL as the confirming break, consistent with
        "opposite sequence confirmed on M15 close."
        """
        if swing.swing_type == SwingType.LOW and swing.label == SwingLabel.LL:
            event = ChochEvent(
                candle=swing.candle,
                from_bias=Bias.BULLISH,
                to_bias=Bias.BEARISH,
                triggering_swing=swing,
            )
            state.choch_history.append(event)
            state.bias = Bias.BEARISH
            logger.info("CHoCH: %s", event)
        # HH / HL continuations: no action needed, bias holds.
        # LH alone: structure is weakening but not yet broken — bias holds.

    def _check_bearish_continuation_or_flip(self, swing: SwingPoint, state: BiasState) -> None:
        """
        Mirror of the bullish case. While BEARISH: maintain on LH+LL continuation.
        Flip to BULLISH on a swing HIGH labeled HH (breaks above the prior
        lower high) — the confirming structure break.
        """
        if swing.swing_type == SwingType.HIGH and swing.label == SwingLabel.HH:
            event = ChochEvent(
                candle=swing.candle,
                from_bias=Bias.BEARISH,
                to_bias=Bias.BULLISH,
                triggering_swing=swing,
            )
            state.choch_history.append(event)
            state.bias = Bias.BULLISH
            logger.info("CHoCH: %s", event)
        # LH / LL continuations: no action needed, bias holds.
        # HL alone: structure is weakening but not yet broken — bias holds.