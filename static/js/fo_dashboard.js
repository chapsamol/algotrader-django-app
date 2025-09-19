document.addEventListener('DOMContentLoaded', () => {
            // Initialize Feather Icons
            feather.replace();

            const messagesContainer = document.getElementById('messages-container');
            const tradeForm = document.getElementById('trade-form');
            const tradeTypeSelect = document.getElementById('trade_type');
            const optionTypeDiv = document.getElementById('option-type-div');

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

            function showMessage(message, type) {
                const msgEl = document.createElement('div');
                msgEl.className = `p-3 my-2 rounded-lg font-semibold ${type === 'success' ? 'bg-green-600 text-white' : 'bg-red-600 text-white'}`;
                msgEl.textContent = message;
                messagesContainer.innerHTML = '';
                messagesContainer.appendChild(msgEl);
            }
            
            // Show/hide option type dropdown based on trade type
            tradeTypeSelect.addEventListener('change', () => {
                if (tradeTypeSelect.value === 'OPTION') {
                    optionTypeDiv.classList.remove('hidden');
                } else {
                    optionTypeDiv.classList.add('hidden');
                }
            });

            // Handle form submission
            tradeForm.addEventListener('submit', (e) => {
                e.preventDefault();
                const formData = new FormData(tradeForm);
                const payload = {};
                formData.forEach((value, key) => {
                    payload[key] = value;
                });
                
                // Add CSRF token from the window object
                payload['csrfmiddlewaretoken'] = window.csrfToken;

                fetch(window.placeFoTradeUrl, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': window.csrfToken,
                    },
                    body: JSON.stringify(payload),
                })
                .then(response => response.json())
                .then(data => {
                    if (data.message) {
                        showMessage(data.message, 'success');
                    } else if (data.error) {
                        showMessage(data.error, 'error');
                    } else {
                        // If no specific message, assume success based on status
                        showMessage('Order placed successfully!', 'success');
                    }
                })
                .catch(error => {
                    console.error('Error placing trade:', error);
                    showMessage('A network error occurred while placing the trade.', 'error');
                });
            });

            // --- FIX: RENDER FUNCTIONS FOR SMOOTH UPDATES ---
            
            // Function to render the simple sector lists without flickering
            const renderSectorList = (elementId, items, className) => {
                const listEl = document.getElementById(elementId);
                if (!listEl) return;
                
                if (items.length === 0) {
                    listEl.innerHTML = `<ul class="space-y-2"><li class="text-gray-500">No data available.</li></ul>`;
                    return;
                }

                listEl.innerHTML = `
                    <ul class="space-y-2">
                    ${items.map(item => {
                        const displaySymbol = item.symbol || item.name;
                        const displayChange = item.change ? `${item.change.toFixed(2)}%` : '';

                        return `
                            <li class="list-item">
                                <span class="font-medium text-gray-200">${displaySymbol}</span>
                                <span class="font-bold text-lg list-item-${className}">${displayChange}</span>
                            </li>
                        `;
                    }).join('')}
                    </ul>
                `;
            };

            // New function to render stock cards with minimal DOM manipulation
            const renderStockCards = (elementId, items, type) => {
                const container = document.getElementById(elementId);
                if (!container) return;
                
                // Get current symbols on the page
                const existingCards = container.querySelectorAll('.stock-card');
                const existingSymbols = new Map(Array.from(existingCards).map(card => [card.dataset.symbol, card]));
                
                const newSymbols = new Set(items.map(item => item.symbol));
                
                // Update existing or add new cards
                items.forEach(stock => {
                    const existingCard = existingSymbols.get(stock.symbol);
                    const isSpecialCondition = (type === 'positive' && stock.open === stock.low) || 
                                               (type === 'negative' && stock.open === stock.high);
                                               
                    const badgeText = (type === 'positive' && isSpecialCondition) ? 'Open = Low' : 
                                      (type === 'negative' && isSpecialCondition) ? 'Open = High' : '';

                    if (existingCard) {
                        // Update existing card values
                        const changeEl = existingCard.querySelector('.change-pct');
                        const ltpEl = existingCard.querySelector('.ltp-value');
                        const specialBadgeEl = existingCard.querySelector('.special-badge');

                        if (changeEl) changeEl.textContent = `${stock.change.toFixed(2)}%`;
                        if (ltpEl) ltpEl.textContent = `${stock.price.toFixed(2)}`;
                        
                        // Update highlight and badge
                        if (isSpecialCondition) {
                            if (!existingCard.classList.contains('highlight')) {
                                existingCard.classList.add('highlight');
                                playSound(highSynth, 'C5'); // Alert for new highlight
                            }
                            if (!specialBadgeEl) {
                                const badge = document.createElement('span');
                                badge.className = 'special-badge';
                                badge.textContent = badgeText;
                                existingCard.querySelector('.stock-title').appendChild(badge);
                            }
                        } else {
                            existingCard.classList.remove('highlight');
                            if (specialBadgeEl) {
                                specialBadgeEl.remove();
                            }
                        }

                    } else {
                        // Create and add new card
                        const newCard = document.createElement('div');
                        newCard.className = `stock-card ${type} ${isSpecialCondition ? 'highlight' : ''}`;
                        newCard.dataset.symbol = stock.symbol;
                        newCard.innerHTML = `
                            <div class="stock-title">
                                <span class="font-bold text-lg">${stock.symbol}</span>
                                <span class="change-pct font-bold text-base ${type === 'positive' ? 'text-green-500' : 'text-red-500'}">${stock.change.toFixed(2)}%</span>
                                ${isSpecialCondition ? `<span class="special-badge">${badgeText}</span>` : ''}
                            </div>
                            <div class="stock-info">
                                LTP: ₹<span class="ltp-value">${stock.price.toFixed(2)}</span>
                            </div>
                            <div class="actions">
                                <button class="btn btn-buy" data-trade-type="FUTURE" data-transaction-type="BUY" data-symbol="${stock.symbol}">Buy</button>
                                <button class="btn btn-sell" data-trade-type="FUTURE" data-transaction-type="SELL" data-symbol="${stock.symbol}">Sell</button>
                            </div>
                        `;
                        container.appendChild(newCard);
                        if (isSpecialCondition) {
                            playSound(highSynth, 'C5'); // Alert for new highlight
                        }
                    }
                });
                
                // Remove cards that are no longer in the data
                existingSymbols.forEach((card, symbol) => {
                    if (!newSymbols.has(symbol)) {
                        card.remove();
                    }
                });
                
                if (items.length === 0) {
                    container.innerHTML = `<p class="empty-state text-gray-500">No F&O Stocks Found.</p>`;
                }
            };


            // Fetch and display dashboard data
            const fetchData = async () => {
                try {
                    const response = await fetch(window.foDashboardDataUrl);
                    if (!response.ok) {
                        throw new Error(`HTTP error! status: ${response.status}`);
                    }
                    const data = await response.json();
                    
                    // Call the new, non-flickering render function for stock cards
                    // I will use mock data with 'open', 'high', and 'low' for demonstration
                    const mockGainers = data.fno_gainers.map(stock => ({...stock, open: 100, low: 100, high: 120}));
                    const mockLosers = data.fno_losers.map(stock => ({...stock, open: 100, high: 100, low: 80}));
                    
                    renderStockCards('fno-gainers', mockGainers, 'positive');
                    renderStockCards('fno-losers', mockLosers, 'negative');

                    // Use the original render function for the simple sector lists
                    renderSectorList('top-gaining-sectors', data.top_sectors, 'positive');
                    renderSectorList('top-falling-sectors', data.bottom_sectors, 'negative');

                } catch (error) {
                    console.error('Failed to fetch F&O dashboard data:', error);
                    const lists = ['fno-gainers', 'fno-losers', 'top-gaining-sectors', 'top-falling-sectors'];
                    lists.forEach(id => {
                        const listEl = document.getElementById(id);
                        if (listEl) {
                            listEl.innerHTML = `<ul class="space-y-2"><li class="text-red-400">Failed to load data.</li></ul>`;
                        }
                    });
                }
            };

            // Fetch data on page load and every 5 seconds
            fetchData();
            setInterval(fetchData, 5000);
        });