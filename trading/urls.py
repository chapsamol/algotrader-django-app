# trading/urls.py

from django.urls import path
from . import views

urlpatterns = [
    # ==============================================================================
    # --- SECTION 0: URL TOKENIZATION (CRITICAL FOR SECURITY) ---
    # ==============================================================================
    # This is the central hub for creating secure, one-time-use links for all protected pages.
    path('generate-secure-link/', views.generate_link_view, name='generate_link_view'),


    # ==============================================================================
    # --- SECTION 1: Publicly Accessible Views (No Token Required) ---
    # ==============================================================================
    path('', views.home, name='home'),

    # --- Authentication & User Management ---
    path('signup/', views.signup_view, name='signup'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('setup-2fa/', views.setup_2fa_view, name='setup_2fa'),
    path('otp-verify/', views.otp_verify_view, name='otp_verify'),
    path('admin_login/', views.admin_login, name='admin_login'),
    path('admin_otp_verify/', views.admin_otp_verify, name='admin_otp_verify'),
    path('verify-phrase/', views.admin_secret_phrase_verify_view, name='admin_phrase_verify'),

    # --- Password Reset Flow ---
    path('password_reset/', views.forgot_password_step1, name='password_reset'),
    path('password_reset/verify_secret/<uuid:token>/', views.password_reset_verify_secret, name='password_reset_verify_secret'),
    path('password_reset/setup_2fa/<uuid:token>/', views.password_reset_setup_2fa, name='password_reset_setup_2fa'),
    path('password_reset/confirm/<uuid:token>/', views.custom_password_reset_confirm, name='custom_password_reset_confirm'),
    path('password_reset/done/', views.password_reset_done, name='password_reset_done'),

    # --- Superuser Password Reset Flow ---
    path('password-reset/superuser/step1/', views.superuser_password_reset_step1_totp, name='superuser_password_reset_step1'),
    path('password-reset/superuser/step2/', views.superuser_password_reset_step2_phrase, name='superuser_password_reset_step2'),
    path('password-reset/superuser/step3/', views.superuser_password_reset_step3_confirm, name='superuser_password_reset_step3'),

    # --- Broker Callback (Cannot be tokenized as it's an external redirect) ---
    path('callback/', views.callback, name='callback'),

    # --- Legal & Public Pages ---
    path('privacy-policy/', views.privacy_policy_view, name='privacy_policy'),
    path('terms-and-conditions/', views.terms_and_conditions_view, name='terms_and_conditions'),
    path('custom-solutions/', views.custom_solutions_view, name='custom_solutions'),
    path('submit-inquiry/', views.submit_inquiry_view, name='submit_inquiry'),

    # ==============================================================================
    # --- SECTION 2: Token-Protected Views (All require <str:token>) ---
    # ==============================================================================

    # --- Main App URLs ---
    path('dashboard/<str:token>/', views.dashboard, name='dashboard'),
    path('subscription/<str:token>/', views.subscription_view, name='subscription'),
    path('academy/<str:token>/', views.academy_view, name='academy'),
    path('volatility_scanner/<str:token>/', views.volatility_scanner, name='volatility_scanner'),
    path('volatility/<str:token>/', views.volatility_dashboard, name='volatility_dashboard'),
    path('backtester/<str:token>/', views.backtester_view, name='backtester'),

    # --- Account and Trading URLs ---
    path('accounts/add/<str:token>/', views.add_account, name='add_account'),
    path('accounts/edit/<int:account_id>/<str:token>/', views.edit_account, name='edit_account'),
    path('accounts/delete/<int:account_id>/<str:token>/', views.delete_account, name='delete_account'),
    path('kite/login/<int:account_id>/<str:token>/', views.kite_login, name='kite_login'),
    path('update_settings/<int:account_id>/<str:token>/', views.update_trading_settings, name='update_trading_settings'),
    path('update_user_algotrading_settings/<int:account_id>/<str:token>/', views.update_user_algotrading_settings, name='update_user_algotrading_settings'),
    path('update_options_trading_settings/<int:account_id>/<str:token>/', views.update_options_trading_settings, name='update_options_trading_settings'),

    # --- Order Placement and Management ---
    path('place_order/cash/<str:token>/', views.place_order_cash, name='place_order_cash'),
    path('place_order/option/<str:token>/', views.place_order_option, name='place_order_option'),
    path('place_order/single_option/<str:token>/', views.place_single_option_sell, name='place_single_option_sell'),
    path('place_basket_order/<str:token>/', views.place_basket_order, name='place_basket_order'),
    path('square_off/<str:trade_group_id>/<str:token>/', views.square_off_trade, name='square_off_trade'),
    path('reconcile/entry/<str:token>/', views.reconcile_entry_orders, name='reconcile_entry'),
    path('reconcile/exit/<str:token>/', views.reconcile_exit_orders, name='reconcile_exit'),

    # --- Backtester & Simulation URLs ---
    path('backtester/run_5ema/<str:token>/', views.run_5ema_backtest_view, name='run_5ema_backtest'),
    path('backtester/download/<str:job_id>/<str:token>/', views.download_backtest_result, name='download_backtest_result'),
    path('simulation/start/<str:token>/', views.start_simulation_view, name='start_simulation'),
    path('simulation/stop/<str:token>/', views.stop_simulation_view, name='stop_simulation'),
    path('simulation/export_csv/<str:token>/', views.export_simulation_csv, name='export_simulation_csv'),

    # --- Other Feature URLs ---
    path('send_telegram/<str:token>/', views.send_telegram_view, name='send_telegram'),
    path('class-recordings/<str:token>/', views.class_recordings, name='class_recordings'),
    path('class-recordings/delete/<int:recording_id>/<str:token>/', views.delete_recording, name='delete_recording'),
    path('chartink-scanner/<str:token>/', views.chartink_scanner_view, name='chartink_scanner'),
    path('chartink-scanner/edit/<int:strategy_id>/<str:token>/', views.chartink_scanner_view, name='edit_chartink_strategy'),
    path('chartink-scanner/delete/<int:strategy_id>/<str:token>/', views.delete_chartink_strategy, name='delete_chartink_strategy'),

    # --- Documentation ---
    path('documentation/user-guide/<str:token>/', views.user_guide_view, name='user_guide'),
    path('documentation/api-setup/<str:token>/', views.api_setup_guide_view, name='api_setup_guide'),


    # ==============================================================================
    # --- SECTION 3: API Endpoints (Not Protected by URL Tokens) ---
    # ==============================================================================
    path('api/dashboard_data/', views.get_dashboard_data, name='get_dashboard_data'),
    path('api/check_ws_status/', views.check_ws_status, name='check_ws_status'),
    path('api/volatility_scanner_data/', views.get_volatility_scanner_data, name='get_volatility_scanner_data'),
    path('api/live_scanner_data/', views.get_live_scanner_data, name='get_live_scanner_data'),
    path('api/toggle_algo_status/<int:account_id>/<str:engine_type>/', views.toggle_algo_status, name='toggle_algo_status'),
    path('api/live_nifty50_data/', views.get_live_nifty50_data, name='get_live_nifty50_data'),
    path('api/nifty500_performance_data/', views.get_nifty500_performance_data, name='get_nifty500_performance_data'),
    path('api/backtest_status/<str:job_id>/', views.check_backtest_status, name='check_backtest_status'),
    path('api/stop_backtest/<str:job_id>/', views.stop_backtest_job, name='stop_backtest_job'),
    path('api/toggle_strategy_status/<int:strategy_id>/', views.toggle_strategy_status, name='toggle_strategy_status'),
    path('api/clear_2fa_success_flag/', views.clear_2fa_success_flag, name='clear_2fa_success_flag'),
]
