document.addEventListener('DOMContentLoaded', function() {
    if (typeof feather !== 'undefined') {
        feather.replace();
    }

    const highSynth = new Tone.Synth({ oscillator: { type: 'sine' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    const lowSynth = new Tone.Synth({ oscillator: { type: 'triangle' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
    let soundEnabled = true;

    const bellIcon = document.getElementById('notification-bell');
    if (bellIcon) {
        bellIcon.addEventListener('click', (event) => {
            soundEnabled = !soundEnabled;
            event.currentTarget.classList.toggle('active', soundEnabled);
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

    // --- Hover-to-freeze logic ---
    let isHovering = {};

    function setupHoverListeners(containerId) {
        const container = document.getElementById(containerId);
        if (!container) return;
        container.addEventListener('mouseenter', () => isHovering[containerId] = true);
        container.addEventListener('mouseleave', () => {
            isHovering[containerId] = false;
            updateDashboardData();
        });
    }

    setupHoverListeners('top-trending-stocks');
    setupHoverListeners('top-falling-stocks');

    // --- Core Data Fetching Function ---
    async function updateDashboardData() {
        if (isHovering['top-trending-stocks'] || isHovering['top-falling-stocks']) {
            return;
        }

        try {
            const response = await fetch(foDashboardDataUrl);
            const data = await response.json();
            renderStockList('top-trending-stocks', data.top_gainers, 'gainer');
            renderStockList('top-falling-stocks', data.top_losers, 'loser');
            renderSectorList('top-gaining-sectors', data.top_sectors);
            renderSectorList('top-falling-sectors', data.bottom_sectors);
            updateMarketStatus();
        } catch (error) {
            console.error("Failed to fetch F&O dashboard data:", error);
        }
    }

    function renderStockList(containerId, items, type) {
        const container = document.getElementById(containerId);
        if (!container) return;

        // Get a list of current symbols on the page
        const existingSymbols = new Set(Array.from(container.querySelectorAll('.stock-card')).map(el => el.dataset.symbol));
        const newSymbols = new Set(items.map(item => item.symbol));
        const symbolsToRemove = Array.from(existingSymbols).filter(symbol => !newSymbols.has(symbol));

        // Update existing cards
        items.forEach(stock => {
            const existingCard = container.querySelector(`.stock-card[data-symbol="${stock.symbol}"]`);
            if (existingCard) {
                const changePctEl = existingCard.querySelector('.change-pct');
                const ltpValueEl = existingCard.querySelector('.ltp-value');
                const changeColor = type === 'gainer' ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
                const changePrefix = type === 'gainer' ? '+' : '';

                if (changePctEl) {
                    changePctEl.style.color = changeColor;
                    changePctEl.textContent = `${changePrefix}${stock.change.toFixed(2)}%`;
                }
                if (ltpValueEl) {
                    ltpValueEl.textContent = `${stock.ltp.toFixed(2)}`;
                }
            } else {
                // Add new cards if they don't exist
                const changeColor = type === 'gainer' ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
                const changePrefix = type === 'gainer' ? '+' : '';
                const highLowText = type === 'gainer' ? `H: ₹${stock.high}` : `L: ₹${stock.low}`;

                const newCardHtml = `
                    <div class="stock-card" data-symbol="${stock.symbol}" data-ltp="${stock.ltp}">
                        <div class="stock-title">
                            <div class="symbol">
                                <span class="symbol-text">${stock.symbol}</span>
                            </div>
                            <span class="change-pct" style="color: ${changeColor}; font-weight: 600;">${changePrefix}${stock.change.toFixed(2)}%</span>
                        </div>
                        <p class="stock-info">
                            LTP: ₹<span class="ltp-value">${stock.ltp.toFixed(2)}</span> | ${highLowText}
                        </p>
                        <div class="actions">
                            <button class="btn btn-buy" data-trade-type="FUTURES" data-transaction-type="BUY" data-symbol="${stock.symbol}">Buy Futures</button>
                            <button class="btn btn-sell" data-trade-type="FUTURES" data-transaction-type="SELL" data-symbol="${stock.symbol}">Sell Futures</button>
                            <button class="btn btn-purple" data-trade-type="OPTIONS" data-option-type="CE" data-transaction-type="BUY" data-symbol="${stock.symbol}">Buy Call</button>
                            <button class="btn btn-purple" data-trade-type="OPTIONS" data-option-type="PE" data-transaction-type="BUY" data-symbol="${stock.symbol}">Buy Put</button>
                        </div>
                    </div>`;
                container.insertAdjacentHTML('beforeend', newCardHtml);
            }
        });

        // Remove old cards
        symbolsToRemove.forEach(symbol => {
            const card = container.querySelector(`.stock-card[data-symbol="${symbol}"]`);
            if (card) {
                card.remove();
            }
        });

        if (items.length === 0) {
            container.innerHTML = '<p class="empty-state">No F&O Stocks Found.</p>';
        }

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
            content = '<p class="empty-state">No Data.</p>';
        }
        container.innerHTML = content;
    }
    
    function updateMarketStatus() {
        const statusText = document.querySelector('#market-status-indicator .status-text');
        const statusDot = document.querySelector('#market-status-indicator .status-dot');

        if (!statusText || !statusDot) return;

        fetch("/api/check_ws_status/")
            .then(response => response.json())
            .then(data => {
                if (data.ready) {
                    statusText.textContent = "Online";
                    statusDot.style.backgroundColor = "var(--md-sys-color-positive)";
                } else {
                    statusText.textContent = "Offline";
                    statusDot.style.backgroundColor = "var(--md-sys-color-negative)";
                }
            })
            .catch(() => {
                statusText.textContent = "Error";
                statusDot.style.backgroundColor = "var(--md-sys-color-negative)";
            });
    }

    // --- Order Placement Logic ---
    document.addEventListener('click', function(event) {
        const button = event.target.closest('.btn-buy, .btn-sell, .btn-purple');
        if (!button || !button.dataset.tradeType) return;
        event.preventDefault();

        const tradeType = button.dataset.tradeType;
        const transactionType = button.dataset.transactionType;
        const optionType = button.dataset.optionType || null;
        const symbol = button.dataset.symbol;

        if (!confirm(`Are you sure you want to place a ${transactionType} order for ${symbol} (${tradeType})?`)) {
            return;
        }

        const payload = {
            symbol: symbol,
            trade_type: tradeType,
            option_type: optionType,
            transaction_type: transactionType
        };

        const originalHtml = button.innerHTML;
        button.disabled = true;
        button.innerHTML = '<i data-feather="loader" class="icon spin"></i> Wait...';
        feather.replace();

        fetch(placeFoTradeUrl, {
            method: 'POST',
            body: JSON.stringify(payload),
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken
            }
        })
        .then(response => response.json())
        .then(data => {
            alert(data.message);
        })
        .catch(error => {
            console.error('Error placing trade:', error);
            alert('A network error occurred while placing the trade.');
        })
        .finally(() => {
            button.disabled = false;
            button.innerHTML = originalHtml;
            feather.replace();
        });
    });

    // --- Initial call and polling ---
    updateDashboardData();
    updateMarketStatus();
    setInterval(updateDashboardData, 5000);
    setInterval(updateMarketStatus, 15000); // Check every 15 seconds
});
