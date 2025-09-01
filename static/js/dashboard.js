// This function ensures that all the HTML is loaded before the script runs.
document.addEventListener('DOMContentLoaded', function() {
    // Make sure the feather icons are replaced on load
    feather.replace();

    // --- F&O Stock List (Example, should be managed server-side ideally) ---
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

    const bellIcon = document.getElementById('notification-bell');
    if (bellIcon) {
        bellIcon.addEventListener('click', () => {
            soundEnabled = !soundEnabled;
            bellIcon.classList.toggle('active', soundEnabled);
            bellIcon.classList.toggle('muted', !soundEnabled);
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
    
    // --- Live Tracker Mode Toggle (Superuser only) ---
    const tradeModeToggle = document.getElementById('trade-mode-toggle');
    const viewTrackerLink = document.getElementById('view-tracker-link');

    if (tradeModeToggle && viewTrackerLink) {
        tradeModeToggle.addEventListener('change', function() {
            if (this.checked) {
                viewTrackerLink.style.display = 'inline-flex';
            } else {
                viewTrackerLink.style.display = 'none';
            }
            updateDashboardData();
        });
    }

    // --- Dashboard Data Update Logic ---
    let isUserInteracting = false;
    async function updateDashboardData() {
        if (isUserInteracting) return;
        try {
            const response = await fetch(dashboardDataUrl);
            if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
            const data = await response.json();

            renderStockList('top-gaining-stocks', data.top_gainers, 'gainer');
            renderStockList('top-losing-stocks', data.top_losers, 'loser');
            renderSectorList('top-gaining-sectors', data.top_sectors);
            renderSectorList('top-falling-sectors', data.bottom_sectors);
            renderOpenPositions(data.grouped_trades);
            
            if (data.simulation_trades) {
                renderSimulationTrades(data.simulation_trades);
            }

            checkAlerts(data.top_gainers, 'gainer');
            checkAlerts(data.top_losers, 'loser');

        } catch (error) {
            console.error("Failed to fetch dashboard data:", error);
        }
    }

    function checkAlerts(stocks, type) {
        if (!stocks) return;

        const containerId = type === 'gainer' ? 'top-gaining-stocks' : 'top-losing-stocks';
        const container = document.getElementById(containerId);
        if (!container) return;
        
        const stockCards = container.querySelectorAll('.stock-card');

        stockCards.forEach(card => {
            const symbol = card.dataset.symbol;
            const stockData = stocks.find(s => s.symbol === symbol);
            const bell = card.querySelector('.stock-alert-bell');

            if (!stockData || !bell) return;

            const key = `alerted_${symbol}_${type}`;
            let shouldAlert = false;
            const ltp = stockData.ltp;

            if (type === 'gainer' && stockData.day_high > 0) {
                if (ltp >= stockData.day_high * 0.998) shouldAlert = true;
            } else if (type === 'loser' && stockData.day_low > 0) {
                if (ltp <= stockData.day_low * 1.002) shouldAlert = true;
            }

            if (shouldAlert) {
                bell.classList.add('vibrating');
                if (!sessionStorage.getItem(key)) {
                    playSound(type === 'gainer' ? highSynth : lowSynth, 'C5');
                    sessionStorage.setItem(key, 'true');
                }
            } else {
                bell.classList.remove('vibrating');
                sessionStorage.removeItem(key);
            }
        });
    }
    
    function renderStockList(containerId, items, type) {
        const container = document.getElementById(containerId);
        if (!container) return;

        const isTrackerMode = tradeModeToggle ? tradeModeToggle.checked : false;
        
        let content = '';
        if (items && items.length > 0) {
            items.forEach(stock => {
                const changeColor = type === 'gainer' ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
                const changePrefix = type === 'gainer' ? '+' : '';
                const highLowText = type === 'gainer' ? `H: ${stock.day_high}` : `L: ${stock.day_low}`;
                const fnoIndicator = FNO_STOCKS.includes(stock.symbol) ? `<span class="fno-badge">F&O</span>` : '';
                let signalIndicator = '';
                if (type === 'gainer' && stock.day_open > 0 && stock.day_open === stock.day_low) {
                    signalIndicator = `<span class="signal-badge gainer">O=L</span>`;
                } else if (type === 'loser' && stock.day_open > 0 && stock.day_open === stock.day_high) {
                    signalIndicator = `<span class="signal-badge loser">O=H</span>`;
                }

               
        // --- FIX: Check for tracker mode AND valid URL before changing action ---
        const isTrackerMode = tradeModeToggle ? tradeModeToggle.checked : false;
        const cashFormAction = (isTrackerMode && placeTrackerTradeUrl !== 'null') ? placeTrackerTradeUrl : placeOrderCashUrl;
        const optionFormAction = (isTrackerMode && placeTrackerTradeUrl !== 'null') ? placeTrackerTradeUrl : placeOrderOptionUrl;
        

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
                            <form class="trade-form" action="${cashFormAction}" method="post" style="display: inline;">
                                <input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="transaction_type" value="${type === 'gainer' ? 'BUY' : 'SELL'}">
                                <input type="hidden" name="trade_type" value="CASH">
                                <button type="submit" class="btn ${type === 'gainer' ? 'btn-buy' : 'btn-sell'}"><i data-feather="dollar-sign" class="icon"></i>Cash</button>
                            </form>
                            <form class="trade-form" action="${optionFormAction}" method="post" style="display: inline;">
                                <input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="option_type" value="${type === 'gainer' ? 'CE' : 'PE'}">
                                <input type="hidden" name="transaction_type" value="BUY">
                                <input type="hidden" name="trade_type" value="OPTION">
                                <button type="submit" class="btn btn-purple"><i data-feather="file-text" class="icon"></i>${type === 'gainer' ? 'Call' : 'Put'}</button>
                            </form>
                            <a href="https://www.tradingview.com/chart/?symbol=NSE:${stock.symbol}" target="_blank" class="btn btn-secondary"><i data-feather="bar-chart-2" class="icon"></i>Chart</a>
                        </div>
                    </div>
                `;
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
                    </div>
                `;
            });
        } else {
            content = '<p class="empty-state">Market Closed or No Data.</p>';
        }
        container.innerHTML = content;
    }

    document.querySelector('.main-content').addEventListener('submit', async function(event) {
        if (event.target.matches('.trade-form')) {
            event.preventDefault();

            const form = event.target;
            const submitButton = form.querySelector('button[type="submit"]');
            const originalButtonHTML = submitButton.innerHTML;

            submitButton.disabled = true;
            submitButton.innerHTML = `<i data-feather="loader" class="icon spin"></i> Placing...`;
            feather.replace();

            try {
                const response = await fetch(form.action, {
                    method: 'POST',
                    body: new FormData(form),
                    headers: { 'X-CSRFToken': csrfToken }
                });

                const result = await response.json();
                
                if (!response.ok) {
                    throw new Error(result.message || 'An unknown server error occurred.');
                }
                
                alert(`Success: ${result.message}`);
                
                if (form.action.includes('place_tracker_trade')) {
                    window.location.href = liveTrackerUrl;
                }

            } catch (error) {
                console.error('Trade placement error:', error);
                alert(`Error placing trade: ${error.message}`);
            } finally {
                submitButton.disabled = false;
                submitButton.innerHTML = originalButtonHTML;
                feather.replace();
                
                updateDashboardData();
                updateOverallPnl();
            }
        }
    });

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
                <tbody>
        `;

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
                            <button class="btn btn-square-off btn-square-off-ajax" data-group-id="${groupId}">
                                <i data-feather="x-circle" class="icon"></i> Square Off
                            </button>
                        </td>
                    </tr>
                `;
            }
        } else {
            content += '<tr><td colspan="6" class="empty-state">You have no open positions.</td></tr>';
        }
        
        content += '</tbody></table>';
        container.innerHTML = content;
        feather.replace();
    }

    function renderSimulationTrades(trades) {
        const container = document.getElementById('simulation-trades-container');
        if (!container) return;

        let content = `
            <table>
                <thead>
                    <tr>
                        <th>Symbol</th><th>Type</th><th>Entry</th><th>Exit</th><th>Target</th>
                        <th>Stop Loss</th><th>P&L</th><th>Status</th><th>Entry Time (IST)</th>
                        <th>Exit Time (IST)</th><th>Exit Reason</th>
                    </tr>
                </thead>
                <tbody>
        `;

        if (trades && trades.length > 0) {
            trades.forEach(trade => {
                const pnlClass = trade.pnl >= 0 ? 'positive-pnl' : 'negative-pnl';
                const exitPrice = trade.exit_price ? `₹${trade.exit_price.toFixed(2)}` : 'N/A';
                const pnl = trade.pnl ? `₹${trade.pnl.toFixed(2)}` : 'N/A';

                content += `
                    <tr>
                        <td>${trade.symbol}</td><td>${trade.option_type}</td>
                        <td>₹${trade.entry_price.toFixed(2)}</td><td>${exitPrice}</td>
                        <td>₹${trade.target_price.toFixed(2)}</td><td>₹${trade.stop_loss_price.toFixed(2)}</td>
                        <td class="${pnlClass}">${pnl}</td><td>${trade.status}</td>
                        <td>${trade.entry_time || 'N/A'}</td><td>${trade.exit_time || 'N/A'}</td>
                        <td>${trade.exit_reason || 'N/A'}</td>
                    </tr>
                `;
            });
        } else {
            content += '<tr><td colspan="11" class="empty-state">No simulation trades for today.</td></tr>';
        }

        content += '</tbody></table>';
        container.innerHTML = content;
    }
    
    async function updateOverallPnl() {
        try {
            const response = await fetch(getOverallPnlUrl);
            if (!response.ok) throw new Error(`Server responded with status: ${response.status}`);
            const data = await response.json();
            const pnlValueEl = document.getElementById('overall-pnl-value');
            
            if (pnlValueEl) {
                const pnl = parseFloat(data.overall_pnl);
                pnlValueEl.classList.remove('loading');
                pnlValueEl.textContent = `₹${pnl.toFixed(2)}`;
                pnlValueEl.className = 'pnl-value';
                if (pnl > 0) pnlValueEl.classList.add('positive-pnl');
                else if (pnl < 0) pnlValueEl.classList.add('negative-pnl');
            }
        } catch (error) {
            console.error("Failed to fetch overall P&L:", error);
            const pnlValueEl = document.getElementById('overall-pnl-value');
            if (pnlValueEl) {
                pnlValueEl.textContent = 'Error';
                pnlValueEl.className = 'pnl-value error';
            }
        }
    }

    document.getElementById('square-off-all-btn')?.addEventListener('click', async function() {
        if (!confirm('Are you sure you want to square off ALL open positions? This action cannot be undone.')) return;

        this.disabled = true;
        this.innerHTML = '<i data-feather="loader" class="icon spin"></i> Squaring Off...';
        feather.replace();

        try {
            const response = await fetch(squareOffAllUrl, {
                method: 'POST',
                headers: { 'X-CSRFToken': csrfToken, 'Content-Type': 'application/json' }
            });
            const result = await response.json();
            alert(result.message || 'An unknown error occurred.');
        } catch (error) {
            console.error('Error during square off all:', error);
            alert('A network error occurred. Please check your connection and open positions manually.');
        } finally {
            setTimeout(() => {
                this.disabled = false;
                this.innerHTML = '<i data-feather="zap" class="icon"></i> Square Off All';
                feather.replace();
                updateDashboardData();
                updateOverallPnl();
            }, 1000);
        }
    });

    document.getElementById('open-positions-container')?.addEventListener('click', async function(event) {
        const button = event.target.closest('.btn-square-off-ajax');
        if (!button) return;

        const groupId = button.dataset.groupId;
        if (!confirm(`Are you sure you want to square off this position?`)) return;

        button.disabled = true;
        button.innerHTML = '<i data-feather="loader" class="icon spin"></i> Exiting...';
        feather.replace();

        try {
            const url = squareOffTradeUrl.replace('0', groupId);
            const response = await fetch(url, {
                method: 'POST',
                headers: { 'X-CSRFToken': csrfToken, 'Content-Type': 'application/json' }
            });
            const result = await response.json();
            if (!response.ok) throw new Error(result.message || 'Server error');
        } catch (error) {
            console.error('Error during individual square off:', error);
            alert(`Failed to square off trade: ${error.message}`);
        } finally {
            updateDashboardData();
            updateOverallPnl();
        }
    });

    // Initial load and interval
    updateDashboardData();
    updateOverallPnl();
    setInterval(updateDashboardData, 5000);
    setInterval(updateOverallPnl, 3000);
});

