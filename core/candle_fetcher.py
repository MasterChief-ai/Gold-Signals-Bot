"""
Candle Fetcher
Fetches OHLCV candles for M15, M5, M1 from MT5 with integrity validation.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional
import MetaTrader5 as mt5
import numpy as np

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------
# Constants
# ------------------------------------------------------------------

SYMBOL = "XAUUSDm"

# MT5 timeframe constants
TIMEFRAMES = {
    "M1":  mt5.TIMEFRAME_M1,
    "M5":  mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
}

# Max tolerated gap between consecutive candles (seconds) before raising
MAX_GAP_SECONDS = {
    "M1":  120,   # 2 min — 1 missed candle tolerance
    "M5":  600,   # 10 min
    "M15": 1800,  # 30 min
}

# Expected candle duration in seconds
CANDLE_SECONDS = {
    "M1":  60,
    "M5":  300,
    "M15": 900,
}


# ------------------------------------------------------------------
# Data types
# ------------------------------------------------------------------

@dataclass
class Candle:
    """Single OHLCV candle."""
    time: datetime      # UTC open time
    open: float
    high: float
    low: float
    close: float
    volume: int
    timeframe: str      # "M1", "M5", or "M15"

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open

    @property
    def is_bearish(self) -> bool:
        return self.close < self.open

    @property
    def body_size(self) -> float:
        return abs(self.close - self.open)

    @property
    def upper_wick(self) -> float:
        return self.high - max(self.open, self.close)

    @property
    def lower_wick(self) -> float:
        return min(self.open, self.close) - self.low

    def __repr__(self) -> str:
        direction = "▲" if self.is_bullish else "▼" if self.is_bearish else "—"
        return (
            f"[{self.timeframe}] {self.time.strftime('%Y-%m-%d %H:%M')} UTC  "
            f"{direction}  O:{self.open:.2f}  H:{self.high:.2f}  "
            f"L:{self.low:.2f}  C:{self.close:.2f}"
        )


class DataIntegrityError(Exception):
    """Raised when fetched candle data fails integrity checks."""
    pass


# ------------------------------------------------------------------
# Fetcher
# ------------------------------------------------------------------

class CandleFetcher:
    """
    Fetches and validates candles from MT5.

    Depends on an active MT5Connection — call connection.ensure_connected()
    before using this class (or pass the connection object and it does it).
    """

    def __init__(self, connection=None):
        """
        Args:
            connection: MT5Connection instance. If provided, ensure_connected()
                        is called before every fetch. If None, assumes caller
                        manages the connection.
        """
        self._conn = connection

    # ------------------------------------------------------------------
    # Public fetch methods
    # ------------------------------------------------------------------

    def fetch(self, timeframe: str, count: int) -> List[Candle]:
        """
        Fetch the last `count` closed candles on the given timeframe.

        The most recent candle in MT5 is still open (current forming candle).
        We exclude it — the bot only works on confirmed closed candles.

        Args:
            timeframe: "M1", "M5", or "M15"
            count:     How many closed candles to return (most recent last)

        Returns:
            List[Candle] sorted oldest → newest, all closed.

        Raises:
            DataIntegrityError: if data fails gap or sanity checks.
            ValueError: if timeframe is unknown.
        """
        if timeframe not in TIMEFRAMES:
            raise ValueError(f"Unknown timeframe '{timeframe}'. Valid: {list(TIMEFRAMES)}")

        if self._conn:
            self._conn.ensure_connected()

        # Fetch count + 1 so we can drop the still-open current candle
        raw = mt5.copy_rates_from_pos(SYMBOL, TIMEFRAMES[timeframe], 0, count + 1)

        if raw is None or len(raw) == 0:
            code, msg = mt5.last_error()
            raise DataIntegrityError(
                f"copy_rates_from_pos returned None for {SYMBOL} {timeframe}: [{code}] {msg}"
            )

        # Drop the last (still-open) candle
        raw = raw[:-1]

        if len(raw) < count:
            logger.warning(
                "Requested %d closed candles for %s but only got %d. "
                "Market may be closed or data feed is thin.",
                count, timeframe, len(raw)
            )

        candles = self._convert(raw, timeframe)
        self._validate(candles, timeframe)
        return candles

    def fetch_m15(self, count: int = 100) -> List[Candle]:
        return self.fetch("M15", count)

    def fetch_m5(self, count: int = 200) -> List[Candle]:
        return self.fetch("M5", count)

    def fetch_m1(self, count: int = 50) -> List[Candle]:
        return self.fetch("M1", count)

    def fetch_latest_closed(self, timeframe: str) -> Optional[Candle]:
        """
        Fetch just the single most recently closed candle.
        Used by the polling loop to check if a new candle has closed.
        """
        candles = self.fetch(timeframe, count=1)
        return candles[-1] if candles else None

    # ------------------------------------------------------------------
    # Conversion
    # ------------------------------------------------------------------

    def _convert(self, raw: np.ndarray, timeframe: str) -> List[Candle]:
        """Convert MT5 numpy array → list of Candle dataclasses."""
        candles = []
        for row in raw:
            candles.append(Candle(
                time=datetime.fromtimestamp(int(row["time"]), tz=timezone.utc),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=int(row["tick_volume"]),
                timeframe=timeframe,
            ))
        return candles

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def _validate(self, candles: List[Candle], timeframe: str) -> None:
        """
        Run integrity checks on a candle list.
        Raises DataIntegrityError with a descriptive message on failure.
        """
        if not candles:
            return

        self._check_ohlc_logic(candles, timeframe)
        self._check_gaps(candles, timeframe)
        self._check_zero_prices(candles, timeframe)

    def _check_ohlc_logic(self, candles: List[Candle], timeframe: str) -> None:
        """High must be >= open, close, low. Low must be <= open, close, high."""
        for c in candles:
            if c.high < max(c.open, c.close, c.low):
                raise DataIntegrityError(
                    f"{timeframe} candle at {c.time} has invalid OHLC: "
                    f"H={c.high} < max(O={c.open}, C={c.close}, L={c.low})"
                )
            if c.low > min(c.open, c.close, c.high):
                raise DataIntegrityError(
                    f"{timeframe} candle at {c.time} has invalid OHLC: "
                    f"L={c.low} > min(O={c.open}, C={c.close}, H={c.high})"
                )

    def _check_gaps(self, candles: List[Candle], timeframe: str) -> None:
        """
        Detect unexpected time gaps between consecutive candles.
        Weekend gaps (Fri close → Mon open) are expected and skipped.
        """
        max_gap = MAX_GAP_SECONDS[timeframe]
        expected = CANDLE_SECONDS[timeframe]

        for i in range(1, len(candles)):
            prev = candles[i - 1]
            curr = candles[i]
            gap = (curr.time - prev.time).total_seconds()

            if gap <= 0:
                raise DataIntegrityError(
                    f"{timeframe} candles are out of order at index {i}: "
                    f"{prev.time} → {curr.time}"
                )

            # Skip weekend gaps: Friday close to Monday open is ~48h
            # If gap > 24h, assume it's a weekend/holiday — don't flag
            if gap > 86400:
                logger.debug(
                    "Weekend/holiday gap detected in %s data: %s → %s (%.1fh)",
                    timeframe, prev.time, curr.time, gap / 3600
                )
                continue

            # Within a trading day, flag if we're missing more than 1 candle
            if gap > max_gap:
                logger.warning(
                    "Gap detected in %s data: expected ~%ds, got %.0fs between %s and %s. "
                    "Candles may be missing.",
                    timeframe, expected, gap, prev.time, curr.time
                )

    def _check_zero_prices(self, candles: List[Candle], timeframe: str) -> None:
        """Zero or negative prices mean the feed is broken."""
        for c in candles:
            if any(p <= 0 for p in [c.open, c.high, c.low, c.close]):
                raise DataIntegrityError(
                    f"{timeframe} candle at {c.time} has zero or negative price: "
                    f"O={c.open} H={c.high} L={c.low} C={c.close}"
                )
