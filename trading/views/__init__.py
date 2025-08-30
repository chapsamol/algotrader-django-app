from .core_views import (
    home, dashboard, generate_link_view, subscription_view,
    class_recordings, delete_recording, academy_view
)
from .auth_views import (
    login_view, signup_view, logout_view, setup_2fa_view,
    verify_otp_view, admin_login_view, admin_otp_verify_view,
    admin_phrase_verify_view, forgot_password_step1_view,
    forgot_password_step2_view, forgot_password_step3_view,
    custom_password_reset_confirm_view, superuser_password_reset_step1_view,
    superuser_password_reset_step2_view, superuser_password_reset_step3_view
)
from .account_views import (
    account_list, add_account, edit_account, delete_account,
    trading_settings, algo_trading_settings, options_trading_settings
)
from .api_views import (
    get_nifty50_performance_data, get_account_summary_data,
    get_account_pnl_data, get_trading_status, get_simulation_status
)
from .backtesting_views import (
    backtester_view, start_simulation_view, stop_simulation_view,
    export_simulation_csv, run_5ema_backtest_view, stop_backtest_job,
    download_backtest_result
)
from .chartink_views import (
    chartink_scanner_view, chartink_strategy_list, chartink_strategy_create,
    chartink_strategy_edit, chartink_strategy_delete
)
from .trading_views import (
    start_manual_trading, stop_manual_trading, place_manual_order,
    send_telegram_view
)
from .utility_views import (
    check_subscription, volatility_scanner, volatility_dashboard,
    custom_solutions_view, submit_inquiry_view, user_guide_view,
    api_setup_guide_view, privacy_policy_view, terms_and_conditions_view, about_us  # Updated privacy_policy to privacy_policy_view
)