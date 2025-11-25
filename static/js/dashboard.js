document.addEventListener('DOMContentLoaded', function() {
    // Make sure the feather icons are replaced on load
    feather.replace();

    // --- GLOBAL CONSTANTS (Defined in dashboard.html script block) ---
    // These constants are loaded from the Django template:
    // const dashboardDataUrl;
    // const placeManualTradeUrl;
    // const squareOffAllUrl;
    // const squareOffTradeUrl;
    // const csrfToken;
    // const getCbTradesDataUrl;
    // const squareOffCbTradeUrl;
    // const getCbdTradesDataUrl; // NEW
    // const squareOffCbdTradeUrl; // NEW
    // const getTrackedLtpUrl, squareOffTrackerUrl, squareOffAllTrackerUrl...

    // --- F&O Stock List (Hardcoded for frontend convenience) ---
    const FNO_STOCKS = [
        "360ONE", "ABB", "APLAPOLLO", "AUBANK", "ADANIENSOL", "ADANIENT", "ADANIGREEN",
        "ADANIPORTS", "ATGL", "ABCAPITAL", "ABFRL", "ALKEM", "AMBER", "AMBUJACEM",
        "ANGELONE", "APOLLOHOSP", "ASHOKLEY", "ASIANPAINT", "ASTRAL", "AUROPHARMA",
        "DMART", "AXISBANK", "BSE", "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV",
        "BANDHANBNK", "BANKBARODA", "BANKINDIA", "BDL", "BEL", "BHARATFORG", "BHEL",
        "BPCL", "BHARTIARTL", "BIOCON", "BLUESTARCO", "BOSCHLTD", "BRITANNIA", "CESC",
        "CGPOWER", "CANBK", "CDSL", "CHOLAFIN", "CIPLA", "COALINDIA", "COFORGE", "COLPAL",
        "CAMS", "CONCOR", "CROMPTON", "CUMMINSIND", "CYIENT", "DLF", "DABUR", "DALBHARAT",
        "DELHIVERY", "DIVISLAB", "DIXON", "DRREDDY", "ETERNAL", "EICHERMOT", "EXIDEIND",
        "NYKAA", "FORTIS", "GAIL", "GMRAIRPORT", "GLENMARK", "GODREJCP", "GODREJPROP",
        "GRANULES", "GRASIM", "HCLTECH", "HDFCAMC", "HDFCBANK", "HDFCLIFE", "HFCL",
        "HAVELLS", "HEROMOTOCO", "HINDALCO", "HAL", "HINDPETRO", "HINDUNILVR", "HINDZINC",
        "HUDCO", "ICICIBANK", "ICICIGI", "ICICIPRULI", "IDFCFIRSTB", "IIFL", "IRB", "ITC",
        "INDIANB", "IEX", "IOC", "IRCTC", "IRFC", "IREDA", "IGL", "INDUSTOWER", "INDUSINDBK",
        "NAUKRI", "INFY", "INOXWIND", "INDIGO", "JSWENERGY", "JSWSTEEL", "JSL", "JINDALSTEL",
        "JIOFIN", "JUBLFOOD", "KEI", "KPITTECH", "KALYANKJIL", "KAYNES", "KFINTECH", "KOTAKBANK",
        "LTF", "LICHSGFIN", "LTIM", "LT", "LAURUSLABS", "LICI", "LODHA", "LUPIN", "M&M",
        "MANAPPURAM", "MANKIND", "MARICO", "MARUTI", "MFSL", "MAXHEALTH", "MAZDOCK", "MPHASIS",
        "MCX", "MUTHOOTFIN", "NBCC", "NCC", "NHPC", "NMDC", "NTPC", "NATIONALUM", "NESTLEIND",
        "NUVAMA", "OBEROIRLTY", "ONGC", "OIL", "PAYTM", "OFSS", "POLICYBZR", "PGEL", "PIIND",
        "PNBHOUSING", "PAGEIND", "PATANJALI", "PERSISTENT", "PETRONET", "PIDILITIND", "PPLPHARMA",
        "POLYCAB", "POONAWALLA", "PFC", "POWERGRID", "PRESTIGE", "PNB", "RBLBANK", "RECLTD",
        "RVNL", "RELIANCE", "SBICARD", "SBILIFE", "SHREECEM", "SJVN", "SRF", "MOTHERSON",
        "SHRIRAMFIN", "SIEMENS", "SOLARINDS", "SONACOMS", "SBIN", "SAIL", "SUNPHARMA",
        "SUPREMEIND", "SUZLON", "SYNGENE", "TATACONSUM", "TITAGARH", "TVSMOTOR", "TATACHEM",
        "TCS", "TATAELXSI", "TATAMOTORS", "TATAPOWER", "TATASTEEL", "TATATECH", "TECHM",
        "FEDERALBNK", "INDHOTEL", "PHOENIXLTD", "TITAN", "TORNTPHARM", "TORNTPOWER", "TRENT",
        "TIINDIA", "UNOMINDA", "UPL", "ULTRACEMCO", "UNIONBANK", "UNITDSPR", "VBL", "VEDL",
        "IDEA", "VOLTAS", "WIPRO", "YESBANK", "ZYDUSLIFE"
    ];

    const VOLATILITY_STOCK_MAPPING = {
        'TVSMOTOR': 1.63, 'MARUTI': 1.34, 'M&M': 1.79, 'TATAMOTORS':1.85, 'BAJAJ-AUTO': 1.59, 'EICHERMOT': 1.46, 'HEROMOTOCO': 1.60, 'TIINDIA': 2.22, 'ASHOKLEY': 1.83, 'BHARATFORG': 1.97, 'BHEL': 2.37, 'BPCL': 1.73, 'BHARTIARTL': 1.29, 'BIOCON': 2.05, 'BLUESTARCO':2.19, 'BOSCHLTD': 1.48, 'BRITANNIA': 1.29, 'CESC': 2.17, 'CGPOWER': 2.17, 'CANBK': 1.94, 'CDSL': 2.40, 'CHOLAFIN': 2.02, 'CIPLA': 1.40, 'COALINDIA': 1.48, 'COFORGE': 2.24, 'COLPAL': 1.48, 'CAMS':2.21, 'CONCOR': 1.76, 'CROMPTON': 1.70, 'CUMMINSIND': 1.82, 'CYIENT': 2.30, 'DLF': 1.79, 'DABUR': 1.33, 'DALBHARAT': 1.99, 'DELHIVERY': 2.50, 'DIVISLAB':1.67, 'DIXON': 2.36, 'DRREDDY': 1.30, 'ETERNAL':2.38, 'EICHERMOT': 1.46, 'EXIDEIND': 1.83, 'NYKAA': 1.95, 'FORTIS':1.92, 'GAIL': 1.89, 'GMRAIRPORT': 1.92, 'GLENMARK': 1.99, 'GODREJCP': 1.56, 'GODREJPROP': 1.88, 'GRANULES': 2.27, 'GRASIM': 1.52, 'HCLTECH': 1.51, 'HDFCAMC': 1.83, 'HDFCBANK': 1.10, 'HDFCLIFE':1.36, 'HFCL': 2.81, 'HAVELLS': 1.48, 'HEROMOTOCO': 1.60, 'HINDALCO': 1.73, 'HAL': 2.07, 'HINDPETRO': 2.10, 'HINDUNILVR': 1.18, 'HINDZINC': 2.30, 'HUDCO':2.77, 'ICICIBANK': 1.11, 'ICICIGI':1.57, 'ICICIPRULI':1.46, 'IDFCFIRSTB':1.79, 'IIFL': 2.73, 'IRB': 2.13, 'ITC': 1.03, 'INDIANB':2.01, 'IEX': 2.98, 'IOC': 1.64, 'IRCTC': 1.59, 'IRFC': 2.22, 'IREDA': 2.52, 'IGL': 2.19, 'INDUSTOWER': 2.09, 'INDUSINDBK': 2.46, 'NAUKRI': 1.98, 'INFY': 1.53, 'INOXWIND': 2.95, 'INDIGO': 1.70, 'JSWENERGY': 2.35, 'JSWSTEEL': 1.53, 'JSL': 2.31, 'JINDALSTEL': 1.88, 'JIOFIN': 2.20, 'JUBLFOOD': 1.77, 'KEI': 2.53, 'KPITTECH': 2.33, 'KALYANKJIL':2.69, 'KAYNES': 2.88, 'KFINTECH': 2.92, 'KOTAKBANK': 1.44, 'LTF': 1.98, 'LICHSGFIN': 1.79, 'LTIM': 1.71, 'LT': 1.45, 'LAURUSLABS': 2.14, 'LICI': 1.72, 'LODHA': 2.30, 'LUPIN':1.68, 'M&M': 1.79, 'MANAPPURAM': 2.25, 'MANKIND': 1.79, 'MARICO':1.35, 'MARUTI': 1.34, 'MFSL': 1.59, 'MAXHEALTH': 2.14, 'MAZDOCK': 3.10, 'MPHASIS': 1.97, 'MCX': 2.46, 'MUTHOOTFIN': 1.87, 'NBCC': 2.73, 'NCC': 2.05, 'NHPC': 2.03, 'NMDC': 2.03, 'NTPC': 1.49, 'NATIONALUM': 2.47, 'NESTLEIND': 1.28, 'NUVAMA': 2.72, 'OBEROIRLTY': 2.02, 'ONGC': 1.68, 'OIL': 2.31, 'PAYTM': 2.90, 'OFSS':2.18, 'POLICYBZR': 2.48, 'PGEL': 3.63, 'PIIND': 1.57, 'PNBHOUSING': 2.38, 'PAGEIND': 1.54, 'PATANJALI': 1.76, 'PERSISTENT':2.21, 'PETRONET': 1.70, 'PIDILITIND': 1.16, 'PPLPHARMA': 2.43, 'POLYCAB': 2.14, 'POONAWALLA': 2.39, 'PFC':2.29, 'POWERGRID':1.53, 'PRESTIGE': 2.01, 'PNB': 1.93, 'RBLBANK': 2.50, 'RECLTD':2.33, 'RVNL': 2.59, 'RELIANCE': 1.29, 'SBICARD': 1.58, 'SBILIFE':1.33, 'SHREECEM': 1.61, 'SJVN': 2.46, 'SRF': 1.67, 'MOTHERSON': 2.22, 'SHRIRAMFIN': 2.12, 'SIEMENS':2.07, 'SOLARINDS':2.13, 'SONACOMS': 2.15, 'SBIN': 1.37, 'SAIL': 2.33, 'SUNPHARMA': 1.25, 'SUPREMEIND':2.15, 'SUZLON': 2.63, 'SYNGENE':1.74, 'TATACONSUM':1.41, 'TITAGARH': 2.55, 'TVSMOTOR': 1.63, 'TATACHEM': 1.74, 'TCS': 1.28, 'TATAELXSI': 1.84, 'TATAMOTORS':1.85, 'TATAPOWER': 1.68, 'TATASTEEL': 1.76, 'TATATECH': 1.59, 'TECHM': 1.56, 'FEDERALBNK': 1.56, 'INDHOTEL': 1.85, 'PHOENIXLTD': 2.10, 'TITAN': 1.36, 'TORNTPHARM': 1.34, 'TORNTPOWER': 1.50, 'TRENT': 1.78, 'TIINDIA': 2.22, 'UNOMINDA': 1.85, 'UPL':1.72, 'ULTRACEMCO': 1.53, 'UNIONBANK': 2.21, 'UNITDSPR':1.47, 'VBL': 2.00, 'VEDL': 1.96, 'IDEA': 3.53, 'VOLTAS': 1.97, 'WIPRO': 1.63, 'YESBANK': 2.19, 'ZYDUSLIFE': 1.54
    };

    // --- R:R Notification State ---
    let notifiedRRs = {}; // { tradeId: '1.50R' } to track the highest R:R notified for each trade

    // --- Sound and Notification Logic ---
    const highSynth = new Tone.Synth({ oscillator: { type: 'sine' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    const lowSynth = new Tone.Synth({ oscillator: { type: 'triangle' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    let soundEnabled = true;

    const bellIcon = document.getElementById('notification-bell');
    if (bellIcon) {
        bellIcon.addEventListener('click', (event) => {
            soundEnabled = !soundEnabled;
            event.currentTarget.classList.toggle('active', soundEnabled);
            event.currentTarget.classList.toggle('muted', !soundEnabled);
            playSound(soundEnabled ? highSynth : lowSynth, 'C4');
        });
    }
    document.body.addEventListener('click', () => Tone.start(), { once: true });

    function playSound(synth, note, duration = '8n') {
        if (!soundEnabled) return;
        synth.triggerAttackRelease(note, duration);
        if (window.navigator && window.navigator.vibrate) {
            window.navigator.vibrate(200);
        }
    }
    
    // --- AJAX Form Submission Handling (General Settings) ---
    document.querySelectorAll('form.ajax-form').forEach(form => {
        form.addEventListener('submit', function(event) {
            event.preventDefault();
            const formData = new FormData(form);
            const url = form.action;
            const feedbackElement = document.getElementById(form.dataset.feedbackId);

            fetch(url, {
                method: 'POST',
                body: formData,
                headers: {
                    'X-CSRFToken': formData.get('csrfmiddlewaretoken'),
                    'X-Requested-With': 'XMLHttpRequest'
                }
            })
            .then(response => {
                const messages = JSON.parse(response.headers.get('X-Messages') || '[]');
                if (messages.length > 0) {
                    const message = messages[0];
                    if (feedbackElement) {
                        feedbackElement.textContent = message.message;
                        feedbackElement.className = `feedback-message ${message.tags}`;
                        setTimeout(() => { feedbackElement.innerHTML = ''; }, 4000);
                    } else {
                        alert(message.message);
                    }
                }
                updateDashboardData();
                updateCbTradesData();
                updateCbdTradesData(); // NEW: Refresh breakdown data
            })
            .catch(error => {
                console.error('AJAX form submission error:', error);
                if (feedbackElement) {
                    feedbackElement.textContent = 'A network error occurred.';
                    feedbackElement.className = 'feedback-message error';
                }
            });
        });
    });

    // --- Superuser Mode Toggle and Unified Manual Trading Logic ---
    const trackingModeSwitch = document.getElementById('tracking-mode-switch');
    const dematContainer = document.getElementById('demat-positions-container');
    const cbContainer = document.getElementById('cb-positions-container');
    const cbdContainer = document.getElementById('cbd-positions-container'); // NEW
    const trackingContainer = document.getElementById('live-tracking-table-container');
    const trackingTableBody = document.querySelector('#live-tracker-trades');
    
    if (cbContainer) {
        cbContainer.style.display = 'block'; 
    }
    if (cbdContainer) { // NEW
        cbdContainer.style.display = 'block';
    }


    if (trackingModeSwitch) {
        trackingModeSwitch.addEventListener('change', function() {
            const isTracking = this.checked;
            if (dematContainer) dematContainer.style.display = isTracking ? 'none' : 'block';
            if (cbContainer) cbContainer.style.display = isTracking ? 'none' : 'block';
            if (cbdContainer) cbdContainer.style.display = isTracking ? 'none' : 'block'; // NEW
            if (trackingContainer) trackingContainer.style.display = isTracking ? 'block' : 'none';
            updateOverallPnl(); 
            if (isTracking) {
                updateTrackedPrices();
            }
        });
    }

    // --- Event Delegation for all action buttons ---
    document.querySelector('.main-content').addEventListener('click', function(event) {
        const button = event.target.closest('button');
        if (!button) return;

        // Manual Trades (CASH/OPTION from scanner)
        if (button.matches('.btn-buy, .btn-sell, .btn-purple') && button.closest('.actions')) {
            event.preventDefault();
            handleManualTrade(button);
        }
        // General Square Off All
        if (button.id === 'square-off-all-btn') {
            event.preventDefault();
            handleSquareOffAll(button);
        }
        // Demat Group Square Off
        if (button.matches('.square-off-demat-btn')) {
            event.preventDefault();
            handleSquareOffIndividual(button);
        }
        // Tracker Square Off
        if (button.matches('.square-off-tracker-btn')) {
            event.preventDefault();
            handleSquareOffTracker(button);
        }
        // CB Trade Square Off (Long Buy)
        if (button.matches('.square-off-cb-btn')) {
            event.preventDefault();
            handleSquareOffCbTrade(button);
        }
        // NEW: CBD Trade Square Off (Short Sell)
        if (button.matches('.square-off-cbd-btn')) {
            event.preventDefault();
            handleSquareOffCbdTrade(button);
        }
    });
    
    // --- Removed CSL Update Listener (CSL feature removed) ---

    // --- Core Action Handlers ---

    function handleManualTrade(button) {
        const form = button.closest('form');
        const payload = {
            symbol: form.querySelector('input[name="symbol"]').value,
            trade_type: form.querySelector('input[name="trade_type"]').value,
            option_type: form.querySelector('input[name="option_type"]')?.value || '',
            transaction_type: form.querySelector('input[name="transaction_type"]').value,
            is_tracking_mode: trackingModeSwitch ? trackingModeSwitch.checked : false
        };

        fetch(placeManualTradeUrl, {
            method: 'POST',
            body: JSON.stringify(payload),
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken }
        })
        .then(response => response.json())
        .then(data => {
            alert(data.message);
            if (data.status === 'ok' && payload.is_tracking_mode) {
                updateTrackedPrices();
            } else if (data.status === 'ok') {
                updateDashboardData();
                updateCbTradesData();
                updateCbdTradesData(); // NEW: Refresh breakdown data
                updateOverallPnl();
            }
        })
        .catch(error => console.error('Error placing manual trade:', error));
    }
    
    // --- CB Trade Square Off Handler (Long Buy, exit SELL) ---
    function handleSquareOffCbTrade(button) {
        const tradeId = button.dataset.id;
        if (!confirm(`Are you sure you want to square off Breakout Trade ${tradeId}?`)) return;
        
        const url = squareOffCbTradeUrl.replace('0', tradeId);
        
        fetchWithButtonState(button, url, { 
            method: 'POST', 
            body: JSON.stringify({ trade_id: tradeId }),
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken } 
        });
    }

    // --- NEW: CBD Trade Square Off Handler (Short Sell, exit BUY) ---
    function handleSquareOffCbdTrade(button) {
        const tradeId = button.dataset.id;
        if (!confirm(`Are you sure you want to square off Breakdown Trade ${tradeId}?`)) return;
        
        const url = squareOffCbdTradeUrl.replace('0', tradeId);
        
        fetchWithButtonState(button, url, { 
            method: 'POST', 
            body: JSON.stringify({ trade_id: tradeId }),
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken } 
        });
    }

    function handleSquareOffAll(button) {
        if (!confirm('Are you sure you want to square off ALL open positions? This action cannot be undone.')) return;
        const isTracking = trackingModeSwitch ? trackingModeSwitch.checked : false;
        const url = isTracking ? squareOffAllTrackerUrl : squareOffAllUrl;
        
        fetchWithButtonState(button, url, { 
            method: 'POST', 
            headers: { 'X-CSRFToken': csrfToken } 
        });
    }

    function handleSquareOffIndividual(button) {
        const groupId = button.dataset.groupId;
        if (!confirm(`Are you sure you want to square off this position group?`)) return;
        const url = squareOffTradeUrl.replace('0', groupId);
        fetchWithButtonState(button, url, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
    }
    
    function handleSquareOffTracker(button) {
        const tradeId = button.dataset.id;
        if (!confirm(`Are you sure you want to square off this tracked position?`)) return;
        const url = squareOffTrackerUrl.replace('0', tradeId);
        fetchWithButtonState(button, url, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
    }

    async function fetchWithButtonState(button, url, options) {
        const originalHtml = button.innerHTML;
        button.disabled = true;
        button.innerHTML = '<i data-feather="loader" class="icon spin"></i> Please wait...';
        feather.replace();
        
        try {
            const response = await fetch(url, options);
            const result = await response.json();
            alert(result.message || 'An unknown error occurred.');
        } catch (error) {
            console.error('Fetch error:', error);
            alert('A network error occurred. Please try again.');
        } finally {
            button.disabled = false;
            button.innerHTML = originalHtml;
            feather.replace();
            updateDashboardData();
            updateCbTradesData(); 
            updateCbdTradesData(); // NEW
            updateOverallPnl();
        }
    }
    
    // --- API Polling Functions ---

    function updateTrackedPrices() {
        if (!trackingModeSwitch || !trackingModeSwitch.checked || !trackingTableBody) return;

        fetch(getTrackedLtpUrl)
            .then(response => response.ok ? response.json() : Promise.reject('Network error'))
            .then(data => {
                if (!trackingTableBody) return;
                trackingTableBody.innerHTML = '';
                if (data.trades && data.trades.length > 0) {
                    data.trades.forEach(trade => {
                        const pnlColor = trade.pnl > 0 ? 'positive-pnl' : (trade.pnl < 0 ? 'negative-pnl' : '');
                        const rowHTML = `
                            <tr>
                                <td>${trade.symbol}</td>
                                <td>${trade.transaction_type} ${trade.trade_type} ${trade.option_type || ''}</td>
                                <td>${trade.quantity}</td>
                                <td>${trade.entry_price.toFixed(2)}</td>
                                <td>${trade.ltp.toFixed(2)}</td>
                                <td class="${pnlColor}">${trade.pnl.toFixed(2)}</td>
                                <td><button class="btn btn-sell square-off-tracker-btn" data-id="${trade.id}">Square Off</button></td>
                            </tr>`;
                        trackingTableBody.insertAdjacentHTML('beforeend', rowHTML);
                    });
                } else {
                    trackingTableBody.innerHTML = '<tr><td colspan="7" class="empty-state">No active tracked positions.</td></tr>';
                }
                feather.replace();
            })
            .catch(error => {
                console.error('Error fetching tracked prices:', error);
                if (trackingTableBody) trackingTableBody.innerHTML = '<tr><td colspan="7" class="empty-state">Error loading live data.</td></tr>';
            });
    }

    async function updateDashboardData() {
        try {
            const response = await fetch(dashboardDataUrl);
            const data = await response.json();
            renderStockList('top-gaining-stocks', data.top_gainers, 'gainer');
            renderStockList('top-losing-stocks', data.top_losers, 'loser');
            renderSectorList('top-gaining-sectors', data.top_sectors);
            renderSectorList('top-losing-sectors', data.bottom_sectors);
            renderOpenPositions(data.grouped_trades);

            if (data.algotrades) renderAlgoTrades(data.algotrades);
            if (data.simulation_trades) renderSimulationTrades(data.simulation_trades);
            if (data.simulation_summary) updateSimulationSummary(data.simulation_summary);

        } catch (error) {
            console.error("Failed to fetch dashboard data:", error);
        }
    }
    
    // --- Breakout Cash Trades Polling and Rendering (Long Buy) ---
    async function updateCbTradesData() {
        const container = document.getElementById('cb-trades-body');
        if (!container) return;

        try {
            const response = await fetch(getCbTradesDataUrl);
            const data = await response.json();

            if (data.open_trades.length === 0) {
                container.innerHTML = '<tr><td colspan="6" class="empty-state">No active breakout cash trades.</td></tr>';
                return;
            }
            
            let content = '';
            data.open_trades.forEach(trade => {
                const pnlClass = trade.pnl > 0 ? 'positive-pnl' : (trade.pnl < 0 ? 'negative-pnl' : 'zero-pnl');
                const pnlText = `₹${trade.pnl.toFixed(2)}`;
                const rrText = `${trade.current_rr.toFixed(2)}:1`;
                
                // Determine R:R milestone for highlighting/sound (Hardcoded TSL logic)
                let rrHighlightClass = '';
                let rrMilestoneHit = ''; // '1.25R' or '1.50R'
                
                if (trade.rr_status === '1.50R') {
                     rrHighlightClass = 'highlight-rr-1-50';
                     rrMilestoneHit = '1.50R';
                } else if (trade.rr_status === '1.25R') {
                     rrHighlightClass = 'highlight-rr-1-25';
                     rrMilestoneHit = '1.25R';
                }

                // Check for notification (only trigger if current milestone is higher than the last notified one)
                const lastNotified = notifiedRRs[trade.id] || '0R';
                const currentMilestoneRank = ['0R', '1.25R', '1.50R'].indexOf(rrMilestoneHit);
                const lastMilestoneRank = ['0R', '1.25R', '1.50R'].indexOf(lastNotified);

                if (currentMilestoneRank > lastMilestoneRank) {
                    playSound(highSynth, 'G5', '4n'); // Bell sound and vibration
                    notifiedRRs[trade.id] = rrMilestoneHit; // Update state
                }
                
                // REMOVED CSL COLUMNS
                content += `
                    <tr data-trade-id="${trade.id}" class="${trade.status.toLowerCase().replace(' ', '-')}">
                        <td><span class="symbol-hover" data-symbol="NSE:${trade.symbol}">${trade.symbol}</span></td>
                        <td>${trade.quantity}</td>
                        <td>
                            E: ${trade.entry_price ? trade.entry_price.toFixed(2) : 'N/A'}<br>
                            SL: ${trade.stop_level.toFixed(2)}<br>
                            Tgt: ${trade.target_level.toFixed(2)}
                        </td>
                        <td>₹${trade.ltp.toFixed(2)}</td>
                        <td class="${pnlClass}">
                            ${pnlText} (<strong class="${rrHighlightClass}">${rrText}</strong>)
                        </td>
                        <td>
                            ${trade.status === 'OPEN' ? 
                                `<button class="btn btn-sell square-off-cb-btn" data-id="${trade.id}"><i data-feather="x-circle" class="icon"></i> Exit</button>` : 
                                `(${trade.status_display})`
                            }
                            <a href="https://www.tradingview.com/chart/?symbol=NSE:${trade.symbol}" target="_blank" class="btn btn-secondary btn-chart-mini"><i data-feather="bar-chart-2" class="icon"></i></a>
                        </td>
                    </tr>
                `;
            });
            container.innerHTML = content;
            feather.replace();
            
        } catch (error) {
            console.error("Failed to fetch Cash Breakout trades:", error);
            container.innerHTML = '<tr><td colspan="6" class="empty-state">Error loading live breakout data.</td></tr>';
        }
    }
    
    // --- NEW: Breakdown Cash Trades Polling and Rendering (Short Sell) ---
    async function updateCbdTradesData() {
        const container = document.getElementById('cbd-trades-body');
        if (!container) return;

        try {
            const response = await fetch(getCbdTradesDataUrl);
            const data = await response.json();

            if (data.open_trades.length === 0) {
                container.innerHTML = '<tr><td colspan="6" class="empty-state">No active breakdown cash trades.</td></tr>';
                return;
            }
            
            let content = '';
            data.open_trades.forEach(trade => {
                const pnlClass = trade.pnl > 0 ? 'positive-pnl' : (trade.pnl < 0 ? 'negative-pnl' : 'zero-pnl');
                const pnlText = `₹${trade.pnl.toFixed(2)}`;
                const rrText = `${trade.current_rr.toFixed(2)}:1`;
                
                // Determine R:R milestone for highlighting/sound (Hardcoded TSL logic)
                let rrHighlightClass = '';
                let rrMilestoneHit = ''; 
                
                if (trade.current_rr >= 1.5) {
                     rrHighlightClass = 'highlight-rr-1-50';
                     rrMilestoneHit = '1.50R';
                } else if (trade.current_rr >= 1.25) {
                     rrHighlightClass = 'highlight-rr-1-25';
                     rrMilestoneHit = '1.25R';
                }

                // Notification check
                const lastNotified = notifiedRRs[trade.id] || '0R';
                const currentMilestoneRank = ['0R', '1.25R', '1.50R'].indexOf(rrMilestoneHit);
                const lastMilestoneRank = ['0R', '1.25R', '1.50R'].indexOf(lastNotified);

                if (currentMilestoneRank > lastMilestoneRank) {
                    playSound(highSynth, 'G5', '4n');
                    notifiedRRs[trade.id] = rrMilestoneHit;
                }
                
                content += `
                    <tr data-trade-id="${trade.id}" class="${trade.status.toLowerCase().replace(' ', '-')}">
                        <td><span class="symbol-hover" data-symbol="NSE:${trade.symbol}">${trade.symbol}</span></td>
                        <td>${trade.quantity}</td>
                        <td>
                            E: ${trade.entry_price ? trade.entry_price.toFixed(2) : 'N/A'}<br>
                            SL: ${trade.stop_level.toFixed(2)}<br>
                            Tgt: ${trade.target_level.toFixed(2)}
                        </td>
                        <td>₹${trade.ltp.toFixed(2)}</td>
                        <td class="${pnlClass}">
                            ${pnlText} (<strong class="${rrHighlightClass}">${rrText}</strong>)
                        </td>
                        <td>
                            ${trade.status === 'OPEN' ? 
                                `<button class="btn btn-buy square-off-cbd-btn" data-id="${trade.id}"><i data-feather="x-circle" class="icon"></i> Exit</button>` : 
                                `(${trade.status_display})`
                            }
                            <a href="https://www.tradingview.com/chart/?symbol=NSE:${trade.symbol}" target="_blank" class="btn btn-secondary btn-chart-mini"><i data-feather="bar-chart-2" class="icon"></i></a>
                        </td>
                    </tr>
                `;
            });
            container.innerHTML = content;
            feather.replace();
            
        } catch (error) {
            console.error("Failed to fetch Cash Breakdown trades:", error);
            container.innerHTML = '<tr><td colspan="6" class="empty-state">Error loading live breakdown data.</td></tr>';
        }
    }

    // --- Rendering / helper functions (Unchanged) ---

    function renderStockList(containerId, items, type) {
        const container = document.getElementById(containerId);
        if (!container) return;
        let content = '';
        if (items && items.length > 0) {
            items.forEach(stock => {
                const changeColor = type === 'gainer' ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
                const changePrefix = type === 'gainer' ? '+' : '';
                const highLowText = type === 'gainer' ? `H: ${stock.high}` : `L: ${stock.low}`;
                const fnoIndicator = FNO_STOCKS.includes(stock.symbol) ? `<span class="fno-badge">F&O</span>` : '';
                let signalIndicator = '';
                const volatility = VOLATILITY_STOCK_MAPPING[stock.symbol] || 0;
                const isHighVolatility = volatility > 2;
                if (type === 'gainer' && stock.open > 0 && stock.open === stock.low) {
                    signalIndicator = `<span class="signal-badge gainer">O=L</span>`;
                    if (isHighVolatility) {
                        signalIndicator += `<span class="ai-cnn-badge">AI CNN scan</span>`;
                    }
                } else if (type === 'loser' && stock.open > 0 && stock.open === stock.high) {
                    signalIndicator = `<span class="signal-badge loser">O=H</span>`;
                    if (isHighVolatility) {
                        signalIndicator += `<span class="ai-cnn-badge">AI CNN scan</span>`;
                    }
                }

                content += `
                    <div class="stock-card" data-symbol="${stock.symbol}">
                        <div class="stock-title">
                            <div class="symbol">
                                <i data-feather="bell" class="icon stock-alert-bell"></i>
                                <span class="symbol-hover" data-symbol="NSE:${stock.symbol}">${stock.symbol}</span>${fnoIndicator}${signalIndicator}
                            </div>
                            <span style="color: ${changeColor}; font-weight: 600;">${changePrefix}${stock.change.toFixed(2)}%</span>
                        </div>
                        <p class="stock-info">
                            <span class="sector">${stock.sector}</span> | LTP: ₹${stock.ltp} | ${highLowText}
                        </p>
                        <div class="actions">
                            <form class="trade-form" method="post">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="transaction_type" value="${type === 'gainer' ? 'BUY' : 'SELL'}">
                                <input type="hidden" name="trade_type" value="CASH">
                                <button type="submit" class="btn ${type === 'gainer' ? 'btn-buy' : 'btn-sell'}"><i data-feather="dollar-sign" class="icon"></i>Cash</button>
                            </form>
                            <form class="trade-form" method="post">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="option_type" value="${type === 'gainer' ? 'CE' : 'PE'}">
                                <input type="hidden" name="transaction_type" value="BUY">
                                <input type="hidden" name="trade_type" value="OPTION">
                                <button type="submit" class="btn btn-purple"><i data-feather="file-text" class="icon"></i>${type === 'gainer' ? 'Call' : 'Put'}</button>
                            </form>
                            <a href="https://www.tradingview.com/chart/?symbol=NSE:${stock.symbol}" target="_blank" class="btn btn-secondary"><i data-feather="bar-chart-2" class="icon"></i>Chart</a>
                        </div>
                    </div>`;
            });
        } else {
            content = '<p class="empty-state">Market Closed or No Data.</p>';
        }
        container.innerHTML = content;
        feather.replace();
    }

    function renderSectorList(containerId, items) {
        const container = document.getElementById(containerId);
        if (!container) return;
        let content = '';
        if (items && items.length > 0) {
            items.forEach(sector => {
                const isPositive = sector.change >= 0;
                const changeColor = isPositive ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
                const changePrefix = isPositive ? '+' : '';
                content += `
                    <div class="list-item">
                        <span class="name">${sector.symbol}</span>
                        <span class="change" style="color: ${changeColor};">${changePrefix}${sector.change.toFixed(2)}%</span>
                    </div>`;
            });
        } else {
            content = '<p class="empty-state">Market Closed or No Data.</p>';
        }
        container.innerHTML = content;
    }
    
    function renderOpenPositions(grouped_trades) {
        const container = document.getElementById('open-positions-container');
        if (!container) return;
        let content = `
            <table>
                <thead>
                    <tr>
                        <th>Symbol(s)</th><th>Type</th><th>Qty</th><th>Entry Price</th><th>P&L</th><th>Action</th>
                    </tr>
                </thead>
                <tbody>`;

        if (grouped_trades && Object.keys(grouped_trades).length > 0) {
            for (const groupId in grouped_trades) {
                const group = grouped_trades[groupId];
                const trades = group.trades;
                const totalPnl = group.pnl;
                const pnlClass = totalPnl >= 0 ? 'positive-pnl' : 'negative-pnl';

                content += `
                    <tr>
                        <td>${trades.map(t => `<div>${t.symbol}</div>`).join('')}</td>
                        <td>${trades.map(t => `<div>${t.transaction_type}</div>`).join('')}</td>
                        <td>${trades.map(t => `<div>${t.quantity}</div>`).join('')}</td>
                        <td>${trades.map(t => `<div>₹${t.entry_price.toFixed(2)}</div>`).join('')}</td>
                        <td class="${pnlClass}" style="font-weight: 600;">₹${totalPnl.toFixed(2)}</td>
                        <td>
                            <button class="btn btn-square-off square-off-demat-btn" data-group-id="${groupId}">
                                <i data-feather="x-circle" class="icon"></i> Square Off
                            </button>
                        </td>
                    </tr>`;
            }
        } else {
            content += '<tr><td colspan="6" class="empty-state">You have no open positions.</td></tr>';
        }
        
        content += '</tbody></table>';
        container.innerHTML = content;
        feather.replace();
    }
    
    function renderAlgoTrades(trades) {
        const container = document.getElementById('algotrades-table-container');
        if (!container) return;
        let content = `
            <table>
                <thead><tr><th>Symbol</th><th>Type</th><th>Entry</th><th>Status</th><th>P&L</th></tr></thead>
                <tbody>`;
        if (trades && trades.length > 0) {
            trades.forEach(trade => {
                const pnlClass = trade.pnl >= 0 ? 'positive-pnl' : 'negative-pnl';
                content += `
                    <tr>
                        <td>${trade.symbol}</td>
                        <td>${trade.transaction_type}</td>
                        <td>${trade.entry_price.toFixed(2)}</td>
                        <td>${trade.status}</td>
                        <td class="${pnlClass}">${trade.pnl.toFixed(2)}</td>
                    </tr>`;
            });
        } else {
            content += '<tr><td colspan="5" class="empty-state">No algorithmic trades found.</td></tr>';
        }
        content += '</tbody></table>';
        container.innerHTML = content;
    }

    function renderSimulationTrades(trades) {
        const container = document.getElementById('simulation-trades-container');
        if (!container) return;
        let content = `
            <table>
                <thead><tr><th>Symbol</th><th>Type</th><th>Entry</th><th>Exit</th><th>P&L</th><th>Status</th><th>Reason</th></tr></thead>
                <tbody>`;
        if (trades && trades.length > 0) {
            trades.forEach(trade => {
                const pnlClass = trade.pnl >= 0 ? 'positive-pnl' : 'negative-pnl';
                content += `
                    <tr>
                        <td>${trade.symbol}</td>
                        <td>${trade.option_type}</td>
                        <td>${trade.entry_price.toFixed(2)}</td>
                        <td>${trade.exit_price ? trade.exit_price.toFixed(2) : 'N/A'}</td>
                        <td class="${pnlClass}">${trade.pnl.toFixed(2)}</td>
                        <td>${trade.status}</td>
                        <td>${trade.exit_reason || 'N/A'}</td>
                    </tr>`;
            });
        } else {
            content += '<tr><td colspan="7" class="empty-state">No simulation trades found.</td></tr>';
        }
        content += '</tbody></table>';
        container.innerHTML = content;
    }

    function updateSimulationSummary(summary) {
        const container = document.getElementById('simulation-summary-card');
        if (!container) return;
        const pnlClass = summary.total_pnl >= 0 ? 'positive-pnl' : 'negative-pnl';
        container.innerHTML = `
            <div class="stat-grid">
                <div class="stat-item"><h4>Total P&L</h4><p class="${pnlClass}">₹${summary.total_pnl.toFixed(2)}</p></div>
                <div class="stat-item"><h4>Wins</h4><p class="positive-pnl">${summary.wins}</p></div>
                <div class="stat-item"><h4>Losses</h4><p class="negative-pnl">${summary.losses}</p></div>
            </div>`;
    }
    
    async function updateOverallPnl() {
        const pnlValueEl = document.getElementById('overall-pnl-value');
        if (!pnlValueEl) return;
        const isTracking = trackingModeSwitch ? trackingModeSwitch.checked : false;
        const url = isTracking ? getTrackedLtpUrl : dashboardDataUrl;
        
        try {
            const response = await fetch(url);
            const data = await response.json();
            
            let pnl;
            if (isTracking) {
                pnl = data.total_pnl;
            } else {
                let totalPnlFromTrades = 0;
                for (const groupId in data.grouped_trades) {
                    totalPnlFromTrades += data.grouped_trades[groupId].pnl;
                }
                
                // Fetch realized P&L from both CB and CBD engines and add them to unrealized P&L
                const cbRealizedPnl = (await (await fetch(getCbTradesDataUrl)).json()).total_realized_pnl || 0.0;
                const cbdRealizedPnl = (await (await fetch(getCbdTradesDataUrl)).json()).total_realized_pnl || 0.0; // NEW
                
                pnl = totalPnlFromTrades + cbRealizedPnl + cbdRealizedPnl;
            }

            pnlValueEl.textContent = `₹${pnl.toFixed(2)}`;
            pnlValueEl.className = 'pnl-value';
            if (pnl > 0) pnlValueEl.classList.add('positive-pnl');
            else if (pnl < 0) pnlValueEl.classList.add('negative-pnl');
        } catch (error) {
            console.error("Failed to fetch overall P&L:", error);
            pnlValueEl.textContent = 'Error';
        }
    }

    // --- Start all polling loops ---
    updateDashboardData();
    updateCbTradesData(); 
    updateCbdTradesData(); // NEW
    updateOverallPnl();
    
    setInterval(updateDashboardData, 5000);
    setInterval(updateCbTradesData, 3000);
    setInterval(updateCbdTradesData, 3000); // NEW
    setInterval(updateOverallPnl, 3000);

    if (trackingModeSwitch) {
        setInterval(updateTrackedPrices, 3000);
    }
});