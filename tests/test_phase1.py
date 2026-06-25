"""
Phase 1 Test — Data Feed
Run this directly on the VPS against a live MT5 terminal.

What this tests:
1. MT5 connection and authentication
2. Candle fetch for M15, M5, M1
3. Data integrity validation
4. Live polling loop — watches for new candle closes and prints them

HOW TO RUN:
    python tests/test_phase1.py

Fill in your credentials in the CONFIG block below, or set them as
environment variables: MT5_LOGIN, MT5_PASSWORD, MT5_SERVER
"""

import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.mt5_connection import MT5Connection, MT5ConnectionError
from core.candle_fetcher import CandleFetcher, DataIntegrityError
from core.polling_loop import CandlePollingLoop

# Credentials come from config.py — edit that file, not this one
import config

LOGIN         = config.MT5_LOGIN    or None
PASSWORD      = config.MT5_PASSWORD or None
SERVER        = config.MT5_SERVER   or None
TERMINAL_PATH = config.MT5_PATH     or None

# ------------------------------------------------------------------
# Logging
# ------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(name)s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("phase1_test")

SEPARATOR = "─" * 65


# ------------------------------------------------------------------
# Test 1 — Connection
# ------------------------------------------------------------------

def test_connection(conn: MT5Connection) -> None:
    print(f"\n{SEPARATOR}")
    print("TEST 1 — MT5 CONNECTION")
    print(SEPARATOR)

    info = conn.account_info()
    print(f"  Login    : {info['login']}")
    print(f"  Server   : {info['server']}")
    print(f"  Balance  : {info['currency']} {info['balance']:,.2f}")
    print(f"  Leverage : 1:{info['leverage']}")
    print("  Status   : ✓ Connected")


# ------------------------------------------------------------------
# Test 2 — Candle fetch
# ------------------------------------------------------------------

def test_candle_fetch(fetcher: CandleFetcher) -> None:
    print(f"\n{SEPARATOR}")
    print("TEST 2 — CANDLE FETCH  (5 most recent closed candles each)")
    print(SEPARATOR)

    for tf, count in [("M15", 5), ("M5", 5), ("M1", 5)]:
        print(f"\n  [{tf}]")
        try:
            candles = fetcher.fetch(tf, count)
            for c in candles:
                print(f"    {c}")
        except DataIntegrityError as exc:
            print(f"    ✗ Integrity check failed: {exc}")
            raise


# ------------------------------------------------------------------
# Test 3 — Integrity validation (synthetic bad data)
# ------------------------------------------------------------------

def test_integrity_checks() -> None:
    print(f"\n{SEPARATOR}")
    print("TEST 3 — INTEGRITY CHECKS  (expects failures on bad data)")
    print(SEPARATOR)

    from core.candle_fetcher import Candle, DataIntegrityError, CandleFetcher
    from datetime import timedelta

    fetcher = CandleFetcher()

    # Test: OHLC logic violation — high < close
    bad_candles = [
        Candle(
            time=datetime(2024, 1, 1, 10, 0, tzinfo=timezone.utc),
            open=2000.0, high=1999.0, low=1995.0, close=2001.0,
            volume=100, timeframe="M15"
        )
    ]
    try:
        fetcher._check_ohlc_logic(bad_candles, "M15")
        print("  ✗ OHLC check should have caught high < close")
    except DataIntegrityError as exc:
        print(f"  ✓ OHLC check caught: {exc}")

    # Test: time gap detection
    now = datetime(2024, 1, 2, 10, 0, tzinfo=timezone.utc)  # A Tuesday
    gap_candles = [
        Candle(time=now,                                    open=2000, high=2005, low=1995, close=2002, volume=100, timeframe="M15"),
        Candle(time=now.replace(minute=15),                open=2002, high=2010, low=2000, close=2008, volume=100, timeframe="M15"),
        # 60 min gap — missing 3 candles
        Candle(time=now.replace(hour=11, minute=15),       open=2008, high=2012, low=2005, close=2010, volume=100, timeframe="M15"),
    ]
    import io, logging as lg
    log_capture = io.StringIO()
    handler = lg.StreamHandler(log_capture)
    lg.getLogger("core.candle_fetcher").addHandler(handler)
    fetcher._check_gaps(gap_candles, "M15")
    lg.getLogger("core.candle_fetcher").removeHandler(handler)
    captured = log_capture.getvalue()
    if "Gap detected" in captured:
        print("  ✓ Gap check logged warning for missing candles")
    else:
        print("  ✗ Gap check did NOT warn about missing candles")

    # Test: zero price
    zero_candles = [
        Candle(time=now, open=0.0, high=2005, low=1995, close=2002, volume=100, timeframe="M5")
    ]
    try:
        fetcher._check_zero_prices(zero_candles, "M5")
        print("  ✗ Zero price check should have caught open=0")
    except DataIntegrityError as exc:
        print(f"  ✓ Zero price check caught: {exc}")


# ------------------------------------------------------------------
# Test 4 — Live polling
# ------------------------------------------------------------------

def on_new_candle(timeframe: str, candle) -> None:
    now_utc = datetime.now(tz=timezone.utc).strftime("%H:%M:%S")
    print(f"  [{now_utc} UTC]  NEW CANDLE  {candle}")


async def test_live_polling(conn: MT5Connection, fetcher: CandleFetcher) -> None:
    print(f"\n{SEPARATOR}")
    print("TEST 4 — LIVE POLLING  (runs for 20 minutes, Ctrl+C to stop early)")
    print("Long enough to guarantee at least one M5 close AND one M15 close.")
    print("Waiting for new M1, M5, M15 candle closes...")
    print(SEPARATOR)

    loop = CandlePollingLoop(conn, fetcher)
    loop.on_candle_close("M1",  on_new_candle)
    loop.on_candle_close("M5",  on_new_candle)
    loop.on_candle_close("M15", on_new_candle)

    # Track which timeframes actually fired, so we can report gaps honestly
    seen_timeframes = set()

    def tracking_callback(timeframe: str, candle) -> None:
        seen_timeframes.add(timeframe)
        on_new_candle(timeframe, candle)

    # Re-register with tracking wrapper instead of plain callback
    loop._callbacks = {tf: [] for tf in loop._callbacks}
    loop.on_candle_close("M1",  tracking_callback)
    loop.on_candle_close("M5",  tracking_callback)
    loop.on_candle_close("M15", tracking_callback)

    # Auto-stop after 20 minutes — enough to guarantee M5 and M15 closes land inside the window
    TEST_DURATION_SECONDS = 20 * 60

    async def auto_stop():
        await asyncio.sleep(TEST_DURATION_SECONDS)
        loop.stop()
        print(f"\n  Auto-stopped after {TEST_DURATION_SECONDS // 60} minutes.")

    await asyncio.gather(loop.run(), auto_stop())

    # Honest pass/fail report — don't let silence on M5/M15 slide
    print(f"\n{SEPARATOR}")
    print("TEST 4 — COVERAGE REPORT")
    print(SEPARATOR)
    for tf in ["M1", "M5", "M15"]:
        status = "✓ fired at least once" if tf in seen_timeframes else "✗ NEVER FIRED — re-run, window may have been unlucky"
        print(f"  {tf:<5} {status}")

    missing = {"M1", "M5", "M15"} - seen_timeframes
    if missing:
        print(f"\n  ⚠  {missing} did not fire in this window. Do not proceed to Phase 2")
        print("     until every timeframe has fired at least once.")
    else:
        print("\n  All three timeframes confirmed firing correctly in the live loop.")


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------

async def main() -> None:
    print("\n" + "═" * 65)
    print("  PHASE 1 — DATA FEED TEST")
    print("  XAUUSD Gold Signal Bot")
    print("═" * 65)

    if not LOGIN:
        print("\n  ⚠  No MT5 credentials set. Using terminal's active login.")
        print("     Set MT5_LOGIN / MT5_PASSWORD / MT5_SERVER env vars to authenticate.\n")

    try:
        with MT5Connection(
            login=LOGIN,
            password=PASSWORD,
            server=SERVER,
            path=TERMINAL_PATH,
        ) as conn:

            # Test 1 — Connection
            test_connection(conn)

            # Test 2 — Candle fetch
            fetcher = CandleFetcher(connection=conn)
            test_candle_fetch(fetcher)

            # Test 3 — Integrity (synthetic)
            test_integrity_checks()

            # Test 4 — Live polling
            await test_live_polling(conn, fetcher)

    except MT5ConnectionError as exc:
        print(f"\n  ✗ CONNECTION FAILED: {exc}")
        print("\n  Checklist:")
        print("    1. Is MetaTrader5 terminal running on this machine?")
        print("    2. Is the Exness account logged in?")
        print("    3. Is XAUUSD in the Market Watch panel?")
        print("    4. Is Tools > Options > Expert Advisors > Allow automated trading ON?")
        sys.exit(1)

    print(f"\n{SEPARATOR}")
    print("Phase 1 tests complete.")
    print(SEPARATOR + "\n")


if __name__ == "__main__":
    asyncio.run(main())