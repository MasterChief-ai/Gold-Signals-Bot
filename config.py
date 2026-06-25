"""
config.py — Central configuration for XAUUSD Signal Bot
All credentials, constants, and tunable parameters live here.
One file. No hunting across modules.

ENVIRONMENT VARIABLES (optional override):
    MT5_LOGIN, MT5_PASSWORD, MT5_SERVER, MT5_PATH
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL_ID
    ADMIN_TELEGRAM_ID

If env vars are set, they take priority over the values below.
In production (VPS), use env vars. In local dev, edit this file directly.
"""

import os

# ------------------------------------------------------------------
# MT5 — Broker connection
# ------------------------------------------------------------------

MT5_LOGIN    = int(os.getenv("MT5_LOGIN",    "436177494"))
MT5_PASSWORD = os.getenv("MT5_PASSWORD",     "Omowerey101.")
MT5_SERVER   = os.getenv("MT5_SERVER",       "Exness-MT5Trial9")
MT5_PATH     = os.getenv("MT5_PATH",         "")   # leave empty for auto-detect

# When you switch from trial to live account, change MT5_SERVER here.
# Nothing else needs to change.

# ------------------------------------------------------------------
# Symbol
# ------------------------------------------------------------------

SYMBOL = "XAUUSDm"

# ------------------------------------------------------------------
# Telegram — Phase 8
# ------------------------------------------------------------------

TELEGRAM_BOT_TOKEN  = os.getenv("TELEGRAM_BOT_TOKEN",  "")   # from BotFather
TELEGRAM_CHANNEL_ID = os.getenv("TELEGRAM_CHANNEL_ID", "")   # e.g. "@your_channel"

# ------------------------------------------------------------------
# Admin — Phase 10
# ------------------------------------------------------------------

# Your personal Telegram user ID. Only this ID can run /admin_* commands.
# Get yours by messaging @userinfobot on Telegram.
ADMIN_TELEGRAM_ID = int(os.getenv("ADMIN_TELEGRAM_ID", "0"))

# ------------------------------------------------------------------
# Strategy — tunable constants
# ------------------------------------------------------------------

# Swing high/low lookback for M15 bias engine.
# A candle qualifies as a swing point if it beats this many candles
# on EACH side. 2 = balances noise filtering vs reaction speed.
# Validate against manual chart reading during Phase 2 testing.
SWING_LOOKBACK = 2

# ATR buffer multiplier for SL calculation (SL = sweep wick + ATR(14) × this)
# Locked at 0.3 for v1. Tune after backtesting in Phase 4.
ATR_BUFFER_MULTIPLIER = 0.3

# ATR period
ATR_PERIOD = 14

# Risk:Reward ratio — fixed, no exceptions
RR_RATIO = 2.0

# ------------------------------------------------------------------
# Filters
# ------------------------------------------------------------------

# Spread filter — max allowed spread in points at entry trigger
MAX_SPREAD_POINTS = 25

# News filter — minutes before/after high-impact event to block signals
NEWS_BLACKOUT_MINUTES = 15

# Session filter — UTC hours only
LONDON_SESSION_START = 8    # 08:00 UTC
LONDON_SESSION_END   = 12   # 12:00 UTC
NY_SESSION_START     = 13   # 13:00 UTC
NY_SESSION_END       = 17   # 17:00 UTC

# ------------------------------------------------------------------
# Data feed
# ------------------------------------------------------------------

# How often the polling loop checks for new candle closes (seconds)
POLL_INTERVAL_SECONDS = 10

# How many closed candles to fetch per timeframe on each cycle
# M15: 100 gives ~25 hours of history — enough for swing mapping
# M5:  200 gives ~16 hours
# M1:  50  gives ~50 minutes — enough for entry engine
CANDLE_COUNT_M15 = 100
CANDLE_COUNT_M5  = 200
CANDLE_COUNT_M1  = 50

# Connection retry settings
MT5_MAX_RETRIES  = 3
MT5_RETRY_DELAY  = 5.0   # seconds between retries

# ------------------------------------------------------------------
# Database
# ------------------------------------------------------------------

DB_PATH = "db/signals.db"

# ------------------------------------------------------------------
# Logging
# ------------------------------------------------------------------

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOG_DIR   = "logs"
