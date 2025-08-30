from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import HttpResponse
from trading.utils import is_market_open, get_kite, get_strike_step, round_to_tick, get_last_thursday_of_month, send_telegram_message
from trading.models import Account, Trade
from kiteconnect import KiteConnect
import uuid
import math
import logging
from datetime import datetime
import time
from trading.decorators import token_required  # Updated import
order_logger = logging.getLogger('trading.views')

@login_required
@token_required
def place_order_cash(request, token):
    """Place a cash order."""
    if not is_market_open():
        messages.error(request, "Market is closed.")
        return redirect('dashboard', token=token)
    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        transaction_type = request.POST.get('transaction_type')
        accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False)
        if not accounts_to_trade:
            messages.error(request, "No connected accounts to trade with.")
            return redirect('dashboard', token=token)
        trade_group_id = uuid.uuid4().hex
        for account in accounts_to_trade:
            kite = get_kite(account)
            if not kite:
                continue
            try:
                ltp_data = kite.ltp(f"NSE:{symbol}")
                ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
                if ltp == 0:
                    raise Exception("LTP is 0")
                quantity = math.floor(account.trade_capital / ltp)
                if quantity == 0:
                    raise Exception("Insufficient capital for 1 share")
                order_id = kite.place_order(
                    variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
                    tradingsymbol=symbol, transaction_type=transaction_type,
                    quantity=quantity, product=kite.PRODUCT_MIS,
                    order_type=kite.ORDER_TYPE_MARKET,
                )
                order_logger.info(
                    f"PLACED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Order ID: {order_id}")
                is_reconciled = False
                for _ in range(5):
                    time.sleep(1)
                    order_history = kite.order_history(order_id)
                    if order_history:
                        last_order = order_history[-1]
                        if last_order['status'] == 'COMPLETE':
                            Trade.objects.create(
                                account=account, symbol=symbol, transaction_type=transaction_type,
                                trade_type='CASH', quantity=quantity, entry_order_id=order_id,
                                status='OPEN', entry_price=last_order['average_price'], trade_group_id=trade_group_id
                            )
                            messages.success(request, f"Trade for {symbol} executed successfully.")
                            is_reconciled = True
                            break
                        elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                            messages.error(request,
                                           f"Trade for {symbol} failed: {last_order.get('status_message', 'Unknown reason')}")
                            is_reconciled = True
                            break
                if not is_reconciled:
                    Trade.objects.create(
                        account=account, symbol=symbol, transaction_type=transaction_type,
                        trade_type='CASH', quantity=quantity, entry_order_id=order_id,
                        status='PENDING_ENTRY', trade_group_id=trade_group_id
                    )
                    messages.info(request, f"Trade for {symbol} placed but confirmation is pending. Please reconcile.")
            except Exception as e:
                messages.error(request, f"Failed to place trade for {symbol}: {e}")
                order_logger.error(
                    f"FAILED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Reason: {e}")
    return redirect('dashboard', token=token)

@login_required
@token_required
def place_order_option(request, token):
    """Place an option order."""
    if not is_market_open():
        messages.error(request, "Market is closed. Cannot place intraday orders.")
        return redirect('dashboard', token=token)
    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        option_type = request.POST.get('option_type')
        accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False)
        if not accounts_to_trade:
            messages.error(request, "No connected accounts to trade with.")
            return redirect('dashboard', token=token)
        trade_group_id = uuid.uuid4().hex
        primary_account = accounts_to_trade.first()
        kite = get_kite(primary_account)
        if not kite:
            messages.error(request, "Primary account is not connected.")
            return redirect('dashboard', token=token)
        try:
            instruments = kite.instruments("NFO")
            if not any(inst['name'] == symbol for inst in instruments):
                messages.error(request, f"{symbol} is not tradable in the F&O segment.")
                return redirect('dashboard', token=token)
            ltp_data = kite.ltp(f"NSE:{symbol}")
            ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
            step = get_strike_step(ltp)
            percentage = primary_account.manual_option_strike_percentage / 100.0
            target_price = ltp * (1 + percentage if option_type == 'CE' else 1 - percentage)
            strike_price = round(target_price / step) * step
            potential_options = [
                inst for inst in instruments
                if inst['name'] == symbol and inst['strike'] == strike_price and inst['instrument_type'] == option_type and
                inst['expiry'] > datetime.now().date()
            ]
            if not potential_options:
                raise Exception(f"No options found for {symbol} at strike {strike_price}")
            potential_options.sort(key=lambda x: x['expiry'])
            option_instrument = potential_options[0]
            option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
            option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
            if option_ltp == 0:
                raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")
            limit_price = round_to_tick(option_ltp * 1.05)
        except Exception as e:
            order_logger.error(f"FAILED [OPTION LOOKUP] - Symbol: {symbol}, Reason: {e}")
            messages.error(request, f"Could not find a suitable option for {symbol}. Reason: {e}")
            return redirect('dashboard', token=token)
        for account in accounts_to_trade:
            kite_instance = get_kite(account)
            if not kite_instance:
                continue
            try:
                lot_size = option_instrument['lot_size']
                quantity = account.manual_option_lots * lot_size
                order_id = kite_instance.place_order(
                    variety=kite_instance.VARIETY_REGULAR, exchange=kite_instance.EXCHANGE_NFO,
                    tradingsymbol=option_instrument['tradingsymbol'],
                    transaction_type=kite_instance.TRANSACTION_TYPE_BUY,
                    quantity=quantity, product=kite_instance.PRODUCT_MIS,
                    order_type=kite_instance.ORDER_TYPE_LIMIT, price=limit_price
                )
                order_logger.info(
                    f"PLACED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Order ID: {order_id}")
                is_reconciled = False
                for _ in range(5):
                    time.sleep(1)
                    order_history = kite_instance.order_history(order_id)
                    if order_history:
                        last_order = order_history[-1]
                        if last_order['status'] == 'COMPLETE':
                            Trade.objects.create(
                                account=account, symbol=option_instrument['tradingsymbol'],
                                transaction_type=kite_instance.TRANSACTION_TYPE_BUY,
                                trade_type='OPTION', quantity=quantity, entry_order_id=order_id,
                                status='OPEN', entry_price=last_order['average_price'],
                                trade_group_id=trade_group_id
                            )
                            messages.success(request, f"Option trade for {option_instrument['tradingsymbol']} executed successfully.")
                            is_reconciled = True
                            break
                        elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                            messages.error(request, f"Option trade for {option_instrument['tradingsymbol']} failed: {last_order.get('status_message', 'Unknown reason')}")
                            is_reconciled = True
                            break
                if not is_reconciled:
                    Trade.objects.create(
                        account=account, symbol=option_instrument['tradingsymbol'],
                        transaction_type=kite_instance.TRANSACTION_TYPE_BUY,
                        trade_type='OPTION', quantity=quantity, entry_order_id=order_id,
                        status='PENDING_ENTRY', trade_group_id=trade_group_id
                    )
                    messages.info(request, f"Option trade for {option_instrument['tradingsymbol']} placed but confirmation is pending. Please reconcile.")
            except Exception as e:
                order_logger.error(
                    f"FAILED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Reason: {e}")
                messages.error(request, f"Failed to place option trade for {account.account_name}: {e}")
    return redirect('dashboard', token=token)

@login_required
@token_required
def square_off_trade(request, trade_group_id, token):
    """Square off a trade group."""
    trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account__user=request.user, status='OPEN')
    if not trades_to_close:
        messages.error(request, "No open trades found for this group.")
        return redirect('dashboard', token=token)
    symbol_to_report = trades_to_close.first().symbol
    for trade in trades_to_close:
        kite = get_kite(trade.account)
        if not kite:
            continue
        try:
            exit_transaction_type = kite.TRANSACTION_TYPE_SELL if trade.transaction_type == kite.TRANSACTION_TYPE_BUY else kite.TRANSACTION_TYPE_BUY
            exchange = kite.EXCHANGE_NFO if trade.trade_type == 'OPTION' else kite.EXCHANGE_NSE
            ltp_data = kite.ltp(f"{exchange}:{trade.symbol}")
            ltp = ltp_data[f"{exchange}:{trade.symbol}"]["last_price"]
            if trade.trade_type == 'OPTION':
                limit_price = round_to_tick(ltp * 0.95)
                order_type = kite.ORDER_TYPE_LIMIT
            else:
                limit_price = None
                order_type = kite.ORDER_TYPE_MARKET
            order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, exchange=exchange,
                tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
                quantity=trade.quantity, product=kite.PRODUCT_MIS,
                order_type=order_type, price=limit_price
            )
            trade.status = 'PENDING_EXIT'
            trade.exit_order_id = order_id
            trade.save()
            order_logger.info(
                f"PLACED [SQUARE OFF] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Exit Order ID: {order_id}")
        except Exception as e:
            order_logger.error(
                f"FAILED [SQUARE OFF] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Reason: {e}")
    send_telegram_message(f"✅ SQUARE OFF: Trade for <b>{symbol_to_report}</b> has been exited.")
    messages.success(request, f"Trade group {trade_group_id} squared off successfully.")
    return redirect('dashboard', token=token)

@login_required
@token_required
def reconcile_entry_orders(request, token):
    """Reconcile pending entry orders."""
    pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_ENTRY')
    for trade in pending_trades:
        kite = get_kite(trade.account)
        if not kite:
            continue
        try:
            order_history = kite.order_history(trade.entry_order_id)
            for order in order_history:
                if order['status'] == 'COMPLETE':
                    trade.status = 'OPEN'
                    trade.entry_price = order['average_price']
                    trade.save()
                    order_logger.info(
                        f"RECONCILED [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}")
                    break
                elif order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'FAILED'
                    trade.save()
                    order_logger.error(
                        f"RECONCILED [ENTRY FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {order['status_message']}")
                    break
        except Exception as e:
            order_logger.error(
                f"RECONCILE ERROR [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {e}")
    messages.success(request, "Entry orders reconciled successfully.")
    return redirect('dashboard', token=token)

@login_required
@token_required
def reconcile_exit_orders(request, token):
    """Reconcile pending exit orders."""
    pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_EXIT')
    for trade in pending_trades:
        kite = get_kite(trade.account)
        if not kite:
            continue
        try:
            order_history = kite.order_history(trade.exit_order_id)
            for order in order_history:
                if order['status'] == 'COMPLETE':
                    trade.status = 'CLOSED'
                    trade.exit_price = order['average_price']
                    trade.save()
                    order_logger.info(
                        f"RECONCILED [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}")
                    break
                elif order['status'] in ['REJECTED', 'CANCELLED']:
                    trade.status = 'OPEN'
                    trade.exit_order_id = None
                    trade.save()
                    order_logger.error(
                        f"RECONCILED [EXIT FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {order['status_message']}")
                    break
        except Exception as e:
            order_logger.error(
                f"RECONCILE ERROR [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {e}")
    messages.success(request, "Exit orders reconciled successfully.")
    return redirect('dashboard', token=token)

@login_required
@token_required
def place_basket_order(request, token):
    """Place a basket order for options (sell call and put)."""
    if not is_market_open():
        messages.error(request, "Market is closed. Basket orders can only be placed during market hours.")
        return redirect('volatility_dashboard', token=token)
    if request.method == 'POST':
        instrument_name = request.POST.get('instrument_name')
        lots = int(request.POST.get('lots', 1))
        call_strike = float(request.POST.get('call_strike'))
        put_strike = float(request.POST.get('put_strike'))
        primary_account = Account.objects.filter(user=request.user, is_master=True).first()
        if not primary_account or not primary_account.access_token:
            messages.error(request, "Your primary account is not connected.")
            return redirect('volatility_dashboard', token=token)
        kite = get_kite(primary_account)
        trade_group_id = uuid.uuid4().hex
        order_logger.info(f"BASKET ORDER: Initiating for {instrument_name} with group ID {trade_group_id}")
        try:
            instruments = kite.instruments("NFO")
            today = datetime.now().date()
            if instrument_name == 'NIFTY':
                expiry = min(inst['expiry'] for inst in instruments if inst['name'] == 'NIFTY' and inst['expiry'] >= today)
            elif instrument_name == 'BANKNIFTY':
                expiry = get_last_thursday_of_month(today.year, today.month)
            else:
                raise Exception(f"Unsupported instrument for basket order: {instrument_name}")
            order_logger.info(f"BASKET ORDER: Determined expiry for {instrument_name} as {expiry}")
            call_instrument = next((inst for inst in instruments if inst['name'] == instrument_name and inst['strike'] == call_strike and inst['instrument_type'] == 'CE' and inst['expiry'] == expiry), None)
            put_instrument = next((inst for inst in instruments if inst['name'] == instrument_name and inst['strike'] == put_strike and inst['instrument_type'] == 'PE' and inst['expiry'] == expiry), None)
            if not call_instrument or not put_instrument:
                raise Exception("Could not find one or both instruments for the basket.")
            # Place call option sell order
            call_order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, 
                exchange=kite.EXCHANGE_NFO,
                tradingsymbol=call_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                quantity=lots * call_instrument['lot_size'], 
                product=kite.PRODUCT_NRML,
                order_type=kite.ORDER_TYPE_MARKET
            )
            order_logger.info(f"BASKET ORDER: Placed SELL order for {call_instrument['tradingsymbol']}, Order ID: {call_order_id}")
            Trade.objects.create(
                account=primary_account, 
                symbol=call_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL, 
                trade_type='OPTION',
                quantity=lots * call_instrument['lot_size'], 
                status='PENDING_ENTRY',
                entry_order_id=call_order_id, 
                trade_group_id=trade_group_id
            )
            # Place put option sell order
            put_order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR, 
                exchange=kite.EXCHANGE_NFO,
                tradingsymbol=put_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                quantity=lots * put_instrument['lot_size'], 
                product=kite.PRODUCT_NRML,
                order_type=kite.ORDER_TYPE_MARKET
            )
            order_logger.info(f"BASKET ORDER: Placed SELL order for {put_instrument['tradingsymbol']}, Order ID: {put_order_id}")
            Trade.objects.create(
                account=primary_account, 
                symbol=put_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL, 
                trade_type='OPTION',
                quantity=lots * put_instrument['lot_size'], 
                status='PENDING_ENTRY',
                entry_order_id=put_order_id, 
                trade_group_id=trade_group_id
            )
            # Attempt reconciliation for call order
            is_call_reconciled = False
            for _ in range(5):
                time.sleep(1)
                order_history = kite.order_history(call_order_id)
                if order_history:
                    last_order = order_history[-1]
                    if last_order['status'] == 'COMPLETE':
                        trade = Trade.objects.get(entry_order_id=call_order_id)
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.save()
                        order_logger.info(f"RECONCILED [CALL ENTRY] - Account: {primary_account.account_name}, Symbol: {call_instrument['tradingsymbol']}, Order ID: {call_order_id}")
                        is_call_reconciled = True
                        break
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade = Trade.objects.get(entry_order_id=call_order_id)
                        trade.status = 'FAILED'
                        trade.save()
                        order_logger.error(f"RECONCILED [CALL ENTRY FAILED] - Account: {primary_account.account_name}, Symbol: {call_instrument['tradingsymbol']}, Order ID: {call_order_id}, Reason: {last_order.get('status_message', 'Unknown reason')}")
                        is_call_reconciled = True
                        break
            if not is_call_reconciled:
                order_logger.info(f"PENDING [CALL ENTRY] - Account: {primary_account.account_name}, Symbol: {call_instrument['tradingsymbol']}, Order ID: {call_order_id}")
            # Attempt reconciliation for put order
            is_put_reconciled = False
            for _ in range(5):
                time.sleep(1)
                order_history = kite.order_history(put_order_id)
                if order_history:
                    last_order = order_history[-1]
                    if last_order['status'] == 'COMPLETE':
                        trade = Trade.objects.get(entry_order_id=put_order_id)
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.save()
                        order_logger.info(f"RECONCILED [PUT ENTRY] - Account: {primary_account.account_name}, Symbol: {put_instrument['tradingsymbol']}, Order ID: {put_order_id}")
                        is_put_reconciled = True
                        break
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade = Trade.objects.get(entry_order_id=put_order_id)
                        trade.status = 'FAILED'
                        trade.save()
                        order_logger.error(f"RECONCILED [PUT ENTRY FAILED] - Account: {primary_account.account_name}, Symbol: {put_instrument['tradingsymbol']}, Order ID: {put_order_id}, Reason: {last_order.get('status_message', 'Unknown reason')}")
                        is_put_reconciled = True
                        break
            if not is_put_reconciled:
                order_logger.info(f"PENDING [PUT ENTRY] - Account: {primary_account.account_name}, Symbol: {put_instrument['tradingsymbol']}, Order ID: {put_order_id}")
            # Send Telegram notification
            send_telegram_message(
                f"📦 BASKET ORDER PLACED\n\n"
                f"User: {request.user.username}\n"
                f"Instrument: {instrument_name}\n"
                f"Call: {call_instrument['tradingsymbol']} (Lots: {lots})\n"
                f"Put: {put_instrument['tradingsymbol']} (Lots: {lots})\n"
                f"Group ID: {trade_group_id}"
            )
            messages.success(request, f"Basket order for {instrument_name} placed successfully.")
        except Exception as e:
            order_logger.error(f"FAILED [BASKET ORDER] - Account: {primary_account.account_name}, Instrument: {instrument_name}, Reason: {e}")
            messages.error(request, f"Failed to place basket order: {e}")
    return redirect('volatility_dashboard', token=token)

@login_required
@token_required
def place_single_option_sell(request, token):
    """Place a single option sell order."""
    if not is_market_open():
        messages.error(request, "Market is closed. Cannot place intraday orders.")
        return redirect('volatility_dashboard', token=token)
    if request.method == 'POST':
        instrument_name = request.POST.get('instrument_name')
        option_type = request.POST.get('option_type')
        strike = float(request.POST.get('strike'))
        lots = int(request.POST.get('lots', 1))
        primary_account = Account.objects.filter(user=request.user, is_master=True).first()
        if not primary_account or not primary_account.access_token:
            messages.error(request, "Your primary account is not connected.")
            return redirect('volatility_dashboard', token=token)
        kite = get_kite(primary_account)
        trade_group_id = uuid.uuid4().hex
        order_logger.info(f"SINGLE OPTION SELL: Initiating for {instrument_name} ({option_type}, Strike: {strike}) with group ID {trade_group_id}")
        try:
            instruments = kite.instruments("NFO")
            today = datetime.now().date()
            if instrument_name == 'NIFTY':
                expiry = min(inst['expiry'] for inst in instruments if inst['name'] == 'NIFTY' and inst['expiry'] >= today)
            elif instrument_name == 'BANKNIFTY':
                expiry = get_last_thursday_of_month(today.year, today.month)
            else:
                raise Exception(f"Unsupported instrument: {instrument_name}")
            option_instrument = next(
                (inst for inst in instruments if inst['name'] == instrument_name and inst['strike'] == strike and inst['instrument_type'] == option_type and inst['expiry'] == expiry),
                None
            )
            if not option_instrument:
                raise Exception(f"No option found for {instrument_name} at strike {strike} ({option_type})")
            ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
            option_ltp = ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
            if option_ltp == 0:
                raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")
            lot_size = option_instrument['lot_size']
            quantity = lots * lot_size
            order_id = kite.place_order(
                variety=kite.VARIETY_REGULAR,
                exchange=kite.EXCHANGE_NFO,
                tradingsymbol=option_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                quantity=quantity,
                product=kite.PRODUCT_NRML,
                order_type=kite.ORDER_TYPE_MARKET
            )
            order_logger.info(f"SINGLE OPTION SELL: Placed SELL order for {option_instrument['tradingsymbol']}, Order ID: {order_id}")
            Trade.objects.create(
                account=primary_account,
                symbol=option_instrument['tradingsymbol'],
                transaction_type=kite.TRANSACTION_TYPE_SELL,
                trade_type='OPTION',
                quantity=quantity,
                status='PENDING_ENTRY',
                entry_order_id=order_id,
                trade_group_id=trade_group_id
            )
            # Attempt reconciliation
            is_reconciled = False
            for _ in range(5):
                time.sleep(1)
                order_history = kite.order_history(order_id)
                if order_history:
                    last_order = order_history[-1]
                    if last_order['status'] == 'COMPLETE':
                        trade = Trade.objects.get(entry_order_id=order_id)
                        trade.status = 'OPEN'
                        trade.entry_price = last_order['average_price']
                        trade.save()
                        order_logger.info(f"RECONCILED [OPTION SELL ENTRY] - Account: {primary_account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Order ID: {order_id}")
                        is_reconciled = True
                        break
                    elif last_order['status'] in ['REJECTED', 'CANCELLED']:
                        trade = Trade.objects.get(entry_order_id=order_id)
                        trade.status = 'FAILED'
                        trade.save()
                        order_logger.error(f"RECONCILED [OPTION SELL ENTRY FAILED] - Account: {primary_account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Order ID: {order_id}, Reason: {last_order.get('status_message', 'Unknown reason')}")
                        is_reconciled = True
                        break
            if not is_reconciled:
                order_logger.info(f"PENDING [OPTION SELL ENTRY] - Account: {primary_account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Order ID: {order_id}")
            send_telegram_message(
                f"📈 SINGLE OPTION SELL PLACED\n\n"
                f"User: {request.user.username}\n"
                f"Instrument: {option_instrument['tradingsymbol']}\n"
                f"Type: {option_type}\n"
                f"Strike: {strike}\n"
                f"Lots: {lots}\n"
                f"Group ID: {trade_group_id}"
            )
            messages.success(request, f"Option sell order for {option_instrument['tradingsymbol']} placed successfully.")
        except Exception as e:
            order_logger.error(f"FAILED [SINGLE OPTION SELL] - Account: {primary_account.account_name}, Instrument: {instrument_name}, Reason: {e}")
            messages.error(request, f"Failed to place option sell order: {e}")
    return redirect('volatility_dashboard', token=token)

@login_required
@token_required
def send_telegram_view(request, token):
    """Send a custom Telegram message."""
    if request.method == 'POST':
        message = request.POST.get('message')
        if not message:
            messages.error(request, "Message cannot be empty.")
            return redirect('dashboard', token=token)
        try:
            send_telegram_message(f"📢 Custom Message\n\nUser: {request.user.username}\nMessage: {message}")
            messages.success(request, "Telegram message sent successfully.")
        except Exception as e:
            order_logger.error(f"FAILED [SEND TELEGRAM] - User: {request.user.username}, Reason: {e}")
            messages.error(request, f"Failed to send Telegram message: {e}")
        return redirect('dashboard', token=token)
    return render(request, 'trading/send_telegram.html', {'token': token})