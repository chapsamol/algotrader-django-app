// fo_dashboard.js
// Integrated non-flickering updater + highlight + vibration + New Features: Theme Toggle, Filter/Sort, Last Updated, TradingView Charts
document.addEventListener('DOMContentLoaded', function () {
  // try one-time feather replace for static parts
  if (typeof feather !== 'undefined') {
    try { feather.replace(); } catch (e) { console.warn('feather.replace() failed', e); }
  }

  // config injected from Django template
  const foDashboardDataUrl = window.foDashboardDataUrl;
  const placeFoTradeUrl = window.placeFoTradeUrl;
  const csrfToken = window.csrfToken;

  // DOM containers
  const topGainingSectorsContainer = document.getElementById('top-gaining-sectors');
  const topFallingSectorsContainer = document.getElementById('top-falling-sectors');
  const fnoGainersContainer = document.getElementById('fno-gainers');
  const fnoLosersContainer = document.getElementById('fno-losers');
  const mainContent = document.querySelector('.main-content');
  const headerBell = document.getElementById('notification-bell');
  const themeToggle = document.getElementById('theme-toggle');
  const lastUpdatedEl = document.getElementById('last-updated');
  const sortGainersEl = document.getElementById('sort-gainers');
  const sortLosersEl = document.getElementById('sort-losers');
  const applySortBtn = document.getElementById('apply-sort');

  // Polling control
  let dataPollingInterval = null;
  const pollingIntervalMs = 5000;

  // overlap guard
  let isUpdating = false;

  // New: Theme Management
  function initTheme() {
    const savedTheme = localStorage.getItem('theme') || 'light';
    document.documentElement.setAttribute('data-theme', savedTheme);
    const icon = themeToggle.querySelector('.theme-icon');
    if (savedTheme === 'dark') {
      icon.setAttribute('data-feather', 'sun');
    } else {
      icon.setAttribute('data-feather', 'moon');
    }
    feather.replace({ width: '16', height: '16' });
  }

  function toggleTheme() {
    const currentTheme = document.documentElement.getAttribute('data-theme');
    const newTheme = currentTheme === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', newTheme);
    localStorage.setItem('theme', newTheme);
    const icon = themeToggle.querySelector('.theme-icon');
    icon.setAttribute('data-feather', newTheme === 'dark' ? 'sun' : 'moon');
    feather.replace({ width: '16', height: '16' });
  }

  if (themeToggle) {
    themeToggle.addEventListener('click', toggleTheme);
    initTheme();
  }

  // New: Filter/Sort Logic
  let currentGainersData = [];
  let currentLosersData = [];
  function applySort() {
    const sortByGainers = sortGainersEl.value;
    const sortByLosers = sortLosersEl.value;
    currentGainersData.sort((a, b) => {
      const valA = sortByGainers === 'change' ? (a.change || 0) : (a.ltp || 0);
      const valB = sortByGainers === 'change' ? (b.change || 0) : (b.ltp || 0);
      return valB - valA; // Descending
    });
    currentLosersData.sort((a, b) => {
      const valA = sortByLosers === 'change' ? Math.abs(a.change || 0) : (a.ltp || 0);
      const valB = sortByLosers === 'change' ? Math.abs(b.change || 0) : (b.ltp || 0);
      return valB - valA; // Descending (abs for losers)
    });
    renderStockList(fnoGainersContainer, currentGainersData, 'gainer');
    renderStockList(fnoLosersContainer, currentLosersData, 'loser');
  }

  if (applySortBtn) {
    applySortBtn.addEventListener('click', applySort);
  }

  // New: Last Updated
  function updateLastUpdated() {
    if (lastUpdatedEl) {
      lastUpdatedEl.textContent = `Last updated: ${new Date().toLocaleTimeString()}`;
    }
  }

  // New: TradingView Charts Management
  const chartInstances = new Map(); // Map symbol to chart widget
  function initTradingViewChart(container, symbol) {
    const chartId = `tv-chart-${symbol}`;
    const chartContainer = container.querySelector(`#${chartId}`);
    if (!chartContainer || chartInstances.has(symbol)) return;

    try {
      const widget = new TradingView.widget({
        "width": "100%",
        "height": "100%",
        "symbol": `NSE:${symbol}`,
        "interval": "5",
        "timezone": "Asia/Kolkata",
        "theme": document.documentElement.getAttribute('data-theme') || 'light',
        "style": "1",
        "locale": "en",
        "toolbar_bg": "#f1f3f6",
        "enable_publishing": false,
        "hide_top_toolbar": true,
        "hide_legend": true,
        "save_image": false,
        "container_id": chartId
      });
      chartInstances.set(symbol, widget);
    } catch (e) {
      console.warn(`Failed to init TradingView for ${symbol}:`, e);
    }
  }

  // Tone / sound
  let soundEnabled = true;
  let highSynth = null;
  let lowSynth = null;
  if (typeof Tone !== 'undefined') {
    try {
      highSynth = new Tone.Synth({
        oscillator: { type: 'sine' },
        envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 }
      }).toDestination();
      lowSynth = new Tone.Synth({
        oscillator: { type: 'triangle' },
        envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 }
      }).toDestination();
    } catch (e) {
      console.warn('Tone init failed', e);
      highSynth = null; lowSynth = null;
    }

    const bellIcon = document.getElementById('notification-bell');
    if (bellIcon) {
      bellIcon.addEventListener('click', (event) => {
        soundEnabled = !soundEnabled;
        event.currentTarget.classList.toggle('active', soundEnabled);
        // optional immediate feedback
        if (soundEnabled && highSynth) playSound(highSynth, 'C5');
        else if (!soundEnabled && lowSynth) playSound(lowSynth, 'C3');
      });
    }

    // ensure Tone is started after first user gesture
    document.body.addEventListener('click', () => {
      if (Tone && Tone.start) { try { Tone.start(); } catch (e) {} }
    }, { once: true });
  }

  function playSound(synth, note = 'C5', duration = '8n') {
    if (!soundEnabled || !synth) return;
    try { synth.triggerAttackRelease(note, duration); } catch (e) { /* ignore */ }
  }

  // Inline feather icon SVG helper (so we avoid global replace on each update)
  function createIconSvg(name) {
    if (window.feather && window.feather.icons && window.feather.icons[name]) {
      try {
        return window.feather.icons[name].toSvg({ class: 'icon' });
      } catch (e) {
        return `<i data-feather="${name}" class="icon"></i>`;
      }
    }
    return `<i data-feather="${name}" class="icon"></i>`;
  }
  const INLINE_ICONS = {
    bell: createIconSvg('bell'),
    up: createIconSvg('trending-up'),
    down: createIconSvg('trending-down'),
    call: createIconSvg('arrow-up-right'),
    put: createIconSvg('arrow-down-right')
  };

  // --- Sector rendering (block updates ok) ---
  function renderSectorList(container, items) {
    if (!container) return;
    let content = '';
    if (items && items.length) {
      items.forEach(sec => {
        const isPositive = (typeof sec.change === 'number') && sec.change >= 0;
        const color = isPositive ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
        const prefix = isPositive ? '+' : '';
        content += `<div class="list-item"><span class="name">${sec.symbol}</span><span class="change" style="color:${color}">${prefix}${(sec.change || 0).toFixed(2)}%</span></div>`;
      });
    } else {
      content = '<p class="empty-state">No Data.</p>';
    }
    container.innerHTML = content;
  }

  // Highlight + vibrate helper
  function triggerHighlightVibrate(node, stock, type) {
    const prevGainer = node.classList.contains('highlight-gainer');
    const prevLoser = node.classList.contains('highlight-loser');

    const isGainerSignal = (type === 'gainer' && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.low);
    const isLoserSignal  = (type === 'loser'  && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.high);

    // Toggle highlight classes (persist as long as condition true)
    node.classList.toggle('highlight-gainer', !!isGainerSignal);
    node.classList.toggle('highlight-loser', !!isLoserSignal);

    // find per-row bell element
    const rowBell = node.querySelector('.stock-alert-bell');

    // if it newly became highlighted (wasn't before), trigger vibration + bell animation + optional sound
    const newlyGainer = isGainerSignal && !prevGainer;
    const newlyLoser = isLoserSignal && !prevLoser;

    if (newlyGainer || newlyLoser) {
      // add vibrating class to row bell and header bell (CSS animates)
      if (rowBell) rowBell.classList.add('vibrating');
      if (headerBell) headerBell.classList.add('vibrating');

      // device vibration (mobile)
      if (navigator.vibrate) {
        try { navigator.vibrate([180, 80, 180]); } catch (e) { /* ignore */ }
      }

      // optional audio cue via Tone
      if (typeof Tone !== 'undefined' && soundEnabled) {
        // play a short high/low depending on gainer/loser
        if (newlyGainer && highSynth) playSound(highSynth, 'C6', '16n');
        if (newlyLoser && lowSynth) playSound(lowSynth, 'C3', '16n');
      }

      // remove vibrating class after a short time to avoid perpetual motion
      setTimeout(() => {
        if (rowBell) rowBell.classList.remove('vibrating');
        if (headerBell) headerBell.classList.remove('vibrating');
      }, 1400);
    }

    // If highlight is no longer true, ensure bells are not vibrating
    if (!isGainerSignal && !isLoserSignal) {
      if (rowBell) rowBell.classList.remove('vibrating');
    }
  }

  // --- Efficient stock list renderer (minimal diff) + TradingView Integration ---
  function renderStockList(container, items, type) {
    if (!container) return;
    items = items || [];

    // Store current data for sorting
    if (type === 'gainer') currentGainersData = [...items];
    if (type === 'loser') currentLosersData = [...items];

    // map existing nodes to preserve identity & avoid reflows
    const existingNodes = new Map();
    container.querySelectorAll('.stock-card').forEach(n => {
      const s = n.getAttribute('data-symbol');
      if (s) existingNodes.set(s, n);
    });

    // helper to create new node
    function createStockCard(stock, type) {
      const changeColor = (type === 'gainer') ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
      const changePrefix = (type === 'gainer') ? '+' : '';
      const signalBadge = (type === 'gainer' && stock.open > 0 && stock.open === stock.low) ? `<span class="signal-badge gainer">O=L</span>`
                        : (type === 'loser' && stock.open > 0 && stock.open === stock.high) ? `<span class="signal-badge loser">O=H</span>` : '';

      const highLowText = (type === 'gainer') ? `H: ${(stock.high || 0).toFixed(2)}` : `L: ${(stock.low || 0).toFixed(2)}`;

      const chartId = `tv-chart-${stock.symbol}`;
      const chartContainer = `<div class="tv-chart-container" id="${chartId}"></div>`;

      const wrapper = document.createElement('div');
      wrapper.className = 'stock-card';
      wrapper.setAttribute('data-symbol', stock.symbol);

      // Note: bell is wrapped with .stock-alert-bell so CSS animation can target it
      wrapper.innerHTML = `
        <div class="stock-title">
          <div class="symbol">
            <span class="stock-alert-bell">${INLINE_ICONS.bell}</span>
            <span class="symbol-hover" data-symbol="NSE:${stock.symbol}">${stock.symbol}</span>
            ${signalBadge}
          </div>
          <span class="stock-change" style="color:${changeColor}; font-weight:600;">${changePrefix}${(stock.change||0).toFixed(2)}%</span>
        </div>
        <p class="stock-info">
          <span class="sector">${stock.sector || ''}</span> | LTP: <span class="stock-ltp">₹${(stock.ltp||0).toFixed(2)}</span> | <span class="stock-highlow">${highLowText}</span>
        </p>
        ${chartContainer}
        <div class="actions">
          <form class="trade-form" method="post">
            <input type="hidden" name="symbol" value="${stock.symbol}">
            <input type="hidden" name="transaction_type" value="BUY">
            <input type="hidden" name="trade_type" value="FUTURE">
            <button type="submit" class="btn btn-buy">${INLINE_ICONS.up} Buy</button>
          </form>
          <form class="trade-form" method="post">
            <input type="hidden" name="symbol" value="${stock.symbol}">
            <input type="hidden" name="transaction_type" value="SELL">
            <input type="hidden" name="trade_type" value="FUTURE">
            <button type="submit" class="btn btn-sell">${INLINE_ICONS.down} Sell</button>
          </form>
          <form class="trade-form" method="post">
            <input type="hidden" name="symbol" value="${stock.symbol}">
            <input type="hidden" name="transaction_type" value="BUY">
            <input type="hidden" name="option_type" value="CE">
            <input type="hidden" name="trade_type" value="OPTION">
            <button type="submit" class="btn btn-primary">${INLINE_ICONS.call} Call</button>
          </form>
          <form class="trade-form" method="post">
            <input type="hidden" name="symbol" value="${stock.symbol}">
            <input type="hidden" name="transaction_type" value="BUY">
            <input type="hidden" name="option_type" value="PE">
            <input type="hidden" name="trade_type" value="OPTION">
            <button type="submit" class="btn btn-purple">${INLINE_ICONS.put} Put</button>
          </form>
        </div>
      `;
      return wrapper;
    }

    const frag = document.createDocumentFragment();

    items.forEach(stock => {
      const key = stock.symbol;
      const existingNode = existingNodes.get(key);

      if (existingNode) {
        // update only text nodes to avoid re-create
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

        // manage signal badge without re-create
        const existingSignal = existingNode.querySelector('.signal-badge');
        const shouldSignal = (type === 'gainer' && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.low) ||
                             (type === 'loser' && typeof stock.open === 'number' && stock.open > 0 && stock.open === stock.high);
        if (shouldSignal && !existingSignal) {
          const symDiv = existingNode.querySelector('.symbol');
          if (symDiv) symDiv.insertAdjacentHTML('beforeend', (type === 'gainer') ? `<span class="signal-badge gainer">O=L</span>` : `<span class="signal-badge loser">O=H</span>`);
        } else if (!shouldSignal && existingSignal) {
          existingSignal.remove();
        }

        // append node and remove from map
        existingNodes.delete(key);
        frag.appendChild(existingNode);

        // apply highlight/vibrate behavior (only trigger vibrate when it becomes highlighted newly)
        try { triggerHighlightVibrate(existingNode, stock, type); } catch (e) { console.warn(e); }

      } else {
        const newNode = createStockCard(stock, type);
        frag.appendChild(newNode);

        // apply highlight/vibrate to the newly created node
        try { triggerHighlightVibrate(newNode, stock, type); } catch (e) { console.warn(e); }

        // New: Init TradingView Chart for new nodes
        setTimeout(() => initTradingViewChart(newNode, stock.symbol), 100); // Delay for DOM settle
      }
    });

    // remove leftover nodes that were not present in new data
    existingNodes.forEach(node => node.remove());

    // one DOM insertion to minimize reflow
    container.innerHTML = '';
    container.appendChild(frag);
  }

  // fetch + render with overlap protection
  async function updateFoDashboardData() {
    if (isUpdating) return;
    isUpdating = true;
    try {
      const response = await fetch(foDashboardDataUrl);
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const data = await response.json();

      renderSectorList(topGainingSectorsContainer, data.top_sectors);
      renderSectorList(topFallingSectorsContainer, data.bottom_sectors);
      renderStockList(fnoGainersContainer, data.fno_gainers, 'gainer');
      renderStockList(fnoLosersContainer, data.fno_losers, 'loser');

      // New: Update last updated
      updateLastUpdated();
    } catch (err) {
      console.error('Failed to fetch F&O dashboard data:', err);
    } finally {
      isUpdating = false;
    }
  }

  // event delegation for trade buttons
  if (mainContent) {
    mainContent.addEventListener('click', function (event) {
      const button = event.target.closest('button');
      if (!button) return;
      if (button.closest('.trade-form')) {
        event.preventDefault();
        handleManualTrade(button);
      }
    });
  }

  // safe hover pause/resume logic
  const startPolling = () => {
    if (!dataPollingInterval) dataPollingInterval = setInterval(updateFoDashboardData, pollingIntervalMs);
  };
  const stopPolling = () => {
    if (dataPollingInterval) { clearInterval(dataPollingInterval); dataPollingInterval = null; }
  };

  if (mainContent) {
    mainContent.addEventListener('mouseenter', (ev) => {
      const card = ev.target.closest('.stock-card');
      if (card) {
        card.classList.add('paused');
        stopPolling();
      }
    }, true);

    mainContent.addEventListener('mouseleave', (ev) => {
      const card = ev.target.closest('.stock-card');
      if (card) {
        card.classList.remove('paused');
        // resume if not already polling
        startPolling();
      }
    }, true);
  }

  // manual trade handler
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
      body: JSON.stringify(payload),
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken }
    })
    .then(r => r.json())
    .then(d => { if (d && d.message) alert(d.message); else alert('Trade response received.'); })
    .catch(e => { console.error('Error placing manual trade:', e); alert('Failed to place trade.'); });
  }

  // initial fetch + start polling
  updateFoDashboardData();
  startPolling();
});