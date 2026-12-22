"""
AllocationWorkspace — workspace "Allocazione" (E5, Ctrl+7).

GUI di monitoraggio del motore di allocazione (AllocationEngine, ERC su 8 ETF
SPY VEA VWO TLT IEF TIP GLD DJP, vol target 12%, circuit breaker drawdown).

Layout:
    QVBoxLayout root
    ├── Header (titolo + sottotitolo + toggle motore allocazione)
    ├── Status strip: StatusDot circuit breaker | KPIBadge drawdown | KPIBadge HWM
    ├── Gauge vol realizzata vs target 12%
    └── Tabella pesi target vs attuali con BiDirectionalBar per la deviazione %

Bridge dati:
    Il workspace NON importa core/ né portfolio/ — legge solo AppState:
        state.allocation_weights_changed  → set_weights()
        state.allocation_status_changed   → set_status()
        state.engine_running_changed      → gating del toggle (engine-gated)

    Il toggle emette allocation_toggle_requested(bool) sul workspace: il
    collegamento all'AllocationEngineRunner (core/engine_adapter.py) è
    responsabilità del chiamante (stesso pattern engine-gated degli altri
    workspace). Default/idle neutri ("—") quando il motore non gira,
    come l'empty-state di ChartPanel.

NON modifica core/ né portfolio/ — integrazione affidata a Paky.
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gui.i18n import tr
from gui.state.app_state import AppState
from gui.widgets.info import (
    BiDirectionalBar,
    ConfidenceBar,
    Gauge,
    HelpIcon,
    KPIBadge,
    StatusDot,
)


# ── Palette (coerente con dark.qss, dashboard.py, order_ticket.py) ───────────
_BG_BASE      = "#0d1117"
_BG_SURFACE   = "#161b22"
_BG_ELEVATED  = "#21262d"
_BORDER       = "#30363d"
_BORDER_DIM   = "#21262d"
_TEXT         = "#e6edf3"
_MUTED        = "#a8b1bb"
_BULL         = "#3fb950"
_BEAR         = "#f85149"
_WARN         = "#d29922"
_ACCENT       = "#a371f7"
_INFO_LIGHT   = "#58a6ff"

_UI_STACK    = '"Segoe UI", "Inter", "SF Pro Display", sans-serif'
_MONO_STACK  = '"Consolas", "Cascadia Code", "JetBrains Mono", monospace'

# Universo ETF del motore di allocazione (8 asset, ordine canonico)
_ALLOCATION_ETFS = ["SPY", "VEA", "VWO", "TLT", "IEF", "TIP", "GLD", "DJP"]

# Vol target 12% annualizzata — scala Gauge 0..0.40 (40% = zona rossa)
_VOL_GAUGE_MAX = 0.40

# Circuit breaker: floor esposizione 30%
_CB_FLOOR = 0.30


def _label(
    text: str,
    size: int = 12,
    color: str = _TEXT,
    bold: bool = False,
    mono: bool = False,
) -> QLabel:
    """Factory QLabel con stile inline (stesso pattern di dashboard.py)."""
    lbl = QLabel(text)
    weight = "700" if bold else "400"
    family = _MONO_STACK if mono else _UI_STACK
    lbl.setStyleSheet(
        f"color:{color}; font-size:{size}px; font-weight:{weight};"
        f" font-family:{family}; background:transparent; border:none;"
    )
    lbl.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    return lbl


# ═══════════════════════════════════════════════════════════════════════════
# _WeightsTable — tabella pesi target vs attuali + deviazione
# ═══════════════════════════════════════════════════════════════════════════

class _WeightsTable(QFrame):
    """
    Tabella 8 ETF: SYMBOL | TARGET % | ATTUALE % | DEVIAZIONE (BiDirectionalBar).

    La deviazione è (attuale − target): barra a destra = sovrappesato (bull),
    a sinistra = sottopesato (bear), split dal centro come BiDirectionalBar.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WeightsTable")
        self.setStyleSheet(
            f"background:{_BG_SURFACE}; border:1px solid {_BORDER};"
            "border-radius:4px;"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(6)

        # Header colonne
        header = QHBoxLayout()
        header.setContentsMargins(4, 0, 4, 0)
        header.setSpacing(8)
        for text, stretch in (
            (tr("allocation.col_symbol"), 1),
            (tr("allocation.col_target"), 1),
            (tr("allocation.col_current"), 1),
            (tr("allocation.col_deviation"), 2),
        ):
            lbl = _label(text, size=10, color=_MUTED, bold=True)
            header.addWidget(lbl, stretch)
        outer.addLayout(header)

        # Righe: una per ETF
        self._rows: dict[str, dict] = {}
        for sym in _ALLOCATION_ETFS:
            row = QHBoxLayout()
            row.setContentsMargins(4, 0, 4, 0)
            row.setSpacing(8)

            sym_lbl = _label(sym, size=12, color=_TEXT, bold=True, mono=True)
            tgt_lbl = _label("—", size=12, color=_MUTED, mono=True)
            cur_lbl = _label("—", size=12, color=_MUTED, mono=True)

            bar = BiDirectionalBar()
            bar.set_labels("", "")
            bar.setMinimumHeight(18)
            bar.setToolTip(tr("allocation.deviation_tooltip"))

            row.addWidget(sym_lbl, 1)
            row.addWidget(tgt_lbl, 1)
            row.addWidget(cur_lbl, 1)
            row.addWidget(bar, 2)
            outer.addLayout(row)

            self._rows[sym] = {
                "target": tgt_lbl,
                "current": cur_lbl,
                "bar": bar,
            }

        outer.addStretch(1)

    # ── API pubblica ──────────────────────────────────────────────────────────

    def set_weights(self, weights: dict[str, dict[str, float]]) -> None:
        """
        Aggiorna la tabella.

        Args:
            weights: {symbol: {"target": 0..1, "current": 0..1}}
                     Simboli assenti restano "—".
        """
        for sym, widgets in self._rows.items():
            data = weights.get(sym)
            if not data:
                widgets["target"].setText("—")
                widgets["current"].setText("—")
                widgets["target"].setStyleSheet(
                    f"color:{_MUTED}; font-size:12px; font-family:{_MONO_STACK};"
                    "background:transparent; border:none;"
                )
                widgets["current"].setStyleSheet(
                    f"color:{_MUTED}; font-size:12px; font-family:{_MONO_STACK};"
                    "background:transparent; border:none;"
                )
                widgets["bar"].set_split(0.0, 0.0)
                continue

            target = float(data.get("target", 0.0))
            current = float(data.get("current", 0.0))
            dev = current - target  # >0 sovrappesato, <0 sottopesato

            widgets["target"].setText(f"{target * 100:5.1f}%")
            widgets["current"].setText(f"{current * 100:5.1f}%")

            color = _BULL if dev >= 0 else _BEAR
            for key in ("target", "current"):
                widgets[key].setStyleSheet(
                    f"color:{color if key == 'current' else _MUTED};"
                    f" font-size:12px; font-family:{_MONO_STACK};"
                    "background:transparent; border:none;"
                )

            # BiDirectionalBar: split dal centro — destra = sovrappesato
            half = 0.5
            if dev >= 0:
                bull = min(1.0, half + dev * 2.5)   # scala: 20% dev = full
                bear = half
            else:
                bull = half
                bear = max(0.0, half - abs(dev) * 2.5)
            widgets["bar"].set_split(bull, bear)


# ═══════════════════════════════════════════════════════════════════════════
# AllocationWorkspace
# ═══════════════════════════════════════════════════════════════════════════

class AllocationWorkspace(QWidget):
    """
    Workspace "Allocazione" — pesi target ERC, vol target, circuit breaker.

    Uso in MainWindow:
        ws = AllocationWorkspace()
        stack.addWidget(ws)   # indice 6 → Ctrl+7
    """

    # Richiesta toggle motore allocazione (il chiamante la instrada all'adapter)
    allocation_toggle_requested = pyqtSignal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AllocationWorkspace")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet(f"background:{_BG_BASE};")

        self._engine_active = False

        self._setup_ui()
        self._connect_state()

        # Empty-state neutro iniziale (motore non in esecuzione)
        self.set_engine_active(False)
        # Engine-gated: il toggle è attivo solo col motore principale in esecuzione
        self._toggle_btn.setEnabled(AppState.instance().engine_running)

    # ── Build UI ──────────────────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        # ── Header: titolo + sottotitolo + toggle ─────────────────────────
        header = QHBoxLayout()
        header.setSpacing(8)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_col.addWidget(_label(tr("workspace.allocation"), size=18, bold=True))
        title_col.addWidget(_label(tr("workspace.subtitle.allocation"), size=12, color=_MUTED))
        header.addLayout(title_col)
        header.addStretch(1)

        self._toggle_btn = QPushButton(tr("allocation.btn_enable"))
        self._toggle_btn.setStyleSheet(
            "QPushButton { background:#21262d; color:#e6edf3;"
            " border:1px solid #30363d; border-radius:4px;"
            " padding:6px 14px; font-size:11px; }"
            "QPushButton:hover { background:#30363d; }"
            "QPushButton:disabled { color:#a8b1bb; background:#161b22; }"
            f"QPushButton:checked {{ background:{_ACCENT}; color:#0d1117;"
            " border:1px solid #a371f7; }"
        )
        self._toggle_btn.setCheckable(True)
        self._toggle_btn.setToolTip(tr("allocation.btn_tooltip"))
        self._toggle_btn.clicked.connect(self._on_toggle_clicked)
        header.addWidget(self._toggle_btn)
        root.addLayout(header)

        sep = QWidget()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background:{_BORDER_DIM};")
        root.addWidget(sep)

        # ── Status strip: circuit breaker + drawdown + HWM + vol ──────────
        strip = QHBoxLayout()
        strip.setSpacing(16)

        # Circuit breaker: StatusDot + ConfidenceBar esposizione vs floor 30%
        cb_frame = QFrame()
        cb_frame.setStyleSheet(
            f"background:{_BG_SURFACE}; border:1px solid {_BORDER};"
            "border-radius:4px; padding:4px;"
        )
        cb_lay = QVBoxLayout(cb_frame)
        cb_lay.setContentsMargins(10, 6, 10, 8)
        cb_lay.setSpacing(4)

        cb_header = QHBoxLayout()
        cb_header.setSpacing(4)
        cb_header.addWidget(_label(tr("allocation.circuit_breaker"), size=10, color=_MUTED, bold=True))
        cb_header.addWidget(HelpIcon(tr("allocation.cb_help_title"), tr("allocation.cb_help_body")))
        cb_header.addStretch(1)
        cb_lay.addLayout(cb_header)

        self._cb_dot = StatusDot()
        self._cb_dot.set_state("idle")
        self._cb_dot.set_label(tr("allocation.cb_idle"))
        cb_lay.addWidget(self._cb_dot)

        self._cb_bar = ConfidenceBar()
        self._cb_bar.set_threshold(_CB_FLOOR)
        self._cb_bar.set_value(0.0)
        cb_lay.addWidget(self._cb_bar)
        strip.addWidget(cb_frame, stretch=2)

        # KPI drawdown
        self._dd_badge = KPIBadge(tr("allocation.kpi_drawdown"), value_color=_BEAR)
        self._dd_badge.set_value("—")
        strip.addWidget(self._dd_badge, stretch=1)

        # KPI HWM
        self._hwm_badge = KPIBadge(tr("allocation.kpi_hwm"), value_color=_TEXT)
        self._hwm_badge.set_value("—")
        strip.addWidget(self._hwm_badge, stretch=1)

        # Gauge vol realizzata vs target 12%
        self._vol_gauge = Gauge(
            label=tr("allocation.gauge_vol"),
            width=220,
            height=26,
            zones=[
                (0.0, 0.30, _INFO_LIGHT),                       # <12%: sotto target
                (0.30, 0.45, _BULL),                            # ~12%: a target
                (0.45, 1.00, _WARN),                            # >18%: sopra target
            ],
        )
        self._vol_gauge.set_value(0.0)
        vol_frame = QFrame()
        vol_frame.setStyleSheet(
            f"background:{_BG_SURFACE}; border:1px solid {_BORDER};"
            "border-radius:4px; padding:4px;"
        )
        vol_lay = QVBoxLayout(vol_frame)
        vol_lay.setContentsMargins(10, 6, 10, 8)
        vol_lay.setSpacing(4)
        vol_header = QHBoxLayout()
        vol_header.setSpacing(4)
        vol_header.addWidget(_label(tr("allocation.gauge_vol"), size=10, color=_MUTED, bold=True))
        vol_header.addWidget(HelpIcon(tr("allocation.vol_help_title"), tr("allocation.vol_help_body")))
        vol_header.addStretch(1)
        vol_lay.addLayout(vol_header)
        vol_lay.addWidget(self._vol_gauge, 0, Qt.AlignmentFlag.AlignCenter)
        strip.addWidget(vol_frame, stretch=2)

        root.addLayout(strip)

        # ── Tabella pesi ──────────────────────────────────────────────────
        self._weights_table = _WeightsTable()
        root.addWidget(self._weights_table, stretch=1)

        # ── Empty-state neutro (motore fermo) ─────────────────────────────
        self._empty_label = QLabel(tr("allocation.empty_state"))
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setStyleSheet(
            f"color:{_MUTED}; font-size:14px; font-family:{_UI_STACK};"
            "background:transparent;"
        )
        root.addWidget(self._empty_label, stretch=1)

    # ── Bridge AppState ───────────────────────────────────────────────────────

    def _connect_state(self) -> None:
        state = AppState.instance()
        state.allocation_weights_changed.connect(self.set_weights)
        state.allocation_status_changed.connect(self.set_status)
        state.engine_running_changed.connect(self._on_engine_running_changed)
        state.allocation_engine_active_changed.connect(self.set_engine_active)

    def _on_engine_running_changed(self, running: bool) -> None:
        """Engine-gated: il toggle è attivo solo col motore principale in esecuzione."""
        self._toggle_btn.setEnabled(running)
        if not running:
            # Motore principale fermo → allocazione spenta, empty-state
            self.set_engine_active(False)

    # ── Toggle motore allocazione ─────────────────────────────────────────────

    def _on_toggle_clicked(self) -> None:
        checked = self._toggle_btn.isChecked()
        self._toggle_btn.setText(
            tr("allocation.btn_disable") if checked else tr("allocation.btn_enable")
        )
        self.allocation_toggle_requested.emit(checked)

    def set_engine_active(self, active: bool) -> None:
        """Stato effettivo del motore di allocazione (riflesso anche se impostato fuori)."""
        self._engine_active = bool(active)
        self._toggle_btn.blockSignals(True)
        self._toggle_btn.setChecked(self._engine_active)
        self._toggle_btn.setText(
            tr("allocation.btn_disable") if self._engine_active else tr("allocation.btn_enable")
        )
        self._toggle_btn.blockSignals(False)
        self._empty_label.setVisible(not self._engine_active)
        if not self._engine_active:
            self._reset_idle()

    def _reset_idle(self) -> None:
        """Riporta tutti i widget a valori neutri (empty-state come ChartPanel)."""
        self._weights_table.set_weights({})
        self._cb_dot.set_state("idle")
        self._cb_dot.set_label(tr("allocation.cb_idle"))
        self._cb_bar.set_value(0.0)
        self._dd_badge.set_value("—")
        self._hwm_badge.set_value("—")
        self._vol_gauge.set_value(0.0)

    # ── API pubblica (chiamate dai segnali AppState) ──────────────────────────

    def set_weights(self, weights: dict) -> None:
        """
        Riceve {symbol: {"target": float, "current": float}}.
        Ignorato se il motore allocazione è spento (empty-state resta neutro).
        """
        if not self._engine_active or not weights:
            return
        self._weights_table.set_weights(weights)

    def set_status(self, status: dict) -> None:
        """
        Riceve lo stato del motore di allocazione:
            vol_realized: float   (0..1, annualizzata)
            exposure: float       (0..1, esposizione corrente)
            drawdown: float       (0..1)
            hwm: float            (high water mark, in valuta)
            breaker_tripped: bool
        Ignorato se il motore allocazione è spento.
        """
        if not self._engine_active or not status:
            return

        vol = float(status.get("vol_realized", 0.0))
        self._vol_gauge.set_value(min(1.0, max(0.0, vol / _VOL_GAUGE_MAX)))

        exposure = float(status.get("exposure", 0.0))
        tripped = bool(status.get("breaker_tripped", False))
        self._cb_bar.set_value(min(1.0, max(0.0, exposure)))
        if tripped:
            self._cb_dot.set_state("error")
            self._cb_dot.set_label(tr("allocation.cb_tripped"))
        elif exposure <= _CB_FLOOR:
            self._cb_dot.set_state("loading")
            self._cb_dot.set_label(tr("allocation.cb_scaling"))
        else:
            self._cb_dot.set_state("active")
            self._cb_dot.set_label(tr("allocation.cb_ok"))

        dd = float(status.get("drawdown", 0.0))
        self._dd_badge.set_value(f"{dd * 100:.1f}%")
        self._dd_badge.set_value_color(_BEAR if dd > 0.15 else _WARN if dd > 0.05 else _TEXT)

        hwm = status.get("hwm")
        if hwm is not None:
            self._hwm_badge.set_value(f"{float(hwm):,.0f}")
