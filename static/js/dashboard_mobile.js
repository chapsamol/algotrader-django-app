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

    // --- Sound and Notification Logic ---
    const menuToggle = document.getElementById('menuToggle');
    const navLinks = document.getElementById('navLinks');
    menuToggle.addEventListener('click', () => {
      navLinks.classList.toggle('is-open');
    });

    const bellIcon = document.getElementById('bellIcon');
    const notifSwitch = document.getElementById('notifSwitch');
    let soundEnabled = true;
    notifSwitch.addEventListener('change', () => {
      soundEnabled = notifSwitch.checked;
      bellIcon.textContent = soundEnabled ? 'notifications_active' : 'notifications_off';
    });

    const synth = new Tone.FMSynth({
      harmonicity: 3, modulationIndex: 10,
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
          if (!sessionStorage.getItem(key)) { play('C6'); sessionStorage.setItem(key, 'true'); }
        } else if (type === 'loser' && stock.ltp <= stock.day_low) {
          if (!sessionStorage.getItem(key)) { play('C3'); sessionStorage.setItem(key, 'true'); }
        } else { sessionStorage.removeItem(key); }
      });
    }

    function renderStockList(containerId, items, type) {
      const container = document.getElementById(containerId);
      if (!container) return;
      let html = '';
      if (items && items.length > 0) {
        items.forEach((s, i) => {
          const changeClass = type === 'gainer' ? 'text-positive' : 'text-negative';
          const changePrefix = type === 'gainer' ? '+' : '';
          const fnoIndicator = FNO_STOCKS.includes(s.symbol) ? `<span class="fno-badge">F&O</span>` : '';
          html += `
            <div class="stock-card" data-symbol="${s.symbol}">
              <div class="stock-title">${i + 1}. ${s.symbol} ${fnoIndicator}</div>
              <div class="stock-info">
                  <div>LTP: ₹${s.ltp.toFixed(2)}</div>
                  <div class="${changeClass}">${changePrefix}${s.change.toFixed(2)}%</div>
                  <div>${type === 'gainer' ? `H: ${s.day_high}` : `L: ${s.day_low}`}</div>
              </div>
              <div class="actions">
                <form action="{% url 'place_order_cash' %}" method="post" style="display:contents;">{% csrf_token %}<input type="hidden" name="symbol" value="${s.symbol}"><input type="hidden" name="transaction_type" value="${type === 'gainer' ? 'BUY' : 'SELL'}"><button class="btn">${type === 'gainer' ? 'Buy' : 'Sell'}</button></form>
                <form action="{% url 'place_order_option' %}" method="post" style="display:contents;">{% csrf_token %}<input type="hidden" name="symbol" value="${s.symbol}"><input type="hidden" name="option_type" value="${type === 'gainer' ? 'CE' : 'PE'}"><button class="btn secondary">${type === 'gainer' ? 'Call' : 'Put'}</button></form>
                <a href="https://www.tradingview.com/chart/?symbol=NSE:${s.symbol}" target="_blank" class="btn" style="flex-grow:0; background:var(--color-bg); border:1px solid var(--color-border); color:var(--color-text-secondary);"><span class="material-icons" style="margin:0;">bar_chart</span></a>
              </div>
            </div>`;
        });
      } else { html = '<p>No data available for this category.</p>'; }
      container.innerHTML = html;
    }

    function renderSectorList(containerId, items, type) {
      const container = document.getElementById(containerId);
      if (!container) return;
      let html = '';
      if (items && items.length > 0) {
        items.forEach(sec => {
          const changeClass = type === 'gainer' ? 'text-positive' : 'text-negative';
          html += `<div class="list-item"><span>${sec.symbol}</span><span class="${changeClass}">${type === 'gainer' ? '+' : ''}${sec.change.toFixed(2)}%</span></div>`;
        });
      } else { html = '<p style="font-size: 14px; padding: 8px 0;">No data.</p>'; }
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
        } else { html += '<tr><td colspan="6" style="text-align:center; padding: 20px 0;">No open positions.</td></tr>'; }
        html += '</tbody></table>'; container.innerHTML = html;
    }

    async function updateDashboardData() {
      try {
        const response = await fetch("{% url 'get_dashboard_data' %}");
        if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
        const data = await response.json();
        renderStockList('top-gaining-stocks', data.top_gainers, 'gainer');
        renderStockList('top-losing-stocks', data.top_losers, 'loser');
        renderSectorList('top-gaining-sectors', data.top_sectors, 'gainer');
        renderSectorList('top-falling-sectors', data.bottom_sectors, 'loser');
        renderOpenPositions(data.grouped_trades);
        checkAlerts(data.top_gainers, 'gainer');
        checkAlerts(data.top_losers, 'loser');
      } catch (error) { console.error('Dashboard update failed:', error); }
    }

    updateDashboardData();
    setInterval(updateDashboardData, 5000);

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

        closeDisclaimerBtn.addEventListener('click', closeDisclaimer);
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
            fetch("{% url 'clear_2fa_success_flag' %}");
        };
        closeSuccessBtn.addEventListener('click', closeSuccess);
    }

    if (twoFAPromptModal) {
        const closePrompt = () => {
            twoFAPromptModal.classList.remove('active');
        };
        remindLaterBtn.addEventListener('click', closePrompt);
        twoFAPromptModal.addEventListener('click', (e) => {
            if (e.target === twoFAPromptModal) {
                closePrompt();
            }
        });
    }
  });