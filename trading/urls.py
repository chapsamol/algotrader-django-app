# trading/urls.py

from django.urls import path, re_path
from . import views

urlpatterns = [
    # --- Main App URLs ---
    path('', views.home, name='home'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('subscription/', views.subscription_view, name='subscription'),
    path('academy/', views.academy_view, name='academy'),
    path('volatility-scanner/', views.volatility_scanner, name='volatility_scanner'),
    path('volatility-dashboard/', views.volatility_dashboard, name='volatility_dashboard'),
    path('analysis-hub/', views.backtester_view, name='backtester'),
    
    # --- Authentication URLs ---
    path('signup/', views.signup_view, name='signup'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    
    # --- Security and 2FA URLs ---
    path('setup-2fa/', views.setup_2fa_view, name='setup_2fa'),
    path('otp-verify/', views.otp_verify_view, name='otp_verify'),
    path('admin-login/', views.admin_login, name='admin_login'),
    path('admin-otp-verify/', views.admin_otp_verify, name='admin_otp_verify'),
    path('verify-phrase/', views.admin_secret_phrase_verify_view, name='admin_phrase_verify'),
    
    # --- Multi-Step Password Reset URLs ---
    path('password-reset/', views.forgot_password_step1, name='password_reset'),
    path('password-reset/verify-secret/<int:user_id>/', views.password_reset_verify_secret, name='password_reset_verify_secret'),
    path('password-reset/setup-2fa/<int:user_id>/', views.password_reset_setup_2fa, name='password_reset_setup_2fa'),
    path('password-reset/confirm/<int:user_id>/', views.custom_password_reset_confirm, name='custom_password_reset_confirm'),
    path('password-reset/done/', views.password_reset_done, name='password_reset_done'),
    
    # Superuser password reset flow
    path('password-reset/superuser/step1/', views.superuser_password_reset_step1_totp, name='superuser_password_reset_step1'),
    path('password-reset/superuser/step2/', views.superuser_password_reset_step2_phrase, name='superuser_password_reset_step2'),
    path('password-reset/superuser/step3/', views.superuser_password_reset_step3_confirm, name='superuser_password_reset_step3'),
    
    # --- Account and Trading URLs ---
    path('accounts/add/', views.add_account, name='add_account'),
    path('accounts/edit/<int:account_id>/', views.edit_account, name='edit_account'),
    path('accounts/delete/<int:account_id>/', views.delete_account, name='delete_account'),
    path('kite/login/<int:account_id>/', views.kite_login, name='kite_login'),
    path('callback/', views.callback, name='callback'),
    path('update-settings/<int:account_id>/', views.update_trading_settings, name='update_trading_settings'),
    path('update-user-algotrading-settings/<int:account_id>/', views.update_user_algotrading_settings, name='update_user_algotrading_settings'),
    path('update-options-trading-settings/<int:account_id>/', views.update_options_trading_settings, name='update_options_trading_settings'),

    path('place-order/cash/', views.place_order_cash, name='place_order_cash'),
    path('place-order/option/', views.place_order_option, name='place_order_option'),
    path('place-order/single-option/', views.place_single_option_sell, name='place_single_option_sell'),
    path('place-basket-order/', views.place_basket_order, name='place_basket_order'),
    path('square-off/<uuid:trade_group_id>/', views.square_off_trade, name='square_off_trade'),
    path('reconcile/entry/', views.reconcile_entry_orders, name='reconcile_entry'),
    path('reconcile/exit/', views.reconcile_exit_orders, name='reconcile_exit'),

    # --- API Endpoints ---
    path('api/dashboard-data/', views.get_dashboard_data, name='get_dashboard_data'),
    path('api/check-ws-status/', views.check_ws_status, name='check_ws_status'),
    path('api/volatility-scanner-data/', views.get_volatility_scanner_data, name='get_volatility_scanner_data'),
    path('api/live-scanner-data/', views.get_live_scanner_data, name='get_live_scanner_data'),
    path('api/toggle-algo-status/<int:account_id>/<str:engine_type>/', views.toggle_algo_status, name='toggle_algo_status'),
    path('api/clear-2fa-success-flag/', views.clear_2fa_success_flag, name='clear_2fa_success_flag'),
    path('api/live-nifty50-data/', views.get_live_nifty50_data, name='get_live_nifty50_data'),
    path('api/nifty500-performance-data/', views.get_nifty500_performance_data, name='get_nifty500_performance_data'),
    path('api/backtest-status/<str:job_id>/', views.check_backtest_status, name='check_backtest_status'),
    path('api/stop-backtest/<str:job_id>/', views.stop_backtest_job, name='stop_backtest_job'),
    
    # --- Backtester URLs ---
    path('backtester/run-5ema/', views.run_5ema_backtest_view, name='run_5ema_backtest'),
    path('backtester/download/<str:job_id>/', views.download_backtest_result, name='download_backtest_result'),
    
    # --- Other Feature URLs ---
    path('send-telegram/', views.send_telegram_view, name='send_telegram'),
    path('simulation/start/', views.start_simulation_view, name='start_simulation'),
    path('simulation/stop/', views.stop_simulation_view, name='stop_simulation'),
    path('simulation/export-csv/', views.export_simulation_csv, name='export_simulation_csv'),
    path('class-recordings/', views.class_recordings, name='class_recordings'),
    path('custom-solutions/', views.custom_solutions_view, name='custom_solutions'),
    path('submit-inquiry/', views.submit_inquiry_view, name='submit_inquiry'),
    
    # --- Documentation & Legal ---
    path('privacy-policy/', views.privacy_policy_view, name='privacy_policy'),
    path('terms-and-conditions/', views.terms_and_conditions_view, name='terms_and_conditions'),
    path('documentation/user-guide/', views.user_guide_view, name='user_guide'),
    path('documentation/api-setup/', views.api_setup_guide_view, name='api_setup_guide'),
    
    # --- Chartink Scanner URLs ---
    path('chartink-scanner/', views.chartink_scanner_view, name='chartink_scanner'),
    path('api/toggle-chartink-strategy-status/<int:strategy_id>/', views.toggle_strategy_status, name='toggle_chartink_strategy_status'),
    path('chartink-scanner/edit/<int:strategy_id>/', views.chartink_scanner_view, name='edit_chartink_strategy'),
    path('chartink-scanner/delete/<int:strategy_id>/', views.delete_chartink_strategy, name='delete_chartink_strategy'),
    path('class-recordings/delete/<int:recording_id>/', views.delete_recording, name='delete_recording'),
]
