document.addEventListener('DOMContentLoaded', () => {
    // --- F&O Stock List (for reference) ---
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

    // --- Basic UI Interactivity ---
    const menuToggle = document.getElementById('menuToggle');
    const navLinks = document.getElementById('navLinks');
    if (menuToggle && navLinks) {
        menuToggle.addEventListener('click', () => {
            navLinks.classList.toggle('active');
        });
    }

    // --- Sound and Notification Logic ---
    const highSynth = new Tone.Synth({ oscillator: { type: 'sine' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    const lowSynth = new Tone.Synth({ oscillator: { type: 'triangle' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    let soundEnabled = true;

    const notifSwitch = document.getElementById('notifSwitch');
    const bellIcon = document.getElementById('bellIcon');
    if (notifSwitch && bellIcon) {
        soundEnabled = notifSwitch.checked;
        notifSwitch.addEventListener('change', (e) => {
            soundEnabled = e.target.checked;
            bellIcon.textContent = soundEnabled ? 'notifications_active' : 'notifications_off';
        });
    }

    document.body.addEventListener('click', () => Tone.start(), { once: true });

    function playSound(type) {
        if (!soundEnabled) return;
        const synth = type === 'gainer' ? highSynth : lowSynth;
        const note = type === 'gainer' ? 'C5' : 'C3';
        synth.triggerAttackRelease(note, '8n');
        if (window.navigator && window.navigator.vibrate) {
            window.navigator.vibrate(150);
        }
    }

    function checkAlerts(stocks, type) {
        if (!stocks) return;
        stocks.forEach(stock => {
            const key = `alerted_${stock.symbol}_${type}`;
            let shouldAlert = false;

            if (type === 'gainer' && stock.day_high > 0 && stock.ltp >= stock.day_high) {
                shouldAlert = true;
            } else if (type === 'loser' && stock.day_low > 0 && stock.ltp <= stock.day_low) {
                shouldAlert = true;
            }

            if (shouldAlert) {
                if (!sessionStorage.getItem(key)) {
                    playSound(type);
                    sessionStorage.setItem(key, 'true');
                }
            } else {
                sessionStorage.removeItem(key);
            }
        });
    }

    // --- Dashboard Data Fetching and Rendering ---
    let isUserInteracting = false;
    async function updateDashboardData() {
        if (isUserInteracting) return;
        try {
            // Use the global variable from the HTML
            const response = await fetch(dashboardDataUrl);
            if (!response.ok) throw new Error(`HTTP error! Status: ${response.status}`);
            const data = await response.json();

            renderStockList('top-gaining-stocks', data.top_gainers, 'gainer');
            renderStockList('top-losing-stocks', data.top_losers, 'loser');
            renderSectorList('top-gaining-sectors', data.top_sectors, 'gainer');
            renderSectorList('top-falling-sectors', data.bottom_sectors, 'loser');
            renderOpenPositions(data.grouped_trades);
            checkAlerts(data.top_gainers, 'gainer');
            checkAlerts(data.top_losers, 'loser');

        } catch (error) {
            console.error("Failed to fetch dashboard data:", error);
        }
    }

    function renderStockList(containerId, stocks, type) {
        const container = document.getElementById(containerId);
        if (!container) return;
        if (!stocks || stocks.length === 0) {
            container.innerHTML = `<p style="color: var(--color-text-secondary); text-align: center;">Market Closed or No Data.</p>`;
            return;
        }

        container.innerHTML = stocks.map((s, i) => {
            const changeClass = type === 'gainer' ? 'text-positive' : 'text-negative';
            const changePrefix = type === 'gainer' ? '+' : '';
            const fnoIndicator = FNO_STOCKS.includes(s.symbol) ? `<span class="fno-badge">F&O</span>` : '';
            let signalIndicator = '';
            if (type === 'gainer' && s.day_open > 0 && s.day_open === s.day_low) {
                signalIndicator = `<span class="signal-badge gainer">O=L</span>`;
            } else if (type === 'loser' && s.day_open > 0 && s.day_open === s.day_high) {
                signalIndicator = `<span class="signal-badge loser">O=H</span>`;
            }
            return `
                <div class="stock-card" data-symbol="${s.symbol}">
                    <div class="stock-title">
                        <span>${i + 1}. ${s.symbol} ${fnoIndicator} ${signalIndicator}</span>
                        <span class="${changeClass}" style="font-weight: 600;">${changePrefix}${s.change.toFixed(2)}%</span>
                    </div>
                    <div class="stock-info">
                        <span>LTP: ₹${s.ltp.toFixed(2)}</span>
                        <span>${type === 'gainer' ? `H: ${s.day_high}` : `L: ${s.day_low}`}</span>
                    </div>
                    <div class="actions">
                        <form action="${placeOrderCashUrl}" method="post" class="ajax-form" style="display:contents;">
                            <input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">
                            <input type="hidden" name="symbol" value="${s.symbol}">
                            <input type="hidden" name="transaction_type" value="${type === 'gainer' ? 'BUY' : 'SELL'}">
                            <button type="submit" class="btn"><span class="material-icons">monetization_on</span>${type === 'gainer' ? 'Buy' : 'Sell'}</button>
                        </form>
                        <form action="${placeOrderOptionUrl}" method="post" class="ajax-form" style="display:contents;">
                            <input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}">
                            <input type="hidden" name="symbol" value="${s.symbol}">
                            <input type="hidden" name="option_type" value="${type === 'gainer' ? 'CE' : 'PE'}">
                            <button type="submit" class="btn secondary"><span class="material-icons">article</span>${type === 'gainer' ? 'Call' : 'Put'}</button>
                        </form>
                        <a href="https://www.tradingview.com/chart/?symbol=NSE:${s.symbol}" target="_blank" class="btn secondary"><span class="material-icons">bar_chart</span></a>
                    </div>
                </div>
            `;
        }).join('');
    }

    function renderSectorList(containerId, sectors, type) {
        const container = document.getElementById(containerId);
        if (!container) return;
        if (!sectors || sectors.length === 0) {
            container.innerHTML = `<p style="color: var(--color-text-secondary); font-size: 0.9em;">N/A</p>`;
            return;
        }
        container.innerHTML = sectors.map(sector => {
            const changeClass = type === 'gainer' ? 'text-positive' : 'text-negative';
            return `
                <div class="list-item">
                    <span>${sector.symbol}</span>
                    <span class="${changeClass}" style="font-weight: 500;">
                        ${type === 'gainer' ? '+' : ''}${sector.change.toFixed(2)}%
                    </span>
                </div>
            `;
        }).join('');
    }

    function renderOpenPositions(grouped_trades) {
        const container = document.getElementById('open-positions-container');
        if (!container) return;
        if (!grouped_trades || Object.keys(grouped_trades).length === 0) {
            container.innerHTML = `<p style="color: var(--color-text-secondary); text-align: center;">No open positions.</p>`;
            return;
        }

        let tableHtml = `
            <table style="width: 100%; border-collapse: collapse; font-size: 0.9em;">
                <thead>
                    <tr>
                        <th style="text-align: left; padding: 8px; border-bottom: 1px solid var(--color-border);">Symbol</th>
                        <th style="text-align: right; padding: 8px; border-bottom: 1px solid var(--color-border);">P&L</th>
                        <th style="text-align: right; padding: 8px; border-bottom: 1px solid var(--color-border);">Action</th>
                    </tr>
                </thead>
                <tbody>
        `;
        for (const groupId in grouped_trades) {
            const group = grouped_trades[groupId];
            const pnlClass = group.pnl >= 0 ? 'text-positive' : 'text-negative';
            tableHtml += `
                <tr>
                    <td style="padding: 8px;">${group.trades.map(t => t.symbol).join(',<br>')}</td>
                    <td class="${pnlClass}" style="text-align: right; padding: 8px; font-weight: 600;">${group.pnl.toFixed(2)}</td>
                    <td style="text-align: right; padding: 8px;">
                        <a href="/square_off/${groupId}/" class="btn danger" style="padding: 4px 8px; font-size: 0.8rem;">Square Off</a>
                    </td>
                </tr>
            `;
        }
        tableHtml += `</tbody></table>`;
        container.innerHTML = tableHtml;
    }

    // --- AJAX Form Submission ---
    document.body.addEventListener('submit', function(event) {
        if (event.target.matches('.ajax-form')) {
            event.preventDefault();
            const form = event.target;
            const button = form.querySelector('button[type="submit"]');
            const originalContent = button.innerHTML;
            button.innerHTML = `<span class="material-icons" style="animation: spin 1s linear infinite;">sync</span>`;
            button.disabled = true;

            fetch(form.action, {
                method: 'POST',
                body: new FormData(form),
                headers: {
                    'X-CSRFToken': csrfToken // Use global variable
                }
            })
            .then(response => {
                if (response.ok) {
                    button.innerHTML = `<span class="material-icons">check</span>`;
                    button.style.backgroundColor = 'var(--color-positive)';
                } else {
                    button.innerHTML = `<span class="material-icons">error</span>`;
                    button.style.backgroundColor = 'var(--color-negative)';
                }
            })
            .catch(() => {
                button.innerHTML = `<span class="material-icons">error</span>`;
                button.style.backgroundColor = 'var(--color-negative)';
            })
            .finally(() => {
                setTimeout(() => {
                    button.innerHTML = originalContent;
                    button.style.backgroundColor = '';
                    button.disabled = false;
                }, 2000);
            });
        }
    });

    // --- Modal Logic ---
    function setupModal(modalId, closeBtnId) {
        const modal = document.getElementById(modalId);
        const closeBtn = document.getElementById(closeBtnId);

        if (modal && closeBtn) {
            const closeModal = () => modal.classList.remove('active');
            closeBtn.addEventListener('click', closeModal);
            modal.addEventListener('click', (e) => {
                if (e.target === modal) closeModal();
            });
        }
    }

    setupModal('disclaimer-modal', 'close-disclaimer-btn');
    setupModal('2fa-prompt-modal', 'remind-later-btn');
    setupModal('2fa-success-modal', 'close-success-btn');
    setupModal('morning-token-prompt', 'close-token-prompt-btn');

    // --- Sequential Modal Display ---
    const disclaimerModal = document.getElementById('disclaimer-modal');
    if (disclaimerModal && !sessionStorage.getItem('disclaimerShown')) {
        disclaimerModal.classList.add('active');
        sessionStorage.setItem('disclaimerShown', 'true');
    }

    // --- Initial Load & Interval ---
    updateDashboardData();
    setInterval(updateDashboardData, 5000);
});
