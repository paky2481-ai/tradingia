"""
[Paky] AppState — Singleton stato globale GUI

Fonte unica di verità per tutti i panel. I panel si abbonano ai segnali
di AppState invece di ascoltare SignalBus direttamente.

Uso tipico (panel):
    state = AppState.instance()
    state.equity_changed.connect(self._on_equity)

Uso tipico (main_window):
    from core.signal_bus import get_bus
    AppState.instance().connect_signal_bus(get_bus())
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal


class AppState(QObject):
    """Singleton stato globale GUI. Fonte unica di verità."""

    # ------------------------------------------------------------------
    # Segnali — emessi quando la property corrispondente cambia valore
    # ------------------------------------------------------------------
    engine_running_changed   = pyqtSignal(bool)
    broker_connected_changed = pyqtSignal(bool)
    equity_changed           = pyqtSignal(float)
    daily_pnl_changed        = pyqtSignal(float)
    open_positions_changed   = pyqtSignal(int)
    win_rate_changed         = pyqtSignal(float)
    current_symbol_changed   = pyqtSignal(str)
    current_scan_symbol_changed = pyqtSignal(str, str)  # (symbol_yf, loop_name) — Fase B
    current_regime_changed   = pyqtSignal(str)   # "trending"|"choppy"|"cycling"|"unknown"
    current_hurst_changed    = pyqtSignal(float)
    mode_changed             = pyqtSignal(str)   # "paper" | "live"
    broker_latency_changed   = pyqtSignal(int)   # ms
    language_changed         = pyqtSignal(str)   # "it" | "en"

    # E5 — Allocazione (emessi da core/engine_adapter.py via SignalBus bridge)
    allocation_weights_changed        = pyqtSignal(dict)  # {sym: {"target": f, "current": f}}
    allocation_status_changed         = pyqtSignal(dict)  # {vol_realized, exposure, drawdown, hwm, breaker_tripped}
    allocation_engine_active_changed  = pyqtSignal(bool)  # motore allocazione on/off

    _instance: "AppState | None" = None

    # ------------------------------------------------------------------
    # Singleton
    # ------------------------------------------------------------------

    @classmethod
    def instance(cls) -> "AppState":
        """Ritorna l'istanza singleton (la crea se non esiste ancora)."""
        if cls._instance is None:
            cls._instance = AppState()
        return cls._instance

    # ------------------------------------------------------------------
    # Costruttore
    # ------------------------------------------------------------------

    def __init__(self) -> None:
        super().__init__()
        # Valori di default sensati
        self._engine_running    = False
        self._broker_connected  = False
        self._equity            = 0.0
        self._daily_pnl         = 0.0
        self._open_positions    = 0
        self._win_rate          = 0.0
        self._current_symbol    = "EURUSD=X"
        self._current_scan_symbol: str = ""      # Fase B — orfano se engine fermo
        self._current_scan_loop:   str = ""      # Fase B — loop_name corrente
        self._current_regime    = "unknown"
        self._current_hurst     = 0.5
        self._mode              = "paper"
        self._broker_latency    = 0
        self._language          = "it"

        # E5 — Allocazione: default neutri (motore non in esecuzione)
        self._allocation_weights: dict = {}
        self._allocation_status: dict  = {}
        self._allocation_engine_active = False

    # ------------------------------------------------------------------
    # Properties con guard di cambio
    # ------------------------------------------------------------------

    @property
    def engine_running(self) -> bool:
        return self._engine_running

    @engine_running.setter
    def engine_running(self, v: bool) -> None:
        if v != self._engine_running:
            self._engine_running = v
            self.engine_running_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def broker_connected(self) -> bool:
        return self._broker_connected

    @broker_connected.setter
    def broker_connected(self, v: bool) -> None:
        if v != self._broker_connected:
            self._broker_connected = v
            self.broker_connected_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def equity(self) -> float:
        return self._equity

    @equity.setter
    def equity(self, v: float) -> None:
        if v != self._equity:
            self._equity = v
            self.equity_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def daily_pnl(self) -> float:
        return self._daily_pnl

    @daily_pnl.setter
    def daily_pnl(self, v: float) -> None:
        if v != self._daily_pnl:
            self._daily_pnl = v
            self.daily_pnl_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def open_positions(self) -> int:
        return self._open_positions

    @open_positions.setter
    def open_positions(self, v: int) -> None:
        if v != self._open_positions:
            self._open_positions = v
            self.open_positions_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def win_rate(self) -> float:
        return self._win_rate

    @win_rate.setter
    def win_rate(self, v: float) -> None:
        if v != self._win_rate:
            self._win_rate = v
            self.win_rate_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def current_symbol(self) -> str:
        return self._current_symbol

    @current_symbol.setter
    def current_symbol(self, v: str) -> None:
        if v != self._current_symbol:
            self._current_symbol = v
            self.current_symbol_changed.emit(v)

    # ------------------------------------------------------------------

    # ------------------------------------------------------------------

    @property
    def current_scan_symbol(self) -> str:
        """Simbolo che l'engine sta scansionando ADESSO (stringa vuota se fermo)."""
        return self._current_scan_symbol

    @property
    def current_scan_loop(self) -> str:
        """Nome del loop che ha emesso l'ultimo current_scan_symbol."""
        return self._current_scan_loop

    def set_scan_symbol(self, symbol: str, loop_name: str) -> None:
        """Aggiorna il simbolo in scansione. Emette sempre (anche se uguale — heartbeat)."""
        self._current_scan_symbol = symbol
        self._current_scan_loop   = loop_name
        self.current_scan_symbol_changed.emit(symbol, loop_name)

    def clear_scan_symbol(self) -> None:
        """Resetta a idle quando l'engine si ferma."""
        if self._current_scan_symbol or self._current_scan_loop:
            self._current_scan_symbol = ""
            self._current_scan_loop   = ""
            self.current_scan_symbol_changed.emit("", "")

    # ------------------------------------------------------------------

    @property
    def current_regime(self) -> str:
        return self._current_regime

    @current_regime.setter
    def current_regime(self, v: str) -> None:
        if v != self._current_regime:
            self._current_regime = v
            self.current_regime_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def current_hurst(self) -> float:
        return self._current_hurst

    @current_hurst.setter
    def current_hurst(self, v: float) -> None:
        if v != self._current_hurst:
            self._current_hurst = v
            self.current_hurst_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def mode(self) -> str:
        return self._mode

    @mode.setter
    def mode(self, v: str) -> None:
        if v != self._mode:
            self._mode = v
            self.mode_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def broker_latency(self) -> int:
        return self._broker_latency

    @broker_latency.setter
    def broker_latency(self, v: int) -> None:
        if v != self._broker_latency:
            self._broker_latency = v
            self.broker_latency_changed.emit(v)

    # ------------------------------------------------------------------

    @property
    def language(self) -> str:
        return self._language

    @language.setter
    def language(self, v: str) -> None:
        if v not in ("it", "en"):
            return
        if v != self._language:
            self._language = v
            from gui.i18n import set_language
            set_language(v)
            self.language_changed.emit(v)

    # ------------------------------------------------------------------
    # E5 — Allocazione
    # ------------------------------------------------------------------

    @property
    def allocation_weights(self) -> dict:
        """Pesi correnti {symbol: {"target": f, "current": f}}. Vuoto se idle."""
        return self._allocation_weights

    def set_allocation_weights(self, weights: dict) -> None:
        """
        Aggiorna i pesi del motore di allocazione. Emette SEMPRE (heartbeat,
        come set_scan_symbol) così il workspace vede anche valori identici.
        """
        self._allocation_weights = dict(weights or {})
        self.allocation_weights_changed.emit(self._allocation_weights)

    @property
    def allocation_status(self) -> dict:
        """Stato rischio allocazione. Vuoto se idle."""
        return self._allocation_status

    def set_allocation_status(self, status: dict) -> None:
        """Aggiorna lo stato rischio (vol, exposure, drawdown, hwm, breaker). Emette sempre."""
        self._allocation_status = dict(status or {})
        self.allocation_status_changed.emit(self._allocation_status)

    @property
    def allocation_engine_active(self) -> bool:
        return self._allocation_engine_active

    @allocation_engine_active.setter
    def allocation_engine_active(self, v: bool) -> None:
        if v != self._allocation_engine_active:
            self._allocation_engine_active = v
            self.allocation_engine_active_changed.emit(v)
            if not v:
                # Reset a idle neutro quando il motore si ferma (come clear_scan_symbol)
                self._allocation_weights = {}
                self._allocation_status = {}
                self.allocation_weights_changed.emit({})
                self.allocation_status_changed.emit({})

    # ------------------------------------------------------------------
    # Bridge SignalBus → AppState
    # ------------------------------------------------------------------

    def connect_signal_bus(self, bus) -> None:
        """
        Collega i segnali Qt del SignalBus a questo AppState.

        Da chiamare UNA SOLA VOLTA in main_window.py dopo la creazione
        dell'istanza singleton:

            from core.signal_bus import get_bus
            AppState.instance().connect_signal_bus(get_bus())

        Args:
            bus: istanza di SignalBus (da core.signal_bus.get_bus())
        """
        bus.qt.engine_started.connect(self._on_engine_started)
        bus.qt.engine_stopped.connect(self._on_engine_stopped)
        bus.qt.engine_status.connect(self._on_engine_status)
        bus.qt.current_scan_symbol.connect(self._on_scan_symbol)  # Fase B

    # ------------------------------------------------------------------
    # Slot interni (privati)
    # ------------------------------------------------------------------

    def _on_engine_started(self) -> None:
        self.engine_running = True

    def _on_engine_stopped(self) -> None:
        self.engine_running = False
        self.clear_scan_symbol()  # Fase B — resetta chip scansione

    def _on_scan_symbol(self, symbol: str, loop_name: str) -> None:
        """Fase B — bridge SignalBus.current_scan_symbol → AppState."""
        self.set_scan_symbol(symbol, loop_name)

    def _on_engine_status(self, ev) -> None:
        """Gestisce EngineStatusEvent: aggiorna equity, P&L, posizioni e mode."""
        self.equity          = ev.equity
        self.daily_pnl       = ev.daily_pnl
        self.open_positions  = ev.open_positions
        self.mode            = ev.mode
