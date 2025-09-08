// This function ensures that all the HTML is loaded before the script runs.
document.addEventListener('DOMContentLoaded', function() {
    // Make sure the feather icons are replaced on load
    feather.replace();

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

    // --- Sound and Notification Logic ---
    const highSynth = new Tone.Synth({ oscillator: { type: 'sine' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    const lowSynth = new Tone.Synth({ oscillator: { type: 'triangle' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    let soundEnabled = true;

    // Global state to track if any alerts are currently active
    let hasActiveAlerts = { gainers: false, losers: false };

    const bellIcon = document.getElementById('notification-bell');
    if (bellIcon) {
        bellIcon.addEventListener('click', (event) => {
            soundEnabled = !soundEnabled;
            event.currentTarget.classList.toggle('active', soundEnabled);
            event.currentTarget.classList.toggle('muted', !soundEnabled);
            playSound(soundEnabled ? highSynth : lowSynth, 'C4');

            // If sound has just been turned OFF, remove all alert visuals immediately.
            if (!soundEnabled) {
                bellIcon.classList.remove('vibrating');
                document.querySelectorAll('.stock-alert-bell.vibrating').forEach(bell => {
                    bell.classList.remove('vibrating');
                });
            }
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
    
    // --- AJAX Form Submission Handling ---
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

    // --- Superuser Mode Toggle Logic ---
    const trackingModeSwitch = document.getElementById('tracking-mode-switch');
    const dematContainer = document.getElementById('demat-positions-container');
    const trackingContainer = document.getElementById('live-tracking-table-container');
    const trackingTableBody = document.querySelector('#superuser-tracking-table tbody');

    if (trackingModeSwitch) {
        trackingModeSwitch.addEventListener('change', function() {
            const isTracking = this.checked;
            if (dematContainer) dematContainer.style.display = isTracking ? 'none' : 'block';
            if (trackingContainer) trackingContainer.style.display = isTracking ? 'block' : 'none';
            updateOverallPnl(); 
            if (isTracking) {
                updateTrackedPrices();
            }
        });
    }
    
    // --- Event Delegation for all action buttons ---
    document.body.addEventListener('click', function(event) {
        const target = event.target;
        const button = target.closest('button');
        const deleteLink = target.closest('.delete-account-btn');

        if (deleteLink) {
            event.preventDefault();
            handleDeleteAccount(deleteLink);
            return;
        }

        if (!button) return;

        if (button.matches('.btn-buy, .btn-sell, .btn-purple') && button.closest('.actions')) {
            event.preventDefault();
            handleManualTrade(button);
        }
        if (button.id === 'square-off-all-btn') {
            event.preventDefault();
            handleSquareOffAll(button);
        }
        if (button.matches('.square-off-demat-btn')) {
            event.preventDefault();
            handleSquareOffIndividual(button);
        }
        if (button.matches('.square-off-tracker-btn')) {
            event.preventDefault();
            handleSquareOffTracker(button);
        }
    });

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
            if (data.status === 'ok') {
                if (payload.is_tracking_mode) {
                    updateTrackedPrices();
                } else {
                    // Refresh relevant data after a trade
                    fetchAndRenderOpenPositions();
                }
                updateOverallPnl();
            }
        })
        .catch(error => console.error('Error placing manual trade:', error));
    }

    function handleSquareOffAll(button) {
        if (!confirm('Are you sure you want to square off ALL open positions? This action cannot be undone.')) return;
        const isTracking = trackingModeSwitch ? trackingModeSwitch.checked : false;
        const url = isTracking ? squareOffAllTrackerUrl : squareOffAllUrl;
        fetchWithButtonState(button, url, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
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
            // Refresh data after action
            fetchAndRenderOpenPositions();
            updateOverallPnl();
            if(trackingModeSwitch && trackingModeSwitch.checked) {
                updateTrackedPrices();
            }
        }
    }

    function updateTrackedPrices() {
        if (!trackingModeSwitch || !trackingModeSwitch.checked || !trackingContainer) return;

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
                                <td>${trade.entry_price.toFixed(2)}</td>
                                <td>${trade.ltp.toFixed(2)}</td>
                                <td class="${pnlColor}">${trade.pnl.toFixed(2)}</td>
                                <td><button class="btn btn-sell square-off-tracker-btn" data-id="${trade.id}">Square Off</button></td>
                            </tr>`;
                        trackingTableBody.insertAdjacentHTML('beforeend', rowHTML);
                    });
                } else {
                    trackingTableBody.innerHTML = '<tr><td colspan="6" class="empty-state">No active tracked positions.</td></tr>';
                }
                feather.replace();
            })
            .catch(error => {
                console.error('Error fetching tracked prices:', error);
                if (trackingTableBody) trackingTableBody.innerHTML = '<tr><td colspan="6" class="empty-state">Error loading live data.</td></tr>';
            });
    }

    // --- START OF FIX: Independent data fetching functions ---

    // Fetches and renders Top Gainers
    async function fetchAndRenderGainers() {
        try {
            const response = await fetch(dashboardDataUrl);
            if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
            const data = await response.json();
            renderStockList('top-gaining-stocks', data.top_gainers, 'gainer');
        } catch (error) {
            console.error("Failed to fetch top gainers:", error);
            const container = document.getElementById('top-gaining-stocks');
            if (container) container.innerHTML = '<p class="empty-state">Error loading data.</p>';
        }
    }

    // Fetches and renders Top Losers
    async function fetchAndRenderLosers() {
        try {
            const response = await fetch(dashboardDataUrl);
            if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
            const data = await response.json();
            renderStockList('top-losing-stocks', data.top_losers, 'loser');
        } catch (error) {
            console.error("Failed to fetch top losers:", error);
            const container = document.getElementById('top-losing-stocks');
            if (container) container.innerHTML = '<p class="empty-state">Error loading data.</p>';
        }
    }

    // Fetches and renders both Sector lists
    async function fetchAndRenderSectors() {
        try {
            const response = await fetch(dashboardDataUrl);
            if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
            const data = await response.json();
            renderSectorList('top-gaining-sectors', data.top_sectors);
            renderSectorList('top-falling-sectors', data.bottom_sectors);
        } catch (error) {
            console.error("Failed to fetch sectors:", error);
            const gainingContainer = document.getElementById('top-gaining-sectors');
            const fallingContainer = document.getElementById('top-falling-sectors');
            if (gainingContainer) gainingContainer.innerHTML = '<p class="empty-state">Error loading data.</p>';
            if (fallingContainer) fallingContainer.innerHTML = '<p class="empty-state">Error loading data.</p>';
        }
    }
    
    // Fetches and renders Open Positions and other tables
    async function fetchAndRenderOpenPositions() {
        try {
            const response = await fetch(dashboardDataUrl);
            if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
            const data = await response.json();
            renderOpenPositions(data.grouped_trades);

            // These are only for superusers but we can check the data exists
            if (data.algotrades) renderAlgoTrades(data.algotrades);
            if (data.simulation_trades) renderSimulationTrades(data.simulation_trades);
            if (data.simulation_summary) updateSimulationSummary(data.simulation_summary);

        } catch (error) {
            console.error("Failed to fetch open positions and trades:", error);
        }
    }

    // --- END OF FIX ---

    function checkAlerts(stocks, type) {
        if (!stocks || !bellIcon) return;
        let listHasAlerts = false;
        
        const gainerThresholdMultiplier = 0.998;
        const loserThresholdMultiplier = 1.002;

        stocks.forEach(stock => {
            const key = `alerted_${stock.symbol}_${type}`;
            let shouldAlert = false;

            if (type === 'gainer' && stock.high > 0) {
                if (stock.ltp >= stock.high * gainerThresholdMultiplier) { shouldAlert = true; }
            } else if (type === 'loser' && stock.low > 0) {
                if (stock.ltp <= stock.low * loserThresholdMultiplier) { shouldAlert = true; }
            }

            const stockCardElement = document.querySelector(`.stock-card[data-symbol="${stock.symbol}"]`);
            const individualBell = stockCardElement ? stockCardElement.querySelector('.stock-alert-bell') : null;

            const canAlert = soundEnabled && shouldAlert;

            if (canAlert) {
                listHasAlerts = true;
                if (!sessionStorage.getItem(key)) {
                    const synth = type === 'gainer' ? highSynth : lowSynth;
                    const note = type === 'gainer' ? 'G5' : 'C4';
                    playSound(synth, note);
                    sessionStorage.setItem(key, 'true');
                }
            } else {
                sessionStorage.removeItem(key);
            }
            
            if (individualBell) {
                individualBell.classList.toggle('vibrating', canAlert);
            }
        });

        hasActiveAlerts[type === 'gainer' ? 'gainers' : 'losers'] = listHasAlerts;

        const mainBellShouldVibrate = soundEnabled && (hasActiveAlerts.gainers || hasActiveAlerts.losers);
        bellIcon.classList.toggle('vibrating', mainBellShouldVibrate);
    }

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
                if (type === 'gainer' && stock.open > 0 && stock.open === stock.low) {
                    signalIndicator = `<span class="signal-badge gainer">O=L</span>`;
                } else if (type === 'loser' && stock.open > 0 && stock.open === stock.high) {
                    signalIndicator = `<span class="signal-badge loser">O=H</span>`;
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

        checkAlerts(items, type);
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
        const url = isTracking ? getTrackedLtpUrl : (typeof getOverallPnlUrl !== 'undefined' ? getOverallPnlUrl : null);
        if (!url) return;
        
        try {
            const response = await fetch(url);
            const data = await response.json();
            const pnl = parseFloat(isTracking ? data.total_pnl : data.overall_pnl);
            
            pnlValueEl.textContent = `₹${pnl.toFixed(2)}`;
            pnlValueEl.className = 'pnl-value';
            if (pnl > 0) pnlValueEl.classList.add('positive-pnl');
            else if (pnl < 0) pnlValueEl.classList.add('negative-pnl');
        } catch (error) {
            console.error("Failed to fetch overall P&L:", error);
            pnlValueEl.textContent = 'Error';
        }
    }
    
    // --- Sequential Modal Logic ---
    const show2faModal = () => {
        const modal = document.getElementById('2fa-prompt-modal');
        if (modal && modal.dataset.show === 'true' && !sessionStorage.getItem('2fa-prompt-modal_shown')) {
            modal.classList.add('active');
        }
    };

    document.querySelectorAll('.modal-overlay').forEach(modal => {
        const modalId = modal.id;

        if (modalId === 'disclaimer-modal') {
            const closeDisclaimerAndCheckNext = () => {
                modal.classList.remove('active');
                sessionStorage.setItem('disclaimer-modal_shown', 'true');
                show2faModal();
            };
            modal.querySelectorAll('.modal-close-btn').forEach(btn => btn.addEventListener('click', closeDisclaimerAndCheckNext));
            modal.addEventListener('click', (e) => { if (e.target === modal) closeDisclaimerAndCheckNext(); });

        } else { 
            const closeModal = () => {
                modal.classList.remove('active');
                sessionStorage.setItem(`${modalId}_shown`, 'true');
            };
            modal.querySelectorAll('.modal-close-btn, #remind-later-btn, .cancel-btn').forEach(btn => btn.addEventListener('click', closeModal));
            modal.addEventListener('click', (e) => { if (e.target === modal) closeModal(); });
        }
    });

    const disclaimerModal = document.getElementById('disclaimer-modal');
    if (disclaimerModal && !sessionStorage.getItem('disclaimer-modal_shown')) {
        disclaimerModal.classList.add('active');
    } else {
        show2faModal();
    }
    
    const successModal = document.getElementById('2fa-success-modal');
    if (successModal && successModal.dataset.show === 'true') {
        successModal.classList.add('active');
    }

    const morningModal = document.getElementById('morning-token-prompt');
    if (morningModal && morningModal.dataset.show === 'true' && !sessionStorage.getItem('morning-token-prompt_shown')) {
        morningModal.classList.add('active');
    }


    // --- Account Deletion Modal ---
    const deleteModal = document.getElementById('delete-account-modal');
    const confirmDeleteBtn = document.getElementById('confirm-delete-btn');
    let accountDeleteUrl = '';

    function handleDeleteAccount(link) {
        accountDeleteUrl = link.href;
        if (deleteModal) deleteModal.classList.add('active');
    }

    if (confirmDeleteBtn) {
        confirmDeleteBtn.addEventListener('click', () => {
            if (accountDeleteUrl) {
                window.location.href = accountDeleteUrl;
            }
        });
    }

    // --- Logout Logic ---
    const logoutForm = document.getElementById('logout-form');
    if (logoutForm) {
        logoutForm.addEventListener('submit', function() {
            sessionStorage.removeItem('disclaimer-modal_shown');
            sessionStorage.removeItem('2fa-prompt-modal_shown');
        });
    }


    // --- START OF FIX: Start all independent polling loops ---
    
    // Initial load for all components
    fetchAndRenderGainers();
    fetchAndRenderLosers();
    fetchAndRenderSectors();
    fetchAndRenderOpenPositions();
    updateOverallPnl();

    // Setup independent intervals. Staggering them slightly can help reduce load.
    setInterval(fetchAndRenderGainers, 5000);
    setInterval(fetchAndRenderLosers, 5100);
    setInterval(fetchAndRenderSectors, 5200);
    setInterval(fetchAndRenderOpenPositions, 7000); // This one fetches more data, so can be less frequent
    setInterval(updateOverallPnl, 3000);

    if (trackingModeSwitch) {
        setInterval(updateTrackedPrices, 3000);
    }
    // --- END OF FIX ---
});
