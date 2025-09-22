document.addEventListener('DOMContentLoaded', function() {
    // --- UI Elements ---
    const appContainer = document.getElementById('btst-app-container');
    const symbolSearchInput = document.getElementById('symbol-search');
    const symbolSearchResults = document.getElementById('symbol-search-results');
    const addToWatchlistBtn = document.getElementById('add-to-watchlist-btn');
    const watchlistContainer = document.getElementById('btst-watchlist');
    const createBatchBtn = document.getElementById('create-batch-btn');
    const batchListContainer = document.getElementById('user-batch-list');
    const deploySymbolSelect = document.getElementById('deploy-symbol-select');
    const deployBatchSelect = document.getElementById('deploy-batch-select');
    const deployTradeBtn = document.getElementById('deploy-trade-btn');
    const tradeLogContainer = document.getElementById('trade-log');
    const openPositionsContainer = document.getElementById('open-positions-container');
    const pendingPositionsContainer = document.getElementById('pending-positions-container');
    const reconcileBtn = document.getElementById('reconcile-btn');
    const bulkSquareOffSymbolSelect = document.getElementById('bulk-square-off-symbol-select');
    const bulkSquareOffBtn = document.getElementById('bulk-square-off-btn');


    // --- Modals ---
    const createBatchModal = document.getElementById('create-batch-modal');
    const newBatchNameInput = document.getElementById('new-batch-name');
    const confirmCreateBatchBtn = document.getElementById('confirm-create-batch');
    const cancelCreateBatchBtn = document.getElementById('cancel-create-batch');
    const manageBatchModal = document.getElementById('manage-batch-modal');
    const managedBatchNameSpan = document.getElementById('managed-batch-name');
    const allUsersList = document.getElementById('all-users-list');
    const closeManageBatchModalBtn = document.getElementById('close-manage-batch-modal');

    // --- API Endpoints ---
    const api = {
        watchlist: '/api/btst/watchlist/',
        search: '/api/btst/search_symbols/',
        batches: '/api/btst/batches/',
        addMember: '/api/btst/batches/add_member/',
        removeMember: '/api/btst/batches/remove_member/', // New API endpoint
        deploy: '/api/btst/deploy/',
        squareOff: '/api/btst/square_off/',
        squareOffAll: '/api/btst/square_off_all/', // New API endpoint
        openPositions: '/api/btst/open_positions/',
        allUsers: '/api/all_users/',
        reconcile: '/api/btst/reconcile/',
        logs: '/api/btst/logs/'
    };

    // --- Global State ---
    let watchlist = [];
    let batches = [];
    let openPositions = [];
    let allUsers = [];
    let currentBatchId = null;

    // --- Utility Functions ---
    const handleApiResponse = async (response) => {
        const data = await response.json();
        if (response.ok) {
            handleLog(data.message, data.status);
            return data;
        } else {
            handleLog(`API Error: ${data.message}`, 'error');
            throw new Error(`API Error: ${data.message}`);
        }
    };

    const handleLog = async (message, status = 'info') => {
        const payload = { message, status };
        await fetch(api.logs, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken
            },
            body: JSON.stringify(payload)
        });
        await fetchLogs(); // Immediately refresh the logs
    };

    const fetchLogs = async () => {
        const response = await fetch(api.logs);
        const data = await response.json();
        if (response.ok) {
            tradeLogContainer.innerHTML = '';
            data.logs.forEach(log => {
                const logItem = document.createElement('li');
                let statusClass = '';
                if (log.status === 'success') {
                    statusClass = 'log-success';
                } else if (log.status === 'error') {
                    statusClass = 'log-error';
                } else if (log.status === 'warning') {
                    statusClass = 'log-warning';
                }
                const timestamp = new Date(log.timestamp).toLocaleTimeString();
                logItem.innerHTML = `<span class="log-timestamp">[${timestamp}]</span> <span class="log-status ${statusClass}">${log.status.toUpperCase()}</span>: ${log.message}`;
                tradeLogContainer.appendChild(logItem);
            });
            tradeLogContainer.scrollTop = tradeLogContainer.scrollHeight;
        }
    };

    const debounce = (func, delay) => {
        let timeoutId;
        return (...args) => {
            clearTimeout(timeoutId);
            timeoutId = setTimeout(() => func.apply(this, args), delay);
        };
    };

    // --- Watchlist Functions ---
    const fetchWatchlist = async () => {
        const response = await fetch(api.watchlist);
        const data = await response.json();
        if (response.ok) {
            watchlist = data.watchlist;
            renderWatchlist();
        } else {
            handleLog(`Failed to fetch watchlist: ${data.message}`, 'error');
        }
    };

    const renderWatchlist = () => {
        watchlistContainer.innerHTML = '';
        deploySymbolSelect.innerHTML = '<option value="">-- Select a Symbol --</option>';
        if (watchlist.length > 0) {
            watchlist.forEach(symbol => {
                const li = document.createElement('li');
                li.innerHTML = `
                    <span>${symbol}</span>
                    <button class="btn btn-sell btn-sm delete-symbol" data-symbol="${symbol}">
                        <i data-feather="trash-2"></i>
                    </button>
                `;
                watchlistContainer.appendChild(li);

                const option = document.createElement('option');
                option.value = symbol;
                option.textContent = symbol;
                deploySymbolSelect.appendChild(option);
            });
        } else {
            watchlistContainer.innerHTML = '<li class="empty-state">Watchlist is empty.</li>';
        }
        feather.replace();
    };

    // --- Batch Functions ---
    const fetchBatches = async () => {
        const response = await fetch(api.batches);
        const data = await response.json();
        if (response.ok) {
            batches = data.batches;
            renderBatches();
        } else {
            handleLog(`Failed to fetch batches: ${data.message}`, 'error');
        }
    };

    const renderBatches = () => {
        batchListContainer.innerHTML = '';
        deployBatchSelect.innerHTML = '<option value="">-- Select a Batch --</option>';
        if (batches.length > 0) {
            batches.forEach(batch => {
                const memberCount = batch.members ? batch.members.length : 0;
                const li = document.createElement('li');
                li.innerHTML = `
                    <span>${batch.name} (${memberCount} users)</span>
                    <div class="batch-actions">
                        <button class="btn btn-secondary btn-sm manage-members-btn" data-batch-id="${batch.id}" data-batch-name="${batch.name}">
                            <i data-feather="users"></i> Manage
                        </button>
                        <button class="btn btn-sell btn-sm delete-batch" data-batch-id="${batch.id}">
                            <i data-feather="trash-2"></i>
                        </button>
                    </div>
                `;
                batchListContainer.appendChild(li);

                const option = document.createElement('option');
                option.value = batch.id;
                option.textContent = batch.name;
                deployBatchSelect.appendChild(option);
            });
        } else {
            batchListContainer.innerHTML = '<li class="empty-state">No batches created.</li>';
        }
        feather.replace();
    };
    
    const fetchAllUsers = async () => {
        const response = await fetch(api.allUsers);
        const data = await response.json();
        if (response.ok) {
            allUsers = data.users;
        } else {
            handleLog(`Failed to fetch user list: ${data.message}`, 'error');
        }
    };

    // --- Trade Functions ---
    const fetchOpenPositions = async () => {
        const response = await fetch(api.openPositions);
        const data = await response.json();
        if (response.ok) {
            openPositions = data.trades;
            renderOpenPositions();
        } else {
            handleLog(`Failed to fetch open positions: ${data.message}`, 'error');
        }
    };

    const renderOpenPositions = () => {
        const openTrades = openPositions.filter(trade => trade.status === 'OPEN');
        const pendingTrades = openPositions.filter(trade => trade.status === 'PENDING_ENTRY' || trade.status === 'PENDING_EXIT');
        
        // Render Open Trades
        openPositionsContainer.innerHTML = '';
        if (openTrades.length > 0) {
            const table = createTradesTable(openTrades, 'open');
            openPositionsContainer.appendChild(table);
        } else {
            openPositionsContainer.innerHTML = '<p class="empty-state">No open positions.</p>';
        }

        // Render Pending Trades
        pendingPositionsContainer.innerHTML = '';
        if (pendingTrades.length > 0) {
            const table = createTradesTable(pendingTrades, 'pending');
            pendingPositionsContainer.appendChild(table);
        } else {
            pendingPositionsContainer.innerHTML = '<p class="empty-state">No pending positions.</p>';
        }

        // Populate Bulk Square Off Select
        populateBulkSquareOffSelect(openTrades);

        feather.replace();
    };

    const createTradesTable = (trades, type) => {
        const table = document.createElement('table');
        table.classList.add('positions-table');
        const tableBody = `
            <thead>
                <tr>
                    <th>Symbol</th>
                    <th>Qty</th>
                    <th>Entry Price</th>
                    <th>Batch</th>
                    <th>Status</th>
                    <th>Actions</th>
                </tr>
            </thead>
            <tbody>
                ${trades.map(trade => `
                    <tr>
                        <td>${trade.symbol}</td>
                        <td>${trade.filled_quantity || trade.quantity}</td>
                        <td>${trade.entry_price ? `₹${trade.entry_price.toFixed(2)}` : 'N/A'}</td>
                        <td>${trade.batch__name}</td>
                        <td><span class="status-${trade.status.toLowerCase().replace('_', '-')}">${trade.status.replace('_', ' ')}</span></td>
                        <td>
                            ${type === 'open' ? `
                            <button class="btn btn-danger btn-sm square-off-btn" data-trade-id="${trade.id}">
                                <i data-feather="x-circle"></i> Square Off
                            </button>
                            ` : 'Awaiting Reconciliation...'}
                        </td>
                    </tr>
                `).join('')}
            </tbody>
        `;
        table.innerHTML = tableBody;
        return table;
    };
    
    const populateBulkSquareOffSelect = (openTrades) => {
        bulkSquareOffSymbolSelect.innerHTML = '<option value="">-- Select a Symbol --</option>';
        const uniqueSymbols = [...new Set(openTrades.map(trade => trade.symbol))];
        uniqueSymbols.forEach(symbol => {
            const option = document.createElement('option');
            option.value = symbol;
            option.textContent = symbol;
            bulkSquareOffSymbolSelect.appendChild(option);
        });
    };

    // --- Event Listeners ---
    const handleAddSymbol = async (symbol) => {
        if (symbol) {
            const response = await fetch(api.watchlist, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ symbol })
            });
            await handleApiResponse(response);
            await fetchWatchlist();
            symbolSearchInput.value = '';
            symbolSearchResults.style.display = 'none';
        } else {
            handleLog('Please enter a symbol to add.', 'error');
        }
    };

    addToWatchlistBtn.addEventListener('click', async () => {
        const symbol = symbolSearchInput.value.toUpperCase().trim();
        handleAddSymbol(symbol);
    });
    
    watchlistContainer.addEventListener('click', async (e) => {
        if (e.target.closest('.delete-symbol')) {
            const symbol = e.target.closest('.delete-symbol').dataset.symbol;
            const response = await fetch(api.watchlist, {
                method: 'DELETE',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ symbol })
            });
            await handleApiResponse(response);
            await fetchWatchlist();
        }
    });
    
    batchListContainer.addEventListener('click', async (e) => {
        const deleteBtn = e.target.closest('.delete-batch');
        if (deleteBtn) {
            const batchId = deleteBtn.dataset.batchId;
            const response = await fetch(`${api.batches}${batchId}/`, {
                method: 'DELETE',
                headers: { 'X-CSRFToken': csrfToken }
            });
            await handleApiResponse(response);
            await fetchBatches();
        }
        
        const manageBtn = e.target.closest('.manage-members-btn');
        if (manageBtn) {
            currentBatchId = manageBtn.dataset.batchId;
            managedBatchNameSpan.textContent = manageBtn.dataset.batchName;
            renderAllUsers();
            manageBatchModal.style.display = 'flex';
        }
    });

    deployTradeBtn.addEventListener('click', async () => {
        const symbol = deploySymbolSelect.value;
        const batchId = deployBatchSelect.value;
        if (symbol && batchId) {
            handleLog(`Deploying trade for ${symbol} to batch ${batches.find(b => b.id == batchId).name}...`, 'info');
            const response = await fetch(api.deploy, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ symbol, batch_id: batchId })
            });
            await handleApiResponse(response);
            await fetchOpenPositions();
        } else {
            handleLog('Please select a symbol and a batch to deploy a trade.', 'error');
        }
    });

    openPositionsContainer.addEventListener('click', async (e) => {
        if (e.target.closest('.square-off-btn')) {
            const btn = e.target.closest('.square-off-btn');
            const tradeId = btn.dataset.tradeId;
            handleLog(`Squaring off single trade with ID: ${tradeId}...`, 'info');
            const response = await fetch(api.squareOff, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ trade_id: tradeId })
            });
            await handleApiResponse(response);
        }
    });

    bulkSquareOffBtn.addEventListener('click', async () => {
        const symbol = bulkSquareOffSymbolSelect.value;
        if (symbol) {
            handleLog(`Initiating bulk square off for all open trades of symbol: ${symbol}...`, 'warning');
            const response = await fetch(api.squareOffAll, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ symbol })
            });
            await handleApiResponse(response);
        } else {
            handleLog('Please select a symbol for bulk square off.', 'error');
        }
    });

    reconcileBtn.addEventListener('click', async () => {
        handleLog('Manually triggering reconciliation...', 'info');
        const response = await fetch(api.reconcile, {
            method: 'POST',
            headers: { 'X-CSRFToken': csrfToken }
        });
        await handleApiResponse(response);
        await fetchOpenPositions();
    });

    // --- Modal Event Listeners ---
    createBatchBtn.addEventListener('click', () => {
        createBatchModal.style.display = 'flex';
    });

    cancelCreateBatchBtn.addEventListener('click', () => {
        createBatchModal.style.display = 'none';
        newBatchNameInput.value = '';
    });

    confirmCreateBatchBtn.addEventListener('click', async () => {
        const name = newBatchNameInput.value.trim();
        if (name) {
            const response = await fetch(api.batches, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ name })
            });
            await handleApiResponse(response);
            await fetchBatches();
            createBatchModal.style.display = 'none';
            newBatchNameInput.value = '';
        } else {
            handleLog('Batch name cannot be empty.', 'error');
        }
    });
    
    closeManageBatchModalBtn.addEventListener('click', () => {
        manageBatchModal.style.display = 'none';
    });

    allUsersList.addEventListener('click', async (e) => {
        const addBtn = e.target.closest('.add-user-to-batch-btn');
        const removeBtn = e.target.closest('.remove-user-from-batch-btn');
        if (addBtn) {
            const userId = addBtn.dataset.userId;
            const response = await fetch(api.addMember, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ batch_id: currentBatchId, user_id: userId })
            });
            const data = await handleApiResponse(response);
            if (data.status === 'success') {
                await fetchBatches();
                renderAllUsers();
            }
        } else if (removeBtn) {
            const userId = removeBtn.dataset.userId;
            const response = await fetch(api.removeMember, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ batch_id: currentBatchId, user_id: userId })
            });
            const data = await handleApiResponse(response);
            if (data.status === 'success') {
                await fetchBatches();
                renderAllUsers();
            }
        }
    });

    const renderAllUsers = () => {
        const currentBatch = batches.find(b => b.id == currentBatchId);
        const memberIds = new Set(currentBatch.members.map(m => m.id));
        allUsersList.innerHTML = '';
        
        if (allUsers.length > 0) {
            allUsers.forEach(user => {
                const isMember = memberIds.has(user.id);
                const li = document.createElement('li');
                li.className = 'user-item flex justify-between items-center space-x-2';
                
                let userContent = `<span>${user.username}</span>`;
                if (user.batches.length > 0) {
                    const batchNames = user.batches.join(', ');
                    userContent += `<span class="user-badge" title="Member of: ${batchNames}">${batchNames}</span>`;
                }
                
                const buttonContent = isMember 
                    ? `<button class="btn btn-danger btn-sm remove-user-from-batch-btn" data-user-id="${user.id}">
                          <i data-feather="minus-circle"></i> Remove
                       </button>`
                    : `<button class="btn btn-primary btn-sm add-user-to-batch-btn" data-user-id="${user.id}">
                         <i data-feather="plus"></i> Add
                       </button>`;

                li.innerHTML = `<div class="flex items-center space-x-2">${userContent}</div> ${buttonContent}`;
                allUsersList.appendChild(li);
            });
        } else {
            allUsersList.innerHTML = '<li class="empty-state">No regular users available to add.</li>';
        }
        feather.replace();
    };

    // --- Symbol Search functionality ---
    const handleSearch = debounce(async (query) => {
        if (query.length > 1) {
            const response = await fetch(`${api.search}?query=${query}`);
            const data = await response.json();
            if (response.ok) {
                renderSearchResults(data.symbols);
            } else {
                handleLog(`Search failed: ${data.message}`, 'error');
            }
        } else {
            symbolSearchResults.innerHTML = '';
            symbolSearchResults.style.display = 'none';
        }
    }, 300);

    const renderSearchResults = (symbols) => {
        symbolSearchResults.innerHTML = '';
        if (symbols.length > 0) {
            const ul = document.createElement('ul');
            symbols.forEach(symbol => {
                const li = document.createElement('li');
                li.textContent = symbol;
                li.addEventListener('click', () => {
                    symbolSearchInput.value = symbol;
                    symbolSearchResults.innerHTML = '';
                    symbolSearchResults.style.display = 'none';
                    symbolSearchInput.focus();
                });
                ul.appendChild(li);
            });
            symbolSearchResults.appendChild(ul);
            symbolSearchResults.style.display = 'block';
        } else {
            symbolSearchResults.innerHTML = '<p class="empty-state">No symbols found.</p>';
            symbolSearchResults.style.display = 'block';
        }
    };
    
    symbolSearchInput.addEventListener('input', (e) => {
        const query = e.target.value.trim();
        handleSearch(query);
    });

    document.addEventListener('click', (e) => {
        if (!e.target.closest('.search-container')) {
            symbolSearchResults.style.display = 'none';
        }
    });

    // --- Initial Data Fetch ---
    const initDashboard = async () => {
        await fetchLogs();
        await fetchWatchlist();
        await fetchBatches();
        await fetchAllUsers();
        await fetchOpenPositions();

        setInterval(async () => {
            await fetchOpenPositions();
        }, 30000); // Poll every 30 seconds
    };

    initDashboard();
});
