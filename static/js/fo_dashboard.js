// fo_dashboard.js
// Non-flickering F&O dashboard with per-row TradingView chart, highlight & vibrate
document.addEventListener('DOMContentLoaded', function () {

  // One-time feather replacement for static icons
  if (typeof feather !== 'undefined') {
    try { feather.replace(); } catch (e) { console.warn('feather.replace() error', e); }
  }

  // --- Config injected by template ---
  const foDashboardDataUrl = window.foDashboardDataUrl;
  const placeFoTradeUrl = window.placeFoTradeUrl;
  const csrfToken = window.csrfToken;

  // --- DOM containers ---
  const topGainingSectorsContainer = document.getElementById('top-gaining-sectors');
  const topFallingSectorsContainer = document.getElementById('top-falling-sectors');
  const fnoGainersContainer = document.getElementById('fno-gainers');
  const fnoLosersContainer = document.getElementById('fno-losers');
  const mainContent = document.querySelector('.main-content');
  const headerBell = document.getElementById('notification-bell');

  // --- Polling & guards ---
  let dataPollingInterval = null;
  const pollingIntervalMs = 5000;
  let isUpdating = false;

  // --- Tone (audio) setup ---
  let soundEnabled = true;
  let highSynth = null, lowSynth = null;
  if (typeof Tone !== 'undefined') {
    try {
      highSynth = new Tone.Synth({ oscillator:{type:'sine'}, envelope:{attack:0.01,decay:0.2,sustain:0.1,release:0.5} }).toDestination();
      lowSynth  = new Tone.Synth({ oscillator:{type:'triangle'}, envelope:{attack:0.01,decay:0.2,sustain:0.1,release:0.5} }).toDestination();
    } catch(e){ console.warn('Tone init failed', e); highSynth = lowSynth = null; }
    if (headerBell) {
      headerBell.addEventListener('click', (ev) => {
        soundEnabled = !soundEnabled;
        ev.currentTarget.classList.toggle('active', soundEnabled);
        if (soundEnabled && highSynth) playSound(highSynth, 'C5', '8n');
        else if (!soundEnabled && lowSynth) playSound(lowSynth, 'C3', '8n');
      });
    }
    document.body.addEventListener('click', () => { try { Tone.start(); } catch(e){} }, { once: true });
  }
  function playSound(synth, note='C5', duration='8n'){ if (!soundEnabled || !synth) return; try { synth.triggerAttackRelease(note, duration); } catch(e){} }

  // --- Inline icon helper (avoid calling feather.replace repeatedly) ---
  function createIconSvg(name) {
    if (window.feather && window.feather.icons && window.feather.icons[name]) {
      try { return window.feather.icons[name].toSvg({ class: 'icon' }); } catch(e) { return `<i data-feather="${name}" class="icon"></i>`; }
    }
    return `<i data-feather="${name}" class="icon"></i>`;
  }
  const ICONS = { bell: createIconSvg('bell'), up: createIconSvg('trending-up'), down: createIconSvg('trending-down'), call: createIconSvg('arrow-up-right'), put: createIconSvg('arrow-down-right') };

  // --- Render sector lists (still block replace - sectors are stable) ---
  function renderSectorList(container, items) {
    if (!container) return;
    let html = '';
    if (items && items.length) {
      items.forEach(s => {
        const isPositive = (typeof s.change === 'number' && s.change >= 0);
        const color = isPositive ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
        const prefix = isPositive ? '+' : '';
        html += `<div class="list-item"><span class="name">${s.symbol}</span><span class="change" style="color:${color}">${prefix}${(s.change||0).toFixed(2)}%</span></div>`;
      });
    } else html = '<p class="empty-state">No Data.</p>';
    container.innerHTML = html;
  }

  // --- Highlight + vibrate function ---
  function triggerHighlightVibrate(node, stock, type) {
    const prevG = node.classList.contains('highlight-gainer');
    const prevL = node.classList.contains('highlight-loser');

    const isGainerSignal = (type === 'gainer' && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.low);
    const isLoserSignal  = (type === 'loser'  && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.high);

    node.classList.toggle('highlight-gainer', !!isGainerSignal);
    node.classList.toggle('highlight-loser', !!isLoserSignal);

    const rowBell = node.querySelector('.stock-alert-bell');

    const newlyG = isGainerSignal && !prevG;
    const newlyL = isLoserSignal && !prevL;

    if (newlyG || newlyL) {
      if (rowBell) rowBell.classList.add('vibrating');
      if (headerBell) headerBell.classList.add('vibrating');
      if (navigator.vibrate) { try { navigator.vibrate([180,80,180]); } catch(e){} }
      if (typeof Tone !== 'undefined' && soundEnabled) {
        if (newlyG && highSynth) playSound(highSynth, 'C6', '16n');
        if (newlyL && lowSynth) playSound(lowSynth, 'C3', '16n');
      }
      setTimeout(()=>{ if (rowBell) rowBell.classList.remove('vibrating'); if (headerBell) headerBell.classList.remove('vibrating'); }, 1400);
    } else if (!isGainerSignal && !isLoserSignal) {
      if (rowBell) rowBell.classList.remove('vibrating');
    }
  }

  // --- TradingView Chart init per-card ---
  // Creates a small trading chart inside containerEl with unique id.
  // Note: heavy if you create hundreds of widgets; consider limiting to top N cards if needed.
  function initTradingViewMiniChart(containerEl, symbol, opts = {}) {
    // containerEl: DOM element where chart will be injected
    // symbol: e.g. 'NSE:RELIANCE' or 'NSE:NIFTY'
    // opts: { width, height, interval }
    if (!containerEl) return;
    if (containerEl.dataset.tvInit) return; // already initialized

    const width = opts.width || 280;
    const height = opts.height || 120;
    const interval = opts.interval || '5'; // 5-minute default

    // create placeholder div with unique id
    const id = `tv-${symbol.replace(/[:\/\s]/g,'_')}-${Math.random().toString(36).slice(2,8)}`;
    const chartWrapper = document.createElement('div');
    chartWrapper.id = id;
    chartWrapper.style.width = `${width}px`;
    chartWrapper.style.height = `${height}px`;
    chartWrapper.className = 'tv-mini-chart';
    containerEl.appendChild(chartWrapper);

    // if TradingView library is loaded, create widget
    if (window.TradingView && typeof window.TradingView.widget === 'function') {
      try {
        new TradingView.widget({
          "container_id": id,
          "width": width,
          "height": height,
          "symbol": symbol,
          "interval": interval,
          "timezone": "Asia/Kolkata",
          "theme": "dark",
          "style": "1",
          "locale": "en",
          "enable_publishing": false,
          "hide_side_toolbar": true,
          "allow_symbol_change": false,
          "withdateranges": false,
          "details": false,
          "hideideas": true,
          "studies": [],
        });
        containerEl.dataset.tvInit = '1';
      } catch (e) {
        console.warn('TV widget init failed for', symbol, e);
      }
    } else {
      // Fallback: if TradingView not ready, insert a link or an iframe to Chartink/TradingView snapshot
      // Example Chartink embed (uncomment and adapt your chartink URL if you prefer):
      // const iframe = document.createElement('iframe');
      // iframe.src = `https://chartink.com/screener/chart/${symbol.replace('NSE:','')}`; // adapt as needed
      // iframe.width = width; iframe.height = height; iframe.style.border = 'none';
      // containerEl.appendChild(iframe);
      containerEl.dataset.tvInit = '0';
    }
  }

  // --- Efficient stock list renderer (minimal diff) ---
  function renderStockList(container, items, type) {
    if (!container) return;
    items = items || [];

    const existingNodes = new Map();
    container.querySelectorAll('.stock-card').forEach(n => {
      const sym = n.getAttribute('data-symbol');
      if (sym) existingNodes.set(sym, n);
    });

    function createStockCard(stock, type) {
      const changeColor = (type === 'gainer') ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
      const changePrefix = (type === 'gainer') ? '+' : '';
      const signalBadge = (type === 'gainer' && stock.open > 0 && stock.open === stock.low) ? `<span class="signal-badge gainer">O=L</span>` :
                          (type === 'loser'  && stock.open > 0 && stock.open === stock.high) ? `<span class="signal-badge loser">O=H</span>` : '';

      const highLowText = (type === 'gainer') ? `H: ${(stock.high||0).toFixed(2)}` : `L: ${(stock.low||0).toFixed(2)}`;

      const wrapper = document.createElement('div');
      wrapper.className = 'stock-card';
      wrapper.setAttribute('data-symbol', stock.symbol);

      // minimal structure: left = title/info; right = small tv chart container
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
                <input type="hidden" name="transaction_type" value="BUY">
                <input type="hidden" name="trade_type" value="FUTURE">
                <button type="submit" class="btn btn-buy">${ICONS.up} Buy</button>
              </form>
              <form class="trade-form" method="post" style="display:inline-block;">
                <input type="hidden" name="symbol" value="${stock.symbol}">
                <input type="hidden" name="transaction_type" value="SELL">
                <input type="hidden" name="trade_type" value="FUTURE">
                <button type="submit" class="btn btn-sell">${ICONS.down} Sell</button>
              </form>
              <form class="trade-form" method="post" style="display:inline-block;">
                <input type="hidden" name="symbol" value="${stock.symbol}">
                <input type="hidden" name="transaction_type" value="BUY">
                <input type="hidden" name="option_type" value="CE">
                <input type="hidden" name="trade_type" value="OPTION">
                <button type="submit" class="btn btn-primary">${ICONS.call} Call</button>
              </form>
              <form class="trade-form" method="post" style="display:inline-block;">
                <input type="hidden" name="symbol" value="${stock.symbol}">
                <input type="hidden" name="transaction_type" value="BUY">
                <input type="hidden" name="option_type" value="PE">
                <input type="hidden" name="trade_type" value="OPTION">
                <button type="submit" class="btn btn-purple">${ICONS.put} Put</button>
              </form>
            </div>
          </div>

          <div class="stock-chart-container" style="width:280px;flex:0 0 280px;">
            <!-- TradingView chart will be appended here (init only once per row) -->
          </div>
        </div>
      `;
      return wrapper;
    }

    const frag = document.createDocumentFragment();

    items.forEach(stock => {
      const key = stock.symbol;
      const existingNode = existingNodes.get(key);

      if (existingNode) {
        // update text fields only
        const changeEl = existingNode.querySelector('.stock-change');
        const ltpEl = existingNode.querySelector('.stock-ltp');
        const highLowEl = existingNode.querySelector('.stock-highlow');
        const sectorEl = existingNode.querySelector('.sector');

        const changePrefix = (type === 'gainer') ? '+' : '';
        const desiredChange = `${changePrefix}${(stock.change||0).toFixed(2)}%`;
        if (changeEl && changeEl.textContent !== desiredChange) changeEl.textContent = desiredChange;

        const desiredLtp = `₹${(stock.ltp||0).toFixed(2)}`;
        if (ltpEl && ltpEl.textContent !== desiredLtp) ltpEl.textContent = desiredLtp;

        const desiredHighLow = (type === 'gainer') ? `H: ${(stock.high||0).toFixed(2)}` : `L: ${(stock.low||0).toFixed(2)}`;
        if (highLowEl && highLowEl.textContent !== desiredHighLow) highLowEl.textContent = desiredHighLow;

        if (sectorEl && sectorEl.textContent !== (stock.sector || '')) sectorEl.textContent = (stock.sector || '');

        // manage signal badge presence
        const existingSignal = existingNode.querySelector('.signal-badge');
        const shouldSignal = (type === 'gainer' && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.low) ||
                             (type === 'loser'  && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.high);
        if (shouldSignal && !existingSignal) {
          const symDiv = existingNode.querySelector('.symbol');
          if (symDiv) symDiv.insertAdjacentHTML('beforeend', (type === 'gainer') ? `<span class="signal-badge gainer">O=L</span>` : `<span class="signal-badge loser">O=H</span>`);
        } else if (!shouldSignal && existingSignal) {
          existingSignal.remove();
        }

        // append in order
        existingNodes.delete(key);
        frag.appendChild(existingNode);

        // ensure chart exists (init only if not done)
        const chartContainer = existingNode.querySelector('.stock-chart-container');
        if (chartContainer && !chartContainer.dataset.tvInit) {
          initTradingViewMiniChart(chartContainer, `NSE:${stock.symbol}`, { width: chartContainer.clientWidth || 280, height: 120, interval: '5' });
        }

        // trigger highlight/vibrate when new signal occurs
        try { triggerHighlightVibrate(existingNode, stock, type); } catch(e) { console.warn(e); }

      } else {
        const newNode = createStockCard(stock, type);
        frag.appendChild(newNode);

        // init tv chart for new node (only once)
        const chartContainer = newNode.querySelector('.stock-chart-container');
        if (chartContainer) {
          initTradingViewMiniChart(chartContainer, `NSE:${stock.symbol}`, { width: 280, height: 120, interval: '5' });
        }

        // trigger highlight/vibrate for new node if condition met
        try { triggerHighlightVibrate(newNode, stock, type); } catch(e) { console.warn(e); }
      }
    });

    // remove nodes that no longer exist
    existingNodes.forEach(n => n.remove());

    // one DOM operation
    container.innerHTML = '';
    container.appendChild(frag);
  }

  // --- Fetch & render (safe) ---
  async function updateFoDashboardData() {
    if (isUpdating) return;
    isUpdating = true;
    try {
      const r = await fetch(foDashboardDataUrl);
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const data = await r.json();

      renderSectorList(topGainingSectorsContainer, data.top_sectors);
      renderSectorList(topFallingSectorsContainer, data.bottom_sectors);
      renderStockList(fnoGainersContainer, data.fno_gainers, 'gainer');
      renderStockList(fnoLosersContainer, data.fno_losers, 'loser');
    } catch (e) {
      console.error('F&O data fetch failed', e);
    } finally {
      isUpdating = false;
    }
  }

  // --- Event delegation for trade buttons ---
  if (mainContent) {
    mainContent.addEventListener('click', (ev) => {
      const button = ev.target.closest('button');
      if (!button) return;
      if (button.closest('.trade-form')) {
        ev.preventDefault();
        handleManualTrade(button);
      }
    });
  }

  // --- Pause/resume on hover (safe) ---
  function startPolling(){ if (!dataPollingInterval) dataPollingInterval = setInterval(updateFoDashboardData, pollingIntervalMs); }
  function stopPolling(){ if (dataPollingInterval) { clearInterval(dataPollingInterval); dataPollingInterval = null; } }

  if (mainContent) {
    mainContent.addEventListener('mouseenter', (ev)=> {
      const card = ev.target.closest('.stock-card');
      if (card) { card.classList.add('paused'); stopPolling(); }
    }, true);
    mainContent.addEventListener('mouseleave', (ev)=> {
      const card = ev.target.closest('.stock-card');
      if (card) { card.classList.remove('paused'); startPolling(); }
    }, true);
  }

  // --- Manual trade submit handler ---
  function handleManualTrade(button) {
    const form = button.closest('.trade-form');
    if (!form) return;
    const symbol = form.querySelector('input[name="symbol"]').value;
    const transactionType = form.querySelector('input[name="transaction_type"]').value;
    const tradeType = form.querySelector('input[name="trade_type"]').value;
    const optionType = form.querySelector('input[name="option_type"]')?.value || '';

    const payload = { symbol, trade_type: tradeType, option_type: optionType, transaction_type: transactionType };

    fetch(placeFoTradeUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
      body: JSON.stringify(payload)
    })
    .then(res => res.json())
    .then(d => { if (d && d.message) alert(d.message); else alert('Trade response received'); })
    .catch(err => { console.error('manual trade error', err); alert('Failed to place trade'); });
  }

  // --- Start ---
  updateFoDashboardData();
  startPolling();

});
