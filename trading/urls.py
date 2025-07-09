from django.urls import path
from . import views
from django.contrib.auth import views as auth_views

urlpatterns = [
    path('', views.home, name='home'),
    path('update_algotrading_settings/', views.update_algotrading_settings, name='update_algotrading_settings'),
    path('signup/', views.signup_view, name='signup'),
    # path('login/', views.login_view, name='login'),
    # path('logout/', views.logout_view, name='logout'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('api/dashboard_data/', views.get_dashboard_data, name='get_dashboard_data'), # New API endpoint
    path('volatility/', views.volatility_dashboard, name='volatility_dashboard'),
    path('academy/', views.academy_view, name='academy'),
    path('place_basket_order/', views.place_basket_order, name='place_basket_order'),
    path('subscription/', views.subscription_view, name='subscription'),
    path('accounts/add/', views.add_account, name='add_account'),
    path('accounts/edit/<int:account_id>/', views.edit_account, name='edit_account'),
    path('accounts/delete/<int:account_id>/', views.delete_account, name='delete_account'),
    path('kite/login/<int:account_id>/', views.kite_login, name='kite_login'),
    path('callback/', views.callback, name='callback'),
    path('update_settings/<int:account_id>/', views.update_trading_settings, name='update_trading_settings'),
    path('place_order/cash/', views.place_order_cash, name='place_order_cash'),
    path('place_order/option/', views.place_order_option, name='place_order_option'),
    path('square_off/<str:trade_group_id>/', views.square_off_trade, name='square_off_trade'),
    path('send_telegram/', views.send_telegram_view, name='send_telegram'),
    path('check_ws_status/', views.check_ws_status, name='check_ws_status'),
    path('simulation/start/', views.start_simulation_view, name='start_simulation'),
    path('simulation/stop/', views.stop_simulation_view, name='stop_simulation'),
    path('simulation/export_csv/', views.export_simulation_csv, name='export_simulation_csv'),
    # path('upload_qr/', views.upload_qr_code, name='upload_qr_code'),
    path('reconcile/entry/', views.reconcile_entry_orders, name='reconcile_entry'),
    path('reconcile/exit/', views.reconcile_exit_orders, name='reconcile_exit'),
# Custom Password Reset URLs pointing to Django's views but using our custom templates
    path('password_reset/', auth_views.PasswordResetView.as_view(template_name='trading/registration/password_reset_form.html', success_url='/password_reset/done/'), name='password_reset'),
    path('password_reset/done/', auth_views.PasswordResetDoneView.as_view(template_name='trading/registration/password_reset_done.html'), name='password_reset_done'),
    path('reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(template_name='trading/registration/password_reset_confirm.html', success_url='/reset/done/'), name='password_reset_confirm'),
    path('reset/done/', auth_views.PasswordResetCompleteView.as_view(template_name='trading/registration/password_reset_complete.html'), name='password_reset_complete'),

]