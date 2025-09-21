document.addEventListener('DOMContentLoaded', function() {
    // --- UI Elements ---
    const appContainer = document.getElementById('btst-app-container');
    const symbolSearchInput = document.getElementById('symbol-search');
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

    // --- API Endpoints ---
    const api = {
        watchlist: '/api/btst/watchlist/',
        batches: '/api/btst/batches/',
        deploy: '/api/btst/deploy/',
        squareOff: '/api/btst/square_off/'
    };

    // --- Global State ---
    let watchlist = [];
    let batches = [];
    let openPositions = [];

    // --- Utility Functions ---
    const handleApiResponse = async (response) => {
        if (response.ok) {
            const data = await response.json();
            handleLog(data.message, data.status);
            return data;
        } else {
            const errorText = await response.text();
            handleLog(`API Error: ${errorText}`, 'error');
            throw new Error(`API Error: ${errorText}`);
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

    // --- Watchlist Functions ---
    const fetchWatchlist = async () => {
        const response = await fetch(api.watchlist);
        const data = await handleApiResponse(response);
        if (data && data.watchlist) {
            watchlist = data.watchlist;
            renderWatchlist();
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
        const data = await handleApiResponse(response);
        if (data && data.batches) {
            batches = data.batches;
            renderBatches();
        }
    };

    const renderBatches = () => {
        batchListContainer.innerHTML = '';
        deployBatchSelect.innerHTML = '<option value="">-- Select a Batch --</option>';
        if (batches.length > 0) {
            batches.forEach(batch => {
                const li = document.createElement('li');
                li.innerHTML = `
                    <span>${batch.name} (${batch.members.length} users)</span>
                    <div class="batch-actions">
                        <button class="btn btn-secondary btn-sm edit-batch" data-batch-id="${batch.id}">
                            <i data-feather="edit"></i>
                        </button>
                        <button class="btn btn-sell btn-sm delete-batch" data-batch-id="${batch.id}">
                            <i data-feather="trash-2"></i>
                        </button>
                    </div>
                `;
                batchListContainer.appendChild(li);

                const option = document.createElement('option');
                option.value = batch.id;
                option.textContent = `${batch.name} (${batch.members.length} users)`;
                deployBatchSelect.appendChild(option);
            });
        } else {
            batchListContainer.innerHTML = '<li class="empty-state">No batches created.</li>';
        }
        feather.replace();
    };

    // --- Trade Functions ---
    const fetchOpenPositions = async () => {
        const response = await fetch(api.watchlist);
        const data = await handleApiResponse(response);
        if (data && data.open_positions) {
            openPositions = data.open_positions;
            renderOpenPositions();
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
                            <td>${trade.quantity}</td>
                            <td>${trade.batch_name}</td>
                            <td><span class="status-${trade.status.toLowerCase()}">${trade.status}</span></td>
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
    addToWatchlistBtn.addEventListener('click', async () => {
        const symbol = symbolSearchInput.value.toUpperCase().trim();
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
        } else {
            handleLog('Please enter a symbol to add.', 'error');
        }
    });

    watchlistContainer.addEventListener('click', async (e) => {
        if (e.target.closest('.delete-symbol')) {
            const symbol = e.target.closest('.delete-symbol').dataset.symbol;
            const response = await fetch(`${api.watchlist}${symbol}/`, {
                method: 'DELETE',
                headers: { 'X-CSRFToken': csrfToken }
            });
            await handleApiResponse(response);
            await fetchWatchlist();
        }
    });

    deployTradeBtn.addEventListener('click', async () => {
        const symbol = deploySymbolSelect.value;
        const batchId = deployBatchSelect.value;
        if (symbol && batchId) {
            handleLog(`Deploying trade for ${symbol} to batch ${batchId}...`, 'info');
            const response = await fetch(`${api.deploy}${symbol}/${batchId}/`, {
                method: 'POST',
                headers: { 'X-CSRFToken': csrfToken }
            });
            await handleApiResponse(response);
            // Refresh positions after deployment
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
            const response = await fetch(`${api.squareOff}${symbol}/${batchId}/`, {
                method: 'POST',
                headers: { 'X-CSRFToken': csrfToken }
            });
            await handleApiResponse(response);
            // Refresh positions after squaring off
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

    // --- Initial Data Fetch ---
    const initDashboard = () => {
        fetchWatchlist();
        fetchBatches();
        fetchOpenPositions();
        // Set up polling to refresh data every 10 seconds
        setInterval(() => {
            fetchOpenPositions();
            // We only need to fetch watchlist and batches once per session unless modified
        }, 10000);
    };

    initDashboard();
});
