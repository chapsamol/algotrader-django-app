"""
URL configuration for the trading application.

This file maps URL patterns to the corresponding views that were refactored
into the `views` package. It reflects the new modular structure.
"""
# ==============================================================================
# --- Django Imports ---
# ==============================================================================
from django.urls import path
from django.contrib.auth import views as auth_views

# ==============================================================================
# --- Local Application Imports from the new 'views' package ---
# ==============================================================================
from .decorators import token_required
from .views import (
    account_views,
    api_views,
    auth_views,
    backtesting_views,
    chartink_views,
    core_views,
    trading_views,
    utility_views,
)

# ==============================================================================
# --- URL Patterns ---
# ==============================================================================
urlpatterns = [
    # --- Core and Dashboard ---
    path('', core_views.home, name='home'),
    path('dashboard/<str:token>/', core_views.dashboard, name='dashboard'),
    path('generate-link/', core_views.generate_link_view, name='generate_link_view'),

    # --- Authentication ---
    path('login/', auth_views.login_view, name='login'),
    path('logout/', auth_views.logout_view, name='logout'),
    path('signup/', auth_views.signup_view, name='signup'),
    path('setup-2fa/', auth_views.setup_2fa_view, name='setup_2fa'),
    path('otp-verify/', auth_views.otp_verify_view, name='otp_verify'),

    # --- Admin Authentication ---
    path('admin/login/', auth_views.admin_login, name='admin_login'),
    path('admin/otp-verify/', auth_views.admin_otp_verify, name='admin_otp_verify'),
    path('admin/phrase-verify/', auth_views.admin_secret_phrase_verify_view, name='admin_phrase_verify'),

    # --- Password Reset ---
    path('password-reset/', auth_views.forgot_password_step1, name='password_reset'),
    path('password-reset/verify/<uuid:token>/', auth_views.password_reset_verify_secret, name='password_reset_verify_secret'),
    path('password-reset/setup-2fa/<uuid:token>/', auth_views.password_reset_setup_2fa, name='password_reset_setup_2fa'),
    path('password-reset/confirm/<uuid:token>/', auth_views.custom_password_reset_confirm, name='custom_password_reset_confirm'),
    path('password-reset/done/', auth_views.password_reset_done, name='password_reset_done'),

    # --- Superuser Password Reset ---
    path('superuser-password-reset/step1/', auth_views.superuser_password_reset_step1_totp, name='superuser_password_reset_step1'),
    path('superuser-password-reset/step2/', auth_views.superuser_password_reset_step2_phrase, name='superuser_password_reset_step2'),
    path('superuser-password-reset/step3/', auth_views.superuser_password_reset_step3_confirm, name='superuser_password_reset_step3'),

    # --- Account Management ---
    path('accounts/add/<str:token>/', account_views.add_account, name='add_account'),
    path('accounts/edit/<int:account_id>/<str:token>/', account_views.edit_account, name='edit_account'),
    path('accounts/delete/<int:account_id>/<str:token>/', account_views.delete_account, name='delete_account'),
    path('accounts/kite-login/<int:account_id>/<str:token>/', account_views.kite_login, name='kite_login'),
    path('accounts/callback/', account_views.callback, name='kite_callback'),

    # --- Trading Actions ---
    path('trading/place-order/cash/<str:token>/', trading_views.place_order_cash, name='place_order_cash'),
    path('trading/place-order/option/<str:token>/', trading_views.place_order_option, name='place_order_option'),
    path('trading/square-off/<str:trade_group_id>/<str:token>/', trading_views.square_off_trade, name='square_off_trade'),
    path('trading/reconcile-entry/<str:token>/', trading_views.reconcile_entry_orders, name='reconcile_entry_orders'),
    path('trading/reconcile-exit/<str:token>/', trading_views.reconcile_exit_orders, name='reconcile_exit_orders'),
    path('trading/basket-order/place/<str:token>/', trading_views.place_basket_order, name='place_basket_order'),
    path('trading/options/sell/single/<str:token>/', trading_views.place_single_option_sell, name='place_single_option_sell'),

    # --- Chartink Strategy Views ---
    path('chartink-scanner/<str:token>/', chartink_views.chartink_scanner_view, name='chartink_scanner'),
    path('chartink-scanner/edit/<int:strategy_id>/<str:token>/', chartink_views.chartink_scanner_view, name='edit_chartink_strategy'),
    path('chartink-scanner/delete/<int:strategy_id>/<str:token>/', chartink_views.delete_chartink_strategy, name='delete_chartink_strategy'),
    path('chartink-scanner/toggle-status/<int:strategy_id>/', chartink_views.toggle_strategy_status, name='toggle_strategy_status'),

    # --- Backtesting and Simulation ---
    path('analysis-hub/backtester/<str:token>/', backtesting_views.backtester_view, name='backtester'),
    path('analysis-hub/simulation/start/<str:token>/', backtesting_views.start_simulation_view, name='start_simulation'),
    path('analysis-hub/simulation/stop/<str:token>/', backtesting_views.stop_simulation_view, name='stop_simulation'),
    path('analysis-hub/simulation/export/<str:token>/', backtesting_views.export_simulation_csv, name='export_simulation_csv'),
    path('analysis-hub/backtest/run/5ema/<str:token>/', backtesting_views.run_5ema_backtest_view, name='run_5ema_backtest'),
    path('analysis-hub/backtest/download/<str:job_id>/<str:token>/', backtesting_views.download_backtest_result, name='download_backtest_result'),


    # --- Utility and Content Pages ---
    path('subscription/<str:token>/', core_views.subscription_view, name='subscription'),
    path('class-recordings/<str:token>/', core_views.class_recordings, name='class_recordings'),
    path('class-recordings/delete/<int:recording_id>/<str:token>/', core_views.delete_recording, name='delete_recording'),
    path('academy/<str:token>/', core_views.academy_view, name='academy'),
    path('volatility-scanner/<str:token>/', utility_views.volatility_scanner, name='volatility_scanner'),
    path('volatility-dashboard/<str:token>/', utility_views.volatility_dashboard, name='volatility_dashboard'),
    path('custom-solutions/', utility_views.custom_solutions_view, name='custom_solutions'),
    path('custom-solutions/submit/', utility_views.submit_inquiry_view, name='submit_inquiry'),

    # --- Documentation ---
    path('documentation/user-guide/<str:token>/', utility_views.user_guide_view, name='user_guide'),
    path('documentation/api-setup/<str:token>/', utility_views.api_setup_guide_view, name='api_setup_guide'),

    # --- Legal Pages ---
    path('privacy-policy/', utility_views.privacy_policy_view, name='privacy_policy'),
    path('terms-and-conditions/', utility_views.terms_and_conditions_view, name='terms_and_conditions'),

    # --- API Endpoints (Typically do not need tokens if secured by login_required) ---
    path('api/dashboard-data/', api_views.get_dashboard_data, name='get_dashboard_data'),
    path('api/volatility-scanner-data/', api_views.get_volatility_scanner_data, name='get_volatility_scanner_data'),
    path('api/live-scanner-data/', api_views.get_live_scanner_data, name='get_live_scanner_data'),
    path('api/nifty50-live-data/', api_views.get_live_nifty50_data, name='get_live_nifty50_data'),
    path('api/nifty500-performance-data/', api_views.get_nifty500_performance_data, name='get_nifty500_performance_data'),
    path('api/backtest/status/<str:job_id>/', api_views.check_backtest_status, name='check_backtest_status'),
    path('api/backtest/stop/<str:job_id>/', backtesting_views.stop_backtest_job, name='stop_backtest_job'),
    path('api/clear-2fa-flag/', auth_views.clear_2fa_success_flag, name='clear_2fa_success_flag'),

    # --- Form Handlers ---
    path('settings/update/trading/<int:account_id>/<str:token>/', account_views.update_trading_settings, name='update_trading_settings'),
    path('settings/update/algotrading/<int:account_id>/<str:token>/', account_views.update_user_algotrading_settings, name='update_user_algotrading_settings'),
    path('settings/update/options/<int:account_id>/', account_views.update_options_trading_settings, name='update_options_settings'),
    path('settings/toggle-algo-status/<int:account_id>/<str:engine_type>/', account_views.toggle_algo_status, name='toggle_algo_status'),
    path('actions/send-telegram/<str:token>/', trading_views.send_telegram_view, name='send_telegram'),
]

