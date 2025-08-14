# from django.urls import path
# from . import views
# from django.contrib.auth import views as auth_view

# urlpatterns = [
#     path('', views.home, name='home'),
#     path('signup/', views.signup_view, name='signup'),
#     path('login/', views.login_view, name='login'),
#     path('logout/', views.logout_view, name='logout'),
#     path('dashboard/', views.dashboard, name='dashboard'),
#     path('api/dashboard_data/', views.get_dashboard_data, name='get_dashboard_data'),
#     path('volatility/', views.volatility_dashboard, name='volatility_dashboard'),
#     path('academy/', views.academy_view, name='academy'),
#     path('place_basket_order/', views.place_basket_order, name='place_basket_order'),
#     path('subscription/', views.subscription_view, name='subscription'),
#     path('accounts/add/', views.add_account, name='add_account'),
#     path('accounts/edit/<int:account_id>/', views.edit_account, name='edit_account'),
#     path('accounts/delete/<int:account_id>/', views.delete_account, name='delete_account'),
#     path('kite/login/<int:account_id>/', views.kite_login, name='kite_login'),
#     path('callback/', views.callback, name='callback'),
#     path('update_settings/<int:account_id>/', views.update_trading_settings, name='update_trading_settings'),
#     path('place_order/cash/', views.place_order_cash, name='place_order_cash'),
#     path('place_order/option/', views.place_order_option, name='place_order_option'),
#     path('square_off/<str:trade_group_id>/', views.square_off_trade, name='square_off_trade'),
#     path('send_telegram/', views.send_telegram_view, name='send_telegram'),
#     path('check_ws_status/', views.check_ws_status, name='check_ws_status'),
#     path('simulation/start/', views.start_simulation_view, name='start_simulation'),
#     path('simulation/stop/', views.stop_simulation_view, name='stop_simulation'),
#     path('simulation/export_csv/', views.export_simulation_csv, name='export_simulation_csv'),
#     path('reconcile/entry/', views.reconcile_entry_orders, name='reconcile_entry'),
#     path('reconcile/exit/', views.reconcile_exit_orders, name='reconcile_exit'),
#     path('volatility_scanner/', views.volatility_scanner, name='volatility_scanner'),
#     path('password_reset/', views.forgot_password_step1, name='password_reset'),
#     path('password_reset/<int:user_id>/', views.forgot_password_step2, name='password_reset_step2'),
#     path('password_reset/done/', views.password_reset_done, name='password_reset_done'),
#     path('place_order/single_option/', views.place_single_option_sell, name='place_single_option_sell'),
#     path('api/volatility_scanner_data/', views.get_volatility_scanner_data, name='get_volatility_scanner_data'),
#     path('privacy-policy/', views.privacy_policy_view, name='privacy_policy'),
#     path('terms-and-conditions/', views.terms_and_conditions_view, name='terms_and_conditions'),
#     path('documentation/user-guide/', views.user_guide_view, name='user_guide'),
#     path('documentation/api-setup/', views.api_setup_guide_view, name='api_setup_guide'),
#     path('backtester/', views.backtester_view, name='backtester'),
#     path('backtester/run/', views.run_nifty50_intraday_backtest_view, name='run_nifty50_backtest'),
#     path('backtester/download/<str:job_id>/', views.download_backtest_result, name='download_backtest_result'),
#     path('api/backtest_status/<str:job_id>/', views.check_backtest_status, name='check_backtest_status'),
#     path('api/live_scanner_data/', views.get_live_scanner_data, name='get_live_scanner_data'),
#     path('update_user_algotrading_settings/<int:account_id>/', views.update_user_algotrading_settings, name='update_user_algotrading_settings'),
#     path('otp-verify/', views.otp_verify_view, name='otp_verify'),
#     path('setup-2fa/', views.setup_2fa_view, name='setup_2fa'),
#     path('admin_login/', views.admin_login, name='admin_login'),
#     path('admin_otp_verify/', views.admin_otp_verify, name='admin_otp_verify'),
#      # New URLs for the Superuser Password Reset Flow
#     path('password-reset/superuser/step1/', views.superuser_password_reset_step1_totp, name='superuser_password_reset_step1'),
#     path('password-reset/superuser/step2/', views.superuser_password_reset_step2_phrase, name='superuser_password_reset_step2'),
#     path('password-reset/superuser/step3/', views.superuser_password_reset_step3_confirm, name='superuser_password_reset_step3'),
#     path('admin/verify-phrase/', views.admin_secret_phrase_verify_view, name='admin_phrase_verify'),
#     path('api/fno_performance_data/', views.get_fno_performance_data, name='get_fno_performance_data'),
#     path('class-recordings/', views.class_recordings, name='class_recordings'),
#     path('custom-solutions/', views.custom_solutions_view, name='custom_solutions'),
#     path('submit-inquiry/', views.submit_inquiry_view, name='submit_inquiry'),

# ]
# trading/urls.py

from django.urls import path
from . import views

urlpatterns = [
    # --- Main App URLs ---
    path('', views.home, name='home'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('subscription/', views.subscription_view, name='subscription'),
    path('academy/', views.academy_view, name='academy'),
    path('volatility_scanner/', views.volatility_scanner, name='volatility_scanner'),
    path('volatility/', views.volatility_dashboard, name='volatility_dashboard'),
    path('backtester/', views.backtester_view, name='backtester'),
    
    # --- Authentication URLs ---
    path('signup/', views.signup_view, name='signup'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    
    # --- NEW: Security and 2FA URLs ---
    path('setup-2fa/', views.setup_2fa_view, name='setup_2fa'),
    path('verify-2fa/', views.verify_2fa_view, name='verify_2fa'),
    path('admin_login/', views.admin_login, name='admin_login'),
    path('admin_otp_verify/', views.admin_otp_verify, name='admin_otp_verify'),
    path('admin/verify-phrase/', views.admin_secret_phrase_verify_view, name='admin_phrase_verify'),

    # --- Password Reset URLs ---
    path('password_reset/', views.forgot_password_step1, name='password_reset'),
    path('password_reset/<int:user_id>/', views.forgot_password_step2, name='password_reset_step2'),
    path('password_reset/done/', views.password_reset_done, name='password_reset_done'),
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
    path('place_order/cash/', views.place_order_cash, name='place_order_cash'),
    path('place_order/option/', views.place_order_option, name='place_order_option'),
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
    path('api/fno_performance_data/', views.get_fno_performance_data, name='get_fno_performance_data'),
    path('api/backtest_status/<str:job_id>/', views.check_backtest_status, name='check_backtest_status'),

    # --- Other Feature URLs ---
    path('send_telegram/', views.send_telegram_view, name='send_telegram'),
    path('simulation/start/', views.start_simulation_view, name='start_simulation'),
    path('simulation/stop/', views.stop_simulation_view, name='stop_simulation'),
    path('simulation/export_csv/', views.export_simulation_csv, name='export_simulation_csv'),
    path('backtester/run/', views.run_nifty50_intraday_backtest_view, name='run_nifty50_backtest'),
    path('backtester/download/<str:job_id>/', views.download_backtest_result, name='download_backtest_result'),
    path('class-recordings/', views.class_recordings, name='class_recordings'),
    path('custom-solutions/', views.custom_solutions_view, name='custom_solutions'),
    path('submit-inquiry/', views.submit_inquiry_view, name='submit_inquiry'),
    
    # --- Documentation & Legal ---
    path('privacy-policy/', views.privacy_policy_view, name='privacy_policy'),
    path('terms-and-conditions/', views.terms_and_conditions_view, name='terms_and_conditions'),
    path('documentation/user-guide/', views.user_guide_view, name='user_guide'),
    path('documentation/api-setup/', views.api_setup_guide_view, name='api_setup_guide'),
]
