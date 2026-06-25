"""
MT5 Connection Manager
Handles connection lifecycle, authentication, and reconnection.
"""

import logging
import time
from typing import Optional
import MetaTrader5 as mt5

logger = logging.getLogger(__name__)


class MT5ConnectionError(Exception):
    """Raised when MT5 connection cannot be established or maintained."""
    pass


class MT5Connection:
    """
    Manages the MT5 terminal connection.

    Usage:
        conn = MT5Connection(login=12345678, password="pass", server="Exness-MT5Real")
        conn.connect()
        # ... do work ...
        conn.disconnect()

    Or as context manager:
        with MT5Connection(...) as conn:
            ...
    """

    def __init__(
        self,
        login: Optional[int] = None,
        password: Optional[str] = None,
        server: Optional[str] = None,
        path: Optional[str] = None,
        max_retries: int = 3,
        retry_delay: float = 5.0,
    ):
        """
        Args:
            login:       MT5 account number. None = use terminal's active login.
            password:    MT5 account password.
            server:      Broker server name (e.g. "Exness-MT5Real8").
            path:        Full path to terminal64.exe. None = auto-detect.
            max_retries: How many times to retry on failure before raising.
            retry_delay: Seconds to wait between retries.
        """
        self.login = login
        self.password = password
        self.server = server
        self.path = path
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self._connected = False

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Establish connection to MT5. Retries up to max_retries on failure."""
        for attempt in range(1, self.max_retries + 1):
            try:
                self._attempt_connect()
                logger.info("MT5 connected — account %s on %s", self.login, self.server)
                self._connected = True
                return
            except MT5ConnectionError as exc:
                logger.warning("Connection attempt %d/%d failed: %s", attempt, self.max_retries, exc)
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay)

        raise MT5ConnectionError(
            f"Could not connect to MT5 after {self.max_retries} attempts. "
            "Check terminal is running and credentials are correct."
        )

    def disconnect(self) -> None:
        """Shut down the MT5 connection cleanly."""
        mt5.shutdown()
        self._connected = False
        logger.info("MT5 disconnected.")

    def is_connected(self) -> bool:
        """
        Live health check — not just a flag.
        Calls mt5.terminal_info() which fails if the terminal is gone.
        """
        if not self._connected:
            return False
        info = mt5.terminal_info()
        return info is not None and info.connected

    def ensure_connected(self) -> None:
        """
        Call before any MT5 operation.
        Reconnects transparently if the terminal dropped.
        """
        if not self.is_connected():
            logger.warning("MT5 connection lost — attempting reconnect.")
            self._connected = False
            self.connect()

    def account_info(self) -> dict:
        """Returns basic account info dict for sanity-checking credentials."""
        self.ensure_connected()
        info = mt5.account_info()
        if info is None:
            raise MT5ConnectionError(f"account_info() returned None: {mt5.last_error()}")
        return {
            "login": info.login,
            "server": info.server,
            "currency": info.currency,
            "balance": info.balance,
            "leverage": info.leverage,
        }

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *_):
        self.disconnect()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _attempt_connect(self) -> None:
        """Single connection attempt. Raises MT5ConnectionError on any failure."""
        init_kwargs = {}
        if self.path:
            init_kwargs["path"] = self.path
        if self.login:
            init_kwargs["login"] = self.login
        if self.password:
            init_kwargs["password"] = self.password
        if self.server:
            init_kwargs["server"] = self.server

        if not mt5.initialize(**init_kwargs):
            code, msg = mt5.last_error()
            raise MT5ConnectionError(f"mt5.initialize() failed — [{code}] {msg}")

        # Verify we are actually talking to a live account session
        terminal = mt5.terminal_info()
        if terminal is None:
            mt5.shutdown()
            raise MT5ConnectionError("terminal_info() returned None after initialize.")

        if not terminal.connected:
            mt5.shutdown()
            raise MT5ConnectionError(
                "Terminal initialized but is NOT connected to broker. "
                "Check network and broker server name."
            )
