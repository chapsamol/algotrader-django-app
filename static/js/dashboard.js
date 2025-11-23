document.addEventListener('DOMContentLoaded', function() {
    // Make sure the feather icons are replaced on load
    feather.replace();

    // --- GLOBAL CONSTANTS (from dashboard.html script block) ---
    // Assuming the following variables are defined in dashboard.html:
    // const dashboardDataUrl = "{% url 'get_dashboard_data' %}";
    // const placeManualTradeUrl = "{% url 'place_manual_trade' %}";
    // const squareOffAllUrl = "{% url 'square_off_all_trades' %}";
    // const squareOffTradeUrl = "{% url 'square_off_trade' '0' %}";
    // const csrfToken = "{{ csrf_token }}";
    // const getCbTradesDataUrl = "{% url 'get_cb_trades_data' %}";
    // const squareOffCbTradeUrl = "{% url 'square_off_cb_trade' '0' %}";
    // const updateCslSettingsUrl = "{% url 'update_csl_settings' '0' %}";
    // const getTrackedLtpUrl, squareOffTrackerUrl, squareOffAllTrackerUrl...
    // const FNO_STOCKS, VOLATILITY_STOCK_MAPPING...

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
        'TVSMOTOR': 1.63, 'MARUTI': 1.34, 'M&M': 1.79, 'TATAMOTORS':1.85, 'BAJAJ-AUTO': 1.59, 'EICHERMOT': 1.46, 'HEROMOTOCO': 1.60, 'TIINDIA': 2.22, 'ASHOKLEY': 1.83, 'BHARATFORG': 1.97, 'MRF': 1.44, 'MOTHERSON': 2.22, 'SONACOMS': 2.15, 'BALKRISIND': 1.72, 'BOSCHLTD': 1.48, 'TCS': 1.28, 'INFY': 1.53, 'HCLTECH': 1.51, 'WIPRO': 1.63, 'TECHM': 1.56, 'LTIM': 1.71, 'PERSISTENT':2.21, 'MPHASIS': 1.97, 'COFORGE': 2.24, 'OFSS':2.18, 'ADANIENT': 2.53, 'APLAPOLLO': 1.81, 'HINDALCO': 1.73, 'HINDCOPPER': 2.87, 'HINDZINC': 2.30, 'JINDALSTEL': 1.88, 'JSL': 2.31, 'JSWSTEEL': 1.53, 'LLOYDSME': 2.40, 'NATIONALUM': 2.47, 'NMDC': 2.03, 'RATNAMANI':1.73, 'SAIL': 2.33, 'TATASTEEL': 1.76, 'VEDL': 1.96, 'BAJFINANCE':1.63, 'BAJAJFINSV': 1.48, 'HDFCLIFE':1.36, 'ICICIPRULI':1.46, 'SBILIFE':1.33, 'HDFCAMC': 1.83, 'ICICIGI':1.57, 'CHOLAFIN': 2.02, 'MUTHOOTFIN': 1.87, 'RECLTD':2.33, 'PFC':2.29, 'LICHSGFIN': 1.79, 'SHRIRAMFIN': 2.12, 'SUNDARMFIN': 2.29, 'CANFINHOME': 1.82, 'IIFL': 2.73, 'MANAPPURAM': 2.25, 'MOTILALOFS':2.87, 'CREDITACC': 2.67, 'POLICYBZR': 2.48, 'M&MFIN': 1.81, 'MFSL': 1.59, 'IEX': 2.98, 'SBICARD': 1.58, 'PAYTM': 2.90, 'YESBANK': 2.19, 'BANDHANBNK': 2.19, 'MCX': 2.46, 'ANGELONE': 2.86, 'ABCAPITAL': 2.09, 'RBLBANK': 2.50, 'CDSL': 2.40, 'LTF': 1.98, 'UNIONBANK': 2.21, 'POONAWALLA': 2.39, 'BANKINDIA': 2.06, 'INDIANB':2.01, 'PEL': 1, 'HUDCO':2.77, 'CAMS':2.21, 'IDFCFIRSTB':1.79, 'FEDERALBNK': 1.56, 'AUBANK': 1.97, 'BSE': 3.30, 'FORTIS':1.92, 'LUPIN':1.68, 'AUROPHARMA': 1.78, 'SUNPHARMA': 1.25, 'ALKEM': 1.45, 'CIPLA': 1.40, 'BIOCON': 2.05, 'DRREDDY': 1.30, 'TORNTPHARM': 1.34, 'SYNGENE':1.74, 'ZYDUSLIFE': 1.54, 'APOLLOHOSP': 1.38, 'ABBOTINDIA': 1.46, 'IPCALAB': 1.94, 'GLENMARK': 1.99, 'GRANULES': 2.27, 'DIVISLAB':1.67, 'MAXHEALTH': 2.14, 'LAURUSLABS': 2.14, 'MANKIND': 1.79, 'MEDANTA': 1.96, 'JBCHEPHARM':1.71, 'RAINBOW': 1.96, 'GLAXO': 2.27, 'PFIZER': 1.69, 'POLYMED': 2.46, 'PPLPHARMA': 2.43, 'ASTERDM': 2.11, 'GLAND': 1.89, 'LALPATHLAB': 1.74, 'APLLTD': 2.15, 'NH':1.92, 'NEULANDLAB': 3.27, 'AJANTPHARM':1.96, 'KIMS': 1.83, 'NATCOPHARM': 2.34, 'BANKBARODA': 1.83, 'MAHABANK': 2.28, 'CANBK': 1.94, 'PSB': 2.8, 'CENTRALBK': 2.47, 'IOB': 2.55, 'PNB': 1.93, 'SBIN': 1.37, 'UCOBANK': 2.45, 'CROMPTON': 1.70, 'VGUARD':1.61, 'TITAN': 1.36, 'KALYANKJIL':2.69, 'BATAINDIA': 1.56, 'DIXON': 2.36, 'HAVELLS': 1.48, 'KAJARIACER': 1.79, 'CERA': 1.93, 'BLUESTARCO':2.19, 'PGEL': 3.63, 'VOLTAS': 1.97, 'WHIRLPOOL': 2.43, 'AMBER': 2.83, 'CENTURYPLY': 1.91, 'UNITDSPR':1.47, 'HINDUNILVR': 1.18, 'DABUR': 1.33, 'GODREJCP': 1.56, 'ITC': 1.03, 'NESTLEIND': 1.28, 'MARICO':1.35, 'TATACONSUM':1.41, 'PATANJALI': 1.76, 'BRITANNIA': 1.29, 'UBL': 1.37, 'VBL': 2, 'RADICO':1.99, 'EMAMILTD': 2.07, 'COLPAL': 1.48, 'HDFCBANK': 1.10, 'KOTAKBANK': 1.44, 'AXISBANK': 1.41, 'ICICIBANK': 1.11, 'INDUSINDBK': 2.46, 'RELIANCE': 1.29, 'NTPC': 1.49, 'ONGC': 1.68, 'POWERGRID':1.53, 'COALINDIA': 1.48, 'ADANIPOWER': 3.10, 'IOC': 1.64, 'ADANIGREEN': 3.01, 'BPCL': 1.73, 'TATAPOWER': 1.68, 'GAIL': 1.89, 'ABB': 1.90, 'ADANIENSOL':2.90, 'SIEMENS':2.07, 'PETRONET': 1.70, 'CESC': 2.17, 'IGL': 2.19, 'JSWENERGY': 2.35, 'OIL': 2.31, 'MGL': 2.19, 'POWERINDIA': 3.01, 'GVT&D': 2.66, 'AEGISLOG': 3.07, 'THERMAX': 2.30, 'CGPOWER': 2.17, 'BHEL': 2.37, 'NLCINDIA': 2.55, 'JPPOWER': 3.11, 'SUZLON': 2.63, 'SJVN': 2.46, 'GSPL': 1.90, 'CASTROLIND': 2.09, 'HINDPETRO': 2.10, 'INOXWIND': 2.95, 'GUJGASLTD': 1, 'NHPC': 2.03, 'BEL': 1.96, 'NBCC': 2.73, 'COCHINSHIP': 3.07, 'SONATSOFTW': 2.81, 'BHARTIHEXA': 2.20, 'LTTS': 1.77, 'INDUSTOWER': 2.09, 'TATACOMM': 1.86, 'INTELLECT': 2.89, 'TATAELXSI': 1.84, 'TATATECH': 1.59, 'CYIENT': 2.30, 'IDEA': 3.53, 'KPITTECH': 2.33, 'BSOFT': 2.06, 'AFFLE': 2.10, 'HFCL': 2.81, 'TEJASNET': 2.88, 'ZENSARTECH':2.38, 'HAL': 2.07, 'MAZDOCK': 3.10, 'BEML': 3, 'BDL':2.75, 'SOLARINDS':2.13, 'GRSE': 3.65, 'ASTRAMICRO': 2.75, 'UNIMECH': 2.27, 'DYNAMATECH': 2.44, 'DATAPATTNS': 3.15, 'MTARTECH': 2.61, 'CYIENTDLM': 2.39, 'ZENTEC': 3.18, 'MIDHANI': 2.79, 'DCXINDIA': 2.92, 'ZEEL': 2.85, 'NAZARA': 2.38, 'DBCORP': 2.46, 'TIPSMUSIC':2.42, 'PVRINOX': 1.92, 'NETWORK18':2.83, 'HATHWAY': 2.04, 'SUNTV': 1.89, 'SAREGAMA': 2.33, 'BHARTIARTL': 1.29, 'INDIAMART': 1.90, 'IRCTC': 1.59, 'NAUKRI': 1.98, 'NYKAA': 1.95, 'SWIGGY': 2.39, 'ETERNAL':2.38, 'JUBLFOOD': 1.77, 'DEVYANI': 2.07, 'INDHOTEL': 1.85, 'INDIGO': 1.70, 'DBREALTY': 3.20, 'SAPPHIRE': 2.01, 'TBOTEK': 2.52, 'EIHOTEL': 2.31, 'LEMONTREE': 2.20, 'GMRAIRPORT': 1.92, 'CHALET': 2.04, 'BLS': 2.92, 'WESTLIFE': 2.01, 'NAM-INDIA': 2.38, '360ONE': 2.39, 'ANANDRATHI': 2.07, 'NUVAMA': 2.72, 'ABSLAMC':2.06, 'UTIAMC': 2.17, 'KFINTECH': 2.92, 'ATGL': 3.03, 'UPL':1.72, 'COROMANDEL':2.07, 'DEEPAKNTR': 1.88, 'EXIDEIND': 1.83, 'CUMMINSIND': 1.82, 'POLYCAB': 2.14, 'TATACHEM': 1.74, 'ESCORTS': 1.87, 'SRF': 1.67, 'PIIND': 1.57, 'KPRMILL': 2.33, 'KEI': 2.53, 'ASTRAL': 1.72, 'HSCL': 2.48, 'AIAENG': 1.46, 'PIDILITIND': 1.16, 'PAGEIND': 1.54, 'HONAUT': 1.54, 'ABREL': 2.56, 'KAYNES': 2.88, 'SUPREMEIND':2.15, 'FLUOROCHEM': 2.03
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
    const trackingContainer = document.getElementById('live-tracking-table-container');
    const trackingTableBody = document.querySelector('#live-tracker-trades');
    
    if (cbContainer) {
        cbContainer.style.display = 'block'; 
    }

    if (trackingModeSwitch) {
        trackingModeSwitch.addEventListener('change', function() {
            const isTracking = this.checked;
            if (dematContainer) dematContainer.style.display = isTracking ? 'none' : 'block';
            if (cbContainer) cbContainer.style.display = isTracking ? 'none' : 'block';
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
        // CB Trade Square Off
        if (button.matches('.square-off-cb-btn')) {
            event.preventDefault();
            handleSquareOffCbTrade(button);
        }
    });
    
    // --- Event Delegation for CSL Toggle and Select ---
    document.querySelector('.main-content').addEventListener('change', function(event) {
        const target = event.target;
        if (target.matches('.csl-toggle') || target.matches('.csl-setting-select')) {
            const tradeId = target.closest('tr').dataset.tradeId;
            handleCslUpdate(tradeId);
        }
    });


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
                updateOverallPnl();
            }
        })
        .catch(error => console.error('Error placing manual trade:', error));
    }
    
    // --- NEW: CSL Update Handler ---
    function handleCslUpdate(tradeId) {
        const row = document.querySelector(`#cb-trades-table tr[data-trade-id="${tradeId}"]`);
        if (!row) return;

        const isEnabled = row.querySelector('.csl-toggle').checked;
        const setting = row.querySelector('.csl-setting-select').value;
        
        const url = updateCslSettingsUrl.replace('0', tradeId);
        
        const payload = {
            is_cost_sl_enabled: isEnabled,
            cost_sl_setting: setting,
        };

        fetch(url, {
            method: 'POST',
            body: JSON.stringify(payload),
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken }
        })
        .then(response => response.json())
        .then(data => {
            if (data.status !== 'ok') {
                alert('Failed to save CSL setting: ' + (data.message || 'Unknown Error'));
            }
            const selectEl = row.querySelector('.csl-setting-select');
            if (selectEl) {
                selectEl.disabled = !isEnabled;
            }
        })
        .catch(error => console.error('Error updating CSL:', error));
    }
    
    // --- NEW: CB Trade Square Off Handler ---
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
            renderSectorList('top-falling-sectors', data.bottom_sectors);
            renderOpenPositions(data.grouped_trades);

            if (data.algotrades) renderAlgoTrades(data.algotrades);
            if (data.simulation_trades) renderSimulationTrades(data.simulation_trades);
            if (data.simulation_summary) updateSimulationSummary(data.simulation_summary);

        } catch (error) {
            console.error("Failed to fetch dashboard data:", error);
        }
    }
    
    // --- NEW: Breakout Cash Trades Polling and Rendering (FROM code2; preserved R:R logic) ---
    async function updateCbTradesData() {
        const container = document.getElementById('cb-trades-body');
        const tableContainer = document.getElementById('cb-positions-container');
        if (!container || !tableContainer) return;

        try {
            const response = await fetch(getCbTradesDataUrl);
            const data = await response.json();

            if (data.open_trades.length === 0) {
                container.innerHTML = '<tr><td colspan="9" class="empty-state">No active breakout cash trades.</td></tr>';
                return;
            }
            
            let content = '';
            data.open_trades.forEach(trade => {
                const pnlClass = trade.pnl > 0 ? 'positive-pnl' : (trade.pnl < 0 ? 'negative-pnl' : 'zero-pnl');
                const pnlText = `₹${trade.pnl.toFixed(2)}`;
                const rrText = `${trade.current_rr.toFixed(2)}:1`;
                const cslEnabled = trade.is_cost_sl_enabled;
                
                // Determine R:R milestone for highlighting/sound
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
                
                // Create CSL Select Options
                let cslOptions = '';
                trade.csl_choices.forEach(choice => {
                    const value = choice[0];
                    const label = choice[1];
                    const selected = trade.cost_sl_setting === value ? 'selected' : '';
                    cslOptions += `<option value="${value}" ${selected}>${label}</option>`;
                });
                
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
                            <div class="csl-control-group">
                                <label class="switch switch-small">
                                    <input type="checkbox" class="csl-toggle" data-id="${trade.id}" ${cslEnabled ? 'checked' : ''} ${trade.status !== 'OPEN' ? 'disabled' : ''}>
                                    <span class="slider"></span>
                                </label>
                                <select class="csl-setting-select" data-id="${trade.id}" ${!cslEnabled || trade.status !== 'OPEN' ? 'disabled' : ''}>
                                    ${cslOptions}
                                </select>
                            </div>
                        </td>
                        <td>
                            ${trade.status === 'OPEN' ? 
                                `<button class="btn btn-sell square-off-cb-btn" data-id="${trade.id}">Square Off</button>` : 
                                `(${trade.status})`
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
            container.innerHTML = '<tr><td colspan="9" class="empty-state">Error loading live breakout data.</td></tr>';
        }
    }

    // --- Rendering / helper functions taken from code1 (missing in code2) ---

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
                pnl = totalPnlFromTrades;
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
    updateOverallPnl();
    
    setInterval(updateDashboardData, 5000);
    setInterval(updateCbTradesData, 3000);
    setInterval(updateOverallPnl, 3000);

    if (trackingModeSwitch) {
        setInterval(updateTrackedPrices, 3000);
    }
});
