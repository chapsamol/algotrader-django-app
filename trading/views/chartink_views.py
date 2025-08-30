from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from trading.forms import ChartinkStrategyForm
from trading.models import ChartinkStrategy
from trading.utils import send_telegram_message
from trading.decorators import token_required  # Updated import

@login_required
@token_required
def chartink_scanner_view(request, token, strategy_id=None):
    """Handle Chartink strategy creation and editing."""
    instance = None
    if strategy_id:
        instance = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)
    if request.method == 'POST':
        if not instance:
            user_strategy_count = ChartinkStrategy.objects.filter(user=request.user).count()
            if user_strategy_count >= 4:
                messages.error(request, "You have reached the maximum of 4 strategies for the basic plan. Please contact 7749995311 for a custom plan.")
                return redirect('chartink_scanner', token=token)
        form = ChartinkStrategyForm(request.POST, instance=instance)
        if form.is_valid():
            strategy = form.save(commit=False)
            strategy.user = request.user
            strategy.save()
            form.save_m2m()
            action = "updated" if instance else "created"
            alert_name = strategy.alert_name or "Not set"
            time_exit = f"{strategy.time_based_exit_minutes} mins" if strategy.time_based_exit_minutes else "Not set"
            conditions = strategy.chartink_conditions or "Not set"
            indices = ", ".join(strategy.selected_indices) if strategy.selected_indices else "None"
            sector_filter_status = 'On' if strategy.gainer_loser_filter else 'Off'
            index_exit_status = 'On' if strategy.index_exit_enabled else 'Off'
            message = (
                f"🔔 Chartink Strategy {action.capitalize()} 🔔\n\n"
                f"User: {request.user.username}\n"
                f"Strategy: {strategy.strategy_name}\n"
                f"----------------------------------\n"
                f"Direction: {strategy.get_direction_display()}\n"
                f"Time: {strategy.start_time.strftime('%H:%M')} - {strategy.end_time.strftime('%H:%M')}\n"
                f"Capital/Trade: ₹{strategy.trade_capital}\n"
                f"Max Trades/Day: {strategy.total_trades_per_day}\n"
                f"----------------------------------\n"
                f"Target: {strategy.target_percentage}%\n"
                f"Stop Loss: {strategy.stoploss_percentage}%\n"
                f"Trailing SL: {strategy.trailing_stoploss_percentage}%\n"
                f"----------------------------------\n"
                f"Sector Filter: {sector_filter_status}\n"
                f"Selected Sectors: {indices}\n"
                f"Index-Based Exit: {index_exit_status}\n"
                f"Time-Based Exit: {time_exit}\n"
                f"----------------------------------\n"
                f"Alert Name: {alert_name}\n"
                f"Conditions: {conditions}"
            )
            send_telegram_message(message)
            messages.success(request, f"Strategy '{strategy.strategy_name}' has been saved successfully!")
            return redirect('chartink_scanner', token=token)
        else:
            messages.error(request, "Please correct the errors below.")
    else:
        form = ChartinkStrategyForm(instance=instance)
    user_strategies = ChartinkStrategy.objects.filter(user=request.user).order_by('-created_at')
    context = {
        'form': form,
        'strategies': user_strategies,
        'editing_strategy': instance,
        'token': token,
    }
    return render(request, 'trading/chartink_scanner.html', context)

@login_required
@token_required
def delete_chartink_strategy(request, strategy_id, token):
    """Delete a Chartink strategy."""
    if request.method == 'POST':
        strategy = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)
        strategy_name = strategy.strategy_name
        strategy.delete()
        message = (
            f"🗑️ Chartink Strategy Deleted 🗑️\n\n"
            f"User: {request.user.username}\n"
            f"Strategy Name: {strategy_name}"
        )
        send_telegram_message(message)
        messages.success(request, f"Strategy '{strategy_name}' has been deleted.")
    return redirect('chartink_scanner', token=token)

@login_required
def toggle_strategy_status(request, strategy_id):
    """Toggle the status of a Chartink strategy."""
    if request.method == 'POST':
        strategy = get_object_or_404(ChartinkStrategy, id=strategy_id, user=request.user)
        strategy.is_active = not strategy.is_active
        strategy.save()
        status = "activated" if strategy.is_active else "paused"
        message = (
            f"⏯️ Chartink Strategy Status Changed ⏯️\n\n"
            f"User: {request.user.username}\n"
            f"Strategy Name: {strategy.strategy_name}\n"
            f"New Status: {status.capitalize()}"
        )
        send_telegram_message(message)
        return JsonResponse({'status': 'success', 'is_active': strategy.is_active})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'})