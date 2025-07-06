# # from django.shortcuts import render, redirect, get_object_or_404
# # from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
# # from django.contrib.auth import login, logout
# # from django.contrib.auth.decorators import login_required
# # from django.http import HttpResponse, JsonResponse
# # from .forms import AccountForm, TradingSettingsForm, LicenseKeyForm, QRCodeUploadForm
# # from .models import Account, Trade, SimulationTrade, LicenseKey
# # from .utils import is_market_open, get_kite, get_strike_step, send_telegram_message, round_to_tick
# # from . import websockets, simulation
# # from kiteconnect import KiteConnect
# # from django.conf import settings
# # import requests
# # import math
# # from datetime import datetime, timedelta, time as dt_time
# # from django.utils import timezone
# # import pytz
# # import uuid
# # import time
# # import logging
# # import csv
# # import os
# # from django.core.files.storage import FileSystemStorage
# # from django.contrib import messages
# #
# # order_logger = logging.getLogger(__name__)
# #
# #
# # # ... (home, login_view, logout_view are the same)
# # def home(request):
# #     if request.user.is_authenticated:
# #         return redirect('dashboard')
# #     return redirect('login')
# #
# #
# # def signup_view(request):
# #     if request.user.is_authenticated:
# #         return redirect('dashboard')
# #     if request.method == 'POST':
# #         form = UserCreationForm(request.POST)
# #         if form.is_valid():
# #             user = form.save()
# #             # Create a master account with a 1-day trial
# #             Account.objects.create(
# #                 user=user,
# #                 account_name=f"{user.username}-master",
# #                 is_master=True,
# #                 api_key="",
# #                 api_secret="",
# #                 subscription_expiry=timezone.now() + timedelta(days=1)
# #             )
# #             login(request, user)
# #             return redirect('dashboard')
# #     else:
# #         form = UserCreationForm()
# #     return render(request, 'trading/signup.html', {'form': form})
# #
# #
# # def login_view(request):
# #     if request.user.is_authenticated:
# #         return redirect('dashboard')
# #     if request.method == 'POST':
# #         form = AuthenticationForm(data=request.POST)
# #         if form.is_valid():
# #             user = form.get_user()
# #             login(request, user)
# #             return redirect('dashboard')
# #     else:
# #         form = AuthenticationForm()
# #     return render(request, 'trading/login.html', {'form': form})
# #
# #
# # def logout_view(request):
# #     websockets.stop_websocket()
# #     simulation.stop_simulation()
# #     logout(request)
# #     return redirect('login')
# #
# #
# # @login_required
# # def dashboard(request):
# #     accounts = Account.objects.filter(user=request.user).order_by('-is_master')
# #     master_account = accounts.filter(is_master=True).first()
# #
# #     with websockets.ws_state['lock']:
# #         top_gainers = websockets.ws_state['top_gainers']
# #         top_losers = websockets.ws_state['top_losers']
# #         is_ws_running = websockets.ws_state['running']
# #
# #     with simulation.sim_state['lock']:
# #         is_sim_running = simulation.sim_state['running']
# #
# #     if not is_ws_running and not top_gainers:
# #         top_gainers = [
# #             {'symbol': 'INFY', 'change': 2.5, 'ltp': 1650.25, 'sector': 'NIFTY IT'},
# #             {'symbol': 'M&M', 'change': 3.1, 'ltp': 2450.80, 'sector': 'NIFTY AUTO'},
# #         ]
# #         top_losers = [
# #             {'symbol': 'HINDUNILVR', 'change': -1.2, 'ltp': 2450.10, 'sector': 'NIFTY FMCG'},
# #             {'symbol': 'TATASTEEL', 'change': -2.2, 'ltp': 178.40, 'sector': 'NIFTY METAL'},
# #         ]
# #
# #     open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
# #     grouped_trades = {}
# #     for trade in open_trades_qs:
# #         if trade.trade_group_id not in grouped_trades:
# #             grouped_trades[trade.trade_group_id] = []
# #         grouped_trades[trade.trade_group_id].append(trade)
# #
# #     sim_trades = SimulationTrade.objects.filter(user=request.user)
# #     total_pnl = sum(t.pnl for t in sim_trades.filter(status='CLOSED'))
# #     wins = sim_trades.filter(status='CLOSED', pnl__gt=0).count()
# #     losses = sim_trades.filter(status='CLOSED', pnl__lte=0).count()
# #
# #     is_on_trial = False
# #     if master_account and master_account.subscription_expiry:
# #         # Check if the expiry is in the past but was within the last day (i.e., a recently expired trial)
# #         # or if the expiry is in the future but less than 2 days away (an active trial)
# #         if timezone.now() < master_account.subscription_expiry < timezone.now() + timedelta(days=2):
# #             is_on_trial = True
# #
# #     context = {
# #         'accounts': accounts,
# #         'master_account': master_account,
# #         'top_gainers': top_gainers,
# #         'top_losers': top_losers,
# #         'grouped_trades': grouped_trades,
# #         'ws_running': is_ws_running,
# #         'sim_running': is_sim_running,
# #         'market_open': is_market_open(),
# #         'is_on_trial': is_on_trial,
# #         'simulation_summary': {
# #             'total_pnl': total_pnl,
# #             'wins': wins,
# #             'losses': losses,
# #         }
# #     }
# #
# #     return render(request, 'trading/dashboard.html', context)
# #
# #
# # @login_required
# # def subscription_view(request):
# #     license_form = LicenseKeyForm()
# #     qr_form = QRCodeUploadForm()
# #     message = None
# #
# #     if request.method == 'POST' and 'activate_license' in request.POST:
# #         license_form = LicenseKeyForm(request.POST)
# #         if license_form.is_valid():
# #             key_str = license_form.cleaned_data['license_key']
# #             try:
# #                 license_key = LicenseKey.objects.get(key=key_str, is_used=False)
# #                 master_account = Account.objects.get(user=request.user, is_master=True)
# #
# #                 if master_account.subscription_expiry and master_account.subscription_expiry > timezone.now():
# #                     master_account.subscription_expiry += timedelta(days=license_key.duration_days)
# #                 else:
# #                     master_account.subscription_expiry = timezone.now() + timedelta(days=license_key.duration_days)
# #
# #                 master_account.save()
# #
# #                 license_key.is_used = True
# #                 license_key.used_by = request.user
# #                 license_key.save()
# #
# #                 return redirect('dashboard')
# #             except LicenseKey.DoesNotExist:
# #                 message = "Invalid or already used license key."
# #             except Account.DoesNotExist:
# #                 message = "Master account not found."
# #
# #     qr_code_path = os.path.join(settings.MEDIA_ROOT, 'upi_qr.png')
# #     qr_code_exists = os.path.exists(qr_code_path)
# #
# #     return render(request, 'trading/subscription.html', {
# #         'license_form': license_form,
# #         'qr_form': qr_form,
# #         'message': message,
# #         'qr_code_exists': qr_code_exists,
# #         'MEDIA_URL': settings.MEDIA_URL
# #     })
# #
# #
# # @login_required
# # def upload_qr_code(request):
# #     if not request.user.is_superuser:
# #         return redirect('dashboard')
# #
# #     if request.method == 'POST':
# #         form = QRCodeUploadForm(request.POST, request.FILES)
# #         if form.is_valid():
# #             qr_file = request.FILES['qr_code_image']
# #             fs = FileSystemStorage()
# #             # Delete old file if it exists
# #             if fs.exists('upi_qr.png'):
# #                 fs.delete('upi_qr.png')
# #             # Save new file with a fixed name
# #             fs.save('upi_qr.png', qr_file)
# #     return redirect('subscription')
# #
# #
# # @login_required
# # def add_account(request):
# #     if request.method == 'POST':
# #         form = AccountForm(request.POST)
# #         if form.is_valid():
# #             account = form.save(commit=False)
# #             account.user = request.user
# #             account.save()
# #             return redirect('dashboard')
# #     else:
# #         form = AccountForm()
# #     return render(request, 'trading/add_account.html', {'form': form})
# #
# #
# # @login_required
# # def edit_account(request, account_id):
# #     account = get_object_or_404(Account, id=account_id, user=request.user)
# #     if request.method == 'POST':
# #         # Keep the original secret to compare later
# #         original_secret = account.api_secret
# #         original_key = account.api_key
# #
# #         form = AccountForm(request.POST, instance=account)
# #         if form.is_valid():
# #             updated_account = form.save(commit=False)
# #
# #             # If the secret field in the form is empty, restore the original one
# #             if not form.cleaned_data.get('api_secret'):
# #                 updated_account.api_secret = original_secret
# #
# #             # Only invalidate token if keys have actually changed
# #             if updated_account.api_key != original_key or updated_account.api_secret != original_secret:
# #                 updated_account.access_token = None
# #
# #             updated_account.save()
# #             return redirect('dashboard')
# #     else:
# #         form = AccountForm(instance=account)
# #     return render(request, 'trading/edit_account.html', {'form': form, 'account': account})
# #
# #
# # @login_required
# # def delete_account(request, account_id):
# #     account = get_object_or_404(Account, id=account_id, user=request.user)
# #     if not account.is_master:
# #         account.delete()
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def kite_login(request, account_id):
# #     account = get_object_or_404(Account, id=account_id, user=request.user)
# #     if not account.api_key:
# #         return redirect('dashboard')
# #
# #     request.session['kite_login_account_id'] = account_id
# #     kite = KiteConnect(api_key=account.api_key)
# #     return redirect(kite.login_url())
# #
# #
# # # This view is now public, but relies on a secure session key
# # def callback(request):
# #     request_token = request.GET.get('request_token')
# #     account_id = request.session.get('kite_login_account_id')
# #
# #     if not request_token or not account_id:
# #         return redirect('login')  # Redirect to login if session is lost
# #
# #     try:
# #         account = Account.objects.get(id=account_id)
# #     except Account.DoesNotExist:
# #         return redirect('login')  # Or an error page
# #
# #     kite = KiteConnect(api_key=account.api_key)
# #     try:
# #         data = kite.generate_session(request_token, api_secret=account.api_secret)
# #         account.access_token = data['access_token']
# #         account.save()
# #         if 'kite_login_account_id' in request.session:
# #             del request.session['kite_login_account_id']
# #     except Exception as e:
# #         print(f"Error generating session for account {account_id}: {e}")
# #
# #     # If the user is not logged in, this will prompt them to.
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def update_trading_settings(request, account_id):
# #     account = get_object_or_404(Account, id=account_id, user=request.user)
# #     if request.method == 'POST':
# #         form = TradingSettingsForm(request.POST, instance=account)
# #         if form.is_valid():
# #             form.save()
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def start_websocket_view(request):
# #     master_account = Account.objects.filter(user=request.user, is_master=True).first()
# #     if master_account and master_account.api_key and master_account.access_token:
# #         websockets.start_websocket(master_account.api_key, master_account.access_token)
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def stop_websocket_view(request):
# #     websockets.stop_websocket()
# #     return redirect('dashboard')
# #
# #
# # def check_ws_status(request):
# #     """AJAX endpoint to check if the websocket is ready."""
# #     with websockets.ws_state['lock']:
# #         is_ready = websockets.ws_state['running'] and websockets.ws_state['initial_data_loaded']
# #     return JsonResponse({'ready': is_ready})
# #
# #
# # @login_required
# # def place_order_cash(request):
# #     if not is_market_open():
# #         return HttpResponse("Market is closed. Cannot place intraday orders.", status=400)
# #
# #     if request.method == 'POST':
# #         symbol = request.POST.get('symbol')
# #         transaction_type = request.POST.get('transaction_type')
# #
# #         accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False).order_by('-is_master')
# #         if not accounts_to_trade:
# #             return HttpResponse("No connected accounts to trade with.", status=400)
# #
# #         trade_group_id = uuid.uuid4().hex
# #
# #         for account in accounts_to_trade:
# #             kite = get_kite(account)
# #             if not kite: continue
# #
# #             try:
# #                 ltp_data = kite.ltp(f"NSE:{symbol}")
# #                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
# #                 if ltp == 0: raise Exception("LTP is 0")
# #
# #                 quantity = math.floor(account.trade_capital / ltp)
# #                 if quantity == 0: raise Exception("Insufficient capital for 1 share")
# #
# #                 order_id = kite.place_order(
# #                     variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
# #                     tradingsymbol=symbol, transaction_type=transaction_type,
# #                     quantity=quantity, product=kite.PRODUCT_MIS,
# #                     order_type=kite.ORDER_TYPE_MARKET,
# #                 )
# #
# #                 time.sleep(0.5)
# #                 order_history = kite.order_history(order_id)
# #                 entry_price = order_history[-1]['average_price']
# #
# #                 Trade.objects.create(
# #                     account=account, symbol=symbol, transaction_type=transaction_type,
# #                     trade_type='CASH', quantity=quantity, entry_price=entry_price,
# #                     entry_order_id=order_id, status='OPEN', trade_group_id=trade_group_id
# #                 )
# #                 order_logger.info(
# #                     f"SUCCESS [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Order ID: {order_id}")
# #             except Exception as e:
# #                 order_logger.error(
# #                     f"FAILED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Reason: {e}")
# #
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def place_order_option(request):
# #     if not is_market_open():
# #         return HttpResponse("Market is closed. Cannot place intraday orders.", status=400)
# #
# #     if request.method == 'POST':
# #         symbol = request.POST.get('symbol')
# #         option_type = request.POST.get('option_type')
# #
# #         accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False).order_by('-is_master')
# #         if not accounts_to_trade:
# #             return HttpResponse("No connected accounts to trade with.", status=400)
# #
# #         trade_group_id = uuid.uuid4().hex
# #
# #         master_kite = get_kite(accounts_to_trade.first())
# #         if not master_kite:
# #             return HttpResponse("Master account is not connected.", status=400)
# #
# #         try:
# #             # Check if the stock is in the F&O segment
# #             instruments = master_kite.instruments("NFO")
# #             if not any(inst['name'] == symbol for inst in instruments):
# #                 messages.error(request, f"{symbol} is not tradable in the F&O segment.")
# #                 return redirect('dashboard')
# #
# #             ltp_data = master_kite.ltp(f"NSE:{symbol}")
# #             ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
# #             step = get_strike_step(ltp)
# #
# #             # Use the percentage from the master account to calculate the strike
# #             master_account = accounts_to_trade.first()
# #             percentage = master_account.option_strike_percentage / 100.0
# #
# #             if option_type == 'CE':
# #                 target_price = ltp * (1 + percentage)
# #             else:
# #                 target_price = ltp * (1 - percentage)
# #
# #             strike_price = round(target_price / step) * step
# #
# #             potential_options = [
# #                 inst for inst in instruments
# #                 if
# #                 inst['name'] == symbol and inst['strike'] == strike_price and inst['instrument_type'] == option_type and
# #                 inst['expiry'] > datetime.now().date()
# #             ]
# #             if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")
# #
# #             potential_options.sort(key=lambda x: x['expiry'])
# #             option_instrument = potential_options[0]
# #
# #             option_ltp_data = master_kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
# #             option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
# #             if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")
# #
# #             # Calculate limit price with a 5% buffer
# #             limit_price = round_to_tick(option_ltp * 1.05)
# #
# #         except Exception as e:
# #             order_logger.error(f"FAILED [OPTION LOOKUP] - Symbol: {symbol}, Reason: {e}")
# #             messages.error(request, f"Could not find a suitable option for {symbol}. Reason: {e}")
# #             return redirect('dashboard')
# #
# #         for account in accounts_to_trade:
# #             kite = get_kite(account)
# #             if not kite: continue
# #
# #             try:
# #                 lot_size = option_instrument['lot_size']
# #                 quantity = account.option_lots * lot_size
# #
# #                 order_id = kite.place_order(
# #                     variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NFO,
# #                     tradingsymbol=option_instrument['tradingsymbol'],
# #                     transaction_type=kite.TRANSACTION_TYPE_BUY,
# #                     quantity=quantity, product=kite.PRODUCT_MIS,
# #                     order_type=kite.ORDER_TYPE_LIMIT, price=limit_price
# #                 )
# #
# #                 # Create a pending trade record immediately
# #                 Trade.objects.create(
# #                     account=account, symbol=option_instrument['tradingsymbol'],
# #                     transaction_type=kite.TRANSACTION_TYPE_BUY,
# #                     trade_type='OPTION', quantity=quantity, entry_order_id=order_id,
# #                     status='PENDING_ENTRY', trade_group_id=trade_group_id
# #                 )
# #                 order_logger.info(
# #                     f"PLACED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Order ID: {order_id}")
# #             except Exception as e:
# #                 order_logger.error(
# #                     f"FAILED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Reason: {e}")
# #
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def square_off_trade(request, trade_group_id):
# #     trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account__user=request.user, status='OPEN')
# #     if not trades_to_close:
# #         return redirect('dashboard')
# #
# #     symbol_to_report = trades_to_close.first().symbol
# #
# #     for trade in trades_to_close:
# #         kite = get_kite(trade.account)
# #         if not kite: continue
# #
# #         try:
# #             exit_transaction_type = kite.TRANSACTION_TYPE_SELL if trade.transaction_type == kite.TRANSACTION_TYPE_BUY else kite.TRANSACTION_TYPE_BUY
# #             exchange = kite.EXCHANGE_NFO if trade.trade_type == 'OPTION' else kite.EXCHANGE_NSE
# #             ltp_data = kite.ltp(f"{exchange}:{trade.symbol}")
# #             ltp = ltp_data[f"{exchange}:{trade.symbol}"]["last_price"]
# #
# #             # For option exits, place limit order 5% lower to ensure fill
# #             if trade.trade_type == 'OPTION':
# #                 limit_price = round_to_tick(ltp * 0.95)
# #                 order_type = kite.ORDER_TYPE_LIMIT
# #             else:
# #                 limit_price = None  # Market order for cash
# #                 order_type = kite.ORDER_TYPE_MARKET
# #
# #             order_id = kite.place_order(
# #                 variety=kite.VARIETY_REGULAR, exchange=exchange,
# #                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
# #                 quantity=trade.quantity, product=kite.PRODUCT_MIS,
# #                 order_type=order_type, price=limit_price
# #             )
# #
# #             trade.status = 'PENDING_EXIT'
# #             trade.exit_order_id = order_id
# #             trade.save()
# #             order_logger.info(
# #                 f"PLACED [SQUARE OFF] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Exit Order ID: {order_id}")
# #         except Exception as e:
# #             order_logger.error(
# #                 f"FAILED [SQUARE OFF] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Reason: {e}")
# #
# #     send_telegram_message(f"✅ SQUARE OFF: Trade for <b>{symbol_to_report}</b> has been exited.")
# #
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def send_telegram_view(request):
# #     if request.method == 'POST':
# #         symbol = request.POST.get('symbol')
# #         trade_type = request.POST.get('trade_type')
# #         option_type = request.POST.get('option_type', '')  # CE/PE or empty for cash
# #
# #         account = Account.objects.filter(user=request.user,
# #                                          is_master=True if request.user.is_superuser else False).first()
# #         if not account:
# #             messages.error(request, "Your primary trading account isn't set up for alerts.")
# #             return redirect('dashboard')
# #
# #         kite = get_kite(account)
# #         if not kite:
# #             messages.error(request, "Your primary account is not connected.")
# #             return redirect('dashboard')
# #
# #         try:
# #             if trade_type == 'CASH':
# #                 ltp_data = kite.ltp(f"NSE:{symbol}")
# #                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
# #                 target_price = ltp * (1 + (account.cash_target_percentage / 100.0))
# #                 sl_price = ltp * (1 - (account.cash_sl_percentage / 100.0))
# #                 message = (
# #                     f"🔔 <b>CASH TRADE IDEA</b>\n"
# #                     f"<b>Symbol:</b> {symbol}\n"
# #                     f"<b>Action:</b> BUY\n"
# #                     f"<b>Current Price:</b> ₹{ltp:.2f}\n"
# #                     f"<b>Target:</b> ₹{target_price:.2f} ({account.cash_target_percentage}%)\n"
# #                     f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.cash_sl_percentage}%)"
# #                 )
# #             else:  # Option trade
# #                 ltp_data = kite.ltp(f"NSE:{symbol}")
# #                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
# #                 step = get_strike_step(ltp)
# #
# #                 percentage = account.option_strike_percentage / 100.0
# #                 strike_price = round((ltp * (1 + percentage if option_type == 'CE' else 1 - percentage)) / step) * step
# #
# #                 instruments = kite.instruments("NFO")
# #                 potential_options = [
# #                     inst for inst in instruments
# #                     if inst['name'] == symbol and inst['strike'] == strike_price and inst[
# #                         'instrument_type'] == option_type and inst['expiry'] > datetime.now().date()
# #                 ]
# #                 if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")
# #
# #                 potential_options.sort(key=lambda x: x['expiry'])
# #                 option_instrument = potential_options[0]
# #
# #                 option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
# #                 option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
# #                 if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")
# #
# #                 target_price = option_ltp * (1 + (account.option_target_percentage / 100.0))
# #                 sl_price = option_ltp * (1 - (account.option_sl_percentage / 100.0))
# #                 expiry_display = option_instrument['expiry'].strftime('%d-%b-%Y')
# #
# #                 message = (
# #                     f"🔔 <b>OPTION TRADE IDEA</b>\n"
# #                     f"<b>Symbol:</b> {option_instrument['tradingsymbol']}\n"
# #                     f"<b>Action:</b> BUY\n"
# #                     f"<b>Strike:</b> {strike_price} {option_type}\n"
# #                     f"<b>Expiry:</b> {expiry_display}\n"
# #                     f"<b>Current Price:</b> ₹{option_ltp:.2f}\n"
# #                     f"<b>Target:</b> ₹{target_price:.2f} ({account.option_target_percentage}%)\n"
# #                     f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.option_sl_percentage}%)"
# #                 )
# #
# #             send_telegram_message(message, bot_token=account.telegram_bot_token, chat_id=account.telegram_chat_id)
# #             messages.success(request, "Alert sent to your Telegram channel!")
# #
# #         except Exception as e:
# #             messages.error(request, f"Alert generation failed: {e}")
# #
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def start_simulation_view(request):
# #     simulation.start_simulation(request.user)
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def stop_simulation_view(request):
# #     simulation.stop_simulation()
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def export_simulation_csv(request):
# #     response = HttpResponse(content_type='text/csv')
# #     response['Content-Disposition'] = 'attachment; filename="simulation_trades.csv"'
# #
# #     writer = csv.writer(response)
# #     writer.writerow(
# #         ['Symbol', 'Option Type', 'Entry Price', 'Exit Price', 'Entry Time', 'Exit Time', 'P&L', 'Exit Reason'])
# #
# #     trades = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
# #     for trade in trades:
# #         writer.writerow([
# #             trade.symbol,
# #             trade.option_type,
# #             trade.entry_price,
# #             trade.exit_price,
# #             trade.entry_time.strftime('%Y-%m-%d %H:%M:%S'),
# #             trade.exit_time.strftime('%Y-%m-%d %H:%M:%S') if trade.exit_time else '',
# #             trade.pnl,
# #             trade.exit_reason
# #         ])
# #
# #     return response
# #
# #
# # @login_required
# # def reconcile_entry_orders(request):
# #     pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_ENTRY')
# #     for trade in pending_trades:
# #         kite = get_kite(trade.account)
# #         if not kite: continue
# #         try:
# #             order_history = kite.order_history(trade.entry_order_id)
# #             for order in order_history:
# #                 if order['status'] == 'COMPLETE':
# #                     trade.status = 'OPEN'
# #                     trade.save()
# #                     order_logger.info(
# #                         f"RECONCILED [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}")
# #                     break
# #                 elif order['status'] in ['REJECTED', 'CANCELLED']:
# #                     trade.status = 'FAILED'
# #                     trade.save()
# #                     order_logger.error(
# #                         f"RECONCILED [ENTRY FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {order['status_message']}")
# #                     break
# #         except Exception as e:
# #             order_logger.error(
# #                 f"RECONCILE ERROR [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {e}")
# #     return redirect('dashboard')
# #
# #
# # @login_required
# # def reconcile_exit_orders(request):
# #     pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_EXIT')
# #     for trade in pending_trades:
# #         kite = get_kite(trade.account)
# #         if not kite: continue
# #         try:
# #             order_history = kite.order_history(trade.exit_order_id)
# #             for order in order_history:
# #                 if order['status'] == 'COMPLETE':
# #                     trade.status = 'CLOSED'
# #                     trade.save()
# #                     order_logger.info(
# #                         f"RECONCILED [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}")
# #                     break
# #                 elif order['status'] in ['REJECTED', 'CANCELLED']:
# #                     trade.status = 'FAILED_EXIT'  # A state indicating manual check is needed
# #                     trade.save()
# #                     order_logger.error(
# #                         f"RECONCILED [EXIT FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {order['status_message']}")
# #                     break
# #         except Exception as e:
# #             order_logger.error(
# #                 f"RECONCILE ERROR [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {e}")
# #     return redirect('dashboard')
#
# from django.shortcuts import render, redirect, get_object_or_404
# from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
# from django.contrib.auth import login, logout
# from django.contrib.auth.decorators import login_required, user_passes_test
# from django.http import HttpResponse, JsonResponse
# from .forms import AccountForm, TradingSettingsForm, LicenseKeyForm, QRCodeUploadForm
# from .models import Account, Trade, SimulationTrade, LicenseKey
# from .utils import is_market_open, get_kite, get_strike_step, send_telegram_message, round_to_tick
# from . import websockets, simulation
# from kiteconnect import KiteConnect
# from django.conf import settings
# import requests
# import math
# from datetime import datetime, timedelta, time as dt_time
# from django.utils import timezone
# import pytz
# import uuid
# import time
# import logging
# import csv
# import os
# from django.core.files.storage import FileSystemStorage
# from django.contrib import messages
#
# order_logger = logging.getLogger(__name__)
#
#
# def is_superuser(user):
#     return user.is_superuser
#
#
# def home(request):
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     return redirect('login')
#
#
# def signup_view(request):
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     if request.method == 'POST':
#         form = UserCreationForm(request.POST)
#         if form.is_valid():
#             user = form.save()
#             Account.objects.create(
#                 user=user,
#                 account_name=f"{user.username}-account",
#                 is_master=False,
#                 api_key="",
#                 api_secret="",
#                 subscription_expiry=timezone.now() + timedelta(days=1)
#             )
#             login(request, user)
#             return redirect('dashboard')
#     else:
#         form = UserCreationForm()
#     return render(request, 'trading/signup.html', {'form': form})
#
#
# def login_view(request):
#     if request.user.is_authenticated:
#         return redirect('dashboard')
#     if request.method == 'POST':
#         form = AuthenticationForm(data=request.POST)
#         if form.is_valid():
#             user = form.get_user()
#             login(request, user)
#             return redirect('dashboard')
#     else:
#         form = AuthenticationForm()
#     return render(request, 'trading/login.html', {'form': form})
#
#
# def logout_view(request):
#     websockets.stop_websocket()
#     simulation.stop_simulation()
#     logout(request)
#     return redirect('login')
#
#
# @login_required
# def dashboard(request):
#     accounts = Account.objects.filter(user=request.user).order_by('-is_master')
#     master_account = accounts.filter(is_master=True).first() if request.user.is_superuser else accounts.first()
#
#     with websockets.ws_state['lock']:
#         top_gainers = websockets.ws_state['top_gainers']
#         top_losers = websockets.ws_state['top_losers']
#         is_ws_running = websockets.ws_state['running']
#
#     with simulation.sim_state['lock']:
#         is_sim_running = simulation.sim_state['running']
#
#     if not is_ws_running and not top_gainers:
#         top_gainers = [
#             {'symbol': 'INFY', 'change': 2.5, 'ltp': 1650.25, 'sector': 'NIFTY IT'},
#             {'symbol': 'M&M', 'change': 3.1, 'ltp': 2450.80, 'sector': 'NIFTY AUTO'},
#         ]
#         top_losers = [
#             {'symbol': 'HINDUNILVR', 'change': -1.2, 'ltp': 2450.10, 'sector': 'NIFTY FMCG'},
#             {'symbol': 'TATASTEEL', 'change': -2.2, 'ltp': 178.40, 'sector': 'NIFTY METAL'},
#         ]
#
#     open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
#     grouped_trades = {}
#     for trade in open_trades_qs:
#         if trade.trade_group_id not in grouped_trades:
#             grouped_trades[trade.trade_group_id] = []
#         grouped_trades[trade.trade_group_id].append(trade)
#
#     sim_trades = SimulationTrade.objects.filter(user=request.user)
#     total_pnl = sum(t.pnl for t in sim_trades.filter(status='CLOSED'))
#     wins = sim_trades.filter(status='CLOSED', pnl__gt=0).count()
#     losses = sim_trades.filter(status='CLOSED', pnl__lte=0).count()
#
#     is_on_trial = False
#     if master_account and master_account.subscription_expiry:
#         if timezone.now() < master_account.subscription_expiry < timezone.now() + timedelta(days=2):
#             is_on_trial = True
#
#     context = {
#         'accounts': accounts,
#         'master_account': master_account,
#         'top_gainers': top_gainers,
#         'top_losers': top_losers,
#         'grouped_trades': grouped_trades,
#         'ws_running': is_ws_running,
#         'sim_running': is_sim_running,
#         'market_open': is_market_open(),
#         'is_on_trial': is_on_trial,
#         'simulation_summary': {
#             'total_pnl': total_pnl,
#             'wins': wins,
#             'losses': losses,
#         }
#     }
#     return render(request, 'trading/dashboard.html', context)
#
#
# @login_required
# def subscription_view(request):
#     license_form = LicenseKeyForm()
#     qr_form = QRCodeUploadForm()
#     message = None
#
#     if request.method == 'POST' and 'activate_license' in request.POST:
#         license_form = LicenseKeyForm(request.POST)
#         if license_form.is_valid():
#             key_str = license_form.cleaned_data['license_key']
#             try:
#                 license_key = LicenseKey.objects.get(key=key_str, is_used=False)
#                 user_account = Account.objects.filter(user=request.user).first()
#
#                 if user_account.subscription_expiry and user_account.subscription_expiry > timezone.now():
#                     user_account.subscription_expiry += timedelta(days=license_key.duration_days)
#                 else:
#                     user_account.subscription_expiry = timezone.now() + timedelta(days=license_key.duration_days)
#
#                 user_account.save()
#
#                 license_key.is_used = True
#                 license_key.used_by = request.user
#                 license_key.save()
#
#                 return redirect('dashboard')
#             except LicenseKey.DoesNotExist:
#                 message = "Invalid or already used license key."
#             except Account.DoesNotExist:
#                 message = "No account found for this user."
#
#     qr_code_path = os.path.join(settings.MEDIA_ROOT, 'upi_qr.png')
#     qr_code_exists = os.path.exists(qr_code_path)
#
#     return render(request, 'trading/subscription.html', {
#         'license_form': license_form,
#         'qr_form': qr_form,
#         'message': message,
#         'qr_code_exists': qr_code_exists,
#         'MEDIA_URL': settings.MEDIA_URL
#     })
#
#
# @login_required
# @user_passes_test(is_superuser)
# def upload_qr_code(request):
#     if request.method == 'POST':
#         form = QRCodeUploadForm(request.POST, request.FILES)
#         if form.is_valid():
#             qr_file = request.FILES['qr_code_image']
#             fs = FileSystemStorage()
#             if fs.exists('upi_qr.png'):
#                 fs.delete('upi_qr.png')
#             fs.save('upi_qr.png', qr_file)
#     return redirect('subscription')
#
#
# @login_required
# def add_account(request):
#     if request.method == 'POST':
#         form = AccountForm(request.POST)
#         if form.is_valid():
#             account = form.save(commit=False)
#             account.user = request.user
#             if not request.user.is_superuser:
#                 account.is_master = False
#             account.save()
#             return redirect('dashboard')
#     else:
#         form = AccountForm()
#     return render(request, 'trading/add_account.html', {'form': form})
#
#
# @login_required
# def edit_account(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.method == 'POST':
#         original_secret = account.api_secret
#         original_key = account.api_key
#
#         form = AccountForm(request.POST, instance=account)
#         if form.is_valid():
#             updated_account = form.save(commit=False)
#
#             if not form.cleaned_data.get('api_secret'):
#                 updated_account.api_secret = original_secret
#
#             if updated_account.api_key != original_key or updated_account.api_secret != original_secret:
#                 updated_account.access_token = None
#
#             updated_account.save()
#             return redirect('dashboard')
#     else:
#         form = AccountForm(instance=account)
#     return render(request, 'trading/edit_account.html', {'form': form, 'account': account})
#
#
# @login_required
# def delete_account(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if not account.is_master:
#         account.delete()
#     return redirect('dashboard')
#
#
# @login_required
# def kite_login(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if not account.api_key:
#         return redirect('dashboard')
#
#     request.session['kite_login_account_id'] = account_id
#     kite = KiteConnect(api_key=account.api_key)
#     return redirect(kite.login_url())
#
#
# def callback(request):
#     request_token = request.GET.get('request_token')
#     account_id = request.session.get('kite_login_account_id')
#
#     if not request_token or not account_id:
#         return redirect('login')
#
#     try:
#         account = Account.objects.get(id=account_id)
#     except Account.DoesNotExist:
#         return redirect('login')
#
#     kite = KiteConnect(api_key=account.api_key)
#     try:
#         data = kite.generate_session(request_token, api_secret=account.api_secret)
#         account.access_token = data['access_token']
#         account.save()
#         if 'kite_login_account_id' in request.session:
#             del request.session['kite_login_account_id']
#     except Exception as e:
#         print(f"Error generating session for account {account_id}: {e}")
#
#     return redirect('dashboard')
#
#
# @login_required
# def update_trading_settings(request, account_id):
#     account = get_object_or_404(Account, id=account_id, user=request.user)
#     if request.method == 'POST':
#         form = TradingSettingsForm(request.POST, instance=account)
#         if form.is_valid():
#             form.save()
#     return redirect('dashboard')
#
#
# @login_required
# @user_passes_test(is_superuser)
# def start_websocket_view(request):
#     master_account = Account.objects.filter(user=request.user, is_master=True).first()
#     if master_account and master_account.api_key and master_account.access_token:
#         websockets.start_websocket(master_account.api_key, master_account.access_token)
#     return redirect('dashboard')
#
#
# @login_required
# @user_passes_test(is_superuser)
# def stop_websocket_view(request):
#     websockets.stop_websocket()
#     return redirect('dashboard')
#
#
# def check_ws_status(request):
#     with websockets.ws_state['lock']:
#         is_ready = websockets.ws_state['running'] and websockets.ws_state['initial_data_loaded']
#     return JsonResponse({'ready': is_ready})
#
#
# @login_required
# def place_order_cash(request):
#     if not is_market_open():
#         return HttpResponse("Market is closed. Cannot place intraday orders.", status=400)
#
#     if request.method == 'POST':
#         symbol = request.POST.get('symbol')
#         transaction_type = request.POST.get('transaction_type')
#
#         accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False).order_by('-is_master')
#         if not accounts_to_trade:
#             return HttpResponse("No connected accounts to trade with.", status=400)
#
#         trade_group_id = uuid.uuid4().hex
#
#         for account in accounts_to_trade:
#             kite = get_kite(account)
#             if not kite: continue
#
#             try:
#                 ltp_data = kite.ltp(f"NSE:{symbol}")
#                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
#                 if ltp == 0: raise Exception("LTP is 0")
#
#                 quantity = math.floor(account.trade_capital / ltp)
#                 if quantity == 0: raise Exception("Insufficient capital for 1 share")
#
#                 order_id = kite.place_order(
#                     variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
#                     tradingsymbol=symbol, transaction_type=transaction_type,
#                     quantity=quantity, product=kite.PRODUCT_MIS,
#                     order_type=kite.ORDER_TYPE_MARKET,
#                 )
#
#                 Trade.objects.create(
#                     account=account, symbol=symbol, transaction_type=transaction_type,
#                     trade_type='CASH', quantity=quantity, entry_order_id=order_id,
#                     status='PENDING_ENTRY', trade_group_id=trade_group_id
#                 )
#                 order_logger.info(
#                     f"PLACED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Order ID: {order_id}")
#             except Exception as e:
#                 order_logger.error(
#                     f"FAILED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Reason: {e}")
#
#     return redirect('dashboard')
#
#
# @login_required
# def place_order_option(request):
#     if not is_market_open():
#         return HttpResponse("Market is closed. Cannot place intraday orders.", status=400)
#
#     if request.method == 'POST':
#         symbol = request.POST.get('symbol')
#         option_type = request.POST.get('option_type')
#
#         accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False).order_by('-is_master')
#         if not accounts_to_trade:
#             return HttpResponse("No connected accounts to trade with.", status=400)
#
#         trade_group_id = uuid.uuid4().hex
#
#         master_kite = get_kite(accounts_to_trade.first())
#         if not master_kite:
#             return HttpResponse("Master account is not connected.", status=400)
#
#         try:
#             instruments = master_kite.instruments("NFO")
#             if not any(inst['name'] == symbol for inst in instruments):
#                 messages.error(request, f"{symbol} is not tradable in the F&O segment.")
#                 return redirect('dashboard')
#
#             ltp_data = master_kite.ltp(f"NSE:{symbol}")
#             ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
#             step = get_strike_step(ltp)
#
#             master_account = accounts_to_trade.first()
#             percentage = master_account.option_strike_percentage / 100.0
#
#             if option_type == 'CE':
#                 target_price = ltp * (1 + percentage)
#             else:
#                 target_price = ltp * (1 - percentage)
#
#             strike_price = round(target_price / step) * step
#
#             potential_options = [
#                 inst for inst in instruments
#                 if
#                 inst['name'] == symbol and inst['strike'] == strike_price and inst['instrument_type'] == option_type and
#                 inst['expiry'] > datetime.now().date()
#             ]
#             if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")
#
#             potential_options.sort(key=lambda x: x['expiry'])
#             option_instrument = potential_options[0]
#
#             option_ltp_data = master_kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
#             option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
#             if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")
#
#             limit_price = round_to_tick(option_ltp * 1.05)
#
#         except Exception as e:
#             order_logger.error(f"FAILED [OPTION LOOKUP] - Symbol: {symbol}, Reason: {e}")
#             messages.error(request, f"Could not find a suitable option for {symbol}. Reason: {e}")
#             return redirect('dashboard')
#
#         for account in accounts_to_trade:
#             kite = get_kite(account)
#             if not kite: continue
#
#             try:
#                 lot_size = option_instrument['lot_size']
#                 quantity = account.option_lots * lot_size
#
#                 order_id = kite.place_order(
#                     variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NFO,
#                     tradingsymbol=option_instrument['tradingsymbol'],
#                     transaction_type=kite.TRANSACTION_TYPE_BUY,
#                     quantity=quantity, product=kite.PRODUCT_MIS,
#                     order_type=kite.ORDER_TYPE_LIMIT, price=limit_price
#                 )
#
#                 Trade.objects.create(
#                     account=account, symbol=option_instrument['tradingsymbol'],
#                     transaction_type=kite.TRANSACTION_TYPE_BUY,
#                     trade_type='OPTION', quantity=quantity, entry_order_id=order_id,
#                     status='PENDING_ENTRY', trade_group_id=trade_group_id
#                 )
#                 order_logger.info(
#                     f"PLACED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Order ID: {order_id}")
#             except Exception as e:
#                 order_logger.error(
#                     f"FAILED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Reason: {e}")
#
#     return redirect('dashboard')
#
#
# @login_required
# def square_off_trade(request, trade_group_id):
#     trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account__user=request.user, status='OPEN')
#     if not trades_to_close:
#         return redirect('dashboard')
#
#     symbol_to_report = trades_to_close.first().symbol
#
#     for trade in trades_to_close:
#         kite = get_kite(trade.account)
#         if not kite: continue
#
#         try:
#             exit_transaction_type = kite.TRANSACTION_TYPE_SELL if trade.transaction_type == kite.TRANSACTION_TYPE_BUY else kite.TRANSACTION_TYPE_BUY
#             exchange = kite.EXCHANGE_NFO if trade.trade_type == 'OPTION' else kite.EXCHANGE_NSE
#             ltp_data = kite.ltp(f"{exchange}:{trade.symbol}")
#             ltp = ltp_data[f"{exchange}:{trade.symbol}"]["last_price"]
#
#             if trade.trade_type == 'OPTION':
#                 limit_price = round_to_tick(ltp * 0.95)
#                 order_type = kite.ORDER_TYPE_LIMIT
#             else:
#                 limit_price = None
#                 order_type = kite.ORDER_TYPE_MARKET
#
#             order_id = kite.place_order(
#                 variety=kite.VARIETY_REGULAR, exchange=exchange,
#                 tradingsymbol=trade.symbol, transaction_type=exit_transaction_type,
#                 quantity=trade.quantity, product=kite.PRODUCT_MIS,
#                 order_type=order_type, price=limit_price
#             )
#
#             trade.status = 'PENDING_EXIT'
#             trade.exit_order_id = order_id
#             trade.save()
#             order_logger.info(
#                 f"PLACED [SQUARE OFF] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Exit Order ID: {order_id}")
#         except Exception as e:
#             order_logger.error(
#                 f"FAILED [SQUARE OFF] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Reason: {e}")
#
#     send_telegram_message(f"✅ SQUARE OFF: Trade for <b>{symbol_to_report}</b> has been exited.")
#
#     return redirect('dashboard')
#
#
# @login_required
# def send_telegram_view(request):
#     if request.method == 'POST':
#         symbol = request.POST.get('symbol')
#         trade_type = request.POST.get('trade_type')
#         option_type = request.POST.get('option_type', '')
#
#         account = Account.objects.filter(user=request.user).first()
#         if not account:
#             messages.error(request, "No trading account found.")
#             return redirect('dashboard')
#
#         if not account.telegram_bot_token or not account.telegram_chat_id:
#             if not (request.user.is_superuser and settings.TELEGRAM_BOT_TOKEN):
#                 messages.error(request, "Your Telegram settings are not configured.")
#                 return redirect('dashboard')
#
#         kite = get_kite(account)
#         if not kite:
#             messages.error(request, "Your account is not connected to the broker.")
#             return redirect('dashboard')
#
#         try:
#             if trade_type == 'CASH':
#                 ltp_data = kite.ltp(f"NSE:{symbol}")
#                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
#                 target_price = ltp * (1 + (account.cash_target_percentage / 100.0))
#                 sl_price = ltp * (1 - (account.cash_sl_percentage / 100.0))
#                 message = (
#                     f"🔔 <b>CASH TRADE IDEA</b>\n"
#                     f"<b>Symbol:</b> {symbol}\n"
#                     f"<b>Action:</b> BUY\n"
#                     f"<b>Current Price:</b> ₹{ltp:.2f}\n"
#                     f"<b>Target:</b> ₹{target_price:.2f} ({account.cash_target_percentage}%)\n"
#                     f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.cash_sl_percentage}%)"
#                 )
#             else:  # Option trade
#                 ltp_data = kite.ltp(f"NSE:{symbol}")
#                 ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
#                 step = get_strike_step(ltp)
#
#                 percentage = account.option_strike_percentage / 100.0
#                 strike_price = round((ltp * (1 + percentage if option_type == 'CE' else 1 - percentage)) / step) * step
#
#                 instruments = kite.instruments("NFO")
#                 potential_options = [
#                     inst for inst in instruments
#                     if inst['name'] == symbol and inst['strike'] == strike_price and inst[
#                         'instrument_type'] == option_type and inst['expiry'] > datetime.now().date()
#                 ]
#                 if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")
#
#                 potential_options.sort(key=lambda x: x['expiry'])
#                 option_instrument = potential_options[0]
#
#                 option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
#                 option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
#                 if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")
#
#                 target_price = option_ltp * (1 + (account.option_target_percentage / 100.0))
#                 sl_price = option_ltp * (1 - (account.option_sl_percentage / 100.0))
#                 expiry_display = option_instrument['expiry'].strftime('%d-%b-%Y')
#
#                 message = (
#                     f"🔔 <b>OPTION TRADE IDEA</b>\n"
#                     f"<b>Symbol:</b> {option_instrument['tradingsymbol']}\n"
#                     f"<b>Action:</b> BUY\n"
#                     f"<b>Strike:</b> {strike_price} {option_type}\n"
#                     f"<b>Expiry:</b> {expiry_display}\n"
#                     f"<b>Current Price:</b> ₹{option_ltp:.2f}\n"
#                     f"<b>Target:</b> ₹{target_price:.2f} ({account.option_target_percentage}%)\n"
#                     f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.option_sl_percentage}%)"
#                 )
#
#             send_telegram_message(message, bot_token=account.telegram_bot_token, chat_id=account.telegram_chat_id)
#             messages.success(request, "Alert sent to your Telegram channel!")
#
#         except Exception as e:
#             messages.error(request, f"Alert generation failed: {e}")
#
#     return redirect('dashboard')
#
#
# @login_required
# @user_passes_test(is_superuser)
# def start_simulation_view(request):
#     simulation.start_simulation(request.user)
#     return redirect('dashboard')
#
#
# @login_required
# @user_passes_test(is_superuser)
# def stop_simulation_view(request):
#     simulation.stop_simulation()
#     return redirect('dashboard')
#
#
# @login_required
# @user_passes_test(is_superuser)
# def export_simulation_csv(request):
#     response = HttpResponse(content_type='text/csv')
#     response['Content-Disposition'] = 'attachment; filename="simulation_trades.csv"'
#
#     writer = csv.writer(response)
#     writer.writerow(
#         ['Symbol', 'Option Type', 'Entry Price', 'Exit Price', 'Entry Time', 'Exit Time', 'P&L', 'Exit Reason'])
#
#     trades = SimulationTrade.objects.filter(user=request.user).order_by('-entry_time')
#     for trade in trades:
#         writer.writerow([
#             trade.symbol,
#             trade.option_type,
#             trade.entry_price,
#             trade.exit_price,
#             trade.entry_time.strftime('%Y-%m-%d %H:%M:%S'),
#             trade.exit_time.strftime('%Y-%m-%d %H:%M:%S') if trade.exit_time else '',
#             trade.pnl,
#             trade.exit_reason
#         ])
#
#     return response
#
#
# @login_required
# def reconcile_entry_orders(request):
#     pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_ENTRY')
#     for trade in pending_trades:
#         kite = get_kite(trade.account)
#         if not kite: continue
#         try:
#             order_history = kite.order_history(trade.entry_order_id)
#             for order in order_history:
#                 if order['status'] == 'COMPLETE':
#                     trade.status = 'OPEN'
#                     trade.entry_price = order['average_price']
#                     trade.save()
#                     order_logger.info(
#                         f"RECONCILED [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}")
#                     break
#                 elif order['status'] in ['REJECTED', 'CANCELLED']:
#                     trade.status = 'FAILED'
#                     trade.save()
#                     order_logger.error(
#                         f"RECONCILED [ENTRY FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {order['status_message']}")
#                     break
#         except Exception as e:
#             order_logger.error(
#                 f"RECONCILE ERROR [ENTRY] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.entry_order_id}, Reason: {e}")
#     return redirect('dashboard')
#
#
# @login_required
# def reconcile_exit_orders(request):
#     pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_EXIT')
#     for trade in pending_trades:
#         kite = get_kite(trade.account)
#         if not kite: continue
#         try:
#             order_history = kite.order_history(trade.exit_order_id)
#             for order in order_history:
#                 if order['status'] == 'COMPLETE':
#                     trade.status = 'CLOSED'
#                     trade.exit_price = order['average_price']
#                     trade.save()
#                     order_logger.info(
#                         f"RECONCILED [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}")
#                     break
#                 elif order['status'] in ['REJECTED', 'CANCELLED']:
#                     trade.status = 'OPEN'  # Revert to open if exit fails
#                     trade.exit_order_id = None
#                     trade.save()
#                     order_logger.error(
#                         f"RECONCILED [EXIT FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {order['status_message']}")
#                     break
#         except Exception as e:
#             order_logger.error(
#                 f"RECONCILE ERROR [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {e}")
#     return redirect('dashboard')

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import HttpResponse, JsonResponse
from .forms import AccountForm, TradingSettingsForm, LicenseKeyForm, QRCodeUploadForm
from .models import Account, Trade, SimulationTrade, LicenseKey
from .utils import is_market_open, get_kite, get_strike_step, send_telegram_message, round_to_tick
from . import websockets, simulation
from kiteconnect import KiteConnect
from django.conf import settings
import requests
import math
from datetime import datetime, timedelta, time as dt_time
from django.utils import timezone
import pytz
import uuid
import time
import logging
import csv
import os
from django.core.files.storage import FileSystemStorage
from django.contrib import messages

order_logger = logging.getLogger(__name__)


def is_superuser(user):
    return user.is_superuser


def home(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    return redirect('login')


def signup_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    if request.method == 'POST':
        form = UserCreationForm(request.POST)
        if form.is_valid():
            user = form.save()
            # Create a regular account with a 1-day trial for new users
            Account.objects.create(
                user=user,
                account_name=f"{user.username}-account",
                is_master=False,
                api_key="",
                api_secret="",
                subscription_expiry=timezone.now() + timedelta(days=1)
            )
            login(request, user)
            return redirect('dashboard')
    else:
        form = UserCreationForm()
    return render(request, 'trading/signup.html', {'form': form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    if request.method == 'POST':
        form = AuthenticationForm(data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            return redirect('dashboard')
    else:
        form = AuthenticationForm()
    return render(request, 'trading/login.html', {'form': form})


def logout_view(request):
    websockets.stop_websocket()
    simulation.stop_simulation()
    logout(request)
    return redirect('login')


@login_required
def dashboard(request):
    accounts = Account.objects.filter(user=request.user).order_by('-is_master')
    master_account = accounts.filter(is_master=True).first() if request.user.is_superuser else accounts.first()

    with websockets.ws_state['lock']:
        top_gainers = websockets.ws_state['top_gainers']
        top_losers = websockets.ws_state['top_losers']
        is_ws_running = websockets.ws_state['running']

    with simulation.sim_state['lock']:
        is_sim_running = simulation.sim_state['running']

    if not is_ws_running and not top_gainers:
        top_gainers = [
            {'symbol': 'INFY', 'change': 2.5, 'ltp': 1650.25, 'sector': 'NIFTY IT'},
            {'symbol': 'M&M', 'change': 3.1, 'ltp': 2450.80, 'sector': 'NIFTY AUTO'},
        ]
        top_losers = [
            {'symbol': 'HINDUNILVR', 'change': -1.2, 'ltp': 2450.10, 'sector': 'NIFTY FMCG'},
            {'symbol': 'TATASTEEL', 'change': -2.2, 'ltp': 178.40, 'sector': 'NIFTY METAL'},
        ]

    open_trades_qs = Trade.objects.filter(account__user=request.user, status='OPEN')
    grouped_trades = {}
    for trade in open_trades_qs:
        if trade.trade_group_id not in grouped_trades:
            grouped_trades[trade.trade_group_id] = []
        grouped_trades[trade.trade_group_id].append(trade)

    sim_trades = SimulationTrade.objects.filter(user=request.user)
    total_pnl = sum(t.pnl for t in sim_trades.filter(status='CLOSED'))
    wins = sim_trades.filter(status='CLOSED', pnl__gt=0).count()
    losses = sim_trades.filter(status='CLOSED', pnl__lte=0).count()

    is_on_trial = False
    if master_account and master_account.subscription_expiry:
        if timezone.now() < master_account.subscription_expiry < timezone.now() + timedelta(days=2):
            is_on_trial = True

    context = {
        'accounts': accounts,
        'master_account': master_account,
        'top_gainers': top_gainers,
        'top_losers': top_losers,
        'grouped_trades': grouped_trades,
        'ws_running': is_ws_running,
        'sim_running': is_sim_running,
        'market_open': is_market_open(),
        'is_on_trial': is_on_trial,
        'simulation_summary': {
            'total_pnl': total_pnl,
            'wins': wins,
            'losses': losses,
        }
    }
    return render(request, 'trading/dashboard.html', context)


@login_required
def subscription_view(request):
    license_form = LicenseKeyForm()
    qr_form = QRCodeUploadForm()
    message = None

    if request.method == 'POST' and 'activate_license' in request.POST:
        license_form = LicenseKeyForm(request.POST)
        if license_form.is_valid():
            key_str = license_form.cleaned_data['license_key']
            try:
                license_key = LicenseKey.objects.get(key=key_str, is_used=False)
                user_account = Account.objects.filter(user=request.user).first()

                if user_account.subscription_expiry and user_account.subscription_expiry > timezone.now():
                    user_account.subscription_expiry += timedelta(days=license_key.duration_days)
                else:
                    user_account.subscription_expiry = timezone.now() + timedelta(days=license_key.duration_days)

                user_account.save()

                license_key.is_used = True
                license_key.used_by = request.user
                license_key.save()

                return redirect('dashboard')
            except LicenseKey.DoesNotExist:
                message = "Invalid or already used license key."
            except Account.DoesNotExist:
                message = "No account found for this user."

    qr_code_path = os.path.join(settings.STATIC_ROOT, 'images/upi_qr.png')
    qr_code_exists = os.path.exists(qr_code_path)

    return render(request, 'trading/subscription.html', {
        'license_form': license_form,
        'qr_form': qr_form,
        'message': message,
        'qr_code_exists': qr_code_exists
    })


@login_required
@user_passes_test(is_superuser)
def upload_qr_code(request):
    if request.method == 'POST':
        form = QRCodeUploadForm(request.POST, request.FILES)
        if form.is_valid():
            qr_file = request.FILES['qr_code_image']
            # Save to a predictable static path
            fs = FileSystemStorage(location=os.path.join(settings.BASE_DIR, 'static/images'))
            if fs.exists('upi_qr.png'):
                fs.delete('upi_qr.png')
            fs.save('upi_qr.png', qr_file)
            # Important: Run collectstatic after upload in production
            if not settings.DEBUG:
                from django.core.management import call_command
                call_command('collectstatic', '--noinput')
    return redirect('subscription')


@login_required
def add_account(request):
    if request.method == 'POST':
        form = AccountForm(request.POST)
        if form.is_valid():
            account = form.save(commit=False)
            account.user = request.user
            if not request.user.is_superuser:
                account.is_master = False
            account.save()
            return redirect('dashboard')
    else:
        form = AccountForm()
    return render(request, 'trading/add_account.html', {'form': form})


@login_required
def edit_account(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.method == 'POST':
        original_secret = account.api_secret
        original_key = account.api_key

        form = AccountForm(request.POST, instance=account)
        if form.is_valid():
            updated_account = form.save(commit=False)

            if not form.cleaned_data.get('api_secret'):
                updated_account.api_secret = original_secret

            if updated_account.api_key != original_key or updated_account.api_secret != original_secret:
                updated_account.access_token = None

            updated_account.save()
            return redirect('dashboard')
    else:
        form = AccountForm(instance=account)
    return render(request, 'trading/edit_account.html', {'form': form, 'account': account})


@login_required
def delete_account(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if not account.is_master:
        account.delete()
    return redirect('dashboard')


@login_required
def kite_login(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if not account.api_key:
        return redirect('dashboard')

    request.session['kite_login_account_id'] = account_id
    kite = KiteConnect(api_key=account.api_key)
    return redirect(kite.login_url())


def callback(request):
    request_token = request.GET.get('request_token')
    account_id = request.session.get('kite_login_account_id')

    if not request_token or not account_id:
        return redirect('login')

    try:
        account = Account.objects.get(id=account_id)
    except Account.DoesNotExist:
        return redirect('login')

    kite = KiteConnect(api_key=account.api_key)
    try:
        data = kite.generate_session(request_token, api_secret=account.api_secret)
        account.access_token = data['access_token']
        account.save()
        if 'kite_login_account_id' in request.session:
            del request.session['kite_login_account_id']
    except Exception as e:
        print(f"Error generating session for account {account_id}: {e}")

    return redirect('dashboard')


@login_required
def update_trading_settings(request, account_id):
    account = get_object_or_404(Account, id=account_id, user=request.user)
    if request.method == 'POST':
        form = TradingSettingsForm(request.POST, instance=account)
        if form.is_valid():
            form.save()
    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser)
def start_websocket_view(request):
    master_account = Account.objects.filter(user=request.user, is_master=True).first()
    if master_account and master_account.api_key and master_account.access_token:
        websockets.start_websocket(master_account.api_key, master_account.access_token)
    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser)
def stop_websocket_view(request):
    websockets.stop_websocket()
    return redirect('dashboard')


def check_ws_status(request):
    with websockets.ws_state['lock']:
        is_ready = websockets.ws_state['running'] and websockets.ws_state['initial_data_loaded']
    return JsonResponse({'ready': is_ready})


@login_required
def place_order_cash(request):
    if not is_market_open():
        return HttpResponse("Market is closed. Cannot place intraday orders.", status=400)

    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        transaction_type = request.POST.get('transaction_type')

        accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False).order_by('-is_master')
        if not accounts_to_trade:
            return HttpResponse("No connected accounts to trade with.", status=400)

        trade_group_id = uuid.uuid4().hex

        for account in accounts_to_trade:
            kite = get_kite(account)
            if not kite: continue

            try:
                ltp_data = kite.ltp(f"NSE:{symbol}")
                ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
                if ltp == 0: raise Exception("LTP is 0")

                quantity = math.floor(account.trade_capital / ltp)
                if quantity == 0: raise Exception("Insufficient capital for 1 share")

                order_id = kite.place_order(
                    variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE,
                    tradingsymbol=symbol, transaction_type=transaction_type,
                    quantity=quantity, product=kite.PRODUCT_MIS,
                    order_type=kite.ORDER_TYPE_MARKET,
                )

                Trade.objects.create(
                    account=account, symbol=symbol, transaction_type=transaction_type,
                    trade_type='CASH', quantity=quantity, entry_order_id=order_id,
                    status='PENDING_ENTRY', trade_group_id=trade_group_id
                )
                order_logger.info(
                    f"PLACED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Order ID: {order_id}")
            except Exception as e:
                order_logger.error(
                    f"FAILED [CASH ENTRY] - Account: {account.account_name}, Symbol: {symbol}, Reason: {e}")

    return redirect('dashboard')


@login_required
def place_order_option(request):
    if not is_market_open():
        return HttpResponse("Market is closed. Cannot place intraday orders.", status=400)

    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        option_type = request.POST.get('option_type')

        accounts_to_trade = Account.objects.filter(user=request.user, access_token__isnull=False).order_by('-is_master')
        if not accounts_to_trade:
            return HttpResponse("No connected accounts to trade with.", status=400)

        trade_group_id = uuid.uuid4().hex

        master_kite = get_kite(accounts_to_trade.first())
        if not master_kite:
            return HttpResponse("Master account is not connected.", status=400)

        try:
            instruments = master_kite.instruments("NFO")
            if not any(inst['name'] == symbol for inst in instruments):
                messages.error(request, f"{symbol} is not tradable in the F&O segment.")
                return redirect('dashboard')

            ltp_data = master_kite.ltp(f"NSE:{symbol}")
            ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
            step = get_strike_step(ltp)

            master_account = accounts_to_trade.first()
            percentage = master_account.option_strike_percentage / 100.0

            if option_type == 'CE':
                target_price = ltp * (1 + percentage)
            else:
                target_price = ltp * (1 - percentage)

            strike_price = round(target_price / step) * step

            potential_options = [
                inst for inst in instruments
                if
                inst['name'] == symbol and inst['strike'] == strike_price and inst['instrument_type'] == option_type and
                inst['expiry'] > datetime.now().date()
            ]
            if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")

            potential_options.sort(key=lambda x: x['expiry'])
            option_instrument = potential_options[0]

            option_ltp_data = master_kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
            option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
            if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")

            limit_price = round_to_tick(option_ltp * 1.05)

        except Exception as e:
            order_logger.error(f"FAILED [OPTION LOOKUP] - Symbol: {symbol}, Reason: {e}")
            messages.error(request, f"Could not find a suitable option for {symbol}. Reason: {e}")
            return redirect('dashboard')

        for account in accounts_to_trade:
            kite = get_kite(account)
            if not kite: continue

            try:
                lot_size = option_instrument['lot_size']
                quantity = account.option_lots * lot_size

                order_id = kite.place_order(
                    variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NFO,
                    tradingsymbol=option_instrument['tradingsymbol'],
                    transaction_type=kite.TRANSACTION_TYPE_BUY,
                    quantity=quantity, product=kite.PRODUCT_MIS,
                    order_type=kite.ORDER_TYPE_LIMIT, price=limit_price
                )

                Trade.objects.create(
                    account=account, symbol=option_instrument['tradingsymbol'],
                    transaction_type=kite.TRANSACTION_TYPE_BUY,
                    trade_type='OPTION', quantity=quantity, entry_order_id=order_id,
                    status='PENDING_ENTRY', trade_group_id=trade_group_id
                )
                order_logger.info(
                    f"PLACED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Order ID: {order_id}")
            except Exception as e:
                order_logger.error(
                    f"FAILED [OPTION ENTRY] - Account: {account.account_name}, Symbol: {option_instrument['tradingsymbol']}, Reason: {e}")

    return redirect('dashboard')


@login_required
def square_off_trade(request, trade_group_id):
    trades_to_close = Trade.objects.filter(trade_group_id=trade_group_id, account__user=request.user, status='OPEN')
    if not trades_to_close:
        return redirect('dashboard')

    symbol_to_report = trades_to_close.first().symbol

    for trade in trades_to_close:
        kite = get_kite(trade.account)
        if not kite: continue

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

    return redirect('dashboard')


@login_required
def send_telegram_view(request):
    if request.method == 'POST':
        symbol = request.POST.get('symbol')
        trade_type = request.POST.get('trade_type')
        option_type = request.POST.get('option_type', '')

        account = Account.objects.filter(user=request.user).first()
        if not account:
            messages.error(request, "No trading account found.")
            return redirect('dashboard')

        if not account.telegram_bot_token or not account.telegram_chat_id:
            if not (request.user.is_superuser and settings.TELEGRAM_BOT_TOKEN):
                messages.error(request, "Your Telegram settings are not configured.")
                return redirect('dashboard')

        kite = get_kite(account)
        if not kite:
            messages.error(request, "Your account is not connected to the broker.")
            return redirect('dashboard')

        try:
            if trade_type == 'CASH':
                ltp_data = kite.ltp(f"NSE:{symbol}")
                ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
                target_price = ltp * (1 + (account.cash_target_percentage / 100.0))
                sl_price = ltp * (1 - (account.cash_sl_percentage / 100.0))
                message = (
                    f"🔔 <b>CASH TRADE IDEA</b>\n"
                    f"<b>Symbol:</b> {symbol}\n"
                    f"<b>Action:</b> BUY\n"
                    f"<b>Current Price:</b> ₹{ltp:.2f}\n"
                    f"<b>Target:</b> ₹{target_price:.2f} ({account.cash_target_percentage}%)\n"
                    f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.cash_sl_percentage}%)"
                )
            else:  # Option trade
                ltp_data = kite.ltp(f"NSE:{symbol}")
                ltp = ltp_data[f"NSE:{symbol}"]["last_price"]
                step = get_strike_step(ltp)

                percentage = account.option_strike_percentage / 100.0
                strike_price = round((ltp * (1 + percentage if option_type == 'CE' else 1 - percentage)) / step) * step

                instruments = kite.instruments("NFO")
                potential_options = [
                    inst for inst in instruments
                    if inst['name'] == symbol and inst['strike'] == strike_price and inst[
                        'instrument_type'] == option_type and inst['expiry'] > datetime.now().date()
                ]
                if not potential_options: raise Exception(f"No options found for {symbol} at strike {strike_price}")

                potential_options.sort(key=lambda x: x['expiry'])
                option_instrument = potential_options[0]

                option_ltp_data = kite.ltp(f"NFO:{option_instrument['tradingsymbol']}")
                option_ltp = option_ltp_data[f"NFO:{option_instrument['tradingsymbol']}"]['last_price']
                if option_ltp == 0: raise Exception(f"Option {option_instrument['tradingsymbol']} is illiquid")

                target_price = option_ltp * (1 + (account.option_target_percentage / 100.0))
                sl_price = option_ltp * (1 - (account.option_sl_percentage / 100.0))
                expiry_display = option_instrument['expiry'].strftime('%d-%b-%Y')

                message = (
                    f"🔔 <b>OPTION TRADE IDEA</b>\n"
                    f"<b>Symbol:</b> {option_instrument['tradingsymbol']}\n"
                    f"<b>Action:</b> BUY\n"
                    f"<b>Strike:</b> {strike_price} {option_type}\n"
                    f"<b>Expiry:</b> {expiry_display}\n"
                    f"<b>Current Price:</b> ₹{option_ltp:.2f}\n"
                    f"<b>Target:</b> ₹{target_price:.2f} ({account.option_target_percentage}%)\n"
                    f"<b>Stop Loss:</b> ₹{sl_price:.2f} (-{account.option_sl_percentage}%)"
                )

            send_telegram_message(message, bot_token=account.telegram_bot_token, chat_id=account.telegram_chat_id)
            messages.success(request, "Alert sent to your Telegram channel!")

        except Exception as e:
            messages.error(request, f"Alert generation failed: {e}")

    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser)
def start_simulation_view(request):
    simulation.start_simulation(request.user)
    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser)
def stop_simulation_view(request):
    simulation.stop_simulation()
    return redirect('dashboard')


@login_required
@user_passes_test(is_superuser)
def export_simulation_csv(request):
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
def reconcile_entry_orders(request):
    pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_ENTRY')
    for trade in pending_trades:
        kite = get_kite(trade.account)
        if not kite: continue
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
    return redirect('dashboard')


@login_required
def reconcile_exit_orders(request):
    pending_trades = Trade.objects.filter(account__user=request.user, status='PENDING_EXIT')
    for trade in pending_trades:
        kite = get_kite(trade.account)
        if not kite: continue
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
                    trade.status = 'OPEN'  # Revert to open if exit fails
                    trade.exit_order_id = None
                    trade.save()
                    order_logger.error(
                        f"RECONCILED [EXIT FAILED] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {order['status_message']}")
                    break
        except Exception as e:
            order_logger.error(
                f"RECONCILE ERROR [EXIT] - Account: {trade.account.account_name}, Symbol: {trade.symbol}, Order ID: {trade.exit_order_id}, Reason: {e}")
    return redirect('dashboard')