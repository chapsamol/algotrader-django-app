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
    const deploymentStatusDiv = document.getElementById('deployment-status');
    const tradeLogContainer = document.getElementById('trade-log');
    const openPositionsContainer = document.getElementById('open-positions-container');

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
        deploy: '/api/btst/deploy/',
        squareOff: '/api/btst/square_off/',
        openPositions: '/api/btst/open_positions/',
        allUsers: '/api/all_users/',
        reconcile: '/api/btst/reconcile/'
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

    const handleLog = (message, status = 'info') => {
        const logItem = document.createElement('li');
        const timestamp = new Date().toLocaleTimeString();
        let statusClass = '';
        if (status === 'success') {
            statusClass = 'log-success';
        } else if (status === 'error') {
            statusClass = 'log-error';
        } else if (status === 'warning') {
            statusClass = 'log-warning';
        }
        logItem.innerHTML = `<span class="log-timestamp">[${timestamp}]</span> <span class="log-status ${statusClass}">${status.toUpperCase()}</span>: ${message}`;
        tradeLogContainer.appendChild(logItem);
        tradeLogContainer.scrollTop = tradeLogContainer.scrollHeight;
    };
    
    // Simple debounce function for the search input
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
            openPositions = data.open_positions;
            renderOpenPositions();
        } else {
            handleLog(`Failed to fetch open positions: ${data.message}`, 'error');
        }
    };

    const renderOpenPositions = () => {
        openPositionsContainer.innerHTML = '';
        if (openPositions.length > 0) {
            const table = document.createElement('table');
            table.classList.add('positions-table');
            table.innerHTML = `
                <thead>
                    <tr>
                        <th>Symbol</th>
                        <th>Entry Price</th>
                        <th>Quantity</th>
                        <th>Batch</th>
                        <th>Status</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>
                    ${openPositions.map(trade => `
                        <tr>
                            <td>${trade.symbol}</td>
                            <td>₹${trade.entry_price.toFixed(2)}</td>
                            <td>${trade.filled_quantity}</td>
                            <td>${trade.batch__name}</td>
                            <td><span class="status-open">${trade.status}</span></td>
                            <td>
                                <button class="btn btn-danger btn-sm square-off-btn" data-symbol="${trade.symbol}" data-batch-id="${trade.batch_id}">
                                    <i data-feather="x-circle"></i> Square Off
                                </button>
                            </td>
                        </tr>
                    `).join('')}
                </tbody>
            `;
            openPositionsContainer.appendChild(table);
        } else {
            openPositionsContainer.innerHTML = '<p class="empty-state">No open positions.</p>';
        }
        feather.replace();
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
            symbolSearchResults.style.display = 'none'; // Hide dropdown after adding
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
            await fetchBatches(); // Re-fetch all batches to update the UI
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
            handleLog(`Deploying trade for ${symbol} to batch ${batchId}...`, 'info');
            const response = await fetch(api.deploy, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ symbol, batch_id: batchId })
            });
            await handleApiResponse(response);
            await fetch(api.reconcile, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
            await fetchOpenPositions();
        } else {
            handleLog('Please select a symbol and a batch to deploy a trade.', 'error');
        }
    });

    openPositionsContainer.addEventListener('click', async (e) => {
        if (e.target.closest('.square-off-btn')) {
            const btn = e.target.closest('.square-off-btn');
            const symbol = btn.dataset.symbol;
            const batchId = btn.dataset.batchId;
            handleLog(`Squaring off positions for ${symbol} in batch ${batchId}...`, 'info');
            const response = await fetch(api.squareOff, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrfToken
                },
                body: JSON.stringify({ symbol, batch_id: batchId })
            });
            await handleApiResponse(response);
            await fetch(api.reconcile, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
            await fetchOpenPositions();
        }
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
                    li.classList.add('existing-member');
                }
                
                const buttonContent = isMember 
                    ? '<span class="text-sm text-gray-500">Already in this batch</span>'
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
        await fetchWatchlist();
        await fetchBatches();
        await fetchAllUsers();
        await fetchOpenPositions(); 

        setInterval(async () => {
            await fetchOpenPositions();
        }, 10000);
    };

    initDashboard();
});
