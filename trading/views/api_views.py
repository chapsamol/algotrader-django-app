from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from .utils import is_market_open, get_redis_connection
from .models import Trade, SimulationTrade, AlgoTrade
import json
import logging
from trading.decorators import token_required  # Updated import
logger = logging.getLogger(__name__)
redis_client = get_redis_connection()

@login_required
def get_dashboard_data(request):
    """Fetch live dashboard data from Redis and database."""
    data = {
        'top_gainers': [], 'top_losers': [],
        'top_sectors': [], 'bottom_sectors': [],
        'is_ws_running': False,
        'grouped_trades': {},
        'simulation_summary': {'total_pnl': 0, 'wins': 0, 'losses': 0},
        'algotrades': [],
        'simulation_trades': []
    }
    
    instrument_map = {}
    live_data = {}
    fno_symbols = set()
    if redis_client:
        try:
            data['is_ws_running'] = redis_client.get('websocket_status') == b'running'
            instrument_map = json.loads(redis_client.get('instrument_map') or '{}')
            live_data = json.loads(redis_client.get('live_data') or '{}')
            fno_symbols = redis_client.smembers('fno_tradable_symbols')
            top_gainers_raw = redis_client.get('top_gainers')
            top_losers_raw = redis_client.get('top_losers')
            top_sectors_raw = redis_client.get('top_sectors')
            bottom_sectors_raw = redis_client.get('bottom_sectors')
            top_gainers = json.loads(top_gainers_raw) if top_gainers_raw else []
            top_losers = json.loads(top_losers_raw) if top_losers_raw else []
            for stock in top_gainers:
                stock['is_fno'] = stock['symbol'] in fno_symbols
            for stock in top_losers:
                stock['is_fno'] = stock['symbol'] in fno_symbols
            data['top_gainers'] = top_gainers
            data['top_losers'] = top_losers
            data['top_sectors'] = json.loads(top_sectors_raw) if top_sectors_raw else []
            data['bottom_sectors'] = json.loads(bottom_sectors_raw) if bottom_sectors_raw else []
        except Exception as e:
            logger.error(f"API Error fetching Redis data: {e}")
    
    if request.user.is_authenticated:
        open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
        grouped_trades = {}
        for trade in open_trades_qs:
            group_id = trade.trade_group_id
            if group_id not in grouped_trades:
                grouped_trades[group_id] = {'trades': [], 'pnl': 0}
            token = next((t for t, d in instrument_map.items() if d['symbol'] == trade.symbol), None)
            ltp = live_data.get(token, {}).get('ltp', trade.entry_price)
            pnl = 0
            if ltp and trade.entry_price:
                if trade.transaction_type == 'BUY':
                    pnl = (ltp - trade.entry_price) * trade.quantity
                else:
                    pnl = (trade.entry_price - ltp) * trade.quantity
            grouped_trades[group_id]['trades'].append({
                'id': trade.id, 'symbol': trade.symbol, 'transaction_type': trade.transaction_type,
                'quantity': trade.quantity, 'entry_price': trade.entry_price
            })
            grouped_trades[group_id]['pnl'] += pnl
        data['grouped_trades'] = grouped_trades
        if request.user.is_superuser:
            sim_trades = SimulationTrade.objects.filter(user=request.user)
            data['simulation_summary'] = {
                'total_pnl': sum(t.pnl for t in sim_trades.filter(status='CLOSED')),
                'wins': sim_trades.filter(status='CLOSED', pnl__gt=0).count(),
                'losses': sim_trades.filter(status='CLOSED', pnl__lte=0).count()
            }
            algotrades_qs = AlgoTrade.objects.all().order_by('-entry_time')[:10]
            data['algotrades'] = list(algotrades_qs.values('symbol', 'transaction_type', 'entry_price', 'status', 'pnl'))
            ist = pytz.timezone('Asia/Kolkata')
            sim_trades_qs = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
            data['simulation_trades'] = [{
                'symbol': trade.symbol,
                'option_type': trade.option_type,
                'entry_price': trade.entry_price,
                'exit_price': trade.exit_price,
                'pnl': trade.pnl,
                'status': trade.status,
                'target_price': trade.target_price,
                'stop_loss_price': trade.stop_loss_price,
                'exit_reason': trade.exit_reason,
                'entry_time': trade.entry_time.astimezone(ist).strftime('%Y-%m-%d %H:%M:%S %Z') if trade.entry_time else None,
                'exit_time': trade.exit_time.astimezone(ist).strftime('%Y-%m-%d %H:%M:%S %Z') if trade.exit_time else None,
            } for trade in sim_trades_qs]
    return JsonResponse(data)

@login_required
def get_volatility_scanner_data(request):
    """Fetch volatility scanner data from Redis."""
    data = {
        'unwinding_results': [],
        'top_stocks_details': [],
        'last_updated': None
    }
    try:
        if redis_client:
            scanner_data_raw = redis_client.get('volatility_scanner_data')
            if scanner_data_raw:
                data = json.loads(scanner_data_raw)
    except Exception as e:
        logger.error(f"API Error fetching volatility scanner data from Redis: {e}")
    return JsonResponse(data)

@login_required
def get_live_scanner_data(request):
    """Fetch live scanner data from Redis."""
    data = {'gainers': [], 'losers': [], 'market_status': 'closed'}
    try:
        if redis_client:
            data['market_status'] = 'open' if is_market_open() else 'closed'
            scanner_data_raw = redis_client.get('live_scanner_results')
            if scanner_data_raw:
                scanner_data = json.loads(scanner_data_raw)
                data['gainers'] = scanner_data.get('gainers', [])
                data['losers'] = scanner_data.get('losers', [])
    except Exception as e:
        logger.error(f"API Error fetching live scanner data from Redis: {e}")
    return JsonResponse(data)

@login_required
def get_live_nifty50_data(request):
    """Fetch live Nifty 50 data from Redis."""
    data = {'gainers': [], 'losers': [], 'market_status': 'closed'}
    try:
        if redis_client:
            data['market_status'] = 'open' if is_market_open() else 'closed'
            gainers_raw = redis_client.get('nifty50_live_gainers')
            losers_raw = redis_client.get('nifty50_live_losers')
            data['gainers'] = json.loads(gainers_raw) if gainers_raw else []
            data['losers'] = json.loads(losers_raw) if losers_raw else []
    except Exception as e:
        logger.error(f"API Error fetching live Nifty 50 data from Redis: {e}")
    return JsonResponse(data)

@login_required
def get_nifty500_performance_data(request):
    """Fetch Nifty 500 performance data from Redis."""
    duration = request.GET.get('duration', '30')
    data = {'top_gainers': [], 'top_losers': []}
    try:
        if redis_client:
            gainers_key = f'nifty500_perf:{duration}d:gainers'
            losers_key = f'nifty500_perf:{duration}d:losers'
            gainers_raw = redis_client.get(gainers_key)
            losers_raw = redis_client.get(losers_key)
            data['top_gainers'] = json.loads(gainers_raw) if gainers_raw else []
            data['top_losers'] = json.loads(losers_raw) if losers_raw else []
    except Exception as e:
        logger.error(f"API Error fetching Nifty 500 performance data from Redis: {e}")
    return JsonResponse(data)

@login_required
def check_backtest_status(request, job_id):
    """Check the status of a backtest job."""
    status_data = {'status': 'not_found', 'progress': 0}
    try:
        if redis_client:
            status_raw = redis_client.get(f"backtest_job:{job_id}:status")
            if status_raw:
                status_data = json.loads(status_raw)
    except Exception as e:
        logger.error(f"API Error checking backtest status: {e}")
        status_data['status'] = f"Error: {e}"
    return JsonResponse(status_data)