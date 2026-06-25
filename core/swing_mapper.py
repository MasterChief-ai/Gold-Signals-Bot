"""
Swing Point Mapper
Identifies swing highs and swing lows from candle closes, then classifies
each swing as HH/HL/LH/LL relative to the prior swing of the same type.

LOCKED RULE: bias is determined from candle CLOSES only. Wicks do not count.
This applies regardless of timeframe this module is run on.
"""

import logging
import sys
import os
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
from core.candle_fetcher import Candle

logger = logging.getLogger(__name__)


class SwingType(Enum):
    HIGH = "HIGH"
    LOW = "LOW"


class SwingLabel(Enum):
    """Classification relative to the previous swing of the same type."""
    HH = "HH"   # Higher High
    HL = "HL"   # Higher Low
    LH = "LH"   # Lower High
    LL = "LL"   # Lower Low
    EQUAL = "EQUAL"   # Same level — rare with float prices, handled for completeness
    UNCLASSIFIED = "UNCLASSIFIED"  # First swing of its type — nothing to compare against


@dataclass
class SwingPoint:
    """A single confirmed swing high or low."""
    index: int            # index into the source candle list
    candle: Candle
    swing_type: SwingType
    price: float           # the close price that forms the swing
    label: SwingLabel = SwingLabel.UNCLASSIFIED

    def __repr__(self) -> str:
        return (
            f"{self.swing_type.value:<4} {self.label.value:<12} "
            f"{self.price:.2f}  @  {self.candle.time.strftime('%Y-%m-%d %H:%M')} UTC"
        )


class SwingMapper:
    """
    Maps swing highs/lows from a list of closed candles, using close prices only.

    A candle at index i is a swing high if its close is strictly greater than
    the closes of `lookback` candles immediately before AND after it.
    Same logic inverted for swing lows.

    Lookback comes from config.SWING_LOOKBACK (default 2).
    """

    def __init__(self, lookback: Optional[int] = None):
        self.lookback = lookback if lookback is not None else config.SWING_LOOKBACK
        if self.lookback < 1:
            raise ValueError(f"lookback must be >= 1, got {self.lookback}")

    def find_swings(self, candles: List[Candle]) -> List[SwingPoint]:
        """
        Scan candles and return all confirmed swing points, in chronological order.
        Each swing point is also classified (HH/HL/LH/LL) relative to the
        previous swing of the same type.

        Requires at least (2 * lookback + 1) candles to find even one swing point.
        """
        min_required = 2 * self.lookback + 1
        if len(candles) < min_required:
            logger.debug(
                "Not enough candles to map swings: have %d, need %d (lookback=%d)",
                len(candles), min_required, self.lookback
            )
            return []

        raw_swings = self._find_raw_swings(candles)
        classified = self._classify_swings(raw_swings)
        return classified

    # ------------------------------------------------------------------
    # Internal — detection
    # ------------------------------------------------------------------

    def _find_raw_swings(self, candles: List[Candle]) -> List[SwingPoint]:
        """
        First pass: find every index that qualifies as a swing high or low,
        based on close price only. Unclassified at this stage.
        """
        swings: List[SwingPoint] = []
        n = len(candles)
        lb = self.lookback

        for i in range(lb, n - lb):
            window_before = candles[i - lb:i]
            window_after = candles[i + 1:i + 1 + lb]
            current_close = candles[i].close

            is_swing_high = all(current_close > c.close for c in window_before) and \
                             all(current_close > c.close for c in window_after)

            is_swing_low = all(current_close < c.close for c in window_before) and \
                            all(current_close < c.close for c in window_after)

            # A candle cannot be both — if closes are flat enough that neither
            # condition is strictly satisfied, it's simply not a swing point.
            if is_swing_high:
                swings.append(SwingPoint(
                    index=i, candle=candles[i], swing_type=SwingType.HIGH,
                    price=current_close
                ))
            elif is_swing_low:
                swings.append(SwingPoint(
                    index=i, candle=candles[i], swing_type=SwingType.LOW,
                    price=current_close
                ))

        return swings

    # ------------------------------------------------------------------
    # Internal — classification
    # ------------------------------------------------------------------

    def _classify_swings(self, swings: List[SwingPoint]) -> List[SwingPoint]:
        """
        Second pass: label each swing relative to the previous swing of the
        SAME type (high vs high, low vs low).
        """
        last_high: Optional[SwingPoint] = None
        last_low: Optional[SwingPoint] = None

        for swing in swings:
            if swing.swing_type == SwingType.HIGH:
                swing.label = self._compare(swing.price, last_high, SwingLabel.HH, SwingLabel.LH)
                last_high = swing
            else:
                swing.label = self._compare(swing.price, last_low, SwingLabel.HL, SwingLabel.LL)
                last_low = swing

        return swings

    def _compare(
        self,
        price: float,
        previous: Optional[SwingPoint],
        higher_label: SwingLabel,
        lower_label: SwingLabel,
    ) -> SwingLabel:
        if previous is None:
            return SwingLabel.UNCLASSIFIED
        if price > previous.price:
            return higher_label
        if price < previous.price:
            return lower_label
        return SwingLabel.EQUAL