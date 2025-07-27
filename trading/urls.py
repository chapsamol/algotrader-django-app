from django.urls import path
from django.contrib.auth import views as auth_views
from . import views

app_name = "trading"

urlpatterns = [
    # landing (no auth)
    path('', views.home, name='home'),

    # ─── Auth: use your own signup + Django’s Login/Logout ───
    path('signup/', views.signup_view, name='signup'),

    path('login/',
         auth_views.LoginView.as_view(template_name='registration/login.html'),
         name='login'),
    path('logout/',
         auth_views.LogoutView.as_view(next_page='trading:login'),
         name='logout'),

    # ─── Dashboard & API ───
    path('dashboard/', views.dashboard, name='dashboard'),
    path('api/dashboard_data/', views.get_dashboard_data, name='get_dashboard_data'),

    # ─── Volatility & Academy ───
    path('volatility/', views.volatility_dashboard, name='volatility_dashboard'),
    path('academy/',   views.academy_view,      name='academy'),

    # ─── Account CRUD & Kite OAuth ───
    path('accounts/add/',                    views.add_account,       name='add_account'),
    path('accounts/edit/<int:account_id>/',  views.edit_account,      name='edit_account'),
    path('accounts/delete/<int:account_id>/',views.delete_account,    name='delete_account'),
    path('kite/login/<int:account_id>/',     views.kite_login,        name='kite_login'),
    path('callback/',                        views.callback,          name='callback'),
    path('update_settings/<int:account_id>/',views.update_trading_settings, name='update_trading_settings'),

    # ─── Order endpoints ───
    path('place_order/cash/',       views.place_order_cash,   name='place_order_cash'),
    path('place_order/option/',     views.place_order_option, name='place_order_option'),
    path('place_basket_order/',     views.place_basket_order, name='place_basket_order'),
    path('square_off/<str:trade_group_id>/',
                                     views.square_off_trade,   name='square_off_trade'),

    # ─── Simulation ───
    path('simulation/start/',        views.start_simulation_view, name='start_simulation'),
    path('simulation/stop/',         views.stop_simulation_view,  name='stop_simulation'),
    path('simulation/export_csv/',   views.export_simulation_csv, name='export_simulation_csv'),

    # ─── Reconcilation & scanners ───
    path('reconcile/entry/',                     views.reconcile_entry_orders,     name='reconcile_entry'),
    path('reconcile/exit/',                      views.reconcile_exit_orders,      name='reconcile_exit'),
    path('volatility_scanner/',                  views.volatility_scanner,         name='volatility_scanner'),
    path('api/volatility_scanner_data/',         views.get_volatility_scanner_data,name='get_volatility_scanner_data'),
    path('api/live_scanner_data/',               views.get_live_scanner_data,      name='get_live_scanner_data'),

    # ─── Backtester ───
    path('backtester/',                          views.backtester_view,       name='backtester'),
    path('backtester/run/',                      views.run_backtester_view,   name='run_backtester'),
    path('backtester/download/<str:job_id>/',    views.download_backtest_csv,name='download_backtest_csv'),
    path('api/backtester_data/',                 views.get_backtester_data,   name='get_backtester_data'),
    path('api/backtest_status/<str:job_id>/',    views.get_backtest_job_status, name='get_backtest_job_status'),

    # ─── Volatility single option & settings ───
    path('place_order/single_option/',           views.place_single_option_sell,    name='place_single_option_sell'),
    path('update_user_algotrading_settings/<int:account_id>/',
                                                 views.update_user_algotrading_settings, name='update_user_algotrading_settings'),

    # ─── Legal & Docs ───
    path('privacy-policy/',       views.privacy_policy_view,      name='privacy_policy'),
    path('terms-and-conditions/', views.terms_and_conditions_view, name='terms_and_conditions'),
    path('documentation/user-guide/', views.user_guide_view,      name='user_guide'),
    path('documentation/api-setup/',   views.api_setup_guide_view,  name='api_setup_guide'),

    # ─── Custom Password Reset (if you prefer) ───
    # You can replace these with Django’s built-ins if you want standard names:
    path('password_reset/',
         auth_views.PasswordResetView.as_view(template_name='registration/password_reset_form.html'),
         name='password_reset'),
    path('password_reset/done/',
         auth_views.PasswordResetDoneView.as_view(template_name='registration/password_reset_done.html'),
         name='password_reset_done'),
    path('reset/<uidb64>/<token>/',
         auth_views.PasswordResetConfirmView.as_view(template_name='registration/password_reset_confirm.html'),
         name='password_reset_confirm'),
    path('reset/done/',
         auth_views.PasswordResetCompleteView.as_view(template_name='registration/password_reset_complete.html'),
         name='password_reset_complete'),
]
