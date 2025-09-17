// This function ensures that all the HTML is loaded before the script runs.
document.addEventListener('DOMContentLoaded', function() {
    // Make sure the feather icons are replaced on load.
    if (typeof feather !== 'undefined') {
        feather.replace();
    }

    // --- Core URLs and CSRF Token from Django template context ---
    const foDashboardDataUrl = window.foDashboardDataUrl;
    const placeFoTradeUrl = window.placeFoTradeUrl;
    const csrfToken = window.csrfToken;

    // --- UI Elements ---
    const topGainingSectorsContainer = document.getElementById('top-gaining-sectors');
    const topFallingSectorsContainer = document.getElementById('top-falling-sectors');
    const fnoGainersContainer = document.getElementById('fno-gainers');
    const fnoLosersContainer = document.getElementById('fno-losers');
    const mainContent = document.querySelector('.main-content');
    let dataPollingInterval;

    // --- Sound and Notification Logic ---
    let soundEnabled = true;
    if (typeof Tone !== 'undefined') {
        const highSynth = new Tone.Synth({ oscillator: { type: 'sine' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();
        const lowSynth = new Tone.Synth({ oscillator: { type: 'triangle' }, envelope: { attack: 0.01, decay: 0.2, sustain: 0.1, release: 0.5 } }).toDestination();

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
    }


    // --- Data Fetching and Rendering ---
    async function updateFoDashboardData() {
        try {
            const response = await fetch(foDashboardDataUrl);
            const data = await response.json();
            renderSectorList(topGainingSectorsContainer, data.top_sectors);
            renderSectorList(topFallingSectorsContainer, data.bottom_sectors);
            renderStockList(fnoGainersContainer, data.fno_gainers, 'gainer');
            renderStockList(fnoLosersContainer, data.fno_losers, 'loser');
        } catch (error) {
            console.error("Failed to fetch F&O dashboard data:", error);
        }
    }

    function renderSectorList(container, items) {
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

    function renderStockList(container, items, type) {
        if (!container) return;
        let content = '';
        if (items && items.length > 0) {
            items.forEach(stock => {
                const changeColor = type === 'gainer' ? 'var(--md-sys-color-positive)' : 'var(--md-sys-color-negative)';
                const changePrefix = type === 'gainer' ? '+' : '';
                let signalIndicator = '';
                if (type === 'gainer' && stock.open > 0 && stock.open === stock.low) {
                    signalIndicator = `<span class="signal-badge gainer">O=L</span>`;
                } else if (type === 'loser' && stock.open > 0 && stock.open === stock.high) {
                    signalIndicator = `<span class="signal-badge loser">O=H</span>`;
                }
                const highLowText = type === 'gainer' ? `H: ${stock.high.toFixed(2)}` : `L: ${stock.low.toFixed(2)}`;

                content += `
                    <div class="stock-card" data-symbol="${stock.symbol}">
                        <div class="stock-title">
                            <div class="symbol">
                                <i data-feather="bell" class="icon stock-alert-bell"></i>
                                <span class="symbol-hover" data-symbol="NSE:${stock.symbol}">${stock.symbol}</span>
                                ${signalIndicator}
                            </div>
                            <span style="color: ${changeColor}; font-weight: 600;">${changePrefix}${stock.change.toFixed(2)}%</span>
                        </div>
                        <p class="stock-info">
                            <span class="sector">${stock.sector}</span> | LTP: ₹${stock.ltp.toFixed(2)} | ${highLowText}
                        </p>
                        <div class="actions">
                            <form class="trade-form" method="post">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="transaction_type" value="BUY">
                                <input type="hidden" name="trade_type" value="FUTURE">
                                <button type="submit" class="btn btn-buy"><i data-feather="trending-up" class="icon"></i>Buy Future</button>
                            </form>
                            <form class="trade-form" method="post">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="transaction_type" value="SELL">
                                <input type="hidden" name="trade_type" value="FUTURE">
                                <button type="submit" class="btn btn-sell"><i data-feather="trending-down" class="icon"></i>Sell Future</button>
                            </form>
                            <form class="trade-form" method="post">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="transaction_type" value="BUY">
                                <input type="hidden" name="option_type" value="CE">
                                <input type="hidden" name="trade_type" value="OPTION">
                                <button type="submit" class="btn btn-primary"><i data-feather="arrow-up-right" class="icon"></i>Call</button>
                            </form>
                            <form class="trade-form" method="post">
                                <input type="hidden" name="symbol" value="${stock.symbol}">
                                <input type="hidden" name="transaction_type" value="BUY">
                                <input type="hidden" name="option_type" value="PE">
                                <input type="hidden" name="trade_type" value="OPTION">
                                <button type="submit" class="btn btn-purple"><i data-feather="arrow-down-right" class="icon"></i>Put</button>
                            </form>
                        </div>
                    </div>`;
            });
        } else {
            content = '<p class="empty-state">Market Closed or No Data.</p>';
        }
        container.innerHTML = content;
        feather.replace();
    }


    // --- Event Delegation for all action buttons and hover effect ---
    mainContent.addEventListener('click', function(event) {
        const button = event.target.closest('button');
        if (!button) return;

        if (button.closest('.trade-form')) {
            event.preventDefault();
            handleManualTrade(button);
        }
    });

    // --- Hover-to-freeze logic ---
    if (mainContent) {
        mainContent.addEventListener('mouseenter', (event) => {
            const card = event.target.closest('.stock-card');
            if (card) {
                card.classList.add('paused');
                clearInterval(dataPollingInterval); // Pause polling
            }
        }, true);
        mainContent.addEventListener('mouseleave', (event) => {
            const card = event.target.closest('.stock-card');
            if (card) {
                card.classList.remove('paused');
                dataPollingInterval = setInterval(updateFoDashboardData, 5000); // Resume polling
            }
        }, true);
    }


    // --- Manual Trade Logic ---
    function handleManualTrade(button) {
        const form = button.closest('.trade-form');
        const symbol = form.querySelector('input[name="symbol"]').value;
        const transactionType = form.querySelector('input[name="transaction_type"]').value;
        const tradeType = form.querySelector('input[name="trade_type"]').value;
        const optionType = form.querySelector('input[name="option_type"]')?.value || '';

        const payload = {
            symbol: symbol,
            trade_type: tradeType,
            option_type: optionType,
            transaction_type: transactionType
        };

        const targetUrl = placeFoTradeUrl;
        
        fetch(targetUrl, {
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
        .catch(error => console.error('Error placing manual trade:', error));
    }


    // --- Initial call and polling setup ---
    updateFoDashboardData();
    dataPollingInterval = setInterval(updateFoDashboardData, 5000);

});
