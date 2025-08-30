document.addEventListener('DOMContentLoaded', () => {
    // --- F&O Stock List ---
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

    // --- Navigation Menu Logic ---
    const menuToggle = document.getElementById('menuToggle');
    const navLinks = document.getElementById('navLinks');
    if (menuToggle && navLinks) {
        menuToggle.addEventListener('click', () => {
            // BUG FIX: Use 'is-open' class to match the CSS file
            navLinks.classList.toggle('is-open');
        });
        // Auto-collapse navbar on scroll
        window.addEventListener('scroll', () => {
            if (navLinks.classList.contains('is-open')) {
                navLinks.classList.remove('is-open');
            }
        });
    }

    // --- Sound and Notification Logic ---
    const bellIcon = document.getElementById('bellIcon');
    const notifSwitch = document.getElementById('notifSwitch');
    let soundEnabled = true;
    if (notifSwitch && bellIcon) {
        notifSwitch.addEventListener('change', () => {
            soundEnabled = notifSwitch.checked;
            bellIcon.textContent = soundEnabled ? 'notifications_active' : 'notifications_off';
        });
    }

    const synth = new Tone.FMSynth({
        harmonicity: 3,
        modulationIndex: 10,
        envelope: { attack: 0.01, decay: 0.2, release: 0.5 }
    }).toDestination();
    document.body.addEventListener('click', () => Tone.start(), { once: true });

    function play(note) {
        if (soundEnabled) {
            synth.triggerAttackRelease(note, '8n');
            if (window.navigator && window.navigator.vibrate) {
                window.navigator.vibrate(200);
            }
        }
    }

    function checkAlerts(stocks, type) {
        if (!stocks) return;
        stocks.forEach(stock => {
            const card = document.querySelector(`.stock-card[data-symbol="${stock.symbol}"]`);
            if (!card) return;
            const key = `alerted_${stock.symbol}_${type}`;
            if (type === 'gainer' && stock.ltp >= stock.day_high) {
                if (!sessionStorage.getItem(key)) {
                    play('C6');
                    sessionStorage.setItem(key, 'true');
                }
            } else if (type === 'loser' && stock.ltp <= stock.day_low) {
                if (!sessionStorage.getItem(key)) {
                    play('C3');
                    sessionStorage.setItem(key, 'true');
                }
            } else {
                sessionStorage.removeItem(key);
            }
        });
    }

    function renderStockList(containerId, items, type) {
        const container = document.getElementById(containerId);
        if (!container) return;
        let html = '';
        if (items && items.length > 0) {
            items.forEach((s, i) => {
                const isPositive = s.change >= 0;
                const changeClass = isPositive ? 'text-positive' : 'text-negative';
                const changePrefix = isPositive ? '+' : '';
                const fnoIndicator = FNO_STOCKS.includes(s.symbol) ? `<span class="fno-badge">F&O</span>` : '';
                let signalIndicator = '';
                if (type === 'gainer' && s.day_open > 0 && s.day_open === s.day_low) {
                    signalIndicator = `<span class="signal-badge gainer">O=L</span>`;
                } else if (type === 'loser' && s.day_open > 0 && s.day_open === s.day_high) {
                    signalIndicator = `<span class="signal-badge loser">O=H</span>`;
                }
                html += `
                    <div class="stock-card" data-symbol="${s.symbol}">
                        <div class="stock-title">${i + 1}. ${s.symbol} ${fnoIndicator} ${signalIndicator}</div>
                        <div class="stock-info">
                            <div>LTP: ₹${s.ltp.toFixed(2)}</div>
                            <div class="${changeClass}">${changePrefix}${s.change.toFixed(2)}%</div>
                            <div>${type === 'gainer' ? `H: ${s.day_high}` : `L: ${s.day_low}`}</div>
                        </div>
                        <div class="actions">
                            <form action="${placeOrderCashUrl}" method="post" class="ajax-form" style="display:contents;"><input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}"><input type="hidden" name="symbol" value="${s.symbol}"><input type="hidden" name="transaction_type" value="${type === 'gainer' ? 'BUY' : 'SELL'}"><button class="btn">${type === 'gainer' ? 'Buy' : 'Sell'}</button></form>
                            <form action="${placeOrderOptionUrl}" method="post" class="ajax-form" style="display:contents;"><input type="hidden" name="csrfmiddlewaretoken" value="${csrfToken}"><input type="hidden" name="symbol" value="${s.symbol}"><input type="hidden" name="option_type" value="${type === 'gainer' ? 'CE' : 'PE'}"><button class="btn secondary">${type === 'gainer' ? 'Call' : 'Put'}</button></form>
                            <a href="https://www.tradingview.com/chart/?symbol=NSE:${s.symbol}" target="_blank" class="btn" style="flex-grow:0; background:var(--color-bg); border:1px solid var(--color-border); color:var(--color-text-secondary);"><span class="material-icons" style="margin:0;">bar_chart</span></a>
                        </div>
                    </div>`;
            });
        } else {
            html = '<p>No data available for this category.</p>';
        }
        container.innerHTML = html;
    }

    function renderSectorList(containerId, items) {
        const container = document.getElementById(containerId);
        if (!container) return;
        let html = '';
        if (items && items.length > 0) {
            items.forEach(sec => {
                const isPositive = sec.change >= 0;
                const changeClass = isPositive ? 'text-positive' : 'text-negative';
                const changePrefix = isPositive ? '+' : '';
                html += `<div class="list-item"><span>${sec.symbol}</span><span class="${changeClass}">${changePrefix}${sec.change.toFixed(2)}%</span></div>`;
            });
        } else {
            html = '<p style="font-size: 14px; padding: 8px 0;">No data.</p>';
        }
        container.innerHTML = html;
    }

    function renderOpenPositions(grouped) {
        const container = document.getElementById('open-positions-container');
        if (!container) return;
        let html = '<table><thead><tr><th>Symbol</th><th>Type</th><th>Qty</th><th>Entry</th><th>P&L</th><th>Action</th></tr></thead><tbody>';
        if (Object.keys(grouped).length) {
            Object.entries(grouped).forEach(([id, grp]) => {
                const pnlClass = grp.pnl >= 0 ? 'text-positive' : 'text-negative';
                html += `<tr>
                    <td>${grp.trades.map(t => t.symbol).join('<br>')}</td>
                    <td>${grp.trades.map(t => t.transaction_type).join('<br>')}</td>
                    <td>${grp.trades.map(t => t.quantity).join('<br>')}</td>
                    <td>₹${grp.trades.map(t => t.entry_price.toFixed(2)).join('<br>')}</td>
                    <td class="${pnlClass}">₹${grp.pnl.toFixed(2)}</td>
                    <td><a href="/square_off/${id}/" class="btn danger">Square Off</a></td>
                </tr>`;
            });
        } else {
            html += '<tr><td colspan="6" style="text-align:center; padding: 20px 0;">No open positions.</td></tr>';
        }
        html += '</tbody></table>';
        container.innerHTML = html;
    }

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
            checkAlerts(data.top_gainers, 'gainer');
            checkAlerts(data.top_losers, 'loser');
        } catch (error) {
            console.error('Dashboard update failed:', error);
        }
    }

    updateDashboardData();
    setInterval(updateDashboardData, 5000);

    // --- Pause on Interaction Logic ---
    ['top-gaining-stocks', 'top-losing-stocks'].forEach(id => {
        const container = document.getElementById(id);
        if (container) {
            container.addEventListener('mouseenter', () => isUserInteracting = true);
            container.addEventListener('mouseleave', () => isUserInteracting = false);
            container.addEventListener('touchstart', () => isUserInteracting = true, { passive: true });
            container.addEventListener('touchend', () => isUserInteracting = false);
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
    
    const disclaimerModal = document.getElementById('disclaimer-modal');
    if (disclaimerModal && !sessionStorage.getItem('disclaimerShown')) {
        disclaimerModal.classList.add('active');
        sessionStorage.setItem('disclaimerShown', 'true');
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
                    'X-CSRFToken': csrfToken
                }
            })
            .then(response => {
                if (response.ok) {
                    button.innerHTML = `<span class="material-icons">check</span> Done`;
                    button.style.backgroundColor = 'var(--color-positive)';
                } else {
                    button.innerHTML = `<span class="material-icons">error</span> Error`;
                    button.style.backgroundColor = 'var(--color-negative)';
                }
            })
            .catch(() => {
                button.innerHTML = `<span class="material-icons">error</span> Error`;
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
});
