/*
 * TradingIA — Web Frontend (SPA)
 *
 * Single-page app dark Bloomberg-style. Nessuna dipendenza esterna:
 * fetch() è usato SOLO verso API same-origin `/api/*`.
 *
 * Contratto API (tollerante a campi mancanti):
 *   GET    /api/health
 *   GET    /api/status
 *   GET    /api/instruments
 *   GET    /api/quotes
 *   GET    /api/ohlcv?symbol&timeframe&limit
 *   GET    /api/analysis?symbol&timeframe
 *   GET    /api/patterns?symbol&timeframe
 *   GET    /api/positions
 *   GET    /api/events?limit
 *   POST   /api/backtest  {symbol,strategy,timeframe,capital,days}
 *   POST   /api/orders    {symbol,direction,quantity,stop_loss,take_profit}
 *   DELETE /api/positions/{symbol}
 *   POST   /api/engine/start
 *   POST   /api/engine/stop
 *   GET    /api/settings
 *   GET    /api/allocation
 *
 * Regola: nessun dato inventato. Campi assenti → "—" / "Nessun dato".
 */
(function () {
  'use strict';

  /* ══════════════════════════════════════════════════════════════
     COSTANTI
  ═══════════════════════════════════════════════════════════════ */
  var POLL_STATUS_MS = 5000;
  var POLL_QUOTES_MS = 15000;
  var OHLCV_LIMIT = 300;
  var EVENTS_LIMIT = 120;

  var WORKSPACES = [
    { id: 'dashboard',     label: 'Cruscotto',      title: 'Cruscotto' },
    { id: 'operativo',     label: 'Operativo',      title: 'Operativo' },
    { id: 'osservatorio',  label: 'Osservatorio AI', title: 'Osservatorio AI' },
    { id: 'backtest',      label: 'Backtest',       title: 'Backtest' },
    { id: 'pattern',       label: 'Pattern',        title: 'Pattern' },
    { id: 'impostazioni',  label: 'Impostazioni',   title: 'Impostazioni' },
    { id: 'allocazione',   label: 'Allocazione',    title: 'Allocazione' }
  ];

  var TF_LIST = ['1m', '5m', '15m', '1h', '4h', '1d', '1w'];

  var COLORS = {
    bull: '#3fb950',
    bear: '#f85149',
    warn: '#d29922',
    info: '#58a6ff',
    accent: '#a371f7',
    text: '#e6edf3',
    muted: '#a8b1bb',
    dim: '#6e7681',
    grid: '#21262d',
    border: '#30363d',
    bg: '#0d1117',
    surface: '#161b22'
  };

  var REGIME_LABEL = {
    trending: 'IN TREND',
    choppy: 'LATERALE',
    cycling: 'CICLICO',
    unknown: 'SCONOSCIUTO'
  };

  var REGIME_COLOR = {
    trending: COLORS.bull,
    choppy: COLORS.muted,
    cycling: COLORS.warn,
    unknown: COLORS.dim
  };

  /* ══════════════════════════════════════════════════════════════
     UTILITY
  ═══════════════════════════════════════════════════════════════ */

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  /** Ritorna il primo valore non-null/undefined tra le chiavi indicate. */
  function pick(obj, keys, fallback) {
    if (!obj || typeof obj !== 'object') return fallback;
    for (var i = 0; i < keys.length; i++) {
      var v = obj[keys[i]];
      if (v !== undefined && v !== null && v !== '') return v;
    }
    return fallback;
  }

  /** Coerces a numero finito, altrimenti null. */
  function num(v) {
    if (v === null || v === undefined || v === '') return null;
    if (typeof v === 'number') return isFinite(v) ? v : null;
    if (typeof v === 'boolean') return null;
    var n = parseFloat(String(v).replace(/[^0-9eE+\-.,]/g, '').replace(',', '.'));
    return isFinite(n) ? n : null;
  }

  /** Estrae un array da payload tolleranti: array diretto, {items|data|rows|...}. */
  function asArray(payload, keys) {
    if (Array.isArray(payload)) return payload;
    if (!payload || typeof payload !== 'object') return [];
    var ks = keys || ['items', 'data', 'rows', 'results', 'list', 'values', 'records'];
    for (var i = 0; i < ks.length; i++) {
      var v = payload[ks[i]];
      if (Array.isArray(v)) return v;
    }
    // Envelope {data:{...}} / {result:{...}}: si cerca dentro l'oggetto interno.
    var inner = unwrap(payload);
    if (inner && inner !== payload) {
      var nested = asArray(inner, ks);
      if (nested.length) return nested;
    }
    // Ultimo fallback: prima proprietà array (es. {EURUSD=X: {...}} non è array → no)
    for (var key in payload) {
      if (Object.prototype.hasOwnProperty.call(payload, key) && Array.isArray(payload[key])) {
        return payload[key];
      }
    }
    return [];
  }

  /** Chiave simbolo tollerante: symbol | ticker | code | id. */
  function pickSymbol(obj, fallback) {
    var v = pick(obj, ['symbol', 'ticker', 'code', 'id'], null);
    return v === null ? (fallback === undefined ? '—' : fallback) : String(v);
  }

  /** Srotola eventuali envelope {data: {...}} per raggiungere l'oggetto utile. */
  function unwrap(payload) {
    if (!payload || typeof payload !== 'object') return payload;
    if (payload.data && typeof payload.data === 'object' && !Array.isArray(payload.data)) {
      return payload.data;
    }
    if (payload.result && typeof payload.result === 'object' && !Array.isArray(payload.result)) {
      return payload.result;
    }
    return payload;
  }

  function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }

  function debounce(fn, wait) {
    var t = null;
    return function () {
      var args = arguments, self = this;
      if (t) clearTimeout(t);
      t = setTimeout(function () { t = null; fn.apply(self, args); }, wait);
    };
  }

  /* ── Formattazione ─────────────────────────────────────────────── */

  function fmtNum(v, decimals) {
    var n = num(v);
    if (n === null) return '—';
    var d = decimals === undefined ? 2 : decimals;
    return n.toLocaleString('it-IT', { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function fmtMoney(v, decimals) {
    var n = num(v);
    if (n === null) return '—';
    return '€ ' + fmtNum(n, decimals === undefined ? 2 : decimals);
  }

  function fmtSignedMoney(v, decimals) {
    var n = num(v);
    if (n === null) return '—';
    return (n >= 0 ? '+' : '−') + '€ ' + fmtNum(Math.abs(n), decimals === undefined ? 2 : decimals);
  }

  function fmtPct(v, decimals) {
    var n = num(v);
    if (n === null) return '—';
    return (n >= 0 ? '+' : '−') + fmtNum(Math.abs(n), decimals === undefined ? 2 : decimals) + '%';
  }

  function fmtPctPlain(v, decimals) {
    var n = num(v);
    if (n === null) return '—';
    return fmtNum(n, decimals === undefined ? 2 : decimals) + '%';
  }

  /** Prezzo con precisione adattiva (FX 5 decimali, crypto/azioni 2). */
  function fmtPrice(v) {
    var n = num(v);
    if (n === null) return '—';
    var abs = Math.abs(n);
    var d = abs >= 1000 ? 2 : (abs >= 10 ? 3 : (abs >= 1 ? 4 : 5));
    return n.toLocaleString('it-IT', { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function fmtVolume(v) {
    var n = num(v);
    if (n === null) return '—';
    if (n >= 1e9) return fmtNum(n / 1e9, 1) + 'B';
    if (n >= 1e6) return fmtNum(n / 1e6, 1) + 'M';
    if (n >= 1e3) return fmtNum(n / 1e3, 1) + 'K';
    return fmtNum(n, 0);
  }

  function fmtTime(value) {
    if (value === null || value === undefined || value === '') return '—';
    var d = value instanceof Date ? value : new Date(value);
    if (isNaN(d.getTime())) return String(value);
    return d.toISOString().slice(11, 19);
  }

  function fmtDateTime(value) {
    if (value === null || value === undefined || value === '') return '—';
    var d = value instanceof Date ? value : new Date(value);
    if (isNaN(d.getTime())) return String(value);
    return d.toISOString().slice(0, 19).replace('T', ' ');
  }

  function fmtDate(value) {
    if (value === null || value === undefined || value === '') return '—';
    var d = value instanceof Date ? value : new Date(value);
    if (isNaN(d.getTime())) return String(value);
    return d.toISOString().slice(0, 10);
  }

  function signClass(v) {
    var n = num(v);
    if (n === null) return 'val-muted';
    if (n > 0) return 'val-bull';
    if (n < 0) return 'val-bear';
    return 'val-muted';
  }

  /* ══════════════════════════════════════════════════════════════
     API CLIENT
  ═══════════════════════════════════════════════════════════════ */

  var Api = {
    timeoutMs: 12000,
    backtestTimeoutMs: 300000,

    /* Le anteprime Top sono servite sotto /preview/<id>/. Manteniamo quel
       prefisso nelle chiamate API, altrimenti /api/... punterebbe alla root
       esterna al proxy e la SPA resterebbe offline. */
    basePath: (function () {
      var match = window.location.pathname.match(/^\/preview\/[^/]+(?=\/|$)/);
      return match ? match[0] : '';
    })(),

    request: function (method, path, body, timeoutMs) {
      var limit = timeoutMs || Api.timeoutMs;
      var ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
      var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, limit) : null;
      var opts = {
        method: method,
        headers: { 'Accept': 'application/json' },
        credentials: 'same-origin',
        cache: 'no-store'
      };
      if (ctrl) opts.signal = ctrl.signal;
      if (body !== undefined && body !== null) {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(body);
      }
      var requestPath = path;
      if (Api.basePath && path.charAt(0) === '/') {
        requestPath = Api.basePath + path;
      }
      return fetch(requestPath, opts).then(function (res) {
        if (timer) clearTimeout(timer);
        var ct = res.headers && res.headers.get ? res.headers.get('content-type') || '' : '';
        var parse = res.status === 204 ? Promise.resolve(null) :
          (ct.indexOf('json') >= 0 ? res.json().catch(function () { return null; }) : res.text().then(function (t) {
            try { return JSON.parse(t); } catch (e) { return null; }
          }));
        return parse.then(function (data) {
          if (!res.ok) {
            var msg = null;
            if (data && typeof data === 'object') {
              msg = pick(data, ['error', 'message', 'detail', 'msg']);
            }
            var err = new Error(msg || ('HTTP ' + res.status));
            err.status = res.status;
            err.payload = data;
            throw err;
          }
          return data;
        });
      }, function (networkErr) {
        if (timer) clearTimeout(timer);
        var err = new Error(networkErr && networkErr.name === 'AbortError'
          ? 'Richiesta scaduta' : 'Backend non raggiungibile');
        err.offline = true;
        throw err;
      });
    },

    get: function (path) { return Api.request('GET', path, null); },
    post: function (path, body, timeoutMs) { return Api.request('POST', path, body || {}, timeoutMs); },
    del: function (path) { return Api.request('DELETE', path, null); }
  };

  /* ══════════════════════════════════════════════════════════════
     STATE
  ═══════════════════════════════════════════════════════════════ */

  var State = {
    workspace: 'dashboard',
    symbol: null,
    timeframe: '1h',
    instruments: [],
    quotes: [],
    positions: [],
    events: [],
    patterns: [],
    analysis: null,
    status: null,
    health: null,
    settings: null,
    allocation: null,
    quotesBySymbol: {},
    positionsLoaded: false,
    lastUpdate: null,
    online: false,
    selectedPattern: null
  };

  /* ══════════════════════════════════════════════════════════════
     TOAST
  ═══════════════════════════════════════════════════════════════ */

  function toast(message, kind) {
    var host = $('#toast-host');
    if (!host) return;
    var t = el('div', 'toast', message);
    t.setAttribute('data-kind', kind || 'info');
    host.appendChild(t);
    setTimeout(function () {
      t.style.opacity = '0';
      t.style.transition = 'opacity 160ms ease';
      setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 200);
    }, 4200);
  }

  function setStatusError(msg) {
    var node = $('#status-error');
    if (node) node.textContent = msg || '';
  }

  /* ══════════════════════════════════════════════════════════════
     CONNESSIONE
  ═══════════════════════════════════════════════════════════════ */

  function setOnline(online) {
    State.online = !!online;
    var dot = $('#conn-dot');
    var badge = $('#conn-badge');
    var text = $('#conn-text');
    var st = $('#status-conn');
    if (dot) dot.setAttribute('data-state', online ? 'online' : 'offline');
    if (badge) badge.setAttribute('data-state', online ? 'online' : 'offline');
    if (text) text.textContent = online ? 'Connesso' : 'Offline';
    if (st) {
      st.textContent = online ? 'Connesso' : 'Disconnesso';
      st.className = 'status-item ' + (online ? 'val-bull' : 'val-bear');
    }
  }

  /* ══════════════════════════════════════════════════════════════
     TOP BAR
  ═══════════════════════════════════════════════════════════════ */

  function renderTopBar() {
    var s = State.status ? unwrap(State.status) : null;

    // Engine
    var running = s ? pick(s, ['engine_running', 'running', 'engine', 'active'], null) : null;
    if (typeof running === 'string') running = /^(running|active|true|on|1)$/i.test(running);
    var engineDot = $('#engine-dot');
    var engineState = $('#engine-state');
    if (engineDot) engineDot.setAttribute('data-state', running ? 'active' : 'idle');
    if (engineState) engineState.textContent = s ? (running ? 'ATTIVO' : 'FERMO') : '—';

    // Equity
    var equity = s ? num(pick(s, ['equity', 'capital', 'account_equity', 'balance'])) : null;
    var eqNode = $('#top-equity');
    if (eqNode) eqNode.textContent = equity === null ? '—' : fmtMoney(equity);

    // P&L
    var pnl = s ? num(pick(s, ['daily_pnl', 'pnl', 'pnl_today', 'day_pnl', 'daily_pnl_pct'])) : null;
    var pnlNode = $('#top-pnl');
    if (pnlNode) {
      pnlNode.textContent = pnl === null ? '—' : fmtSignedMoney(pnl);
      pnlNode.className = 'kpi-value mono ' + signClass(pnl);
    }

    // Positions — "0" solo se il dato è noto, altrimenti "—"
    var posCount = s ? num(pick(s, ['open_positions', 'positions_count', 'n_positions', 'positions'])) : null;
    if (posCount === null && State.positionsLoaded) posCount = State.positions.length;
    var posNode = $('#top-positions');
    if (posNode) posNode.textContent = posCount === null ? '—' : String(Math.round(posCount));

    // Mode
    var mode = s ? pick(s, ['mode', 'trading_mode', 'environment'], null) : null;
    if (typeof mode === 'string') mode = mode.toLowerCase();
    var modeNode = $('#top-mode');
    if (modeNode) {
      if (mode === 'paper' || mode === 'live') {
        modeNode.textContent = mode.toUpperCase();
        modeNode.setAttribute('data-mode', mode);
      } else {
        modeNode.textContent = '—';
        modeNode.setAttribute('data-mode', 'unknown');
      }
    }

    // Pulsante start/stop
    var btn = $('#btn-engine');
    var btnLabel = $('#btn-engine-label');
    if (btn && btnLabel) {
      if (running) {
        btn.setAttribute('data-action', 'stop');
        btn.classList.remove('btn-primary');
        btn.classList.add('btn-danger');
        btnLabel.innerHTML = '&#9646; FERMA';
        btn.setAttribute('aria-label', 'Ferma il motore di trading');
      } else {
        btn.setAttribute('data-action', 'start');
        btn.classList.remove('btn-danger');
        btn.classList.add('btn-primary');
        btnLabel.innerHTML = '&#9654; AVVIA';
        btn.setAttribute('aria-label', 'Avvia il motore di trading');
      }
    }

    // Info sistema (workspace Impostazioni)
    var infoMode = $('#info-mode');
    if (infoMode) infoMode.textContent = mode ? String(mode).toUpperCase() : '—';
    var broker = s ? pick(s, ['broker', 'broker_name', 'broker_connected']) : null;
    var infoBroker = $('#info-broker');
    if (infoBroker) {
      if (broker === null || broker === undefined) infoBroker.textContent = '—';
      else if (typeof broker === 'boolean') infoBroker.textContent = broker ? 'Connesso' : 'Disconnesso';
      else infoBroker.textContent = String(broker);
    }
  }

  function renderClock() {
    var node = $('#utc-clock');
    if (!node) return;
    var now = new Date();
    var iso = now.toISOString();
    node.setAttribute('datetime', iso);
    node.textContent = iso.slice(11, 19) + ' UTC';
  }

  /* ══════════════════════════════════════════════════════════════
     CANVAS — helper
  ═══════════════════════════════════════════════════════════════ */

  function setupCanvas(canvas) {
    if (!canvas) return null;
    var dpr = window.devicePixelRatio || 1;
    var rect = canvas.getBoundingClientRect();
    var w = Math.max(1, Math.floor(rect.width));
    var h = Math.max(1, Math.floor(rect.height));
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
    var ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return { ctx: ctx, w: w, h: h };
  }

  function niceTicks(min, max, count) {
    if (!isFinite(min) || !isFinite(max)) return [];
    if (min === max) { min -= 1; max += 1; }
    var span = max - min;
    var step = Math.pow(10, Math.floor(Math.log(span / count) / Math.LN10));
    var err = (span / count) / step;
    if (err >= 7.5) step *= 10; else if (err >= 3.5) step *= 5; else if (err >= 1.5) step *= 2;
    var start = Math.ceil(min / step) * step;
    var ticks = [];
    for (var v = start; v <= max + step * 0.001; v += step) ticks.push(v);
    return ticks;
  }

  /* ══════════════════════════════════════════════════════════════
     CANDLESTICK CHART
  ═══════════════════════════════════════════════════════════════ */

  var CandleChart = {
    canvas: null,
    wrap: null,
    tooltip: null,
    bars: [],
    hover: -1,
    _resizeTimer: null,

    init: function () {
      CandleChart.canvas = $('#candle-canvas');
      CandleChart.wrap = $('#chart-wrap');
      CandleChart.tooltip = $('#chart-tooltip');
      if (!CandleChart.canvas) return;

      CandleChart.canvas.addEventListener('mousemove', function (ev) {
        CandleChart.onMove(ev);
      });
      CandleChart.canvas.addEventListener('mouseleave', function () {
        CandleChart.hover = -1;
        if (CandleChart.tooltip) CandleChart.tooltip.hidden = true;
        CandleChart.draw();
      });

      if (typeof ResizeObserver !== 'undefined' && CandleChart.wrap) {
        var ro = new ResizeObserver(function () {
          clearTimeout(CandleChart._resizeTimer);
          CandleChart._resizeTimer = setTimeout(function () { CandleChart.draw(); }, 60);
        });
        ro.observe(CandleChart.wrap);
      } else {
        window.addEventListener('resize', debounce(function () { CandleChart.draw(); }, 80));
      }
    },

    setBars: function (bars) {
      CandleChart.bars = Array.isArray(bars) ? bars : [];
      CandleChart.hover = -1;
      CandleChart.draw();
    },

    onMove: function (ev) {
      var bars = CandleChart.bars;
      if (!bars.length || !CandleChart.canvas) return;
      var rect = CandleChart.canvas.getBoundingClientRect();
      var x = ev.clientX - rect.left;
      var geo = CandleChart.geometry(rect.width, rect.height);
      if (!geo) return;
      var idx = Math.floor((x - geo.plotX) / geo.slot);
      idx = clamp(idx, 0, bars.length - 1);
      if (idx !== CandleChart.hover) {
        CandleChart.hover = idx;
        CandleChart.draw();
      }
      if (CandleChart.tooltip) {
        var b = bars[idx];
        var lines = [
          (b.timeLabel || '—'),
          'O ' + fmtPrice(b.open) + '   H ' + fmtPrice(b.high),
          'L ' + fmtPrice(b.low) + '   C ' + fmtPrice(b.close),
          'V ' + fmtVolume(b.volume)
        ];
        CandleChart.tooltip.textContent = lines.join('\n');
        CandleChart.tooltip.hidden = false;
        var tw = CandleChart.tooltip.offsetWidth || 150;
        var th = CandleChart.tooltip.offsetHeight || 60;
        var left = clamp(geo.plotX + idx * geo.slot + 10, 4, rect.width - tw - 4);
        var top = clamp(ev.clientY - rect.top - th - 10, 4, rect.height - th - 4);
        CandleChart.tooltip.style.left = left + 'px';
        CandleChart.tooltip.style.top = top + 'px';
      }
    },

    geometry: function (w, h) {
      var bars = CandleChart.bars;
      if (!bars.length) return null;
      var padL = 8, padR = 62, padT = 8, padB = 22;
      var plotX = padL, plotY = padT;
      var plotW = Math.max(10, w - padL - padR);
      var plotH = Math.max(10, h - padT - padB);
      var lo = Infinity, hi = -Infinity;
      for (var i = 0; i < bars.length; i++) {
        var b = bars[i];
        if (b.low !== null) lo = Math.min(lo, b.low);
        if (b.high !== null) hi = Math.max(hi, b.high);
      }
      if (!isFinite(lo) || !isFinite(hi)) return null;
      var span = hi - lo;
      if (span <= 0) { span = Math.abs(hi) * 0.01 || 1; lo -= span / 2; hi += span / 2; }
      lo -= span * 0.06; hi += span * 0.06;
      var slot = plotW / bars.length;
      var bodyW = Math.max(1, Math.min(9, slot * 0.62));
      return {
        plotX: plotX, plotY: plotY, plotW: plotW, plotH: plotH,
        lo: lo, hi: hi, slot: slot, bodyW: bodyW,
        yOf: function (p) { return plotY + (hi - p) / (hi - lo) * plotH; }
      };
    },

    draw: function () {
      var canvas = CandleChart.canvas;
      if (!canvas) return;
      var s = setupCanvas(canvas);
      if (!s) return;
      var ctx = s.ctx, w = s.w, h = s.h;

      var bars = CandleChart.bars;
      if (!bars.length) {
        ctx.fillStyle = COLORS.dim;
        ctx.font = '11px "Segoe UI", system-ui, sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('Nessun dato', w / 2, h / 2);
        return;
      }

      var geo = CandleChart.geometry(w, h);
      if (!geo) return;

      // Griglia orizzontale + asse Y prezzi
      ctx.font = '9px "Consolas", ui-monospace, monospace';
      ctx.textBaseline = 'middle';
      var ticks = niceTicks(geo.lo, geo.hi, 5);
      for (var t = 0; t < ticks.length; t++) {
        var y = geo.yOf(ticks[t]);
        if (y < geo.plotY - 1 || y > geo.plotY + geo.plotH + 1) continue;
        ctx.strokeStyle = COLORS.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(geo.plotX, Math.round(y) + 0.5);
        ctx.lineTo(geo.plotX + geo.plotW, Math.round(y) + 0.5);
        ctx.stroke();
        ctx.fillStyle = COLORS.dim;
        ctx.textAlign = 'left';
        ctx.fillText(fmtPrice(ticks[t]), geo.plotX + geo.plotW + 6, y);
      }

      // Asse X — etichette temporali contestuali
      var maxLabels = Math.max(2, Math.floor(geo.plotW / 78));
      var step = Math.max(1, Math.ceil(bars.length / maxLabels));
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      for (var i = 0; i < bars.length; i += step) {
        var b = bars[i];
        if (!b.timeLabel) continue;
        var x = geo.plotX + (i + 0.5) * geo.slot;
        ctx.fillStyle = COLORS.dim;
        ctx.fillText(b.timeLabel, x, geo.plotY + geo.plotH + 5);
      }

      // Candele
      for (var k = 0; k < bars.length; k++) {
        var bar = bars[k];
        if (bar.open === null || bar.close === null) continue;
        var up = bar.close >= bar.open;
        var color = up ? COLORS.bull : COLORS.bear;
        var cx = geo.plotX + (k + 0.5) * geo.slot;
        var x0 = cx - geo.bodyW / 2;

        // Wick
        if (bar.high !== null && bar.low !== null && bar.high > bar.low) {
          ctx.strokeStyle = color;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(Math.round(cx) + 0.5, geo.yOf(bar.high));
          ctx.lineTo(Math.round(cx) + 0.5, geo.yOf(bar.low));
          ctx.stroke();
        }

        // Corpo (doji = linea 1px)
        var yo = geo.yOf(bar.open), yc = geo.yOf(bar.close);
        var top = Math.min(yo, yc);
        var height = Math.max(1, Math.abs(yc - yo));
        ctx.fillStyle = color;
        ctx.fillRect(Math.round(x0), Math.round(top), Math.max(1, Math.round(geo.bodyW)), Math.max(1, Math.round(height)));
      }

      // Crosshair + etichette
      if (CandleChart.hover >= 0 && CandleChart.hover < bars.length) {
        var hb = bars[CandleChart.hover];
        var hx = geo.plotX + (CandleChart.hover + 0.5) * geo.slot;
        ctx.strokeStyle = 'rgba(110,118,129,0.55)';
        ctx.setLineDash([3, 3]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(Math.round(hx) + 0.5, geo.plotY);
        ctx.lineTo(Math.round(hx) + 0.5, geo.plotY + geo.plotH);
        ctx.stroke();
        ctx.setLineDash([]);
        if (hb.close !== null) {
          var hy = geo.yOf(hb.close);
          ctx.fillStyle = '#010409';
          ctx.fillRect(geo.plotX + geo.plotW + 2, hy - 7, 58, 14);
          ctx.fillStyle = COLORS.text;
          ctx.textAlign = 'left';
          ctx.textBaseline = 'middle';
          ctx.fillText(fmtPrice(hb.close), geo.plotX + geo.plotW + 6, hy);
        }
      }
    }
  };

  /* ══════════════════════════════════════════════════════════════
     EQUITY CURVE
  ═══════════════════════════════════════════════════════════════ */

  var EquityChart = {
    canvas: null,
    points: [],
    _resizeTimer: null,

    init: function () {
      EquityChart.canvas = $('#equity-canvas');
      if (!EquityChart.canvas) return;
      if (typeof ResizeObserver !== 'undefined') {
        var wrap = $('#bt-chart-wrap');
        if (wrap) {
          var ro = new ResizeObserver(function () {
            clearTimeout(EquityChart._resizeTimer);
            EquityChart._resizeTimer = setTimeout(function () { EquityChart.draw(); }, 60);
          });
          ro.observe(wrap);
        }
      } else {
        window.addEventListener('resize', debounce(function () { EquityChart.draw(); }, 80));
      }
    },

    setPoints: function (points) {
      EquityChart.points = Array.isArray(points) ? points.filter(function (p) { return num(p) !== null; }).map(Number) : [];
      EquityChart.draw();
    },

    draw: function () {
      var canvas = EquityChart.canvas;
      if (!canvas) return;
      var s = setupCanvas(canvas);
      if (!s) return;
      var ctx = s.ctx, w = s.w, h = s.h;
      var pts = EquityChart.points;

      if (pts.length < 2) {
        ctx.fillStyle = COLORS.dim;
        ctx.font = '11px "Segoe UI", system-ui, sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('Nessun dato', w / 2, h / 2);
        return;
      }

      var padL = 8, padR = 62, padT = 10, padB = 20;
      var plotX = padL, plotY = padT;
      var plotW = Math.max(10, w - padL - padR);
      var plotH = Math.max(10, h - padT - padB);
      var lo = Math.min.apply(null, pts), hi = Math.max.apply(null, pts);
      if (lo === hi) { lo -= 1; hi += 1; }
      var span = hi - lo;
      lo -= span * 0.08; hi += span * 0.08;

      function xOf(i) { return plotX + (i / (pts.length - 1)) * plotW; }
      function yOf(v) { return plotY + (hi - v) / (hi - lo) * plotH; }

      // Griglia
      ctx.font = '9px "Consolas", ui-monospace, monospace';
      ctx.textBaseline = 'middle';
      var ticks = niceTicks(lo, hi, 4);
      for (var t = 0; t < ticks.length; t++) {
        var y = yOf(ticks[t]);
        ctx.strokeStyle = COLORS.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(plotX, Math.round(y) + 0.5);
        ctx.lineTo(plotX + plotW, Math.round(y) + 0.5);
        ctx.stroke();
        ctx.fillStyle = COLORS.dim;
        ctx.textAlign = 'left';
        ctx.fillText(fmtNum(ticks[t], 0), plotX + plotW + 6, y);
      }

      // Linea
      var positive = pts[pts.length - 1] >= pts[0];
      var stroke = positive ? COLORS.bull : COLORS.bear;
      ctx.strokeStyle = stroke;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      for (var i = 0; i < pts.length; i++) {
        var px = xOf(i), py = yOf(pts[i]);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      }
      ctx.stroke();

      // Area sotto la curva
      ctx.lineTo(xOf(pts.length - 1), plotY + plotH);
      ctx.lineTo(xOf(0), plotY + plotH);
      ctx.closePath();
      ctx.fillStyle = positive ? 'rgba(63,185,80,0.12)' : 'rgba(248,81,73,0.12)';
      ctx.fill();

      // Ultimo punto
      var lx = xOf(pts.length - 1), ly = yOf(pts[pts.length - 1]);
      ctx.fillStyle = stroke;
      ctx.beginPath();
      ctx.arc(lx, ly, 2.5, 0, Math.PI * 2);
      ctx.fill();
    }
  };

  /* ══════════════════════════════════════════════════════════════
     CRUSCOTTO
  ═══════════════════════════════════════════════════════════════ */

  function renderInstrumentOptions() {
    var sel = $('#symbol-select');
    var list = $('#symbol-list');
    if (!sel) return;
    var current = State.symbol;
    sel.innerHTML = '';
    if (list) list.innerHTML = '';

    var items = State.instruments.slice();
    if (!items.length && State.symbol) {
      items = [{ symbol: State.symbol, display: State.symbol }];
    }
    if (!items.length) {
      var opt = el('option', null, '—');
      opt.value = '';
      sel.appendChild(opt);
      sel.disabled = true;
      return;
    }
    sel.disabled = false;
    for (var i = 0; i < items.length; i++) {
      var sym = items[i].symbol;
      var disp = items[i].display || sym;
      var o = el('option', null, disp + '  (' + sym + ')');
      o.value = sym;
      sel.appendChild(o);
      if (list) {
        var lo = el('option', null, sym);
        lo.value = sym;
        list.appendChild(lo);
      }
    }
    if (current) sel.value = current;
    else State.symbol = sel.value || null;
  }

  function renderWatchlist() {
    var body = $('#watchlist-body');
    if (!body) return;
    var filter = ($('#watchlist-filter') || {}).value || '';
    var filterUp = filter.trim().toUpperCase();

    var rows = State.quotes.slice();
    if (filterUp) {
      rows = rows.filter(function (q) {
        return String(q.symbol || '').toUpperCase().indexOf(filterUp) >= 0 ||
               String(q.display || '').toUpperCase().indexOf(filterUp) >= 0;
      });
    }
    body.innerHTML = '';
    if (!rows.length) {
      var tr = el('tr', 'row-empty');
      var td = el('td', null, State.quotes.length ? 'Nessun dato' : 'Nessun dato');
      td.colSpan = 4;
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    for (var i = 0; i < rows.length; i++) {
      var q = rows[i];
      var tr2 = el('tr', 'row-clickable' + (q.symbol === State.symbol ? ' is-selected' : ''));
      tr2.setAttribute('data-symbol', q.symbol);
      tr2.setAttribute('tabindex', '0');
      tr2.setAttribute('role', 'button');
      tr2.setAttribute('aria-label', 'Seleziona ' + q.symbol);

      var tdSym = el('td', null, q.display || q.symbol);
      tdSym.title = q.symbol;
      tr2.appendChild(tdSym);

      var tdPrice = el('td', 'ta-r num', fmtPrice(q.price));
      tr2.appendChild(tdPrice);

      var chg = q.changePct;
      var tdChg = el('td', 'ta-r num ' + signClass(chg), chg === null ? '—' : fmtPct(chg));
      tr2.appendChild(tdChg);

      var tdVol = el('td', 'ta-r num val-muted', fmtVolume(q.volume));
      tr2.appendChild(tdVol);

      body.appendChild(tr2);
    }
  }

  function renderChartInfo() {
    var q = State.quotesBySymbol[State.symbol] || null;
    var priceNode = $('#chart-price');
    var changeNode = $('#chart-change');
    var tfNode = $('#chart-tf');
    if (priceNode) priceNode.textContent = q ? fmtPrice(q.price) : '—';
    if (changeNode) {
      var chg = q ? q.changePct : null;
      changeNode.textContent = chg === null ? '—' : fmtPct(chg);
      changeNode.className = 'chart-change mono ' + signClass(chg);
    }
    if (tfNode) tfNode.textContent = State.symbol ? (State.symbol + ' · ' + State.timeframe) : '—';
  }

  function renderAnalysis() {
    var a = State.analysis ? unwrap(State.analysis) : null;

    var regimeNode = $('#an-regime');
    if (regimeNode) {
      var regime = a ? pick(a, ['regime', 'market_regime'], null) : null;
      var label = regime ? (REGIME_LABEL[String(regime).toLowerCase()] || String(regime).toUpperCase()) : '—';
      regimeNode.textContent = label;
      regimeNode.style.color = regime ? (REGIME_COLOR[String(regime).toLowerCase()] || COLORS.text) : COLORS.dim;
    }

    var hurstNode = $('#an-hurst');
    if (hurstNode) {
      var hurst = a ? num(pick(a, ['hurst', 'hurst_exponent'])) : null;
      hurstNode.textContent = hurst === null ? '—' : fmtNum(hurst, 3);
      hurstNode.style.color = hurst === null ? COLORS.dim :
        (hurst > 0.55 ? COLORS.bull : (hurst < 0.45 ? COLORS.warn : COLORS.muted));
    }

    var cycleNode = $('#an-cycle');
    if (cycleNode) {
      var cyc = a ? num(pick(a, ['dominant_period', 'cycle', 'dominant_cycle', 'cycle_period'])) : null;
      cycleNode.textContent = cyc === null ? '—' : (cyc + ' barre');
    }

    var atrNode = $('#an-atr');
    if (atrNode) {
      var atr = a ? num(pick(a, ['atr', 'atr_14', 'atr14'])) : null;
      atrNode.textContent = atr === null ? '—' : fmtPrice(atr);
    }

    var rsiNode = $('#an-rsi');
    if (rsiNode) {
      var rsi = a ? num(pick(a, ['rsi', 'rsi_14', 'rsi14'])) : null;
      rsiNode.textContent = rsi === null ? '—' : fmtNum(rsi, 1);
      rsiNode.style.color = rsi === null ? COLORS.dim :
        (rsi >= 70 ? COLORS.bear : (rsi <= 30 ? COLORS.bull : COLORS.text));
    }

    var macdNode = $('#an-macd');
    if (macdNode) {
      var macd = a ? num(pick(a, ['macd', 'macd_line', 'macd_hist', 'macd_histogram'])) : null;
      macdNode.textContent = macd === null ? '—' : fmtNum(macd, 4);
      macdNode.style.color = macd === null ? COLORS.dim : (macd >= 0 ? COLORS.bull : COLORS.bear);
    }

    // Fundamentals
    var fund = a ? (pick(a, ['fundamentals', 'fundamental', 'fundamental_data'], null) || a) : null;
    setFund('fund-pe', fund ? num(pick(fund, ['pe_ratio', 'pe', 'trailing_pe'])) : null, 2);
    setFund('fund-mktcap', fund ? num(pick(fund, ['market_cap', 'mkt_cap', 'marketcap'])) : null, 0, true);
    setFund('fund-div', fund ? num(pick(fund, ['dividend_yield', 'dividend'])) : null, 2, true);
    setFund('fund-beta', fund ? num(pick(fund, ['beta'])) : null, 2);
    setFund('fund-score', fund ? num(pick(fund, ['fundamental_score', 'score'])) : null, 2);
  }

  function setFund(id, value, decimals, compact) {
    var node = $('#' + id);
    if (!node) return;
    if (value === null || value === undefined) { node.textContent = '—'; return; }
    if (compact && Math.abs(value) >= 1e9) node.textContent = fmtNum(value / 1e9, 2) + 'B';
    else if (compact && Math.abs(value) >= 1e6) node.textContent = fmtNum(value / 1e6, 2) + 'M';
    else node.textContent = fmtNum(value, decimals === undefined ? 2 : decimals);
  }

  function showChartOverlay(text) {
    var ov = $('#chart-overlay');
    var tx = $('#chart-overlay-text');
    if (tx) tx.textContent = text;
    if (ov) ov.hidden = false;
  }

  function hideChartOverlay() {
    var ov = $('#chart-overlay');
    if (ov) ov.hidden = true;
  }

  function normalizeBars(payload) {
    var raw = asArray(payload, ['bars', 'candles', 'ohlcv', 'data', 'items', 'rows']);
    var out = [];
    for (var i = 0; i < raw.length; i++) {
      var r = raw[i];
      if (!r || typeof r !== 'object') continue;
      var o = num(pick(r, ['open', 'o']));
      var h = num(pick(r, ['high', 'h']));
      var l = num(pick(r, ['low', 'l']));
      var c = num(pick(r, ['close', 'c', 'price']));
      if (o === null && c === null) continue;
      if (o === null) o = c;
      if (c === null) c = o;
      if (h === null) h = Math.max(o, c);
      if (l === null) l = Math.min(o, c);
      var ts = pick(r, ['time', 'timestamp', 'ts', 'date', 'datetime', 't'], null);
      var d = null;
      if (ts !== null) {
        d = (typeof ts === 'number') ? new Date(ts < 1e12 ? ts * 1000 : ts) : new Date(ts);
        if (isNaN(d.getTime())) d = null;
      }
      out.push({
        open: o, high: h, low: l, close: c,
        volume: num(pick(r, ['volume', 'v', 'vol'])),
        time: d,
        timeLabel: d ? formatAxisTime(d, State.timeframe) : '—'
      });
    }
    return out;
  }

  function formatAxisTime(d, tf) {
    var iso = d.toISOString();
    if (tf === '1d' || tf === '1w') return iso.slice(0, 10);
    if (tf === '1m' || tf === '5m' || tf === '15m' || tf === '1h' || tf === '4h') {
      return iso.slice(5, 10) + ' ' + iso.slice(11, 16);
    }
    return iso.slice(0, 10);
  }

  function loadChart() {
    if (!State.symbol) {
      CandleChart.setBars([]);
      hideChartOverlay();
      return Promise.resolve();
    }
    showChartOverlay('Caricamento dati…');
    var url = '/api/ohlcv?symbol=' + encodeURIComponent(State.symbol) +
              '&timeframe=' + encodeURIComponent(State.timeframe) +
              '&limit=' + OHLCV_LIMIT;
    return Api.get(url).then(function (payload) {
      var bars = normalizeBars(payload);
      CandleChart.setBars(bars);
      if (!bars.length) {
        showChartOverlay('Nessun dato');
      } else {
        hideChartOverlay();
      }
    }).catch(function (err) {
      CandleChart.setBars([]);
      showChartOverlay(err && err.offline ? 'Backend non raggiungibile' : ('Errore: ' + (err.message || '—')));
    });
  }

  function loadAnalysis() {
    if (!State.symbol) {
      State.analysis = null;
      renderAnalysis();
      return Promise.resolve();
    }
    var url = '/api/analysis?symbol=' + encodeURIComponent(State.symbol) +
              '&timeframe=' + encodeURIComponent(State.timeframe);
    return Api.get(url).then(function (payload) {
      State.analysis = payload;
      renderAnalysis();
    }).catch(function () {
      State.analysis = null;
      renderAnalysis();
    });
  }

  /* ══════════════════════════════════════════════════════════════
     OPERATIVO
  ═══════════════════════════════════════════════════════════════ */

  var OrderState = { direction: 'BUY' };

  function renderPositions() {
    var body = $('#positions-body');
    if (!body) return;
    body.innerHTML = '';

    if (!State.positions.length) {
      var tr = el('tr', 'row-empty');
      var td = el('td', null, 'Nessuna posizione aperta');
      td.colSpan = 10;
      tr.appendChild(td);
      body.appendChild(tr);
      $('#positions-total-pnl').textContent = '—';
      $('#positions-total-pnl').className = 'total-pnl mono';
      return;
    }

    var total = 0;
    var hasTotal = false;
    for (var i = 0; i < State.positions.length; i++) {
      var p = State.positions[i];
      var pnl = num(pick(p, ['pnl', 'unrealized_pnl', 'profit', 'pl']));
      if (pnl !== null) { total += pnl; hasTotal = true; }
      var dir = String(pick(p, ['direction', 'side', 'dir'], '')).toUpperCase();
      var sym = pickSymbol(p, '—');
      var tr2 = el('tr');

      tr2.appendChild(el('td', null, pick(p, ['display', 'name'], sym) || sym));
      var tdDir = el('td');
      var tag = el('span', 'tag ' + (dir === 'BUY' || dir === 'LONG' ? 'tag-long' :
        (dir === 'SELL' || dir === 'SHORT' ? 'tag-short' : 'tag-neutral')), dir || '—');
      tdDir.appendChild(tag);
      tr2.appendChild(tdDir);

      tr2.appendChild(el('td', 'ta-r num', fmtNum(pick(p, ['quantity', 'qty', 'size']), 0)));
      tr2.appendChild(el('td', 'ta-r num', fmtPrice(pick(p, ['entry_price', 'entry', 'open_price']))));
      tr2.appendChild(el('td', 'ta-r num', fmtPrice(pick(p, ['current_price', 'price', 'last_price']))));
      tr2.appendChild(el('td', 'ta-r num ' + signClass(pnl), pnl === null ? '—' : fmtSignedMoney(pnl)));
      var pnlPct = num(pick(p, ['pnl_pct', 'pnl_percent', 'return_pct']));
      tr2.appendChild(el('td', 'ta-r num ' + signClass(pnlPct), pnlPct === null ? '—' : fmtPct(pnlPct)));
      tr2.appendChild(el('td', 'ta-r num val-muted', fmtPrice(pick(p, ['stop_loss', 'sl']))));
      tr2.appendChild(el('td', 'ta-r num val-muted', fmtPrice(pick(p, ['take_profit', 'tp']))));

      var tdAct = el('td');
      var btn = el('button', 'btn btn-ghost btn-xs', 'Chiudi');
      btn.type = 'button';
      btn.setAttribute('data-close-symbol', sym);
      btn.setAttribute('aria-label', 'Chiudi posizione ' + sym);
      tdAct.appendChild(btn);
      tr2.appendChild(tdAct);

      body.appendChild(tr2);
    }

    var totalNode = $('#positions-total-pnl');
    if (totalNode) {
      totalNode.textContent = hasTotal ? fmtSignedMoney(total) : '—';
      totalNode.className = 'total-pnl mono ' + (hasTotal ? signClass(total) : '');
    }
  }

  function updateOrderRisk() {
    var q = State.quotesBySymbol[State.symbol] || null;
    var priceNode = $('#order-last-price');
    if (priceNode) priceNode.textContent = q ? fmtPrice(q.price) : '—';

    var qty = num(($('#order-qty') || {}).value);
    var sl = num(($('#order-sl') || {}).value);
    var tp = num(($('#order-tp') || {}).value);
    var price = q ? num(q.price) : null;

    var capNode = $('#order-risk-capital');
    if (capNode) {
      if (price === null || sl === null || qty === null) capNode.textContent = '—';
      else capNode.textContent = fmtMoney(Math.abs(price - sl) * qty);
    }

    var rrNode = $('#order-risk-rr');
    if (rrNode) {
      if (price === null || sl === null || tp === null || qty === null) rrNode.textContent = '—';
      else {
        var risk = Math.abs(price - sl);
        var reward = OrderState.direction === 'BUY' ? (tp - price) : (price - tp);
        rrNode.textContent = risk > 0 ? fmtNum(reward / risk, 2) + ' : 1' : '—';
      }
    }
  }

  function submitOrder(ev) {
    ev.preventDefault();
    var msg = $('#order-msg');
    var btn = $('#btn-order-submit');
    var symbol = (($('#order-symbol') || {}).value || '').trim();
    var qty = num(($('#order-qty') || {}).value);
    var sl = num(($('#order-sl') || {}).value);
    var tp = num(($('#order-tp') || {}).value);

    if (!symbol) { setFormMsg(msg, 'Inserisci uno strumento', true); return; }
    if (qty === null || qty <= 0) { setFormMsg(msg, 'Quantità non valida', true); return; }

    var payload = {
      symbol: symbol,
      direction: OrderState.direction,
      quantity: qty,
      stop_loss: sl,
      take_profit: tp
    };

    if (btn) btn.disabled = true;
    setFormMsg(msg, 'Invio ordine…', false);
    Api.post('/api/orders', payload).then(function (res) {
      setFormMsg(msg, 'Ordine inviato', false, true);
      toast('Ordine ' + OrderState.direction + ' ' + symbol + ' inviato', 'ok');
      return loadPositions();
    }).catch(function (err) {
      setFormMsg(msg, 'Errore: ' + (err.message || '—'), true);
      toast('Invio ordine fallito: ' + (err.message || '—'), 'err');
    }).then(function () {
      if (btn) btn.disabled = false;
    });
  }

  function setFormMsg(node, text, isError, isOk) {
    if (!node) return;
    node.textContent = text;
    node.className = 'form-msg' + (isError ? ' is-error' : (isOk ? ' is-ok' : ''));
  }

  function closePosition(symbol) {
    if (!symbol) return;
    Api.del('/api/positions/' + encodeURIComponent(symbol)).then(function () {
      toast('Posizione ' + symbol + ' chiusa', 'ok');
      return loadPositions();
    }).catch(function (err) {
      toast('Chiusura fallita: ' + (err.message || '—'), 'err');
    });
  }

  /* ══════════════════════════════════════════════════════════════
     OSSERVATORIO AI
  ═══════════════════════════════════════════════════════════════ */

  function renderScanList() {
    var list = $('#scan-list');
    if (!list) return;
    list.innerHTML = '';

    var status = State.status ? unwrap(State.status) : null;
    var scanning = status ? pick(status, ['scan_symbol', 'current_scan_symbol', 'scanning_symbol'], null) : null;
    var scanLoop = status ? pick(status, ['scan_loop', 'current_scan_loop'], null) : null;

    var symbols = [];
    var seen = {};
    var push = function (sym, ts) {
      if (!sym || seen[sym]) return;
      seen[sym] = true;
      symbols.push({ symbol: sym, time: ts || null });
    };

    if (scanning) push(scanning, status ? pick(status, ['scan_time', 'scan_timestamp'], null) : null);

    var scanList = status ? pick(status, ['symbols_in_scan', 'scan_symbols', 'watchlist', 'instruments'], null) : null;
    if (Array.isArray(scanList)) {
      for (var i = 0; i < scanList.length; i++) {
        var item = scanList[i];
        if (typeof item === 'string') push(item, null);
        else if (item && typeof item === 'object') {
          push(pick(item, ['symbol', 'ticker', 'code'], null), pick(item, ['time', 'timestamp', 'last_scan'], null));
        }
      }
    }
    if (!symbols.length) {
      for (var j = 0; j < State.instruments.length; j++) {
        push(State.instruments[j].symbol, null);
      }
    }

    if (!symbols.length) {
      var li = el('li', 'row-empty', 'Nessun dato');
      list.appendChild(li);
      return;
    }

    for (var k = 0; k < symbols.length; k++) {
      var s = symbols[k];
      var li2 = el('li', 'scan-item' + (s.symbol === scanning ? ' is-active' : ''));
      var dot = el('span', 'status-dot');
      dot.setAttribute('data-state', s.symbol === scanning ? 'pulse' : 'idle');
      li2.appendChild(dot);
      li2.appendChild(el('span', 'scan-sym', s.symbol));
      if (scanLoop && s.symbol === scanning) {
        li2.appendChild(el('span', 'scan-ts', String(scanLoop)));
      } else {
        li2.appendChild(el('span', 'scan-ts', s.time ? fmtTime(s.time) : ''));
      }
      list.appendChild(li2);
    }
  }

  function renderEvents() {
    var list = $('#event-log');
    if (!list) return;
    list.innerHTML = '';
    var countNode = $('#events-count');

    if (!State.events.length) {
      list.appendChild(el('li', 'row-empty', 'Nessun evento'));
      if (countNode) countNode.textContent = '—';
      return;
    }
    if (countNode) countNode.textContent = State.events.length + ' eventi';

    for (var i = 0; i < State.events.length; i++) {
      var ev = State.events[i];
      if (!ev || typeof ev !== 'object') continue;
      var li = el('li', 'event-item');
      var level = String(pick(ev, ['level', 'type', 'kind', 'event_type'], 'info')).toLowerCase();
      li.setAttribute('data-level', level);
      li.appendChild(el('span', 'event-time', fmtTime(pick(ev, ['time', 'timestamp', 'ts', 'created_at'], null))));
      li.appendChild(el('span', 'event-msg', String(pick(ev, ['msg', 'message', 'text', 'event', 'detail'], '—'))));
      list.appendChild(li);
    }
  }

  function renderSignals() {
    var body = $('#signals-body');
    if (!body) return;
    body.innerHTML = '';

    var signals = State.events.filter(function (ev) {
      if (!ev || typeof ev !== 'object') return false;
      var kind = String(pick(ev, ['type', 'kind', 'event_type'], '')).toLowerCase();
      return kind === 'signal' || kind === 'scan_result' || kind === 'trade_opened' ||
             ev.signal !== undefined || ev.direction !== undefined;
    });

    if (!signals.length) {
      var tr = el('tr', 'row-empty');
      var td = el('td', null, 'Nessun segnale');
      td.colSpan = 6;
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    for (var i = 0; i < signals.length; i++) {
      var s = signals[i];
      var tr2 = el('tr');
      tr2.appendChild(el('td', 'num', fmtTime(pick(s, ['time', 'timestamp', 'ts'], null))));
      tr2.appendChild(el('td', 'num', pickSymbol(s, '—')));
      var dir = String(pick(s, ['direction', 'side', 'signal'], '')).toUpperCase();
      var tdDir = el('td');
      tdDir.appendChild(el('span', 'tag ' + (dir === 'BUY' || dir === 'LONG' ? 'tag-long' :
        (dir === 'SELL' || dir === 'SHORT' ? 'tag-short' : 'tag-neutral')), dir || '—'));
      tr2.appendChild(tdDir);
      var conf = num(pick(s, ['confidence', 'conf', 'score']));
      tr2.appendChild(el('td', 'ta-r num', conf === null ? '—' : fmtNum(conf * (conf <= 1 ? 100 : 1), 1) + '%'));
      tr2.appendChild(el('td', null, pick(s, ['strategy', 'strategy_name'], '—')));
      var regime = pick(s, ['regime'], null);
      tr2.appendChild(el('td', null, regime ? String(regime) : '—'));
      body.appendChild(tr2);
    }
  }

  function renderPerformance() {
    var status = State.status ? unwrap(State.status) : null;
    var perf = status ? (pick(status, ['performance', 'ai_performance', 'stats'], null) || status) : null;

    var preds = perf ? num(pick(perf, ['predictions', 'total_predictions', 'n_predictions'])) : null;
    var hit = perf ? num(pick(perf, ['hit_rate', 'accuracy', 'win_rate'])) : null;
    var acc50 = perf ? num(pick(perf, ['last50', 'accuracy_50', 'recent_accuracy'])) : null;
    var confAvg = perf ? num(pick(perf, ['avg_confidence', 'confidence_avg', 'mean_confidence'])) : null;

    setMetric('#perf-predictions', preds === null ? '—' : fmtNum(preds, 0));
    setMetric('#perf-hitrate', hit === null ? '—' : fmtPctPlain(hit, 1));
    setMetric('#perf-accuracy', acc50 === null ? '—' : fmtPctPlain(acc50, 1));
    setMetric('#perf-confavg', confAvg === null ? '—' : fmtPctPlain(confAvg * (confAvg <= 1 ? 100 : 1), 1));
  }

  function setMetric(sel, text) {
    var node = $(sel);
    if (node) node.textContent = text;
  }

  /* ══════════════════════════════════════════════════════════════
     BACKTEST
  ═══════════════════════════════════════════════════════════════ */

  function renderBacktestMetrics(result) {
    var r = result ? unwrap(result) : null;
    var metrics = r ? (pick(r, ['metrics'], null) || r) : null;

    var ret = metrics ? num(pick(metrics, ['total_return_pct', 'return_pct', 'total_return'])) : null;
    var ann = metrics ? num(pick(metrics, ['annualized_return_pct', 'ann_return_pct', 'annual_return'])) : null;
    var sharpe = metrics ? num(pick(metrics, ['sharpe_ratio', 'sharpe'])) : null;
    var sortino = metrics ? num(pick(metrics, ['sortino_ratio', 'sortino'])) : null;
    var dd = metrics ? num(pick(metrics, ['max_drawdown_pct', 'max_drawdown', 'drawdown_pct'])) : null;
    var wr = metrics ? num(pick(metrics, ['win_rate', 'win_rate_pct'])) : null;
    var pf = metrics ? num(pick(metrics, ['profit_factor'])) : null;
    var trades = metrics ? num(pick(metrics, ['total_trades', 'n_trades', 'trades_count'])) : null;
    var finalCap = metrics ? num(pick(metrics, ['final_capital', 'ending_capital'])) : null;

    var retNode = $('#bt-return');
    if (retNode) {
      retNode.textContent = ret === null ? '—' : fmtPct(ret);
      retNode.className = 'metric-value mono ' + signClass(ret);
    }
    var annNode = $('#bt-ann-return');
    if (annNode) {
      annNode.textContent = ann === null ? '—' : fmtPct(ann);
      annNode.className = 'metric-value mono ' + signClass(ann);
    }
    setMetric('#bt-sharpe', sharpe === null ? '—' : fmtNum(sharpe, 2));
    setMetric('#bt-sortino', sortino === null ? '—' : fmtNum(sortino, 2));
    var ddNode = $('#bt-drawdown');
    if (ddNode) {
      ddNode.textContent = dd === null ? '—' : '−' + fmtNum(Math.abs(dd), 2) + '%';
      ddNode.className = 'metric-value mono ' + (dd === null ? '' : 'val-bear');
    }
    setMetric('#bt-winrate', wr === null ? '—' : fmtPctPlain(wr, 1));
    setMetric('#bt-pf', pf === null ? '—' : fmtNum(pf, 2));
    setMetric('#bt-trades', trades === null ? '—' : fmtNum(trades, 0));
    setMetric('#bt-final', finalCap === null ? '—' : fmtMoney(finalCap));
  }

  function renderBacktestTrades(result) {
    var body = $('#bt-trades-body');
    if (!body) return;
    body.innerHTML = '';
    var r = result ? unwrap(result) : null;
    var trades = r ? asArray(pick(r, ['trades', 'trade_log', 'orders'], null) || r, ['trades', 'trade_log', 'orders']) : [];

    if (!trades.length) {
      var tr = el('tr', 'row-empty');
      var td = el('td', null, 'Nessun dato');
      td.colSpan = 9;
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    for (var i = 0; i < trades.length; i++) {
      var t = trades[i];
      if (!t || typeof t !== 'object') continue;
      var tr2 = el('tr');
      tr2.appendChild(el('td', 'num', String(i + 1)));
      tr2.appendChild(el('td', 'num', fmtDateTime(pick(t, ['entry_time', 'entry_date', 'entry', 'time_in'], null))));
      tr2.appendChild(el('td', 'num', fmtDateTime(pick(t, ['exit_time', 'exit_date', 'exit', 'time_out'], null))));
      var dir = String(pick(t, ['direction', 'side'], '')).toUpperCase();
      var tdDir = el('td');
      tdDir.appendChild(el('span', 'tag ' + (dir === 'BUY' || dir === 'LONG' ? 'tag-long' :
        (dir === 'SELL' || dir === 'SHORT' ? 'tag-short' : 'tag-neutral')), dir || '—'));
      tr2.appendChild(tdDir);
      tr2.appendChild(el('td', 'ta-r num', fmtNum(pick(t, ['quantity', 'qty', 'size']), 0)));
      tr2.appendChild(el('td', 'ta-r num', fmtPrice(pick(t, ['entry_price', 'entry']))));
      tr2.appendChild(el('td', 'ta-r num', fmtPrice(pick(t, ['exit_price', 'exit']))));
      var pnl = num(pick(t, ['pnl', 'profit', 'net_pnl']));
      tr2.appendChild(el('td', 'ta-r num ' + signClass(pnl), pnl === null ? '—' : fmtSignedMoney(pnl)));
      var pnlPct = num(pick(t, ['pnl_pct', 'return_pct', 'pnl_percent']));
      tr2.appendChild(el('td', 'ta-r num ' + signClass(pnlPct), pnlPct === null ? '—' : fmtPct(pnlPct)));
      body.appendChild(tr2);
    }
  }

  function runBacktest(ev) {
    ev.preventDefault();
    var msg = $('#backtest-msg');
    var btn = $('#btn-backtest-run');
    var overlay = $('#bt-chart-overlay');
    var overlayText = $('#bt-chart-overlay-text');

    var symbol = (($('#bt-symbol') || {}).value || '').trim() || State.symbol || '';
    var strategy = (($('#bt-strategy') || {}).value) || 'trend_following';
    var timeframe = (($('#bt-tf') || {}).value) || '1h';
    var capital = num(($('#bt-capital') || {}).value);
    var days = num(($('#bt-days') || {}).value);

    if (!symbol) { setFormMsg(msg, 'Inserisci uno strumento', true); return; }
    if (capital === null || capital <= 0) { setFormMsg(msg, 'Capitale non valido', true); return; }
    if (days === null || days <= 0) { setFormMsg(msg, 'Numero di giorni non valido', true); return; }

    var payload = {
      symbol: symbol,
      strategy: strategy,
      timeframe: timeframe,
      capital: capital,
      days: Math.round(days)
    };

    if (btn) btn.disabled = true;
    setFormMsg(msg, 'Simulazione in corso…', false);
    if (overlay) overlay.hidden = false;
    if (overlayText) overlayText.textContent = 'Simulazione in corso…';

    Api.post('/api/backtest', payload, Api.backtestTimeoutMs).then(function (res) {
      var result = res ? unwrap(res) : null;
      renderBacktestMetrics(result);
      renderBacktestTrades(result);

      var curve = result ? asArray(pick(result, ['equity_curve', 'equity', 'curve'], null), ['equity_curve', 'equity', 'curve']) : [];
      var points = [];
      for (var i = 0; i < curve.length; i++) {
        var v = num(curve[i]);
        if (v !== null) points.push(v);
      }
      EquityChart.setPoints(points);

      if (overlay) overlay.hidden = true;
      setFormMsg(msg, 'Completato', false, true);
      toast('Backtest completato: ' + symbol, 'ok');
    }).catch(function (err) {
      renderBacktestMetrics(null);
      renderBacktestTrades(null);
      EquityChart.setPoints([]);
      if (overlay) overlay.hidden = false;
      if (overlayText) overlayText.textContent = 'Nessun dato';
      setFormMsg(msg, 'Errore: ' + (err.message || '—'), true);
      toast('Backtest fallito: ' + (err.message || '—'), 'err');
    }).then(function () {
      if (btn) btn.disabled = false;
    });
  }

  /* ══════════════════════════════════════════════════════════════
     PATTERN
  ═══════════════════════════════════════════════════════════════ */

  function renderPatterns() {
    var body = $('#pattern-body');
    if (!body) return;
    body.innerHTML = '';

    var filter = (($('#pattern-filter') || {}).value || '').trim().toUpperCase();
    var rows = State.patterns.filter(function (p) {
      if (!filter) return true;
      return String(pick(p, ['symbol'], '')).toUpperCase().indexOf(filter) >= 0 ||
             String(pick(p, ['pattern', 'pattern_name', 'name'], '')).toUpperCase().indexOf(filter) >= 0;
    });

    var countNode = $('#pattern-count');
    if (countNode) countNode.textContent = State.patterns.length ? (rows.length + ' pattern') : '—';

    if (!rows.length) {
      var tr = el('tr', 'row-empty');
      var td = el('td', null, 'Nessun pattern');
      td.colSpan = 8;
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    for (var i = 0; i < rows.length; i++) {
      var p = rows[i];
      var tr2 = el('tr', 'row-clickable');
      tr2.setAttribute('tabindex', '0');
      tr2.setAttribute('data-pattern-index', String(i));

      tr2.appendChild(el('td', 'num', pickSymbol(p, '—')));
      tr2.appendChild(el('td', null, pick(p, ['pattern', 'pattern_name', 'name'], '—')));

      var dir = String(pick(p, ['direction', 'side'], '')).toLowerCase();
      var tdDir = el('td');
      tdDir.appendChild(el('span', 'tag ' + (dir === 'bullish' || dir === 'long' || dir === 'buy' ? 'tag-long' :
        (dir === 'bearish' || dir === 'short' || dir === 'sell' ? 'tag-short' : 'tag-neutral')),
        dir ? dir.toUpperCase() : '—'));
      tr2.appendChild(tdDir);

      var status = String(pick(p, ['status', 'state'], '')).toLowerCase();
      var tdStatus = el('td');
      tdStatus.appendChild(el('span', 'tag tag-' + (status || 'neutral'), status ? status.toUpperCase() : '—'));
      tr2.appendChild(tdStatus);

      var conf = num(pick(p, ['confidence', 'conf']));
      tr2.appendChild(el('td', 'ta-r num', conf === null ? '—' : fmtNum(conf * (conf <= 1 ? 100 : 1), 1) + '%'));
      tr2.appendChild(el('td', 'num', pick(p, ['timeframe', 'tf'], '—')));

      var age = num(pick(p, ['age_minutes', 'age_min', 'minutes_forming']));
      if (age === null) {
        var since = pick(p, ['forming_since', 'timestamp', 'time', 'created_at'], null);
        if (since) {
          var d = new Date(since);
          if (!isNaN(d.getTime())) age = Math.max(0, Math.floor((Date.now() - d.getTime()) / 60000));
        }
      }
      tr2.appendChild(el('td', 'ta-r num', age === null ? '—' : fmtNum(age, 0)));
      tr2.appendChild(el('td', 'ta-r num', fmtPrice(pick(p, ['target_price', 'target']))));

      body.appendChild(tr2);
    }
  }

  function renderPatternDetail() {
    var box = $('#pattern-detail');
    if (!box) return;
    box.innerHTML = '';

    var p = State.selectedPattern;
    if (!p) {
      box.appendChild(el('p', 'empty-state', 'Seleziona un pattern per visualizzarne i dettagli'));
      return;
    }

    var list = el('dl', 'pattern-detail-list');
    var rows = [
      ['Simbolo', pickSymbol(p, '—')],
      ['Pattern', pick(p, ['pattern', 'pattern_name', 'name'], '—')],
      ['Direzione', String(pick(p, ['direction', 'side'], '—')).toUpperCase()],
      ['Stato', String(pick(p, ['status', 'state'], '—')).toUpperCase()],
      ['Confidenza', (function () {
        var c = num(pick(p, ['confidence', 'conf']));
        return c === null ? '—' : fmtNum(c * (c <= 1 ? 100 : 1), 1) + '%';
      })()],
      ['Timeframe', pick(p, ['timeframe', 'tf'], '—')],
      ['Età (min)', (function () {
        var a = num(pick(p, ['age_minutes', 'age_min']));
        return a === null ? '—' : fmtNum(a, 0);
      })()],
      ['Target', fmtPrice(pick(p, ['target_price', 'target']))],
      ['Entry', fmtPrice(pick(p, ['entry_price', 'entry']))],
      ['Stop', fmtPrice(pick(p, ['stop_loss', 'sl']))],
      ['Descrizione', pick(p, ['description', 'notes', 'detail'], '—')]
    ];

    for (var i = 0; i < rows.length; i++) {
      var row = el('div', 'pattern-detail-row');
      row.appendChild(el('dt', null, rows[i][0]));
      row.appendChild(el('dd', null, rows[i][1] === null || rows[i][1] === undefined ? '—' : rows[i][1]));
      list.appendChild(row);
    }
    box.appendChild(list);
  }

  /* ══════════════════════════════════════════════════════════════
     IMPOSTAZIONI
  ═══════════════════════════════════════════════════════════════ */

  var SENSITIVE_RE = /(pass|secret|token|key|credential|api[_-]?key|private|cookie|auth)/i;

  function renderSettings() {
    var body = $('#settings-body');
    if (!body) return;
    body.innerHTML = '';

    var s = State.settings ? unwrap(State.settings) : null;
    var rows = [];
    if (s && typeof s === 'object') {
      for (var key in s) {
        if (!Object.prototype.hasOwnProperty.call(s, key)) continue;
        var value = s[key];
        if (value !== null && typeof value === 'object') {
          try { value = JSON.stringify(value); } catch (e) { value = '—'; }
        }
        rows.push([key, SENSITIVE_RE.test(key) ? '••••••' : String(value)]);
      }
    }

    if (!rows.length) {
      var tr = el('tr', 'row-empty');
      var td = el('td', null, 'Nessun dato');
      td.colSpan = 2;
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    rows.sort(function (a, b) { return a[0].localeCompare(b[0]); });
    for (var i = 0; i < rows.length; i++) {
      var tr2 = el('tr');
      tr2.appendChild(el('td', 'num', rows[i][0]));
      tr2.appendChild(el('td', 'num', rows[i][1]));
      body.appendChild(tr2);
    }
  }

  function renderSystemInfo() {
    var h = State.health ? unwrap(State.health) : null;
    var healthNode = $('#info-health');
    if (healthNode) {
      var ok = h ? pick(h, ['status', 'ok', 'healthy'], null) : null;
      if (ok === null) healthNode.textContent = State.health ? '—' : '—';
      else if (typeof ok === 'boolean') healthNode.textContent = ok ? 'OK' : 'KO';
      else healthNode.textContent = String(ok);
    }

    var version = h ? pick(h, ['version', 'app_version'], null) : null;
    var vNode = $('#info-version');
    if (vNode) vNode.textContent = version === null ? '—' : String(version);

    var backend = h ? pick(h, ['backend', 'server', 'engine'], null) : null;
    var bNode = $('#info-backend');
    if (bNode) bNode.textContent = backend === null ? '—' : String(backend);

    var upd = $('#info-updated');
    if (upd) upd.textContent = State.lastUpdate ? fmtDateTime(State.lastUpdate) : '—';

    var poll = $('#info-polling');
    if (poll) poll.textContent = 'status ' + (POLL_STATUS_MS / 1000) + 's · quotes ' + (POLL_QUOTES_MS / 1000) + 's';
  }

  /* ══════════════════════════════════════════════════════════════
     ALLOCAZIONE
  ═══════════════════════════════════════════════════════════════ */

  function renderAllocation() {
    var a = State.allocation ? unwrap(State.allocation) : null;

    var vol = a ? num(pick(a, ['realized_vol', 'vol_realized', 'volatility'])) : null;
    var exposure = a ? num(pick(a, ['exposure', 'exposure_pct', 'cb_exposure'])) : null;
    var dd = a ? num(pick(a, ['drawdown', 'drawdown_pct'])) : null;
    var hwm = a ? num(pick(a, ['hwm', 'high_water_mark'])) : null;

    setMetric('#alloc-vol', vol === null ? '—' : fmtPctPlain(vol * (vol <= 1 ? 100 : 1), 2));
    setMetric('#alloc-exposure', exposure === null ? '—' : fmtPctPlain(exposure * (exposure <= 1 ? 100 : 1), 2));

    var ddNode = $('#alloc-drawdown');
    if (ddNode) {
      ddNode.textContent = dd === null ? '—' : fmtPctPlain(dd * (dd <= 1 ? 100 : 1), 2);
      ddNode.className = 'metric-value mono ' + (dd === null ? '' : (dd > 0.05 ? 'val-bear' : 'val-muted'));
    }
    setMetric('#alloc-hwm', hwm === null ? '—' : fmtMoney(hwm));

    var cbNode = $('#alloc-cb');
    if (cbNode) {
      var cb = a ? pick(a, ['circuit_breaker', 'breaker', 'cb_state', 'cb_status'], null) : null;
      var tripped = a ? pick(a, ['breaker_tripped', 'tripped'], null) : null;
      if (cb === null && tripped === null) {
        cbNode.textContent = '—';
        cbNode.className = 'metric-value';
      } else {
        var isTripped = tripped === true || (typeof cb === 'string' && /tripped|intervent/i.test(cb));
        cbNode.textContent = isTripped ? 'INTERVENTO' : (cb ? String(cb).toUpperCase() : 'NORMALE');
        cbNode.className = 'metric-value ' + (isTripped ? 'val-bear' : 'val-bull');
      }
    }

    var body = $('#allocation-body');
    if (!body) return;
    body.innerHTML = '';

    var weights = a ? pick(a, ['weights', 'positions', 'rows', 'items'], null) : null;
    var rows = [];
    if (Array.isArray(weights)) {
      for (var i = 0; i < weights.length; i++) {
        var w = weights[i];
        if (!w || typeof w !== 'object') continue;
        rows.push({
          symbol: pick(w, ['symbol', 'ticker'], '—'),
          target: num(pick(w, ['target', 'target_weight', 'target_pct'])),
          current: num(pick(w, ['current', 'current_weight', 'actual', 'executed']))
        });
      }
    } else if (weights && typeof weights === 'object') {
      for (var key in weights) {
        if (!Object.prototype.hasOwnProperty.call(weights, key)) continue;
        var v = weights[key];
        if (v && typeof v === 'object') {
          rows.push({
            symbol: key,
            target: num(pick(v, ['target', 'target_weight'])),
            current: num(pick(v, ['current', 'current_weight', 'executed']))
          });
        } else {
          rows.push({ symbol: key, target: num(v), current: null });
        }
      }
    }

    if (!rows.length) {
      var tr = el('tr', 'row-empty');
      var td = el('td', null, 'Nessun dato');
      td.colSpan = 5;
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }

    for (var r = 0; r < rows.length; r++) {
      var row = rows[r];
      var tr2 = el('tr');
      tr2.appendChild(el('td', 'num', row.symbol));

      var targetPct = row.target === null ? null : row.target * (Math.abs(row.target) <= 1 ? 100 : 1);
      var currentPct = row.current === null ? null : row.current * (Math.abs(row.current) <= 1 ? 100 : 1);
      tr2.appendChild(el('td', 'ta-r num', targetPct === null ? '—' : fmtNum(targetPct, 2) + '%'));
      tr2.appendChild(el('td', 'ta-r num', currentPct === null ? '—' : fmtNum(currentPct, 2) + '%'));

      var dev = null;
      if (targetPct !== null && currentPct !== null) dev = currentPct - targetPct;
      tr2.appendChild(el('td', 'ta-r num ' + signClass(dev), dev === null ? '—' : fmtPct(dev)));

      var tdBar = el('td');
      var bar = el('div', 'dev-bar');
      bar.setAttribute('role', 'img');
      bar.setAttribute('aria-label', dev === null ? 'Deviazione non disponibile' : ('Deviazione ' + fmtPct(dev)));
      if (dev !== null) {
        var fill = el('div', 'dev-fill ' + (dev >= 0 ? 'pos' : 'neg'));
        var width = clamp(Math.abs(dev) / 20 * 50, 1, 50);
        fill.style.width = width + '%';
        bar.appendChild(fill);
      }
      tdBar.appendChild(bar);
      tr2.appendChild(tdBar);

      body.appendChild(tr2);
    }
  }

  /* ══════════════════════════════════════════════════════════════
     LOADERS
  ═══════════════════════════════════════════════════════════════ */

  function loadHealth() {
    return Api.get('/api/health').then(function (payload) {
      State.health = payload;
      renderSystemInfo();
      return payload;
    }).catch(function () {
      State.health = null;
      renderSystemInfo();
      return null;
    });
  }

  function loadStatus() {
    return Api.get('/api/status').then(function (payload) {
      State.status = payload;
      setOnline(true);
      State.lastUpdate = new Date();
      renderTopBar();
      renderScanList();
      renderPerformance();
      renderSystemInfo();
      var upd = $('#status-updated');
      if (upd) upd.textContent = 'Aggiornato ' + fmtTime(State.lastUpdate);
      setStatusError('');
      return payload;
    }).catch(function (err) {
      setOnline(false);
      setStatusError(err && err.offline ? 'Backend non raggiungibile' : ('Errore status: ' + (err.message || '—')));
      return null;
    });
  }

  function loadInstruments() {
    return Api.get('/api/instruments').then(function (payload) {
      var raw = asArray(payload, ['instruments', 'items', 'data', 'rows', 'symbols']);
      var list = [];
      for (var i = 0; i < raw.length; i++) {
        var it = raw[i];
        if (typeof it === 'string') { list.push({ symbol: it, display: it }); continue; }
        if (!it || typeof it !== 'object') continue;
        var sym = pick(it, ['symbol', 'ticker', 'code', 'id'], null);
        if (!sym) continue;
        list.push({
          symbol: String(sym),
          display: pick(it, ['display', 'name', 'label', 'description'], String(sym)),
          asset_class: pick(it, ['asset_class', 'class', 'type'], null)
        });
      }
      State.instruments = list;
      if (!State.symbol && list.length) State.symbol = list[0].symbol;
      renderInstrumentOptions();
      return list;
    }).catch(function () {
      State.instruments = [];
      renderInstrumentOptions();
      return [];
    });
  }

  function loadQuotes() {
    return Api.get('/api/quotes').then(function (payload) {
      var root = payload ? unwrap(payload) : null;
      var raw = asArray(root, ['quotes', 'items', 'data', 'rows', 'results']);
      var list = [];
      var bySymbol = {};
      for (var i = 0; i < raw.length; i++) {
        var q = raw[i];
        if (!q || typeof q !== 'object') continue;
        var sym = pick(q, ['symbol', 'ticker', 'code'], null);
        if (!sym) continue;
        sym = String(sym);
        var price = num(pick(q, ['price', 'last', 'last_price', 'close', 'bid']));
        var change = num(pick(q, ['change', 'price_change', 'delta']));
        var changePct = num(pick(q, ['change_pct', 'change_percent', 'change_percent_pct', 'pct_change', 'percent_change']));
        if (changePct === null && change !== null && price !== null && price !== 0) {
          changePct = (change / price) * 100;
        }
        var display = pick(q, ['display', 'name'], null);
        if (!display) {
          for (var j = 0; j < State.instruments.length; j++) {
            if (State.instruments[j].symbol === sym) { display = State.instruments[j].display; break; }
          }
        }
        var item = {
          symbol: sym,
          display: display || sym,
          price: price,
          change: change,
          changePct: changePct,
          volume: num(pick(q, ['volume', 'vol']))
        };
        list.push(item);
        bySymbol[item.symbol] = item;
      }
      State.quotes = list;
      State.quotesBySymbol = bySymbol;
      renderWatchlist();
      renderChartInfo();
      updateOrderRisk();
      return list;
    }).catch(function () {
      State.quotes = [];
      State.quotesBySymbol = {};
      renderWatchlist();
      renderChartInfo();
      updateOrderRisk();
      return [];
    });
  }

  function loadPositions() {
    return Api.get('/api/positions').then(function (payload) {
      var raw = asArray(payload, ['positions', 'items', 'data', 'rows']);
      var list = [];
      for (var i = 0; i < raw.length; i++) {
        var p = raw[i];
        if (!p || typeof p !== 'object') continue;
        var sym = pick(p, ['symbol', 'ticker', 'code'], null);
        if (!sym) continue;
        list.push(p);
      }
      State.positions = list;
      State.positionsLoaded = true;
      renderPositions();
      renderTopBar();
      return list;
    }).catch(function () {
      // Fallimento: si conserva l'ultimo dato noto (la badge "Disconnesso"
      // segnala che il dato non è più fresco). Se non è mai arrivato nulla,
      // resta "—" — mai un numero inventato.
      renderPositions();
      renderTopBar();
      return [];
    });
  }

  function loadEvents() {
    return Api.get('/api/events?limit=' + EVENTS_LIMIT).then(function (payload) {
      var raw = asArray(payload, ['events', 'items', 'data', 'rows', 'logs']);
      var list = [];
      for (var i = 0; i < raw.length; i++) {
        var e = raw[i];
        if (e && typeof e === 'object') list.push(e);
      }
      State.events = list;
      renderEvents();
      renderSignals();
      return list;
    }).catch(function () {
      State.events = [];
      renderEvents();
      renderSignals();
      return [];
    });
  }

  function loadPatterns() {
    var url = '/api/patterns';
    if (State.symbol) {
      url += '?symbol=' + encodeURIComponent(State.symbol) + '&timeframe=' + encodeURIComponent(State.timeframe);
    }
    return Api.get(url).then(function (payload) {
      var raw = asArray(payload, ['patterns', 'items', 'data', 'rows', 'observations']);
      var list = [];
      for (var i = 0; i < raw.length; i++) {
        var p = raw[i];
        if (p && typeof p === 'object') list.push(p);
      }
      State.patterns = list;
      renderPatterns();
      return list;
    }).catch(function () {
      State.patterns = [];
      renderPatterns();
      return [];
    });
  }

  function loadSettings() {
    return Api.get('/api/settings').then(function (payload) {
      State.settings = payload;
      renderSettings();
      return payload;
    }).catch(function () {
      State.settings = null;
      renderSettings();
      return null;
    });
  }

  function loadAllocation() {
    return Api.get('/api/allocation').then(function (payload) {
      State.allocation = payload;
      renderAllocation();
      return payload;
    }).catch(function () {
      State.allocation = null;
      renderAllocation();
      return null;
    });
  }

  /* ══════════════════════════════════════════════════════════════
     NAVIGATION
  ═══════════════════════════════════════════════════════════════ */

  function switchWorkspace(id) {
    var found = false;
    for (var i = 0; i < WORKSPACES.length; i++) {
      if (WORKSPACES[i].id === id) { found = true; break; }
    }
    if (!found) return;

    State.workspace = id;

    var buttons = $$('.activity-btn');
    for (var b = 0; b < buttons.length; b++) {
      var active = buttons[b].getAttribute('data-workspace') === id;
      buttons[b].classList.toggle('is-active', active);
      buttons[b].setAttribute('aria-selected', active ? 'true' : 'false');
    }

    var panels = $$('.workspace');
    for (var p = 0; p < panels.length; p++) {
      var on = panels[p].id === 'ws-' + id;
      panels[p].classList.toggle('is-active', on);
      panels[p].hidden = !on;
    }

    var ws = null;
    for (var w = 0; w < WORKSPACES.length; w++) {
      if (WORKSPACES[w].id === id) { ws = WORKSPACES[w]; break; }
    }
    var statusNode = $('#status-workspace');
    if (statusNode && ws) statusNode.textContent = 'Spazio di lavoro: ' + ws.title;

    // Carica i dati del workspace attivo
    if (id === 'dashboard') { loadChart(); loadAnalysis(); }
    else if (id === 'operativo') { loadPositions(); }
    else if (id === 'osservatorio') { loadEvents(); }
    else if (id === 'pattern') { loadPatterns(); }
    else if (id === 'impostazioni') { loadSettings(); loadHealth(); }
    else if (id === 'allocazione') { loadAllocation(); }

    // Il canvas va ridimensionato quando diventa visibile
    if (id === 'dashboard') setTimeout(function () { CandleChart.draw(); }, 30);
    if (id === 'backtest') setTimeout(function () { EquityChart.draw(); }, 30);
  }

  function selectSymbol(symbol) {
    if (!symbol) return;
    State.symbol = symbol;
    var sel = $('#symbol-select');
    if (sel && sel.value !== symbol) sel.value = symbol;
    var orderSym = $('#order-symbol');
    if (orderSym && !orderSym.value) orderSym.value = symbol;
    var btSym = $('#bt-symbol');
    if (btSym && !btSym.value) btSym.value = symbol;
    renderWatchlist();
    renderChartInfo();
    loadChart();
    loadAnalysis();
    updateOrderRisk();
  }

  /* ══════════════════════════════════════════════════════════════
     EVENTI UI
  ═══════════════════════════════════════════════════════════════ */

  function bindEvents() {
    // Navigazione
    var buttons = $$('.activity-btn');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].addEventListener('click', function (ev) {
        switchWorkspace(ev.currentTarget.getAttribute('data-workspace'));
      });
    }

    // Shortcut Ctrl+1..7
    document.addEventListener('keydown', function (ev) {
      if (!ev.ctrlKey || ev.altKey || ev.metaKey) return;
      var n = parseInt(ev.key, 10);
      if (n >= 1 && n <= WORKSPACES.length) {
        ev.preventDefault();
        switchWorkspace(WORKSPACES[n - 1].id);
      }
    });

    // Selettore simbolo
    var symbolSelect = $('#symbol-select');
    if (symbolSelect) {
      symbolSelect.addEventListener('change', function () { selectSymbol(symbolSelect.value); });
    }

    // Timeframe
    var tfButtons = $$('#tf-group .seg-btn');
    for (var t = 0; t < tfButtons.length; t++) {
      tfButtons[t].addEventListener('click', function (ev) {
        var btn = ev.currentTarget;
        var group = btn.parentNode;
        var siblings = $$('.seg-btn', group);
        for (var s = 0; s < siblings.length; s++) siblings[s].classList.remove('is-active');
        btn.classList.add('is-active');
        State.timeframe = btn.getAttribute('data-tf');
        renderChartInfo();
        loadChart();
        loadAnalysis();
        if (State.workspace === 'pattern') loadPatterns();
      });
    }

    // Watchlist: click riga
    var watchBody = $('#watchlist-body');
    if (watchBody) {
      watchBody.addEventListener('click', function (ev) {
        var tr = ev.target.closest ? ev.target.closest('tr[data-symbol]') : null;
        if (tr) selectSymbol(tr.getAttribute('data-symbol'));
      });
      watchBody.addEventListener('keydown', function (ev) {
        if (ev.key !== 'Enter' && ev.key !== ' ') return;
        var tr = ev.target.closest ? ev.target.closest('tr[data-symbol]') : null;
        if (tr) { ev.preventDefault(); selectSymbol(tr.getAttribute('data-symbol')); }
      });
    }

    var wlFilter = $('#watchlist-filter');
    if (wlFilter) wlFilter.addEventListener('input', debounce(renderWatchlist, 150));

    var wlRefresh = $('#btn-watchlist-refresh');
    if (wlRefresh) wlRefresh.addEventListener('click', function () { loadQuotes(); });

    var chartRefresh = $('#btn-chart-refresh');
    if (chartRefresh) chartRefresh.addEventListener('click', function () { loadChart(); loadAnalysis(); });

    // Engine start/stop
    var engineBtn = $('#btn-engine');
    if (engineBtn) {
      engineBtn.addEventListener('click', function () {
        var action = engineBtn.getAttribute('data-action');
        engineBtn.disabled = true;
        var path = action === 'stop' ? '/api/engine/stop' : '/api/engine/start';
        Api.post(path, {}).then(function () {
          toast(action === 'stop' ? 'Motore fermato' : 'Motore avviato', 'ok');
          return loadStatus();
        }).catch(function (err) {
          toast('Comando motore fallito: ' + (err.message || '—'), 'err');
        }).then(function () { engineBtn.disabled = false; });
      });
    }

    // Ordine
    var orderForm = $('#order-form');
    if (orderForm) orderForm.addEventListener('submit', submitOrder);

    var dirButtons = $$('#order-form .seg-btn[data-dir]');
    for (var d = 0; d < dirButtons.length; d++) {
      dirButtons[d].addEventListener('click', function (ev) {
        var btn = ev.currentTarget;
        var group = btn.parentNode;
        var siblings = $$('.seg-btn', group);
        for (var s2 = 0; s2 < siblings.length; s2++) {
          siblings[s2].classList.remove('is-active');
          siblings[s2].setAttribute('aria-pressed', 'false');
        }
        btn.classList.add('is-active');
        btn.setAttribute('aria-pressed', 'true');
        OrderState.direction = btn.getAttribute('data-dir');
        updateOrderRisk();
      });
    }

    var orderSymbol = $('#order-symbol');
    if (orderSymbol) {
      orderSymbol.addEventListener('input', debounce(function () {
        var v = orderSymbol.value.trim();
        if (v) {
          State.symbol = v;
          renderChartInfo();
          updateOrderRisk();
        }
      }, 200));
    }

    ['#order-qty', '#order-sl', '#order-tp'].forEach(function (sel) {
      var node = $(sel);
      if (node) node.addEventListener('input', debounce(updateOrderRisk, 120));
    });

    // Chiusura posizioni (delegation)
    var positionsBody = $('#positions-body');
    if (positionsBody) {
      positionsBody.addEventListener('click', function (ev) {
        var btn = ev.target.closest ? ev.target.closest('button[data-close-symbol]') : null;
        if (btn) closePosition(btn.getAttribute('data-close-symbol'));
      });
    }

    var posRefresh = $('#btn-positions-refresh');
    if (posRefresh) posRefresh.addEventListener('click', function () { loadPositions(); });

    // Osservatorio
    var evRefresh = $('#btn-events-refresh');
    if (evRefresh) evRefresh.addEventListener('click', function () { loadEvents(); });

    // Backtest
    var btForm = $('#backtest-form');
    if (btForm) btForm.addEventListener('submit', runBacktest);

    // Pattern
    var patternBody = $('#pattern-body');
    if (patternBody) {
      var onPattern = function (ev) {
        var tr = ev.target.closest ? ev.target.closest('tr[data-pattern-index]') : null;
        if (!tr) return;
        var idx = parseInt(tr.getAttribute('data-pattern-index'), 10);
        State.selectedPattern = State.patterns[idx] || null;
        var rows = $$('#pattern-body tr');
        for (var r = 0; r < rows.length; r++) rows[r].classList.remove('is-selected');
        tr.classList.add('is-selected');
        renderPatternDetail();
      };
      patternBody.addEventListener('click', onPattern);
      patternBody.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter' || ev.key === ' ') onPattern(ev);
      });
    }

    var patternFilter = $('#pattern-filter');
    if (patternFilter) patternFilter.addEventListener('input', debounce(renderPatterns, 150));

    // Allocazione
    var allocRefresh = $('#btn-alloc-refresh');
    if (allocRefresh) allocRefresh.addEventListener('click', function () { loadAllocation(); });
  }

  /* ══════════════════════════════════════════════════════════════
     POLLING
  ═══════════════════════════════════════════════════════════════ */

  function startPolling() {
    setInterval(function () {
      loadStatus();
      loadPositions();
    }, POLL_STATUS_MS);

    setInterval(function () {
      loadQuotes();
    }, POLL_QUOTES_MS);

    setInterval(function () {
      loadEvents();
    }, POLL_STATUS_MS);
  }

  /* ══════════════════════════════════════════════════════════════
     BOOT
  ═══════════════════════════════════════════════════════════════ */

  function boot() {
    CandleChart.init();
    EquityChart.init();
    bindEvents();
    renderClock();
    setInterval(renderClock, 1000);

    // Disconnetto di default: nessun dato inventato
    setOnline(false);
    renderTopBar();
    renderWatchlist();
    renderPositions();
    renderAnalysis();
    renderEvents();
    renderSignals();
    renderPerformance();
    renderPatterns();
    renderPatternDetail();
    renderSettings();
    renderSystemInfo();
    renderAllocation();
    renderBacktestMetrics(null);
    renderBacktestTrades(null);

    // Bootstrap dati
    loadHealth();
    loadInstruments().then(function () {
      return loadQuotes();
    }).then(function () {
      if (State.symbol) {
        var sel = $('#symbol-select');
        if (sel) sel.value = State.symbol;
        loadChart();
        loadAnalysis();
      }
    });
    loadStatus();
    loadPositions();
    loadEvents();
    loadPatterns();
    loadSettings();
    loadAllocation();

    startPolling();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();