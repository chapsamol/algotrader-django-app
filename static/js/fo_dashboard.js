// fo_dashboard.js
// F&O dashboard: minimal-diff updates + per-row mini charts + highlight + vibration
document.addEventListener('DOMContentLoaded', () => {
  // Try one-time feather.replace for static header/icons
  if (typeof feather !== 'undefined') {
    try { feather.replace(); } catch (e) { console.warn('feather.replace() failed', e); }
  }

  // --- Config (injected via template) ---
  const foDashboardDataUrl = window.foDashboardDataUrl;
  const placeFoTradeUrl = window.placeFoTradeUrl;
  const csrfToken = window.csrfToken;
  // optional Chartink template: e.g. "https://chartink.com/screener/embed/{symbol}" or "https://chartink.com/screener/embed/{exchange_symbol}"
  const foChartinkTemplate = window.foChartinkTemplate || null;

  // --- Containers ---
  const topGainingSectorsContainer = document.getElementById('top-gaining-sectors');
  const topFallingSectorsContainer = document.getElementById('top-falling-sectors');
  const fnoGainersContainer = document.getElementById('fno-gainers');
  const fnoLosersContainer = document.getElementById('fno-losers');
  const mainContent = document.querySelector('.main-content');
  const headerBell = document.getElementById('notification-bell');

  // --- Polling & guards ---
  const POLLING_MS = 5000;
  let pollingHandle = null;
  let isUpdating = false;

  // --- Prevent repeated vibration spamming per symbol ---
  // store last signaled timestamp (ms) per symbol; only vibrate again after SIGNAL_COOLDOWN_MS
  const SIGNAL_COOLDOWN_MS = 60 * 1000; // 60s cooldown per symbol
  const lastSignalAt = new Map();

  // --- Tone / sound setup (optional) ---
  let soundEnabled = true;
  let highSynth = null, lowSynth = null;
  if (typeof Tone !== 'undefined') {
    try {
      highSynth = new Tone.Synth({ oscillator: { type: 'sine' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
      lowSynth  = new Tone.Synth({ oscillator: { type: 'triangle' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    } catch (e) { console.warn('Tone init failed', e); highSynth = lowSynth = null; }

    if (headerBell) {
      headerBell.addEventListener('click', (ev) => {
        soundEnabled = !soundEnabled;
        ev.currentTarget.classList.toggle('active', soundEnabled);
        ev.currentTarget.classList.toggle('muted', !soundEnabled);
        // quick feedback
        if (soundEnabled && highSynth) playSound(highSynth, 'C5', '8n');
        else if (!soundEnabled && lowSynth) playSound(lowSynth, 'C3', '8n');
      });
    }

    // Start Tone on first user gesture
    document.body.addEventListener('click', () => { try { if (Tone && Tone.start) Tone.start(); } catch (e) {} }, { once: true });
  }
  function playSound(synth, note = 'C5', duration = '8n') { if (!synth || !soundEnabled) return; try { synth.triggerAttackRelease(note, duration); } catch (e) {} }

  // --- Inline icon helper ---
  function createIconSvg(name) {
    if (window.feather && window.feather.icons && window.feather.icons[name]) {
      try { return window.feather.icons[name].toSvg({ class: 'icon' }); }
      catch (e) { return `<i data-feather="${name}" class="icon"></i>`; }
    }
    return `<i data-feather="${name}" class="icon"></i>`;
  }
  const ICONS = {
    bell: createIconSvg('bell'),
    up: createIconSvg('trending-up'),
    down: createIconSvg('trending-down'),
    call: createIconSvg('arrow-up-right'),
    put: createIconSvg('arrow-down-right'),
    chart: createIconSvg('bar-chart-2'),
  };

  // --- Render sector lists (block updates acceptable) ---
  function renderSectorList(container, items) {
    if (!container) return;
    let html = '';
    if (items && items.length) {
      items.forEach(s => {
        const isPos = typeof s.change === 'number' && s.change >= 0;
        const color = isPos ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
        const prefix = isPos ? '+' : '';
        html += `<div class="list-item"><span class="name">${s.symbol}</span><span class="change" style="color:${color}">${prefix}${(s.change||0).toFixed(2)}%</span></div>`;
      });
    } else html = '<p class="empty-state">No Data.</p>';
    container.innerHTML = html;
  }

  // --- Highlight & vibration (with cooldown) ---
  function triggerHighlightVibrate(node, stock, type) {
    const sym = stock.symbol;
    const prevG = node.classList.contains('highlight-gainer');
    const prevL = node.classList.contains('highlight-loser');

    const isGainer = (type === 'gainer' && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.low);
    const isLoser  = (type === 'loser'  && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.high);

    node.classList.toggle('highlight-gainer', !!isGainer);
    node.classList.toggle('highlight-loser', !!isLoser);

    const rowBell = node.querySelector('.stock-alert-bell');
    const now = Date.now();

    const newly = (isGainer && !prevG) || (isLoser && !prevL);
    const lastAt = lastSignalAt.get(sym) || 0;
    const allowed = (now - lastAt) > SIGNAL_COOLDOWN_MS;

    if (newly && allowed) {
      if (rowBell) rowBell.classList.add('vibrating');
      if (headerBell) headerBell.classList.add('vibrating');

      // device vibrate if available
      if (navigator.vibrate) { try { navigator.vibrate([180, 80, 180]); } catch (e) {} }

      // play sound
      if (typeof Tone !== 'undefined' && soundEnabled) {
        if (isGainer && highSynth) playSound(highSynth, 'C6', '16n');
        if (isLoser  && lowSynth)  playSound(lowSynth, 'C3', '16n');
      }

      lastSignalAt.set(sym, now);

      setTimeout(() => {
        if (rowBell) rowBell.classList.remove('vibrating');
        if (headerBell) headerBell.classList.remove('vibrating');
      }, 1400);
    }

    // clear bell when not highlighted
    if (!isGainer && !isLoser && rowBell) rowBell.classList.remove('vibrating');
  }

  // --- Per-row chart initialization ---
  // Uses TradingView widget if available. Fallback: Chartink iframe if foChartinkTemplate is provided.
  function initMiniChart(containerEl, stockSymbol, options = {}) {
    if (!containerEl) return;
    if (containerEl.dataset.chartInited) return;
    const width = options.width || containerEl.clientWidth || 280;
    const height = options.height || options.height || 120;
    // prefer TradingView widget
    if (window.TradingView && typeof window.TradingView.widget === 'function') {
      try {
        const widgetOptions = {
          container_id: `tv-${stockSymbol.replace(/[:\/\s]/g,'_')}-${Math.random().toString(36).slice(2,7)}`,
          width, height,
          symbol: `NSE:${stockSymbol}`,
          interval: options.interval || '5',
          timezone: 'Asia/Kolkata',
          theme: 'dark',
          style: '1',
          toolbar_bg: 'rgba(0,0,0,0)',
          hide_side_toolbar: true,
          allow_symbol_change: false,
          details: false,
          withdateranges: false,
          studies: []
        };
        // create wrapper
        const tvDiv = document.createElement('div');
        tvDiv.id = widgetOptions.container_id;
        tvDiv.style.width = `${width}px`;
        tvDiv.style.height = `${height}px`;
        containerEl.appendChild(tvDiv);
        new TradingView.widget(widgetOptions);
        containerEl.dataset.chartInited = 'tv';
      } catch (e) {
        console.warn('TradingView mini chart init failed for', stockSymbol, e);
      }
    } else if (foChartinkTemplate) {
      // if Chartink template provided, replace placeholder
      try {
        // support placeholders: {symbol} or {exchange_symbol} (exchange default NSE)
        let src = foChartinkTemplate.replace('{symbol}', stockSymbol).replace('{exchange_symbol}', `NSE:${stockSymbol}`);
        const iframe = document.createElement('iframe');
        iframe.src = src;
        iframe.width = width;
        iframe.height = height;
        iframe.style.border = 'none';
        iframe.setAttribute('loading', 'lazy');
        containerEl.appendChild(iframe);
        containerEl.dataset.chartInited = 'chartink';
      } catch (e) {
        console.warn('Chartink iframe init failed', e);
      }
    } else {
      // fallback: link to TradingView chart
      const a = document.createElement('a');
      a.href = `https://www.tradingview.com/chart/?symbol=NSE:${stockSymbol}`;
      a.target = '_blank';
      a.textContent = 'Open Chart';
      a.className = 'btn btn-secondary';
      containerEl.appendChild(a);
      containerEl.dataset.chartInited = 'link';
    }
  }

  // --- Minimal-diff stock renderer (reuses nodes, updates text only) ---
  function renderStockList(containerEl, items, type) {
    if (!containerEl) return;
    items = items || [];

    // existing nodes map
    const existing = new Map();
    containerEl.querySelectorAll('.stock-card').forEach(n => {
      const sym = n.getAttribute('data-symbol');
      if (sym) existing.set(sym, n);
    });

    function createCard(stock) {
      const changeColor = (type === 'gainer') ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
      const changePrefix = (type === 'gainer') ? '+' : '';
      const signalBadge = (type === 'gainer' && stock.open > 0 && stock.open === stock.low) ? `<span class="signal-badge gainer">O=L</span>` :
                          (type === 'loser'  && stock.open > 0 && stock.open === stock.high) ? `<span class="signal-badge loser">O=H</span>` : '';
      const highLowText = (type === 'gainer') ? `H: ${(stock.high||0).toFixed(2)}` : `L: ${(stock.low||0).toFixed(2)}`;

      const wrapper = document.createElement('div');
      wrapper.className = 'stock-card';
      wrapper.setAttribute('data-symbol', stock.symbol);

      wrapper.innerHTML = `
        <div class="stock-row" style="display:flex;gap:12px;align-items:flex-start;">
          <div class="stock-meta" style="flex:1;">
            <div class="stock-title">
              <div class="symbol" style="display:flex;align-items:center;gap:8px;">
                <span class="stock-alert-bell">${ICONS.bell}</span>
                <span class="symbol-hover" data-symbol="NSE:${stock.symbol}">${stock.symbol}</span>
                ${signalBadge}
              </div>
              <span class="stock-change" style="color:${changeColor}; font-weight:600;">${changePrefix}${(stock.change||0).toFixed(2)}%</span>
            </div>
            <p class="stock-info">
              <span class="sector">${stock.sector || ''}</span> | LTP: <span class="stock-ltp">₹${(stock.ltp||0).toFixed(2)}</span> | <span class="stock-highlow">${highLowText}</span>
            </p>
            <div class="actions">
              <form class="trade-form" method="post" style="display:inline-block;">
                <input type="hidden" name="symbol" value="${stock.symbol}">
                <input type="hidden" name="transaction_type" value="${type === 'gainer' ? 'BUY' : 'SELL'}">
                <input type="hidden" name="trade_type" value="FUTURE">
                <button type="submit" class="btn ${type === 'gainer' ? 'btn-buy' : 'btn-sell'}">${ICONS.up} ${type === 'gainer' ? 'Buy' : 'Sell'}</button>
              </form>
              <form class="trade-form" method="post" style="display:inline-block;">
                <input type="hidden" name="symbol" value="${stock.symbol}">
                <input type="hidden" name="option_type" value="${type === 'gainer' ? 'CE' : 'PE'}">
                <input type="hidden" name="transaction_type" value="BUY">
                <input type="hidden" name="trade_type" value="OPTION">
                <button type="submit" class="btn btn-purple">${ICONS.call} ${type === 'gainer' ? 'Call' : 'Put'}</button>
              </form>
              <a class="btn btn-secondary" href="https://www.tradingview.com/chart/?symbol=NSE:${stock.symbol}" target="_blank">${ICONS.chart} Chart</a>
            </div>
          </div>
          <div class="stock-chart-container" style="width:280px;flex:0 0 280px;"></div>
        </div>
      `;
      return wrapper;
    }

    const frag = document.createDocumentFragment();

    items.forEach(stock => {
      const key = stock.symbol;
      const node = existing.get(key);

      if (node) {
        // update only text nodes
        const changeEl = node.querySelector('.stock-change');
        const ltpEl = node.querySelector('.stock-ltp');
        const highLowEl = node.querySelector('.stock-highlow');
        const sectorEl = node.querySelector('.sector');

        const prefix = (type === 'gainer') ? '+' : '';
        const changeText = `${prefix}${(stock.change||0).toFixed(2)}%`;
        if (changeEl && changeEl.textContent !== changeText) changeEl.textContent = changeText;

        const ltpText = `₹${(stock.ltp||0).toFixed(2)}`;
        if (ltpEl && ltpEl.textContent !== ltpText) ltpEl.textContent = ltpText;

        const hlText = (type === 'gainer') ? `H: ${(stock.high||0).toFixed(2)}` : `L: ${(stock.low||0).toFixed(2)}`;
        if (highLowEl && highLowEl.textContent !== hlText) highLowEl.textContent = hlText;

        if (sectorEl && sectorEl.textContent !== (stock.sector || '')) sectorEl.textContent = (stock.sector || '');

        // signal badge add/remove
        const existingSignal = node.querySelector('.signal-badge');
        const shouldSignal = (type === 'gainer' && stock.open > 0 && stock.open === stock.low) || (type === 'loser' && stock.open > 0 && stock.open === stock.high);
        if (shouldSignal && !existingSignal) {
          const symDiv = node.querySelector('.symbol');
          if (symDiv) symDiv.insertAdjacentHTML('beforeend', (type === 'gainer') ? `<span class="signal-badge gainer">O=L</span>` : `<span class="signal-badge loser">O=H</span>`);
        } else if (!shouldSignal && existingSignal) {
          existingSignal.remove();
        }

        existing.delete(key);
        frag.appendChild(node);

        // ensure chart exists
        const chartContainer = node.querySelector('.stock-chart-container');
        if (chartContainer && !chartContainer.dataset.chartInited) {
          initMiniChart(chartContainer, stock.symbol, { width: chartContainer.clientWidth || 280, height: 120, interval: '5' });
        }

        // highlight/vibrate if new
        try { triggerHighlightVibrate(node, stock, type); } catch (e) { console.warn(e); }

      } else {
        const newNode = createCard(stock);
        frag.appendChild(newNode);

        // init chart for new node
        const chartContainer = newNode.querySelector('.stock-chart-container');
        if (chartContainer) initMiniChart(chartContainer, stock.symbol, { width: 280, height: 120, interval: '5' });

        // highlight/vibrate
        try { triggerHighlightVibrate(newNode, stock, type); } catch (e) { console.warn(e); }
      }
    });

    // remove leftovers
    existing.forEach(n => n.remove());

    // single DOM operation
    containerEl.innerHTML = '';
    containerEl.appendChild(frag);
  }

  // --- Fetch + render with guard ---
  async function updateFoDashboardData() {
    if (isUpdating) return;
    isUpdating = true;
    try {
      const res = await fetch(foDashboardDataUrl);
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const data = await res.json();

      renderSectorList(topGainingSectorsContainer, data.top_sectors);
      renderSectorList(topFallingSectorsContainer, data.bottom_sectors);
      renderStockList(fnoGainersContainer, data.fno_gainers || [], 'gainer');
      renderStockList(fnoLosersContainer, data.fno_losers || [], 'loser');
    } catch (e) {
      console.error('F&O fetch failed', e);
    } finally {
      isUpdating = false;
    }
  }

  // --- Event delegation for trade forms & clicks in main content ---
  if (mainContent) {
    mainContent.addEventListener('click', (ev) => {
      const btn = ev.target.closest('button, a');
      if (!btn) return;

      // trade forms (buttons inside form)
      if (btn.closest('.trade-form') || btn.matches('.trade-form button')) {
        ev.preventDefault();
        const button = btn.closest('button') || btn;
        const form = button.closest('form') || button.closest('.trade-form') || button.closest('form.trade-form');
        if (form) {
          // emulate previous approach: use handleManualTrade or send AJAX depending on app
          // We'll gather payload similar to other parts of app
          const symbolInput = form.querySelector('input[name="symbol"]');
          if (symbolInput) {
            const payload = {
              symbol: symbolInput.value,
              trade_type: form.querySelector('input[name="trade_type"]')?.value || 'FUTURE',
              option_type: form.querySelector('input[name="option_type"]')?.value || '',
              transaction_type: form.querySelector('input[name="transaction_type"]')?.value || 'BUY'
            };
            // Post trade
            fetch(placeFoTradeUrl, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
              body: JSON.stringify(payload)
            })
            .then(r => r.json())
            .then(d => { alert(d.message || 'Trade submitted'); })
            .catch(err => { console.error('Trade error', err); alert('Failed to place trade'); });
          }
        }
        return;
      }

      // clicking symbol hover could open TradingView tooltip or a popup - not handled here
    });
  }

  // --- Hover pause/resume to freeze a card while interacting (safe) ---
  function startPolling() { if (!pollingHandle) pollingHandle = setInterval(updateFoDashboardData, POLLING_MS); }
  function stopPolling() { if (pollingHandle) { clearInterval(pollingHandle); pollingHandle = null; } }

  if (mainContent) {
    mainContent.addEventListener('mouseenter', (ev) => {
      const card = ev.target.closest('.stock-card');
      if (card) { card.classList.add('paused'); stopPolling(); }
    }, true);

    mainContent.addEventListener('mouseleave', (ev) => {
      const card = ev.target.closest('.stock-card');
      if (card) { card.classList.remove('paused'); startPolling(); }
    }, true);
  }

  // --- Start polling immediately ---
  updateFoDashboardData();
  startPolling();

  // Expose update function for debugging if desired
  window.updateFoDashboardData = updateFoDashboardData;
});
