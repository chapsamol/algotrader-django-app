# trading/urls.py

from django.urls import path
from . import views

urlpatterns = [
    # --- Main App URLs ---
    path('', views.home, name='home'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('subscription/', views.subscription_view, name='subscription'),
    path('academy/', views.academy_view, name='academy'),
    path('documentation/contact/', views.contact_view, name='contact'),
    path('volatility_scanner/', views.volatility_scanner, name='volatility_scanner'),
    path('volatility/', views.volatility_dashboard, name='volatility_dashboard'),
    path('backtester/', views.backtester_view, name='backtester'),
    
    # --- Authentication URLs ---
    path('signup/', views.signup_view, name='signup'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    
    # --- CORRECTED: Security and 2FA URLs ---
    path('setup-2fa/', views.setup_2fa_view, name='setup_2fa'),
    path('otp-verify/', views.otp_verify_view, name='otp_verify'),
    path('admin_login/', views.admin_login, name='admin_login'),
    path('admin_otp_verify/', views.admin_otp_verify, name='admin_otp_verify'),
    path('verify-phrase/', views.admin_secret_phrase_verify_view, name='admin_phrase_verify'),

    
    # --- NEW: Multi-Step Password Reset URLs ---
    path('password_reset/', views.forgot_password_step1, name='password_reset'),
    path('password_reset/verify_secret/<uuid:token>/', views.password_reset_verify_secret, name='password_reset_verify_secret'),
    path('password_reset/setup_2fa/<uuid:token>/', views.password_reset_setup_2fa, name='password_reset_setup_2fa'),
    path('password_reset/confirm/<uuid:token>/', views.custom_password_reset_confirm, name='custom_password_reset_confirm'),
    path('password_reset/done/', views.password_reset_done, name='password_reset_done'),
    
    # Superuser password reset flow remains the same
    path('password-reset/superuser/step1/', views.superuser_password_reset_step1_totp, name='superuser_password_reset_step1'),
    path('password-reset/superuser/step2/', views.superuser_password_reset_step2_phrase, name='superuser_password_reset_step2'),
    path('password-reset/superuser/step3/', views.superuser_password_reset_step3_confirm, name='superuser_password_reset_step3'),
    path('api/clear_2fa_success_flag/', views.clear_2fa_success_flag, name='clear_2fa_success_flag'),

    
    # Superuser password reset flow remains the same
    path('password-reset/superuser/step1/', views.superuser_password_reset_step1_totp, name='superuser_password_reset_step1'),
    path('password-reset/superuser/step2/', views.superuser_password_reset_step2_phrase, name='superuser_password_reset_step2'),
    path('password-reset/superuser/step3/', views.superuser_password_reset_step3_confirm, name='superuser_password_reset_step3'),

    # --- Account and Trading URLs ---
    path('accounts/add/', views.add_account, name='add_account'),
    path('accounts/edit/<int:account_id>/', views.edit_account, name='edit_account'),
    path('accounts/delete/<int:account_id>/', views.delete_account, name='delete_account'),
    path('kite/login/<int:account_id>/', views.kite_login, name='kite_login'),
    path('callback/', views.callback, name='callback'),
    path('update_settings/<int:account_id>/', views.update_trading_settings, name='update_trading_settings'),
    path('update_user_algotrading_settings/<int:account_id>/', views.update_user_algotrading_settings, name='update_user_algotrading_settings'),
    path('update_options_trading_settings/<int:account_id>/', views.update_options_trading_settings, name='update_options_trading_settings'),
    path('update_retest_settings/<int:account_id>/', views.update_retest_settings, name='update_retest_settings'),
    path('update_btst_settings/<int:account_id>/', views.update_btst_settings, name='update_btst_settings'),

    path('place_order/single_option/', views.place_single_option_sell, name='place_single_option_sell'),
    path('place_basket_order/', views.place_basket_order, name='place_basket_order'),
    path('square_off/<str:trade_group_id>/', views.square_off_trade, name='square_off_trade'),
    path('reconcile/entry/', views.reconcile_entry_orders, name='reconcile_entry'),
    path('reconcile/exit/', views.reconcile_exit_orders, name='reconcile_exit'),

    # --- API Endpoints ---
    path('api/dashboard_data/', views.get_dashboard_data, name='get_dashboard_data'),
    path('api/check_ws_status/', views.check_ws_status, name='check_ws_status'),
    path('api/volatility_scanner_data/', views.get_volatility_scanner_data, name='get_volatility_scanner_data'),
    path('api/live_scanner_data/', views.get_live_scanner_data, name='get_live_scanner_data'),
    path('api/toggle_algo_status/<int:account_id>/<str:engine_type>/', views.toggle_algo_status, name='toggle_algo_status'),

    path('api/get_overall_pnl/', views.get_overall_pnl, name='get_overall_pnl'),
    path('api/square_off_all/', views.square_off_all_trades, name='square_off_all_trades'),

    # Main page for the Analysis Hub
    path('backtester/', views.backtester_view, name='backtester'),

    path('api/live_nifty50_data/', views.get_live_nifty50_data, name='get_live_nifty50_data'),

    path('api/nifty500_performance_data/', views.get_nifty500_performance_data, name='get_nifty500_performance_data'),

    path('backtester/run_5ema/', views.run_5ema_backtest_view, name='run_5ema_backtest'),

    path('api/backtest_status/<str:job_id>/', views.check_backtest_status, name='check_backtest_status'),

    path('backtester/download/<str:job_id>/', views.download_backtest_result, name='download_backtest_result'),
    path('api/stop_backtest/<str:job_id>/', views.stop_backtest_job, name='stop_backtest_job'),
    
    # --- Other Feature URLs ---
    path('send_telegram/', views.send_telegram_view, name='send_telegram'),
    path('simulation/start/', views.start_simulation_view, name='start_simulation'),
    path('simulation/stop/', views.stop_simulation_view, name='stop_simulation'),
    path('simulation/export_csv/', views.export_simulation_csv, name='export_simulation_csv'),

    path('class-recordings/', views.class_recordings, name='class_recordings'),
    path('custom-solutions/', views.custom_solutions_view, name='custom_solutions'),
    path('submit-inquiry/', views.submit_inquiry_view, name='submit_inquiry'),
    
    # --- Documentation & Legal ---
    path('privacy-policy/', views.privacy_policy_view, name='privacy_policy'),
    path('terms-and-conditions/', views.terms_and_conditions_view, name='terms_and_conditions'),
    path('documentation/user-guide/', views.user_guide_view, name='user_guide'),
    path('documentation/api-setup/', views.api_setup_guide_view, name='api_setup_guide'),
    path('chartink-scanner/', views.chartink_scanner_view, name='chartink_scanner'),
    path('api/toggle_strategy_status/<int:strategy_id>/', views.toggle_strategy_status, name='toggle_strategy_status'),
    path('chartink-scanner/edit/<int:strategy_id>/', views.chartink_scanner_view, name='edit_chartink_strategy'),
    path('chartink-scanner/delete/<int:strategy_id>/', views.delete_chartink_strategy, name='delete_chartink_strategy'),
    path('class-recordings/delete/<int:recording_id>/', views.delete_recording, name='delete_recording'),
    path('live_tracker/', views.live_tracker_view, name='live_tracker'),
    path('api/place_manual_trade/', views.place_manual_trade, name='place_manual_trade'),
    path('api/get_tracked_ltp/', views.get_tracked_trades_ltp, name='get_tracked_ltp'),
    path('api/square_off_all/', views.square_off_all_trades, name='square_off_all_trades'),
    path('api/get_overall_pnl/', views.get_overall_pnl, name='get_overall_pnl'),

    path('api/square_off_tracker_trade/<int:trade_id>/', views.square_off_tracker_trade, name='square_off_tracker_trade'),
    path('api/square_off_all_tracker_trades/', views.square_off_all_tracker_trades, name='square_off_all_tracker_trades'),

    path('fo_dashboard/', views.fo_dashboard, name='fo_dashboard'),
    path('api/fo_dashboard_data/', views.get_fo_dashboard_data, name='get_fo_dashboard_data'),
    path('place_manual_fo_trade/', views.place_manual_fo_trade, name='place_manual_fo_trade'),
    path('fo_dashboard/<str:extra_path>/', views.fo_dashboard, name='fo_dashboard_with_path'),
    
    path('btst_dashboard/', views.btst_dashboard_view, name='btst_dashboard'),
    
    # Consolidated watchlist API endpoint
    path('api/btst/watchlist/', views.btst_watchlist_api, name='btst_watchlist_api'),
    # API endpoint for searching symbols
    path('api/btst/search_symbols/', views.btst_search_symbols, name='btst_search_symbols'),
    
    # NEW: Consolidated batch API endpoint for GET, POST, and DELETE
    path('api/btst/batches/', views.btst_manage_batches, name='btst_manage_batches'),
    path('api/btst/batches/<int:batch_id>/', views.btst_manage_batches, name='btst_delete_batch'),
    # NEW: API endpoint for adding a user to a batch
    path('api/btst/batches/add_member/', views.btst_add_member_to_batch, name='btst_add_member_to_batch'),
    
    # NEW: API endpoint to get a list of all regular users
    path('api/all_users/', views.get_all_regular_users, name='get_all_regular_users'),
    
    path('api/btst/deploy/<str:symbol>/<int:batch_id>/', views.btst_deploy_trade, name='btst_deploy_trade'),
    path('api/btst/square_off/<str:symbol>/<int:batch_id>/', views.btst_square_off_trade, name='btst_square_off_trade'),
    
    # NEW: API endpoint to get open positions
    path('api/btst/open_positions/', views.btst_get_open_positions, name='btst_get_open_positions'),
]
