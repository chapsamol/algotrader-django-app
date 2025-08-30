from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import JsonResponse, HttpResponse
from trading.utils import get_redis_connection
from trading import simulation  # Updated importfrom django.contrib import messages
import uuid
import json
import csv
from trading.decorators import token_required  # Updated import

redis_client = get_redis_connection()

def is_superuser(user):
    return user.is_superuser

@login_required
@token_required
def backtester_view(request, token):
    """Render the analysis hub page."""
    if 'backtest_job_id' in request.session:
        del request.session['backtest_job_id']
    return render(request, 'trading/backtester.html', {'token': token})

@login_required
@user_passes_test(is_superuser)
@token_required
def start_simulation_view(request, token):
    """Start a simulation for the user."""
    simulation.start_simulation(request.user)
    messages.success(request, "Simulation started successfully.")
    return redirect('dashboard', token=token)

@login_required
@user_passes_test(is_superuser)
@token_required
def stop_simulation_view(request, token):
    """Stop the current simulation."""
    simulation.stop_simulation()
    messages.success(request, "Simulation stopped successfully.")
    return redirect('dashboard', token=token)

@login_required
@user_passes_test(is_superuser)
@token_required
def export_simulation_csv(request, token):
    """Export simulation trades as CSV."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="simulation_trades.csv"'
    writer = csv.writer(response)
    writer.writerow(
        ['Symbol', 'Option Type', 'Entry Price', 'Exit Price', 'Entry Time', 'Exit Time', 'P&L', 'Exit Reason'])
    trades = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
    for trade in trades:
        writer.writerow([
            trade.symbol,
            trade.option_type,
            trade.entry_price,
            trade.exit_price,
            trade.entry_time.strftime('%Y-%m-%d %H:%M:%S'),
            trade.exit_time.strftime('%Y-%m-%d %H:%M:%S') if trade.exit_time else '',
            trade.pnl,
            trade.exit_reason
        ])
    return response

@login_required
@token_required
def run_5ema_backtest_view(request, token):
    """Submit a 5 EMA backtest job."""
    if request.method == 'POST':
        job_id = uuid.uuid4().hex
        job_data = {
            'type': '5ema_backtest',
            'job_id': job_id,
            'user_id': request.user.id
        }
        try:
            redis_client.lpush('backtest_jobs', json.dumps(job_data))
            request.session['backtest_job_id'] = job_id
            return JsonResponse({'status': 'ok', 'job_id': job_id})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})

@login_required
def stop_backtest_job(request, job_id):
    """Stop a backtest job."""
    if request.method == 'POST':
        try:
            redis_client.set(f"backtest_job:{job_id}:stop_flag", "1", ex=3600)
            return JsonResponse({'status': 'ok', 'message': 'Stop signal sent.'})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})

@login_required
@token_required
def download_backtest_result(request, job_id, token):
    """Download backtest result as CSV."""
    try:
        if redis_client:
            result_raw = redis_client.get(f"backtest_job:{job_id}:result")
            if result_raw:
                response = HttpResponse(result_raw, content_type='text/csv')
                response['Content-Disposition'] = f'attachment; filename="nifty50_intraday_backtest_{job_id[:8]}.csv"'
                return response
    except Exception as e:
        messages.error(request, f"Could not retrieve download: {e}")
    return redirect('backtester', token=token)