// Dashboard client script (place into your Django template inside a <script> tag so the {% url %} tags render)

// Server-rendered URLs (these must be rendered by Django when the template is generated)
const urls = {
    dashboard: "{% url 'get_dashboard_data' %}",
    placeOrderCash: "{% url 'place_order_cash' %}",
    placeOrderOption: "{% url 'place_order_option' %}",
    sendTelegram: "{% url 'send_telegram' %}",
    clear2fa: "{% url 'clear_2fa_success_flag' %}",
};

// Utility to read Django csrf token from cookie (Django sets 'csrftoken' by default)
function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            // Does this cookie string begin with the name we want?
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
                break;
            }
        }
    }
    return cookieValue;
}
const csrfToken = getCookie('csrftoken');

// --- Main script ---
feather.replace();

document.addEventListener('DOMContentLoaded', function() {
    // --- F&O Stock List ---
    const FNO_STOCKS = ["360ONE", "ABB", "APLAPOLLO", "AUBANK", "ADANIENSOL", "ADANIENT", "ADANIGREEN",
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

    document.body.addEventListener('click', () => Tone.start(), { once: true });

    function playSound(synth, note, duration = '8n') {
        if (!soundEnabled) return;
        synth.triggerAttackRelease(note, duration);
        if (window.navigator && window.navigator.vibrate) {
            window.navigator.vibrate(200);
        }
    }

    // --- Dashboard Data Update Logic ---
    async function updateDashboardData() {
        try {
            const response = await fetch(urls.dashboard, { credentials: 'same-origin' });
            if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
            const data = await response.json();

            renderStockList('top-gaining-stocks', data.top_gainers, 'gainer');
            renderStockList('top-losing-stocks', data.top_losers, 'loser');
            renderSectorList('top-gaining-sectors', data.top_sectors, 'gainer');
            renderSectorList('top-falling-sectors', data.bottom_sectors, 'loser');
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
        stocks.forEach(stock => {
            const el = document.querySelector(`[data-symbol="${stock.symbol}"]`);
            if (!el) return;
            const bellIcon = el.querySelector('.bell-icon');
            if (!bellIcon) return;
            const ltp = stock.ltp;
            const alertKey = `alerted_${stock.symbol}_${type}`;
            let shouldAlert = false;

            if (type === 'gainer' && stock.day_high > 0) {
                if (ltp >= stock.day_high * 0.998) shouldAlert = true;
            } else if (type === 'loser' && stock.day_low > 0) {
                if (ltp <= stock.day_low * 1.002) shouldAlert = true;
            }

            if (shouldAlert) {
                if (!sessionStorage.getItem(alertKey)) {
                    bellIcon.classList.add('vibrating');
                    playSound(type === 'gainer' ? highSynth : lowSynth, type === 'gainer' ? 'C5' : 'C3');
                    sessionStorage.setItem(alertKey, 'true');
                }
            } else {
                sessionStorage.removeItem(alertKey);
                bellIcon.classList.remove('vibrating');
            }
        });
    }

    function renderStockList(containerId, items, type) {
        const container = document.getElementById(containerId);
        if (!container) return;
        let content = '';
        if (items && items.length > 0) {
            items.forEach(stock => {
                const changeColor = type === 'gainer' ? 'var(--positive-green)' : 'var(--negative-red)';
                const changePrefix = type === 'gainer' ? '+' : '';
                const highLowText = type === 'gainer' ? `H: ${stock.day_high}` : `L: ${stock.day_low}`;
                const fnoIndicator = FNO_STOCKS.includes(stock.symbol) ? `<span class="fno-badge">F&O</span>` : '';

                content += `
                    <div class="stock-card" data-symbol="${stock.symbol}">
                        <div class="stock-title">
                            <div class="symbol">
                                <i data-feather="bell" class="icon bell-icon"></i>
                                <span class="symbol-hover" data-symbol="NSE:${stock.symbol}">${stock.symbol}</span>${fnoIndicator}
                            </div>
                            <span style="color: ${changeColor}; font-weight: 600;">${changePrefix}${stock.change.toFixed(2)}%</span>
                        </div>
                        <p class="stock-info">
                            <span class="sector">${stock.sector}</span> | LTP: ₹${stock.ltp} | ${highLowText}
                        </p>
                        <div class="actions">
                            <form action="${urls.placeOrderCash}" method="post" style="display: inline;">
                                <input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="transaction_type" value="${type === 'gainer' ? 'BUY' : 'SELL'}">
                                <button type="submit" class="btn ${type === 'gainer' ? 'btn-buy' : 'btn-sell'}"><i data-feather="dollar-sign" class="icon"></i>Cash</button>
                            </form>
                            <form action="${urls.placeOrderOption}" method="post" style="display: inline;">
                                <input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="option_type" value="${type === 'gainer' ? 'CE' : 'PE'}">
                                <button type="submit" class="btn btn-purple"><i data-feather="file-text" class="icon"></i>${type === 'gainer' ? 'Call' : 'Put'}</button>
                            </form>
                            <form action="${urls.sendTelegram}" method="post" style="display: inline;">
                                <input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="trade_type" value="CASH">
                                <input type="hidden" name="transaction_type" value="${type === 'gainer' ? 'BUY' : 'SELL'}">
                                <button type="submit" class="btn btn-telegram"><i data-feather="send" class="icon"></i>Cash Alert</button>
                            </form>
                             <form action="${urls.sendTelegram}" method="post" style="display: inline;">
                                <input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="trade_type" value="OPTION">
                                <input type="hidden" name="option_type" value="${type === 'gainer' ? 'CE' : 'PE'}">
                                <button type="submit" class="btn btn-telegram"><i data-feather="send" class="icon"></i>Option Alert</button>
                            </form>
                            <a href="https://www.tradingview.com/chart/?symbol=NSE:${stock.symbol}" target="_blank" class="btn btn-secondary"><i data-feather="bar-chart-2" class="icon"></i>Chart</a>
                        </div>
                    </div>
                `;
            });
        } else {
            content = '<p class="empty-state">No data available.</p>';
        }
        container.innerHTML = content;
        feather.replace();
    }

    function renderSectorList(containerId, items, type) {
        const container = document.getElementById(containerId);
        if (!container) return;
        let content = '';
        if (items && items.length > 0) {
            items.forEach(sector => {
                const changeColor = type === 'gainer' ? 'var(--positive-green)' : 'var(--negative-red)';
                const changePrefix = type === 'gainer' ? '+' : '';
                content += `
                    <div class="list-item">
                        <span class="name">${sector.symbol}</span>
                        <span class="change" style="color: ${changeColor};">${changePrefix}${sector.change.toFixed(2)}%</span>
                    </div>
                `;
            });
        } else {
            content = '<p class="empty-state">No data available.</p>';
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
                <tbody>
        `;

        if (!grouped_trades || Object.keys(grouped_trades).length === 0) {
            content += '<tr><td colspan="6" class="empty-state">You have no open positions.</td></tr>';
        } else {
            for (const groupId in grouped_trades) {
                const group = grouped_trades[groupId];
                const trades = group.trades || [];
                const totalPnl = group.pnl || 0;
                const pnlClass = totalPnl >= 0 ? 'positive-pnl' : 'negative-pnl';

                content += `
                    <tr>
                        <td>${trades.map(t => `<div>${t.symbol}</div>`).join('')}</td>
                        <td>${trades.map(t => `<div>${t.transaction_type}</div>`).join('')}</td>
                        <td>${trades.map(t => `<div>${t.quantity}</div>`).join('')}</td>
                        <td>${trades.map(t => `<div>₹${(t.entry_price || 0).toFixed(2)}</div>`).join('')}</td>
                        <td class="${pnlClass}" style="font-weight: 600;">₹${totalPnl.toFixed(2)}</td>
                        <td>
                            <a href="/square_off/${groupId}/" class="btn btn-square-off">
                                <i data-feather="x-circle" class="icon"></i> Square Off
                            </a>
                        </td>
                    </tr>
                `;
            }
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
                        <th>Symbol</th>
                        <th>Type</th>
                        <th>Entry</th>
                        <th>Exit</th>
                        <th>Target</th>
                        <th>Stop Loss</th>
                        <th>P&L</th>
                        <th>Status</th>
                        <th>Exit Reason</th>
                    </tr>
                </thead>
                <tbody>
        `;

        if (trades && trades.length > 0) {
            trades.forEach(trade => {
                const pnlClass = (trade.pnl || 0) >= 0 ? 'positive-pnl' : 'negative-pnl';
                const exitPrice = (trade.exit_price != null) ? `₹${trade.exit_price.toFixed(2)}` : 'N/A';
                const pnl = (trade.pnl != null) ? `₹${trade.pnl.toFixed(2)}` : 'N/A';

                content += `
                    <tr>
                        <td>${trade.symbol}</td>
                        <td>${trade.option_type}</td>
                        <td>₹${(trade.entry_price || 0).toFixed(2)}</td>
                        <td>${exitPrice}</td>
                        <td>₹${(trade.target_price || 0).toFixed(2)}</td>
                        <td>₹${(trade.stop_loss_price || 0).toFixed(2)}</td>
                        <td class="${pnlClass}">${pnl}</td>
                        <td>${trade.status}</td>
                        <td>${trade.exit_reason || 'N/A'}</td>
                    </tr>
                `;
            });
        } else {
            content += '<tr><td colspan="9" class="empty-state">No simulation trades for today.</td></tr>';
        }

        content += '</tbody></table>';
        container.innerHTML = content;
    }

    // --- Sequential Modal Logic ---
    const disclaimerModal = document.getElementById('disclaimer-modal');
    const closeDisclaimerBtn = document.getElementById('close-disclaimer-btn');
    const twoFAPromptModal = document.getElementById('2fa-prompt-modal');
    const remindLaterBtn = document.getElementById('remind-later-btn');
    const twoFASuccessModal = document.getElementById('2fa-success-modal');
    const closeSuccessBtn = document.getElementById('close-success-btn');

    function showPromptModal() {
        if (twoFAPromptModal) {
            twoFAPromptModal.classList.add('active');
        }
    }

    function showSuccessModal() {
        if (twoFASuccessModal) {
            twoFASuccessModal.classList.add('active');
        } else {
            showPromptModal();
        }
    }

    if (disclaimerModal && !sessionStorage.getItem('disclaimerShown')) {
        disclaimerModal.classList.add('active');

        const closeDisclaimer = () => {
            disclaimerModal.classList.remove('active');
            sessionStorage.setItem('disclaimerShown', 'true');
            showSuccessModal();
        };

        if (closeDisclaimerBtn) closeDisclaimerBtn.addEventListener('click', closeDisclaimer);
        disclaimerModal.addEventListener('click', (e) => {
            if (e.target === disclaimerModal) {
                closeDisclaimer();
            }
        });
    } else {
        showSuccessModal();
    }

    if (twoFASuccessModal) {
        const closeSuccess = () => {
            twoFASuccessModal.classList.remove('active');
            // send a GET to clear server flag (credentials included)
            fetch(urls.clear2fa, { method: 'GET', credentials: 'same-origin' }).catch(() => {});
        };
        if (closeSuccessBtn) closeSuccessBtn.addEventListener('click', closeSuccess);
    }

    if (twoFAPromptModal) {
        const closePrompt = () => {
            twoFAPromptModal.classList.remove('active');
        };
        if (remindLaterBtn) remindLaterBtn.addEventListener('click', closePrompt);
        twoFAPromptModal.addEventListener('click', (e) => {
            if (e.target === twoFAPromptModal) {
                closePrompt();
            }
        });
    }

    // Initial load and interval
    updateDashboardData();
    setInterval(updateDashboardData, 5000);
});
