# trading/views/__init__.py

# Core views
from .core_views import (
    home,
    dashboard,
    generate_link_view,
    subscription_view,
    class_recordings,
    delete_recording,
    academy_view,
)

# Authentication views
from .auth_views import (
    login_view,
    logout_view,
    signup_view,
    setup_2fa_view,
    clear_2fa_success_flag,
    otp_verify_view,
    admin_login,
    admin_otp_verify,
    admin_secret_phrase_verify_view,
    forgot_password_step1,
    password_reset_verify_secret,
    password_reset_setup_2fa,
    custom_password_reset_confirm,
    superuser_password_reset_step1_totp,
    superuser_password_reset_step2_phrase,
    superuser_password_reset_step3_confirm,
    password_reset_done,
)

# Account views
from .account_views import (
    add_account,
    edit_account,
    delete_account,
    kite_login,
    callback,
    update_trading_settings,
    update_user_algotrading_settings,
    update_options_trading_settings,
    toggle_algo_status,
)

# API views
from .api_views import (
    get_dashboard_data,
    get_volatility_scanner_data,
    get_live_scanner_data,
    get_live_nifty50_data,
    get_nifty500_performance_data,
    check_backtest_status,
)

# Backtesting views
from .backtesting_views import (
    backtester_view,
    start_simulation_view,
    stop_simulation_view,
    export_simulation_csv,
    run_5ema_backtest_view,
    stop_backtest_job,
    download_backtest_result,
)

# Chartink views
from .chartink_views import (
    chartink_scanner_view,
    delete_chartink_strategy,
    toggle_strategy_status,
)

# Trading views
from .trading_views import (
    place_order_cash,
    place_order_option,
    square_off_trade,
    reconcile_entry_orders,
    reconcile_exit_orders,
    place_basket_order,
    place_single_option_sell,
)

# Utility views
from .utility_views import (
    check_subscription,
    about_us,
    privacy_policy,
    terms_conditions,
)