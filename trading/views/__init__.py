from .views import (
    home, login_view, logout_view, signup_view, setup_2fa_view, otp_verify_view,
    admin_login, admin_otp_verify, admin_secret_phrase_verify_view,
    forgot_password_step1, password_reset_verify_secret, password_reset_setup_2fa,
    custom_password_reset_confirm, superuser_password_reset_step1_totp,
    superuser_password_reset_step2_phrase, superuser_password_reset_step3_confirm,
    dashboard, chartink_scanner_view, delete_chartink_strategy, toggle_strategy_status,
    get_dashboard_data, update_user_algotrading_settings, update_options_trading_settings,
    subscription_view, class_recordings, delete_recording, volatility_scanner,
    get_volatility_scanner_data, place_single_option_sell, add_account, edit_account,
    delete_account, kite_login, toggle_algo_status, callback, update_trading_settings,
    check_ws_status, place_order_cash, place_order_option, square_off_trade,
    send_telegram_view, start_simulation_view, stop_simulation_view,
    export_simulation_csv, reconcile_entry_orders, reconcile_exit_orders,
    volatility_dashboard, academy_view, user_guide_view, api_setup_guide_view,
    backtester_view, stop_backtest_job, get_live_scanner_data,
    get_live_nifty50_data, get_nifty500_performance_data, run_5ema_backtest_view,
    check_backtest_status, download_backtest_result, place_basket_order,
    clear_2fa_success_flag
)
from .utility_views import privacy_policy_view, terms_and_conditions_view, custom_solutions_view, submit_inquiry_view