// fo_dashboard.js
// Integrated non-flickering updater + highlight + vibration + New Features: Theme Toggle, Filter/Sort (Updated: Added signal sort), Last Updated, View Chart Button
document.addEventListener('DOMContentLoaded', function () {
  // try one-time feather replace for static parts
  if (typeof feather !== 'undefined') {
    try { feather.replace(); } catch (e) { console.warn('feather.replace() failed', e); }
  }

  // config injected from Django template
  const foDashboardDataUrl = window.foDashboardDataUrl;
  const placeFoTradeUrl = window.placeFoTradeUrl;
  const csrfToken = window.csrfToken;

  // --- Volatility Stock Mapping (Hardcoded for AI CNN scan badges) ---
  const VOLATILITY_STOCK_MAPPING = {
      'TVSMOTOR': 1.63,
      'MARUTI': 1.34,
      'M&M': 1.79,
      'TATAMOTORS':1.85,
      'BAJAJ-AUTO': 1.59,
      'EICHERMOT': 1.46,
      'HEROMOTOCO': 1.60,
      'TIINDIA': 2.22,
      'ASHOKLEY': 1.83,
      'BHARATFORG': 1.97,
      'MRF': 1.44,
      'MOTHERSON': 2.22,
      'SONACOMS': 2.15,
      'BALKRISIND': 1.72,
      'BOSCHLTD': 1.48,
      'TCS': 1.28,
      'INFY': 1.53,
      'HCLTECH': 1.51,
      'WIPRO': 1.63,
      'TECHM': 1.56,
      'LTIM': 1.71,
      'PERSISTENT':2.21,
      'MPHASIS': 1.97,
      'COFORGE': 2.24,
      'OFSS':2.18,
      'ADANIENT': 2.53,
      'APLAPOLLO': 1.81,
      'HINDALCO': 1.73,
      'HINDCOPPER': 2.87,
      'HINDZINC': 2.30,
      'JINDALSTEL': 1.88,
      'JSL': 2.31,
      'JSWSTEEL': 1.53,
      'LLOYDSME': 2.40,
      'NATIONALUM': 2.47,
      'NMDC': 2.03,
      'RATNAMANI':1.73,
      'SAIL': 2.33,
      'TATASTEEL': 1.76,
      'VEDL': 1.96,
      'BAJFINANCE':1.63,
      'BAJAJFINSV': 1.48,
      'HDFCLIFE':1.36,
      'ICICIPRULI':1.46,
      'SBILIFE':1.33,
      'HDFCAMC': 1.83,
      'ICICIGI':1.57,
      'CHOLAFIN': 2.02,
      'MUTHOOTFIN': 1.87,
      'RECLTD':2.33,
      'PFC':2.29,
      'LICHSGFIN': 1.79,
      'SHRIRAMFIN': 2.12,
      'SUNDARMFIN': 2.29,
      'CANFINHOME': 1.82,
      'IIFL': 2.73,
      'MANAPPURAM': 2.25,
      'MOTILALOFS':2.87,
      'CREDITACC': 2.67,
      'POLICYBZR': 2.48,
      'M&MFIN': 1.81,
      'MFSL': 1.59,
      'IEX': 2.98,
      'SBICARD': 1.58,
      'PAYTM': 2.90,
      'YESBANK': 2.19,
      'BANDHANBNK': 2.19,
      'MCX': 2.46,
      'ANGELONE': 2.86,
      'ABCAPITAL': 2.09,
      'RBLBANK': 2.50,
      'CDSL': 2.40,
      'LTF': 1.98,
      'UNIONBANK': 2.21,
      'POONAWALLA': 2.39,
      'BANKINDIA': 2.06,
      'INDIANB':2.01,
      'PEL': 1,
      'HUDCO':2.77,
      'CAMS':2.21,
      'IDFCFIRSTB':1.79,
      'FEDERALBNK': 1.56,
      'AUBANK': 1.97,
      'BSE': 3.30,
      'FORTIS':1.92,
      'LUPIN':1.68,
      'AUROPHARMA': 1.78,
      'SUNPHARMA': 1.25,
      'ALKEM': 1.45,
      'CIPLA': 1.40,
      'BIOCON': 2.05,
      'DRREDDY': 1.30,
      'TORNTPHARM': 1.34,
      'SYNGENE':1.74,
      'ZYDUSLIFE': 1.54,
      'APOLLOHOSP': 1.38,
      'ABBOTINDIA': 1.46,
      'IPCALAB': 1.94,
      'GLENMARK': 1.99,
      'GRANULES': 2.27,
      'DIVISLAB':1.67,
      'MAXHEALTH': 2.14,
      'LAURUSLABS': 2.14,
      'MANKIND': 1.79,
      'MEDANTA': 1.96,
      'JBCHEPHARM':1.71,
      'RAINBOW': 1.96,
      'GLAXO': 2.27,
      'PFIZER': 1.69,
      'POLYMED': 2.46,
      'PPLPHARMA': 2.43,
      'ASTERDM': 2.11,
      'GLAND': 1.89,
      'LALPATHLAB': 1.74,
      'APLLTD': 2.15,
      'NH':1.92,
      'NEULANDLAB': 3.27,
      'AJANTPHARM':1.96,
      'KIMS': 1.83,
      'NATCOPHARM': 2.34,
      'BANKBARODA': 1.83,
      'MAHABANK': 2.28,
      'CANBK': 1.94,
      'PSB': 2.8,
      'CENTRALBK': 2.47,
      'IOB': 2.55,
      'PNB': 1.93,
      'SBIN': 1.37,
      'UCOBANK': 2.45,
      'CROMPTON': 1.70,
      'VGUARD':1.61,
      'TITAN': 1.36,
      'KALYANKJIL':2.69,
      'BATAINDIA': 1.56,
      'DIXON': 2.36,
      'HAVELLS': 1.48,
      'KAJARIACER': 1.79,
      'CERA': 1.93,
      'BLUESTARCO':2.19,
      'PGEL': 3.63,
      'VOLTAS': 1.97,
      'WHIRLPOOL': 2.43,
      'AMBER': 2.83,
      'CENTURYPLY': 1.91,
      'UNITDSPR':1.47,
      'HINDUNILVR': 1.18,
      'DABUR': 1.33,
      'GODREJCP': 1.56,
      'ITC': 1.03,
      'NESTLEIND': 1.28,
      'MARICO':1.35,
      'TATACONSUM':1.41,
      'PATANJALI': 1.76,
      'BRITANNIA': 1.29,
      'UBL': 1.37,
      'VBL': 2,
      'RADICO':1.99,
      'EMAMILTD': 2.07,
      'COLPAL': 1.48,
      'HDFCBANK': 1.10,
      'KOTAKBANK': 1.44,
      'AXISBANK': 1.41,
      'ICICIBANK': 1.11,
      'INDUSINDBK': 2.46,
      'RELIANCE': 1.29,
      'NTPC': 1.49,
      'ONGC': 1.68,
      'POWERGRID':1.53,
      'COALINDIA': 1.48,
      'ADANIPOWER': 3.10,
      'IOC': 1.64,
      'ADANIGREEN': 3.01,
      'BPCL': 1.73,
      'TATAPOWER': 1.68,
      'GAIL': 1.89,
      'ABB': 1.90,
      'ADANIENSOL':2.90,
      'SIEMENS':2.07,
      'PETRONET': 1.70,
      'CESC': 2.17,
      'IGL': 2.19,
      'JSWENERGY': 2.35,
      'OIL': 2.31,
      'MGL': 2.19,
      'POWERINDIA': 3.01,
      'GVT&D': 2.66,
      'AEGISLOG': 3.07,
      'THERMAX': 2.30,
      'CGPOWER': 2.17,
      'BHEL': 2.37,
      'NLCINDIA': 2.55,
      'JPPOWER': 3.11,
      'SUZLON': 2.63,
      'SJVN': 2.46,
      'GSPL': 1.90,
      'CASTROLIND': 2.09,
      'HINDPETRO': 2.10,
      'INOXWIND': 2.95,
      'GUJGASLTD': 1,
      'NHPC': 2.03,
      'BEL': 1.96,
      'NBCC': 2.73,
      'COCHINSHIP': 3.07,
      'SONATSOFTW': 2.81,
      'BHARTIHEXA': 2.20,
      'LTTS': 1.77,
      'INDUSTOWER': 2.09,
      'TATACOMM': 1.86,
      'INTELLECT': 2.89,
      'TATAELXSI': 1.84,
      'TATATECH': 1.59,
      'CYIENT': 2.30,
      'IDEA': 3.53,
      'KPITTECH': 2.33,
      'BSOFT': 2.06,
      'AFFLE': 2.10,
      'HFCL': 2.81,
      'TEJASNET': 2.88,
      'ZENSARTECH':2.38,
      'HAL': 2.07,
      'MAZDOCK': 3.10,
      'BEML': 3,
      'BDL':2.75,
      'SOLARINDS':2.13,
      'GRSE': 3.65,
      'ASTRAMICRO': 2.75,
      'UNIMECH': 2.27,
      'DYNAMATECH': 2.44,
      'DATAPATTNS': 3.15,
      'MTARTECH': 2.61,
      'CYIENTDLM': 2.39,
      'ZENTEC': 3.18,
      'MIDHANI': 2.79,
      'DCXINDIA': 2.92,
      'ZEEL': 2.85,
      'NAZARA': 2.38,
      'DBCORP': 2.46,
      'TIPSMUSIC':2.42,
      'PVRINOX': 1.92,
      'NETWORK18':2.83,
      'HATHWAY': 2.04,
      'SUNTV': 1.89,
      'SAREGAMA': 2.33,
      'BHARTIARTL': 1.29,
      'INDIAMART': 1.90,
      'IRCTC': 1.59,
      'NAUKRI': 1.98,
      'NYKAA': 1.95,
      'SWIGGY': 2.39,
      'ETERNAL':2.38,
      'JUBLFOOD': 1.77,
      'DEVYANI': 2.07,
      'INDHOTEL': 1.85,
      'INDIGO': 1.70,
      'DBREALTY': 3.20,
      'SAPPHIRE': 2.01,
      'TBOTEK': 2.52,
      'EIHOTEL': 2.31,
      'LEMONTREE': 2.20,
      'GMRAIRPORT': 1.92,
      'CHALET': 2.04,
      'BLS': 2.92,
      'WESTLIFE': 2.01,
      'NAM-INDIA': 2.38,
      '360ONE': 2.39,
      'ANANDRATHI': 2.07,
      'NUVAMA': 2.72,
      'ABSLAMC':2.06,
      'UTIAMC': 2.17,
      'KFINTECH': 2.92,
      'ATGL': 3.03,
      'UPL':1.72,
      'COROMANDEL':2.07,
      'DEEPAKNTR': 1.88,
      'EXIDEIND': 1.83,
      'CUMMINSIND': 1.82,
      'POLYCAB': 2.14,
      'TATACHEM': 1.74,
      'ESCORTS': 1.87,
      'SRF': 1.67,
      'PIIND': 1.57,
      'KPRMILL': 2.33,
      'KEI': 2.53,
      'ASTRAL': 1.72,
      'HSCL': 2.48,
      'AIAENG': 1.46,
      'PIDILITIND': 1.16,
      'PAGEIND': 1.54,
      'HONAUT': 1.54,
      'ABREL': 2.56,
      'KAYNES': 2.88,
      'SUPREMEIND':2.15,
      'FLUOROCHEM': 2.03
  };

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

  // Theme Management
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

  // Filter/Sort Logic (Updated: Added 'signal' sort option)
  let currentGainersData = [];
  let currentLosersData = [];
  function applySort() {
    const sortByGainers = sortGainersEl.value;
    const sortByLosers = sortLosersEl.value;
    currentGainersData.sort((a, b) => {
      let valA, valB;
      if (sortByGainers === 'signal') {
        // Multi-level: Signal (O=L) descending first, then change % descending
        const signalA = (typeof a.open === 'number' && a.open > 0 && a.open === a.low) ? 1 : 0;
        const signalB = (typeof b.open === 'number' && b.open > 0 && b.open === b.low) ? 1 : 0;
        if (signalA !== signalB) return signalB - signalA;
        valA = a.change || 0;
        valB = b.change || 0;
      } else {
        valA = sortByGainers === 'change' ? (a.change || 0) : (a.ltp || 0);
        valB = sortByGainers === 'change' ? (b.change || 0) : (b.ltp || 0);
      }
      return valB - valA; // Descending
    });
    currentLosersData.sort((a, b) => {
      let valA, valB;
      if (sortByLosers === 'signal') {
        // Multi-level: Signal (O=H) descending first, then |change| % descending
        const signalA = (typeof a.open === 'number' && a.open > 0 && a.open === a.high) ? 1 : 0;
        const signalB = (typeof b.open === 'number' && b.open > 0 && b.open === b.high) ? 1 : 0;
        if (signalA !== signalB) return signalB - signalA;
        valA = Math.abs(a.change || 0);
        valB = Math.abs(b.change || 0);
      } else {
        valA = sortByLosers === 'change' ? Math.abs(a.change || 0) : (a.ltp || 0);
        valB = sortByLosers === 'change' ? Math.abs(b.change || 0) : (b.ltp || 0);
      }
      return valB - valA; // Descending (abs for losers)
    });
    renderStockList(fnoGainersContainer, currentGainersData, 'gainer');
    renderStockList(fnoLosersContainer, currentLosersData, 'loser');
  }

  if (applySortBtn) {
    applySortBtn.addEventListener('click', applySort);
  }

  // Last Updated
  function updateLastUpdated() {
    if (lastUpdatedEl) {
      lastUpdatedEl.textContent = `Last updated: ${new Date().toLocaleTimeString()}`;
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
    put: createIconSvg('arrow-down-right'),
    chart: createIconSvg('bar-chart-2') // New: Icon for chart button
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

  // --- Efficient stock list renderer (minimal diff) + View Chart Button ---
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
      let signalBadge = '';
      let aiCnnBadge = '';
      const volatility = VOLATILITY_STOCK_MAPPING[stock.symbol] || 0;
      const isHighVolatility = volatility > 2;
      if (type === 'gainer' && stock.open > 0 && stock.open === stock.low) {
        signalBadge = `<span class="signal-badge gainer">O=L</span>`;
        if (isHighVolatility) {
          aiCnnBadge = `<span class="ai-cnn-badge">AI CNN scan</span>`;
        }
      } else if (type === 'loser' && stock.open > 0 && stock.open === stock.high) {
        signalBadge = `<span class="signal-badge loser">O=H</span>`;
        if (isHighVolatility) {
          aiCnnBadge = `<span class="ai-cnn-badge">AI CNN scan</span>`;
        }
      }

      const highLowText = (type === 'gainer') ? `H: ${(stock.high || 0).toFixed(2)}` : `L: ${(stock.low || 0).toFixed(2)}`;

      const wrapper = document.createElement('div');
      wrapper.className = 'stock-card';
      wrapper.setAttribute('data-symbol', stock.symbol);

      // Note: bell is wrapped with .stock-alert-bell so CSS animation can target it
      wrapper.innerHTML = `
        <div class="stock-title">
          <div class="symbol">
            <span class="stock-alert-bell">${INLINE_ICONS.bell}</span>
            <span class="symbol-hover" data-symbol="NSE:${stock.symbol}">${stock.symbol}</span>
            ${signalBadge}${aiCnnBadge}
          </div>
          <span class="stock-change" style="color:${changeColor}; font-weight:600;">${changePrefix}${(stock.change||0).toFixed(2)}%</span>
        </div>
        <p class="stock-info">
          <span class="sector">${stock.sector || ''}</span> | LTP: <span class="stock-ltp">₹${(stock.ltp||0).toFixed(2)}</span> | <span class="stock-highlow">${highLowText}</span>
        </p>
        <div class="actions">
          <!-- Removed Buy, Sell, Call, and Put buttons as requested -->
          <button class="btn btn-chart" data-symbol="${stock.symbol}" onclick="window.open('https://in.tradingview.com/chart/?symbol=NSE:${stock.symbol}', '_blank')">${INLINE_ICONS.chart} View Chart</button>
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

        // IMPORTANT: This line is now correctly using 'high' and 'low' from the normalized data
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

        // manage AI CNN badge
        const existingAiCnn = existingNode.querySelector('.ai-cnn-badge');
        const volatility = VOLATILITY_STOCK_MAPPING[stock.symbol] || 0;
        const isHighVolatility = volatility > 2;
        const shouldAiCnn = shouldSignal && isHighVolatility;
        if (shouldAiCnn && !existingAiCnn) {
          const symDiv = existingNode.querySelector('.symbol');
          if (symDiv) symDiv.insertAdjacentHTML('beforeend', `<span class="ai-cnn-badge">AI CNN scan</span>`);
        } else if (!shouldAiCnn && existingAiCnn) {
          existingAiCnn.remove();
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

      // Update last updated
      updateLastUpdated();
    } catch (err) {
      console.error('Failed to fetch F&O dashboard data:', err);
    } finally {
      isUpdating = false;
    }
  }

  // event delegation for trade buttons (handler remains but now only handles trades if manually triggered elsewhere)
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