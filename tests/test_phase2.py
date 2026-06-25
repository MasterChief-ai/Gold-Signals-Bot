"""
Phase 2 Test — M15 Bias Engine
Run this directly on the VPS/dev machine against a live MT5 terminal.

What this tests:
1. Swing mapper correctness (unit test, synthetic data — fast, no MT5 needed)
2. Bias state machine transitions (unit test, synthetic data)
3. CHoCH detection logic (unit test, synthetic data)
4. Historical replay — runs the engine candle-by-candle over real M15 history
   and prints every bias state + CHoCH flip with timestamps, so YOU can pull
   up the same period on your MT5 chart and visually confirm the flips match
   where you'd call them by eye.

HOW TO RUN:
    python tests/test_phase2.py

Tests 1-3 require no MT5 connection. Test 4 requires MT5 open (uses config.py
credentials, same as Phase 1).
"""

import sys
import os
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.candle_fetcher import Candle, CandleFetcher
from core.mt5_connection import MT5Connection, MT5ConnectionError
from core.swing_mapper import SwingMapper, SwingType, SwingLabel
from core.bias_engine import BiasEngine, Bias
import config

SEPARATOR = "─" * 65


# ------------------------------------------------------------------
# Helpers — build synthetic candle sequences for unit tests
# ------------------------------------------------------------------

def make_candle(time: datetime, close: float, timeframe: str = "M15") -> Candle:
    """
    Minimal synthetic candle. Open/high/low are derived loosely from close
    since the swing mapper and bias engine only look at .close — but we keep
    OHLC internally consistent in case other code inspects it.
    """
    return Candle(
        time=time, open=close - 0.5, high=close + 1.0, low=close - 1.0,
        close=close, volume=100, timeframe=timeframe
    )


def make_sequence(closes: list[float], start: datetime = None, step_minutes: int = 15) -> list[Candle]:
    """Build a candle list from a list of close prices, 15 min apart by default."""
    start = start or datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)  # a Monday
    return [
        make_candle(start + timedelta(minutes=step_minutes * i), c)
        for i, c in enumerate(closes)
    ]


# ------------------------------------------------------------------
# Test 1 — Swing mapper unit tests
# ------------------------------------------------------------------

def test_swing_mapper() -> bool:
    print(f"\n{SEPARATOR}")
    print("TEST 1 — SWING MAPPER  (synthetic data, lookback=2)")
    print(SEPARATOR)

    mapper = SwingMapper(lookback=2)
    all_pass = True

    # Case A: uptrend with deliberately deep pullbacks (3+ points), so that
    # each local peak/trough is actually a swing point under lookback=2.
    # A shallow zigzag (pullbacks of 1-2 points) will NOT produce swings at
    # lookback=2 — that's correct behavior, not a bug, but it means test
    # data must have real retracements to exercise the logic meaningfully.
    closes_a = [100, 103, 106, 104, 102, 108, 112, 109, 107, 115, 119, 116, 113, 122]
    candles_a = make_sequence(closes_a)
    swings_a = mapper.find_swings(candles_a)

    print("\n  Case A — clean uptrend zigzag:")
    for s in swings_a:
        print(f"    idx={s.index:<3} {s}")

    highs_a = [s for s in swings_a if s.swing_type == SwingType.HIGH]
    lows_a = [s for s in swings_a if s.swing_type == SwingType.LOW]

    # First swing of each type is always UNCLASSIFIED (nothing to compare
    # against yet) — every SUBSEQUENT one in a clean uptrend must be HH/HL.
    highs_after_first = highs_a[1:]
    lows_after_first = lows_a[1:]

    if len(highs_after_first) >= 1 and all(s.label == SwingLabel.HH for s in highs_after_first):
        print(f"    ✓ All {len(highs_after_first)} subsequent swing highs correctly labeled HH")
    else:
        print(f"    ✗ Expected HH for subsequent highs, got: {[s.label.value for s in highs_after_first]}")
        all_pass = False

    if len(lows_after_first) >= 1 and all(s.label == SwingLabel.HL for s in lows_after_first):
        print(f"    ✓ All {len(lows_after_first)} subsequent swing lows correctly labeled HL")
    else:
        print(f"    ✗ Expected HL for subsequent lows, got: {[s.label.value for s in lows_after_first]}")
        all_pass = False

    # Case B: flat data — no swings should be detected (no strict inequality)
    closes_b = [100.0] * 10
    candles_b = make_sequence(closes_b)
    swings_b = mapper.find_swings(candles_b)
    print("\n  Case B — perfectly flat closes:")
    if len(swings_b) == 0:
        print(f"    ✓ No swings detected on flat data (got {len(swings_b)})")
    else:
        print(f"    ✗ Expected 0 swings on flat data, got {len(swings_b)}")
        all_pass = False

    # Case C: too few candles for the lookback — should return empty, not crash
    closes_c = [100, 101, 102]
    candles_c = make_sequence(closes_c)
    swings_c = mapper.find_swings(candles_c)
    print("\n  Case C — fewer candles than lookback requires:")
    if len(swings_c) == 0:
        print(f"    ✓ Returned empty list safely (got {len(swings_c)})")
    else:
        print(f"    ✗ Expected empty list, got {len(swings_c)} swings")
        all_pass = False

    return all_pass


# ------------------------------------------------------------------
# Test 2 — Bias state machine unit tests
# ------------------------------------------------------------------

def test_bias_state_machine() -> bool:
    print(f"\n{SEPARATOR}")
    print("TEST 2 — BIAS STATE MACHINE  (synthetic data)")
    print(SEPARATOR)

    engine = BiasEngine(swing_mapper=SwingMapper(lookback=2))
    all_pass = True

    # NOTE: at lookback=2, a candle only qualifies as a swing point if it
    # beats 2 candles on EACH side. Shallow pullbacks (1-2 points) will NOT
    # register as swings — they get correctly ignored as noise. Test data
    # below uses deliberately deep pullbacks (3+ points) so real swing
    # points exist for the state machine to act on.

    # Case A: clean uptrend with real pullbacks — should establish BULLISH
    closes_a = [100, 103, 106, 104, 102, 108, 112, 109, 107, 115, 119, 116, 113, 122]
    candles_a = make_sequence(closes_a)
    state_a = engine.evaluate(candles_a)

    print(f"\n  Case A — clean uptrend: final bias = {state_a.bias.value}")
    if state_a.bias == Bias.BULLISH:
        print("    ✓ Correctly identified BULLISH")
    else:
        print(f"    ✗ Expected BULLISH, got {state_a.bias.value}")
        all_pass = False

    if len(state_a.choch_history) == 0:
        print("    ✓ No false CHoCH flips during clean trend")
    else:
        print(f"    ✗ Unexpected CHoCH events: {state_a.choch_history}")
        all_pass = False

    # Case B: clean downtrend with real pullbacks — should establish BEARISH
    closes_b = [122, 119, 116, 118, 121, 115, 111, 113, 116, 109, 105, 107, 110, 102]
    candles_b = make_sequence(closes_b)
    state_b = engine.evaluate(candles_b)

    print(f"\n  Case B — clean downtrend: final bias = {state_b.bias.value}")
    if state_b.bias == Bias.BEARISH:
        print("    ✓ Correctly identified BEARISH")
    else:
        print(f"    ✗ Expected BEARISH, got {state_b.bias.value}")
        all_pass = False

    # Case C: uptrend that reverses — should flip BULLISH -> BEARISH via CHoCH (a real LL)
    closes_c = [100, 103, 106, 104, 102, 108, 112, 109, 107, 115,   # uptrend, establishes BULLISH
                119, 116, 113, 111, 108, 104, 99, 95, 92, 100, 105, 102]  # sharp reversal — produces a real LL
    candles_c = make_sequence(closes_c)
    state_c = engine.evaluate(candles_c)

    print(f"\n  Case C — uptrend then reversal: final bias = {state_c.bias.value}")
    print(f"    CHoCH events: {len(state_c.choch_history)}")
    for event in state_c.choch_history:
        print(f"      {event}")

    if state_c.bias == Bias.BEARISH and len(state_c.choch_history) >= 1:
        print("    ✓ Correctly flipped to BEARISH with a recorded CHoCH event")
    else:
        print(f"    ✗ Expected BEARISH with >=1 CHoCH, got bias={state_c.bias.value}, "
              f"choch_count={len(state_c.choch_history)}")
        all_pass = False

    # Case D: insufficient data — should stay NEUTRAL, no signals
    closes_d = [100, 101]
    candles_d = make_sequence(closes_d)
    state_d = engine.evaluate(candles_d)

    print(f"\n  Case D — insufficient data: final bias = {state_d.bias.value}")
    if state_d.bias == Bias.NEUTRAL:
        print("    ✓ Correctly stayed NEUTRAL with insufficient data")
    else:
        print(f"    ✗ Expected NEUTRAL, got {state_d.bias.value}")
        all_pass = False

    return all_pass


# ------------------------------------------------------------------
# Test 3 — CHoCH detection edge cases
# ------------------------------------------------------------------

def test_choch_edge_cases() -> bool:
    print(f"\n{SEPARATOR}")
    print("TEST 3 — CHoCH EDGE CASES")
    print(SEPARATOR)

    engine = BiasEngine(swing_mapper=SwingMapper(lookback=2))
    all_pass = True

    # Edge case: a single lower high (LH) WITHOUT a lower low should NOT
    # flip a BULLISH bias. Per confirmed rule: only LL flips BULLISH->BEARISH.
    closes = [100, 103, 106, 104, 102, 108, 112, 109, 107, 115,   # uptrend, establishes BULLISH
              119, 116, 113, 117, 110, 114]                        # a lower high (117 < 119) — NOT a LL, no flip expected
    candles = make_sequence(closes)
    state = engine.evaluate(candles)

    print(f"\n  Lone weakening signal (no confirmed LL): final bias = {state.bias.value}")
    if state.bias == Bias.BULLISH and len(state.choch_history) == 0:
        print("    ✓ Correctly held BULLISH — no premature flip on unconfirmed weakness")
    else:
        print(f"    ✗ Expected BULLISH with no CHoCH, got bias={state.bias.value}, "
              f"choch={len(state.choch_history)}")
        all_pass = False

    return all_pass


# ------------------------------------------------------------------
# Test 4 — Historical replay against real M15 data
# ------------------------------------------------------------------

def test_historical_replay(fetcher: CandleFetcher, lookback_candles: int = 200) -> None:
    print(f"\n{SEPARATOR}")
    print(f"TEST 4 — HISTORICAL REPLAY  (last {lookback_candles} M15 candles)")
    print(SEPARATOR)
    print("\nThis is the test that matters most. Pull up your MT5 M15 chart for")
    print("the same date range printed below, and visually check: does each")
    print("CHoCH timestamp line up with where YOU would call the structure break?")
    print(SEPARATOR)

    candles = fetcher.fetch("M15", lookback_candles)
    if not candles:
        print("  ✗ No candles returned — check MT5 connection and market hours.")
        return

    print(f"\n  Date range: {candles[0].time.strftime('%Y-%m-%d %H:%M')} "
          f"→ {candles[-1].time.strftime('%Y-%m-%d %H:%M')} UTC")
    print(f"  Total candles: {len(candles)}\n")

    engine = BiasEngine()  # uses config.SWING_LOOKBACK = 2
    state = engine.evaluate(candles)

    print(f"  FINAL BIAS: {state.bias.value}\n")

    if not state.choch_history:
        print("  No CHoCH events detected in this window.")
    else:
        print(f"  CHoCH events detected: {len(state.choch_history)}\n")
        for event in state.choch_history:
            print(f"    {event}")

    print(f"\n  Last swing high: {state.last_swing_high}")
    print(f"  Last swing low:  {state.last_swing_low}")

    print(f"\n{SEPARATOR}")
    print("MANUAL VERIFICATION CHECKLIST:")
    print("  [ ] Open MT5, M15 chart, same date range as above")
    print("  [ ] For each CHoCH timestamp, confirm structure actually broke there")
    print("  [ ] Check for any flip YOU see on the chart that did NOT get detected")
    print("  [ ] Check for any flip detected here that looks wrong on the chart")
    print("  [ ] If lookback=2 looks consistently early/late, report back before Phase 3")
    print(SEPARATOR)


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------

def main() -> None:
    print("\n" + "═" * 65)
    print("  PHASE 2 — M15 BIAS ENGINE TEST")
    print("  XAUUSD Gold Signal Bot")
    print("═" * 65)

    results = {}
    results["swing_mapper"] = test_swing_mapper()
    results["bias_state_machine"] = test_bias_state_machine()
    results["choch_edge_cases"] = test_choch_edge_cases()

    print(f"\n{SEPARATOR}")
    print("UNIT TEST SUMMARY")
    print(SEPARATOR)
    for name, passed in results.items():
        status = "✓ PASS" if passed else "✗ FAIL"
        print(f"  {name:<25} {status}")

    if not all(results.values()):
        print("\n  ⚠  Unit tests failed. Fix before running historical replay.")
        print("     The replay test is meaningless if the underlying logic is broken.")
        return

    print("\n  All unit tests passed. Proceeding to historical replay...")

    try:
        with MT5Connection(
            login=config.MT5_LOGIN,
            password=config.MT5_PASSWORD,
            server=config.MT5_SERVER,
            path=config.MT5_PATH or None,
        ) as conn:
            fetcher = CandleFetcher(connection=conn)
            test_historical_replay(fetcher, lookback_candles=200)

    except MT5ConnectionError as exc:
        print(f"\n  ✗ Could not connect to MT5 for historical replay: {exc}")
        print("    Unit tests passed, but you'll need MT5 open to validate")
        print("    against real chart data before moving to Phase 3.")

    print(f"\n{SEPARATOR}")
    print("Phase 2 tests complete.")
    print(SEPARATOR + "\n")


if __name__ == "__main__":
    main()