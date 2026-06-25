"""
Candle-close Polling Loop
Fires callbacks when each timeframe produces a new closed candle.

Design decision: simple time-based polling rather than APScheduler.
We poll every ~10 seconds and compare the last candle's timestamp to
what we saw previously. When it advances, a new candle has closed.
This is robust to MT5 timing drift and doesn't require precise scheduling.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Callable, Dict, Optional

from core.candle_fetcher import CandleFetcher, Candle
from core.mt5_connection import MT5Connection

logger = logging.getLogger(__name__)

# How often (seconds) we poll MT5 for new candle closes
POLL_INTERVAL = 10

# Timeframes to watch, mapped to their period in seconds
WATCHED_TIMEFRAMES: Dict[str, int] = {
    "M1":  60,
    "M5":  300,
    "M15": 900,
}

# Type alias
CandleCallback = Callable[[str, Candle], None]


class CandlePollingLoop:
    """
    Polls MT5 at POLL_INTERVAL and fires callbacks on new candle closes.

    Usage:
        loop = CandlePollingLoop(conn, fetcher)
        loop.on_candle_close("M15", my_bias_engine.handle_candle)
        loop.on_candle_close("M5",  my_setup_detector.handle_candle)
        loop.on_candle_close("M1",  my_entry_engine.handle_candle)
        await loop.run()
    """

    def __init__(self, connection: MT5Connection, fetcher: CandleFetcher):
        self._conn = connection
        self._fetcher = fetcher
        self._callbacks: Dict[str, list[CandleCallback]] = {tf: [] for tf in WATCHED_TIMEFRAMES}
        self._last_seen: Dict[str, Optional[datetime]] = {tf: None for tf in WATCHED_TIMEFRAMES}
        self._running = False

    def on_candle_close(self, timeframe: str, callback: CandleCallback) -> None:
        """
        Register a callback for candle closes on a timeframe.
        Callback signature: callback(timeframe: str, candle: Candle) -> None

        Multiple callbacks per timeframe are supported — they fire in registration order.
        """
        if timeframe not in WATCHED_TIMEFRAMES:
            raise ValueError(f"Unknown timeframe '{timeframe}'. Valid: {list(WATCHED_TIMEFRAMES)}")
        self._callbacks[timeframe].append(callback)
        logger.debug("Registered callback for %s: %s", timeframe, callback.__qualname__)

    async def run(self) -> None:
        """
        Start the polling loop. Runs until stop() is called or an unhandled
        exception propagates. Call from an asyncio event loop.
        """
        self._running = True
        logger.info(
            "Polling loop started — watching %s every %ds",
            list(WATCHED_TIMEFRAMES), POLL_INTERVAL
        )

        # Warm up: record current candle times so we don't fire stale events on startup
        self._initialize_last_seen()

        while self._running:
            try:
                await self._poll_once()
            except Exception as exc:
                # Log but don't crash — connection drops are expected
                logger.error("Poll cycle error: %s", exc, exc_info=True)
                await asyncio.sleep(POLL_INTERVAL * 2)
                continue

            await asyncio.sleep(POLL_INTERVAL)

    def stop(self) -> None:
        """Signal the loop to exit after the current poll cycle."""
        self._running = False
        logger.info("Polling loop stop requested.")

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _initialize_last_seen(self) -> None:
        """
        On startup, record the current latest closed candle time for each
        timeframe. This prevents the loop from firing callbacks for candles
        that already closed before the bot started.
        """
        for timeframe in WATCHED_TIMEFRAMES:
            try:
                candle = self._fetcher.fetch_latest_closed(timeframe)
                if candle:
                    self._last_seen[timeframe] = candle.time
                    logger.info(
                        "Initialized %s — last closed candle: %s",
                        timeframe, candle.time.strftime("%Y-%m-%d %H:%M UTC")
                    )
            except Exception as exc:
                logger.warning("Could not initialize %s last-seen: %s", timeframe, exc)

    async def _poll_once(self) -> None:
        """Single poll cycle — check all timeframes for new closes."""
        self._conn.ensure_connected()

        for timeframe in WATCHED_TIMEFRAMES:
            try:
                candle = self._fetcher.fetch_latest_closed(timeframe)
            except Exception as exc:
                logger.warning("Failed to fetch %s candle: %s", timeframe, exc)
                continue

            if candle is None:
                continue

            last = self._last_seen[timeframe]

            if last is None or candle.time > last:
                self._last_seen[timeframe] = candle.time
                if last is not None:
                    # Only fire callback if we've seen at least one candle before
                    # (avoids double-firing on the warm-up candle)
                    logger.debug("New %s candle: %s", timeframe, candle)
                    self._fire_callbacks(timeframe, candle)

    def _fire_callbacks(self, timeframe: str, candle: Candle) -> None:
        """Fire all registered callbacks for this timeframe."""
        for cb in self._callbacks[timeframe]:
            try:
                cb(timeframe, candle)
            except Exception as exc:
                logger.error(
                    "Callback %s failed for %s candle at %s: %s",
                    cb.__qualname__, timeframe, candle.time, exc,
                    exc_info=True
                )
                # Don't let one bad callback kill others
