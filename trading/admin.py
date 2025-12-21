# # # from django.contrib import admin
# # # from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
# # # from django.contrib.auth.models import User
# # # from django.db.models import Sum, Count, F
# # # from django.contrib import messages
# # # from django.shortcuts import redirect
# # # import uuid
# # # import csv
# # # import datetime
# # # from django.http import HttpResponse

# # # from .forms import SecretPhraseForm
# # # from .models import (
# # #     Account, Trade, LicenseKey, SimulationTrade, AlgoTrade, Course,
# # #     ClassRecording, CustomAlgoInquiry, ChartinkStrategy, UserSummary, UserProfile,
# # #     UserBatch, BTSTTrade, CandleStick, SimulationCashTrade
# # # )

# # # # --- FIX: Unregister the default User admin before registering our custom one ---
# # # admin.site.unregister(User)

# # # # --- NEW: Inline for UserProfile ---
# # # class UserProfileInline(admin.StackedInline):
# # #     model = UserProfile
# # #     can_delete = False
# # #     verbose_name_plural = 'User Profile'
# # #     fk_name = 'user'

# # # # --- NEW: Custom User Admin to include the inline UserProfile form ---
# # # @admin.register(User)
# # # class UserAdmin(BaseUserAdmin):
# # #     inlines = (UserProfileInline,)
# # #     list_display = ('username', 'email', 'first_name', 'last_name', 'is_staff', 'is_active', 'phone_number')
    
# # #     def phone_number(self, obj):
# # #         try:
# # #             return obj.profile.phone_number
# # #         except Exception:
# # #             return ''
# # #     phone_number.short_description = 'Phone Number'

# # #     # The rest of the UserAdmin configuration
# # #     fieldsets = (
# # #         (None, {'fields': ('username', 'password')}),
# # #         ('Personal info', {'fields': ('first_name', 'last_name', 'email')}),
# # #         ('Permissions', {
# # #             'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions'),
# # #         }),
# # #         ('Important dates', {'fields': ('last_login', 'date_joined')}),
# # #     )

# # # @admin.register(UserProfile)
# # # class UserProfileAdmin(admin.ModelAdmin):
# # #     list_display = ('user', 'phone_number')
# # #     search_fields = ('user__username', 'phone_number')
# # #     fieldsets = (
# # #         (None, {'fields': ('user', 'phone_number')}),
# # #     )


# # # @admin.register(UserSummary)
# # # class UserSummaryAdmin(admin.ModelAdmin):
# # #     list_display = ('username', 'email', 'total_trades', 'total_pnl')
# # #     search_fields = ('username', 'email')
# # #     change_form_template = 'admin/trading/account/change_form.html'

# # #     def has_add_permission(self, request):
# # #         return False
    
# # #     def has_delete_permission(self, request, obj=None):
# # #         return False

# # #     def get_queryset(self, request):
# # #         queryset = super().get_queryset(request).annotate(
# # #             total_pnl=Sum('accounts__algotrades__pnl'),
# # #             total_trades=Count('accounts__algotrades')
# # #         )
# # #         return queryset

# # #     def total_pnl(self, obj):
# # #         return f"₹{obj.total_pnl:.2f}" if obj.total_pnl is not None else "₹0.00"
# # #     total_pnl.short_description = "Total P&L"
# # #     total_pnl.admin_order_field = 'total_pnl'

# # #     def total_trades(self, obj):
# # #         return obj.total_trades
# # #     total_trades.short_description = "Total Trades"
# # #     total_trades.admin_order_field = 'total_trades'
    
# # #     def change_view(self, request, object_id, form_url='', extra_context=None):
# # #         user = self.get_object(request, object_id)
# # #         all_trades = AlgoTrade.objects.filter(account__user=user).order_by('-entry_time')
        
# # #         extra_context = extra_context or {}
# # #         extra_context['user_summary'] = user
# # #         extra_context['all_trades'] = all_trades
# # #         extra_context['total_pnl'] = all_trades.aggregate(total=Sum('pnl'))['total'] or 0
        
# # #         return super().change_view(request, object_id, form_url, extra_context=extra_context)

# # # # --- Inline for SimulationCash trades so admin can see them on Account pages ---
# # # class SimulationCashTradeInline(admin.TabularInline):
# # #     model = SimulationCashTrade
# # #     extra = 0
# # #     readonly_fields = ('created_at', 'updated_at', 'entry_time', 'exit_time')
# # #     fields = ('symbol', 'status', 'candle_ts', 'entry_level', 'stop_level', 'target_level', 'quantity', 'entry_price', 'entry_time', 'exit_price', 'exit_time', 'pnl')
# # #     show_change_link = True
# # #     ordering = ('-created_at',)

# # # @admin.register(Account)
# # # class AccountAdmin(admin.ModelAdmin):
# # #     list_display = ('user', 'account_name', 'is_master', 'is_retest_active', 'is_btst_active', 'algotrading_expiry','is_option_trading_active')
# # #     list_filter = ('is_master', 'is_algotrading_active', 'is_option_trading_active', 'is_retest_active', 'is_btst_active')
# # #     search_fields = ('user__username', 'account_name')
# # #     change_form_template = 'admin/trading/account/change_form.html'
# # #     inlines = (SimulationCashTradeInline,)  # show simulation cash trades in account view

# # #     fieldsets = (
# # #         (None, {
# # #             'fields': ('user', 'account_name', 'is_master', 'api_key', 'api_secret', 'is_2fa_enabled')
# # #         }),
# # #         ('Subscription & Expiry', {
# # #             'fields': ('dashboard_expiry', 'algotrading_expiry', 'chartink_algo_expiry', 'full_course_expiry', 'purchased_courses')
# # #         }),
# # #         ('Manual Trading Settings', {
# # #             'fields': ('trade_capital', 'manual_option_lots', 'manual_option_strike_percentage', 'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage', 'cash_sl_percentage', 'telegram_option_target_percentage', 'telegram_option_sl_percentage')
# # #         }),
# # #         ('BTST Trading Engine Settings', {
# # #             'fields': (
# # #                 'is_btst_active', 'btst_capital', 'btst_timeframe', 'btst_rsi_min', 'btst_rsi_max',
# # #                 'btst_bollinger_upper_cross', 'btst_bollinger_lower_cross', 'btst_ltp_cross_resistance',
# # #                 'btst_adx_min', 'btst_adx_max', 'btst_consolidation_breakout'
# # #             )
# # #         }),
# # #         ('Retest Breakout Engine Settings', {
# # #             'fields': [
# # #                 'is_retest_active', 'retest_capital',
# # #                 'retest_max_total_trades', 'retest_max_buy_trades',
# # #                 'retest_timeframe', 'retest_start_time', 'retest_end_time',
# # #                 'retest_target_percentage', 'retest_sl_percentage', 'retest_tsl_percentage',
# # #                 'retest_pnl_exit_enabled', 'retest_pnl_profit_target', 'retest_pnl_stop_loss',
# # #                 'retest_use_sector_filter', 'retest_top_n_sectors',
# # #                 'retest_gainer_change_threshold', 'retest_use_sharia_compliant_stocks',
# # #             ]
# # #         }),
# # #         ('Cash Algotrading Engine Settings', {
# # #             'fields': [
# # #                 'is_algotrading_active', 'algotrading_capital', 'enforce_full_order',
# # #                 'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
# # #                 'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
# # #                 'use_sharia_compliant_stocks', 'use_sector_filter', 'top_n_sectors',
# # #                 'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
# # #                 'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage',
# # #                 'index_trailing_stoploss_long_percentage', 'index_trailing_stoploss_short_percentage',
# # #                 'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
# # #             ]
# # #         }),
# # #         ('Options Trading Engine Settings', {
# # #             'fields': [
# # #                 'is_option_trading_active', 'option_wallet', 'option_lots', 'option_strike_percentage',
# # #                 'option_max_total_trades', 'option_max_call_trades', 'option_max_put_trades',
# # #                 'option_max_lot_size_limit', 'option_target_percentage', 'option_sl_percentage',
# # #                 'option_trailing_sl_percentage', 'option_pnl_exit_enabled', 'option_pnl_profit_target',
# # #                 'option_pnl_stop_loss', 'option_trading_start_time', 'option_call_start_time',
# # #                 'option_put_start_time', 'option_trading_end_time', 'option_use_sector_filter',
# # #                 'option_top_n_sectors', 'option_gainer_change_threshold', 'option_loser_change_threshold',
# # #             ]
# # #         }),
# # #         ('Security Settings', {
# # #             'fields': ('secret_question', 'secret_answer_hash', 'secret_phrase')
# # #         }),
# # #     )

# # #     def change_view(self, request, object_id, form_url='', extra_context=None):
# # #         extra_context = extra_context or {}
# # #         account = self.get_object(request, object_id)

# # #         if request.user.is_superuser and account.user == request.user and account.is_master:
# # #             if 'set_secret_phrase' in request.POST:
# # #                 phrase_form = SecretPhraseForm(request.POST)
# # #                 if phrase_form.is_valid():
# # #                     phrase = phrase_form.cleaned_data['secret_phrase']
# # #                     account.set_secret_phrase(phrase)
# # #                     account.save()
# # #                     messages.success(request, "Your secret recovery phrase has been set successfully.")
# # #                     return redirect(request.path)
# # #             else:
# # #                 phrase_form = SecretPhraseForm()
            
# # #             extra_context['phrase_form'] = phrase_form
# # #             extra_context['has_secret_phrase'] = bool(account.secret_phrase)

# # #         return super().change_view(request, object_id, form_url, extra_context)

# # # # Admin registration for other models
# # # @admin.register(LicenseKey)
# # # class LicenseKeyAdmin(admin.ModelAdmin):
# # #     list_display = ('key', 'plan_type', 'is_used', 'used_by', 'created_at')
# # #     list_filter = ('is_used', 'plan_type')
# # #     search_fields = ('key', 'used_by__username')
# # #     actions = ['generate_new_key']
    
# # #     fieldsets = (
# # #         (None, {'fields': ('plan_type', 'key')}),
# # #         ('Feature Durations (in days)', {'fields': ('dashboard_duration', 'algotrading_duration', 'chartink_algo_duration')}),
# # #         ('Status', {'fields': ('is_used', 'used_by')}),
# # #     )

# # #     def save_model(self, request, obj, form, change):
# # #         if not obj.key:
# # #             obj.key = uuid.uuid4().hex.upper()[:16]
# # #         super().save_model(request, obj, form, change)

# # #     def generate_new_key(self, request, queryset):
# # #         for obj in queryset:
# # #             obj.pk = None
# # #             obj.key = uuid.uuid4().hex.upper()[:16]
# # #             obj.is_used = False
# # #             obj.used_by = None
# # #             obj.save()
# # #         self.message_user(request, "Successfully created new license keys from selected.")
# # #     generate_new_key.short_description = "Generate new key(s) from selected"

# # # @admin.register(Trade)
# # # class TradeAdmin(admin.ModelAdmin):
# # #     list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
# # #     list_filter = ('status', 'trade_type')
# # #     search_fields = ('symbol', 'account__account_name')

# # # @admin.register(SimulationTrade)
# # # class SimulationTradeAdmin(admin.ModelAdmin):
# # #     list_display = ('user', 'symbol', 'status', 'entry_price', 'exit_price', 'pnl', 'exit_reason', 'entry_time')
# # #     list_filter = ('status', 'exit_reason')
# # #     search_fields = ('symbol', 'user__username')

# # # @admin.register(AlgoTrade)
# # # class AlgoTradeAdmin(admin.ModelAdmin):
# # #     list_display = ('account', 'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time', 'exit_time')
# # #     list_filter = ('status', 'transaction_type', 'account__user__username')
# # #     search_fields = ('symbol', 'account__user__username')
    
# # # # Admin registration for new BTST models
# # # # @admin.register(UserBatch)
# # # # class UserBatchAdmin(admin.ModelAdmin):
# # # #     list_display = ('name', 'member_count', 'created_at')
# # # #     filter_horizontal = ('members',)
# # # #     search_fields = ('name',)
# # # @admin.register(UserBatch)
# # # class UserBatchAdmin(admin.ModelAdmin):
# # #     list_display = ('name', 'member_count', 'created_at') # 'member_count' is here
# # #     filter_horizontal = ('members',)
# # #     search_fields = ('name',)

# # #     def member_count(self, obj):
# # #         return obj.members.count()
# # #     member_count.short_description = "Number of Members" # Optional: provides a nicer column header
# # # @admin.register(BTSTTrade)
# # # class BTSTTradeAdmin(admin.ModelAdmin):
# # #     list_display = ('account', 'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time')
# # #     list_filter = ('status', 'transaction_type', 'batch')
# # #     search_fields = ('symbol', 'account__user__username', 'batch__name')

# # # # -------------------------
# # # # SimulationCashTrade admin
# # # # -------------------------
# # # @admin.register(SimulationCashTrade)
# # # class SimulationCashTradeAdmin(admin.ModelAdmin):
# # #     list_display = ('id', 'user', 'symbol', 'status', 'candle_ts', 'entry_level', 'stop_level', 'target_level', 'quantity', 'entry_price', 'entry_time', 'exit_price', 'exit_time', 'pnl')
# # #     list_filter = ('status', 'symbol', 'user')
# # #     search_fields = ('symbol', 'user__username')
# # #     readonly_fields = ('created_at', 'updated_at',)
# # #     date_hierarchy = 'created_at'
# # #     ordering = ('-created_at',)
# # #     list_per_page = 50

# # #     fieldsets = (
# # #         (None, {
# # #             'fields': ('user', 'symbol', 'status')
# # #         }),
# # #         ('Trigger Candle & PrevDay', {
# # #             'fields': ('candle_ts', ('candle_open', 'candle_high', 'candle_low', 'candle_close'), 'candle_volume', 'prev_day_high')
# # #         }),
# # #         ('Computed Levels', {
# # #             'fields': ('entry_level', 'stop_level', 'target_level', 'volume_price')
# # #         }),
# # #         ('Execution', {
# # #             'fields': ('quantity', 'entry_price', 'entry_time', 'exit_price', 'exit_time', 'exit_reason', 'pnl')
# # #         }),
# # #         ('Audit', {
# # #             'fields': ('created_at', 'updated_at')
# # #         })
# # #     )

# # #     actions = ['mark_as_open', 'mark_as_closed', 'mark_as_expired', 'export_as_csv']

# # #     def mark_as_open(self, request, queryset):
# # #         updated = queryset.update(status='OPEN')
# # #         self.message_user(request, f"{updated} trade(s) marked as OPEN.")
# # #     mark_as_open.short_description = "Mark selected trades as OPEN"

# # #     def mark_as_closed(self, request, queryset):
# # #         updated = queryset.update(status='CLOSED')
# # #         self.message_user(request, f"{updated} trade(s) marked as CLOSED.")
# # #     mark_as_closed.short_description = "Mark selected trades as CLOSED"

# # #     def mark_as_expired(self, request, queryset):
# # #         updated = queryset.update(status='EXPIRED')
# # #         self.message_user(request, f"{updated} trade(s) marked as EXPIRED.")
# # #     mark_as_expired.short_description = "Mark selected trades as EXPIRED"

# # #     def export_as_csv(self, request, queryset):
# # #         """Export selected SimulationCashTrade rows as CSV."""
# # #         meta = self.model._meta
# # #         field_names = [
# # #             'id','user','symbol','status','candle_ts','candle_open','candle_high','candle_low','candle_close','candle_volume',
# # #             'prev_day_high','entry_level','stop_level','target_level','volume_price',
# # #             'quantity','entry_price','entry_time','exit_price','exit_time','exit_reason','pnl','created_at','updated_at'
# # #         ]

# # #         response = HttpResponse(content_type='text/csv')
# # #         ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
# # #         response['Content-Disposition'] = f'attachment; filename=simulation_cash_trades_{ts}.csv'
# # #         writer = csv.writer(response)

# # #         writer.writerow(field_names)
# # #         for obj in queryset:
# # #             row = []
# # #             for field in field_names:
# # #                 val = getattr(obj, field, '')
# # #                 # convert user to username
# # #                 if field == 'user' and val:
# # #                     val = val.username
# # #                 # format datetimes nicely
# # #                 if isinstance(val, datetime.datetime):
# # #                     val = val.isoformat()
# # #                 row.append(val)
# # #             writer.writerow(row)

# # #         return response
# # #     export_as_csv.short_description = "Export selected Simulation Cash trades as CSV"

# # # # Registering other models to make them accessible in the admin panel
# # # admin.site.register(Course)
# # # admin.site.register(ClassRecording)
# # # admin.site.register(CustomAlgoInquiry)
# # # admin.site.register(ChartinkStrategy)
# # # admin.site.register(CandleStick)

# # from django.contrib import admin
# # from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
# # from django.contrib.auth.models import User
# # from django.db.models import Sum, Count
# # from django.shortcuts import redirect
# # from django.http import HttpResponse

# # import uuid
# # import csv
# # import datetime

# # from .forms import SecretPhraseForm
# # from .models import (
# #     Account, Trade, LicenseKey, SimulationTrade, AlgoTrade, Course,
# #     ClassRecording, CustomAlgoInquiry, ChartinkStrategy, UserSummary, UserProfile,
# #     UserBatch, BTSTTrade, CandleStick, CashBreakoutTrade # <-- CRITICAL: Updated import for the new model name
# # )

# # # --- FIX: Unregister the default User admin before registering our custom one ---
# # admin.site.unregister(User)

# # # --- User Admin Setup (Unchanged) ---

# # class UserProfileInline(admin.StackedInline):
# #     model = UserProfile
# #     can_delete = False
# #     verbose_name_plural = 'User Profile'
# #     fk_name = 'user'

# # @admin.register(User)
# # class UserAdmin(BaseUserAdmin):
# #     inlines = (UserProfileInline,)
# #     list_display = ('username', 'email', 'first_name', 'last_name', 'is_staff', 'is_active', 'phone_number')
    
# #     def phone_number(self, obj):
# #         try:
# #             return obj.profile.phone_number
# #         except Exception:
# #             return ''
# #     phone_number.short_description = 'Phone Number'

# #     fieldsets = (
# #         (None, {'fields': ('username', 'password')}),
# #         ('Personal info', {'fields': ('first_name', 'last_name', 'email')}),
# #         ('Permissions', {
# #             'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions'),
# #         }),
# #         ('Important dates', {'fields': ('last_login', 'date_joined')}),
# #     )

# # @admin.register(UserProfile)
# # class UserProfileAdmin(admin.ModelAdmin):
# #     list_display = ('user', 'phone_number')
# #     search_fields = ('user__username', 'phone_number')
# #     fieldsets = (
# #         (None, {'fields': ('user', 'phone_number')}),
# #     )


# # @admin.register(UserSummary)
# # class UserSummaryAdmin(admin.ModelAdmin):
# #     list_display = ('username', 'email', 'total_trades', 'total_pnl')
# #     search_fields = ('username', 'email')
# #     change_form_template = 'admin/trading/account/change_form.html'

# #     def has_add_permission(self, request):
# #         return False
    
# #     def has_delete_permission(self, request, obj=None):
# #         return False

# #     def get_queryset(self, request):
# #         queryset = super().get_queryset(request).annotate(
# #             total_pnl=Sum('accounts__algotrades__pnl'),
# #             total_trades=Count('accounts__algotrades')
# #         )
# #         return queryset

# #     def total_pnl(self, obj):
# #         return f"₹{obj.total_pnl:.2f}" if obj.total_pnl is not None else "₹0.00"
# #     total_pnl.short_description = "Total P&L"
# #     total_pnl.admin_order_field = 'total_pnl'

# #     def total_trades(self, obj):
# #         return obj.total_trades
# #     total_trades.short_description = "Total Trades"
# #     total_trades.admin_order_field = 'total_trades'
    
# #     def change_view(self, request, object_id, form_url='', extra_context=None):
# #         user = self.get_object(request, object_id)
# #         all_trades = AlgoTrade.objects.filter(account__user=user).order_by('-entry_time')
        
# #         extra_context = extra_context or {}
# #         extra_context['user_summary'] = user
# #         extra_context['all_trades'] = all_trades
# #         extra_context['total_pnl'] = all_trades.aggregate(total=Sum('pnl'))['total'] or 0
        
# #         return super().change_view(request, object_id, form_url, extra_context=extra_context)

# # # --- Inline for CashBreakoutTrade (renamed from SimulationCashTradeInline) ---
# # class CashBreakoutTradeInline(admin.TabularInline):
# #     model = CashBreakoutTrade # <-- CRITICAL: Use the new model name
# #     extra = 0
# #     readonly_fields = ('created_at', 'updated_at', 'entry_time', 'exit_time')
# #     fields = ('symbol', 'status', 'candle_ts', 'entry_level', 'stop_level', 'target_level', 'quantity', 'entry_price', 'entry_time', 'exit_price', 'exit_time', 'pnl')
# #     show_change_link = True
# #     ordering = ('-created_at',)

# # @admin.register(Account)
# # class AccountAdmin(admin.ModelAdmin):
# #     list_display = ('user', 'account_name', 'is_master', 'is_retest_active', 'is_btst_active', 'is_breakout_cash_active', 'algotrading_expiry','is_option_trading_active')
# #     list_filter = ('is_master', 'is_algotrading_active', 'is_option_trading_active', 'is_retest_active', 'is_btst_active', 'is_breakout_cash_active')
# #     search_fields = ('user__username', 'account_name')
# #     change_form_template = 'admin/trading/account/change_form.html'
# #     inlines = (CashBreakoutTradeInline,)  # <-- CRITICAL: Use the new inline name

# #     fieldsets = (
# #         (None, {
# #             'fields': ('user', 'account_name', 'is_master', 'api_key', 'api_secret', 'is_2fa_enabled')
# #         }),
# #         ('Subscription & Expiry', {
# #             'fields': ('dashboard_expiry', 'algotrading_expiry', 'chartink_algo_expiry', 'full_course_expiry', 'purchased_courses')
# #         }),
# #         ('Manual Trading Settings', {
# #             'fields': ('trade_capital', 'manual_option_lots', 'manual_option_strike_percentage', 'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage', 'cash_sl_percentage', 'telegram_option_target_percentage', 'telegram_option_sl_percentage')
# #         }),
# #         ('BTST Trading Engine Settings', {
# #             'fields': (
# #                 'is_btst_active', 'btst_capital', 'btst_timeframe', 'btst_rsi_min', 'btst_rsi_max',
# #                 'btst_bollinger_upper_cross', 'btst_bollinger_lower_cross', 'btst_ltp_cross_resistance',
# #                 'btst_adx_min', 'btst_adx_max', 'btst_consolidation_breakout'
# #             )
# #         }),
# #         ('Retest Breakout Engine Settings', {
# #             'fields': [
# #                 'is_retest_active', 'retest_capital',
# #                 'retest_max_total_trades', 'retest_max_buy_trades',
# #                 'retest_timeframe', 'retest_start_time', 'retest_end_time',
# #                 'retest_target_percentage', 'retest_sl_percentage', 'retest_tsl_percentage',
# #                 'retest_pnl_exit_enabled', 'retest_pnl_profit_target', 'retest_pnl_stop_loss',
# #                 'retest_use_sector_filter', 'retest_top_n_sectors',
# #                 'retest_gainer_change_threshold', 'retest_use_sharia_compliant_stocks',
# #             ]
# #         }),
# #         # --- NEW FIELDSET FOR BREAKOUT CASH ENGINE ---
# #         ('Breakout Cash Trading Engine Settings', {
# #             'fields': [
# #                 'is_breakout_cash_active', 'breakout_per_trade_sl_amount',
# #                 'breakout_volume_price_threshold', 'breakout_max_total_trades',
# #                 'breakout_top_n_sectors',
# #                 'breakout_start_time', 'breakout_entry_end_time', 'breakout_end_time',
# #             ]
# #         }),
# #         # --- END NEW FIELDSET ---
# #         ('Cash Algotrading Engine Settings', {
# #             'fields': [
# #                 'is_algotrading_active', 'algotrading_capital', 'enforce_full_order',
# #                 'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
# #                 'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
# #                 'use_sharia_compliant_stocks', 'use_sector_filter', 'top_n_sectors',
# #                 'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
# #                 'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage',
# #                 'index_trailing_stoploss_long_percentage', 'index_trailing_stoploss_short_percentage',
# #                 'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
# #             ]
# #         }),
# #         ('Options Trading Engine Settings', {
# #             'fields': [
# #                 'is_option_trading_active', 'option_wallet', 'option_lots', 'option_strike_percentage',
# #                 'option_max_total_trades', 'option_max_call_trades', 'option_max_put_trades',
# #                 'option_max_lot_size_limit', 'option_target_percentage', 'option_sl_percentage',
# #                 'option_trailing_sl_percentage', 'option_pnl_exit_enabled', 'option_pnl_profit_target',
# #                 'option_pnl_stop_loss', 'option_trading_start_time', 'option_call_start_time',
# #                 'option_put_start_time', 'option_trading_end_time', 'option_use_sector_filter',
# #                 'option_top_n_sectors', 'option_gainer_change_threshold', 'option_loser_change_threshold',
# #             ]
# #         }),
# #         ('Security Settings', {
# #             'fields': ('secret_question', 'secret_answer_hash', 'secret_phrase')
# #         }),
# #     )

# #     def change_view(self, request, object_id, form_url='', extra_context=None):
# #         extra_context = extra_context or {}
# #         account = self.get_object(request, object_id)

# #         if request.user.is_superuser and account.user == request.user and account.is_master:
# #             if 'set_secret_phrase' in request.POST:
# #                 phrase_form = SecretPhraseForm(request.POST)
# #                 if phrase_form.is_valid():
# #                     phrase = phrase_form.cleaned_data['secret_phrase']
# #                     account.set_secret_phrase(phrase)
# #                     account.save()
# #                     messages.success(request, "Your secret recovery phrase has been set successfully.")
# #                     return redirect(request.path)
# #                 else:
# #                     messages.error(request, "Invalid secret phrase format.")
# #             else:
# #                 phrase_form = SecretPhraseForm()
            
# #             extra_context['phrase_form'] = phrase_form
# #             extra_context['has_secret_phrase'] = bool(account.secret_phrase)

# #         return super().change_view(request, object_id, form_url, extra_context)

# # # --- Admin registration for other models (including the new CashBreakoutTrade) ---
# # @admin.register(LicenseKey)
# # class LicenseKeyAdmin(admin.ModelAdmin):
# #     list_display = ('key', 'plan_type', 'is_used', 'used_by', 'created_at')
# #     list_filter = ('is_used', 'plan_type')
# #     search_fields = ('key', 'used_by__username')
# #     actions = ['generate_new_key']
    
# #     fieldsets = (
# #         (None, {'fields': ('plan_type', 'key')}),
# #         ('Feature Durations (in days)', {'fields': ('dashboard_duration', 'algotrading_duration', 'chartink_algo_duration')}),
# #         ('Status', {'fields': ('is_used', 'used_by')}),
# #     )

# #     def save_model(self, request, obj, form, change):
# #         if not obj.key:
# #             obj.key = uuid.uuid4().hex.upper()[:16]
# #         super().save_model(request, obj, form, change)

# #     def generate_new_key(self, request, queryset):
# #         for obj in queryset:
# #             obj.pk = None
# #             obj.key = uuid.uuid4().hex.upper()[:16]
# #             obj.is_used = False
# #             obj.used_by = None
# #             obj.save()
# #         self.message_user(request, "Successfully created new license keys from selected.")
# #     generate_new_key.short_description = "Generate new key(s) from selected"

# # @admin.register(Trade)
# # class TradeAdmin(admin.ModelAdmin):
# #     list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
# #     list_filter = ('status', 'trade_type')
# #     search_fields = ('symbol', 'account__account_name')

# # @admin.register(SimulationTrade)
# # class SimulationTradeAdmin(admin.ModelAdmin):
# #     list_display = ('user', 'symbol', 'status', 'entry_price', 'exit_price', 'pnl', 'exit_reason', 'entry_time')
# #     list_filter = ('status', 'exit_reason')
# #     search_fields = ('symbol', 'user__username')

# # @admin.register(AlgoTrade)
# # class AlgoTradeAdmin(admin.ModelAdmin):
# #     list_display = ('account', 'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time', 'exit_time')
# #     list_filter = ('status', 'transaction_type', 'account__user__username')
# #     search_fields = ('symbol', 'account__user__username')
    
# # @admin.register(UserBatch)
# # class UserBatchAdmin(admin.ModelAdmin):
# #     list_display = ('name', 'member_count', 'created_at')
# #     filter_horizontal = ('members',)
# #     search_fields = ('name',)

# #     def member_count(self, obj):
# #         return obj.members.count()
# #     member_count.short_description = "Number of Members" 

# # @admin.register(BTSTTrade)
# # class BTSTTradeAdmin(admin.ModelAdmin):
# #     list_display = ('account', 'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time')
# #     list_filter = ('status', 'transaction_type', 'batch')
# #     search_fields = ('symbol', 'account__user__username', 'batch__name')

# # # -------------------------
# # # CashBreakoutTrade admin (Renamed and Registered)
# # # -------------------------
# # @admin.register(CashBreakoutTrade)
# # class CashBreakoutTradeAdmin(admin.ModelAdmin):
# #     list_display = ('id', 'user', 'account', 'symbol', 'status', 'candle_ts', 'entry_level', 'target_level', 'quantity', 'entry_price', 'exit_price', 'pnl')
# #     list_filter = ('status', 'symbol', 'user')
# #     search_fields = ('symbol', 'user__username')
# #     readonly_fields = ('created_at', 'updated_at',)
# #     date_hierarchy = 'created_at'
# #     ordering = ('-created_at',)
# #     list_per_page = 50

# #     fieldsets = (
# #         (None, {
# #             'fields': ('user', 'account', 'symbol', 'status')
# #         }),
# #         ('Trigger Candle & PrevDay', {
# #             'fields': ('candle_ts', ('candle_open', 'candle_high', 'candle_low', 'candle_close'), 'candle_volume', 'prev_day_high')
# #         }),
# #         ('Computed Levels', {
# #             'fields': ('entry_level', 'stop_level', 'target_level', 'volume_price')
# #         }),
# #         ('Execution', {
# #             'fields': ('quantity', 'entry_price', 'entry_time', 'exit_price', 'exit_time', 'exit_reason', 'pnl')
# #         }),
# #         ('Audit', {
# #             'fields': ('created_at', 'updated_at')
# #         })
# #     )

# #     actions = ['mark_as_open', 'mark_as_closed', 'mark_as_expired', 'export_as_csv']

# #     def mark_as_open(self, request, queryset):
# #         updated = queryset.update(status='OPEN')
# #         self.message_user(request, f"{updated} trade(s) marked as OPEN.")
# #     mark_as_open.short_description = "Mark selected trades as OPEN"

# #     def mark_as_closed(self, request, queryset):
# #         updated = queryset.update(status='CLOSED')
# #         self.message_user(request, f"{updated} trade(s) marked as CLOSED.")
# #     mark_as_closed.short_description = "Mark selected trades as CLOSED"

# #     def mark_as_expired(self, request, queryset):
# #         updated = queryset.update(status='EXPIRED')
# #         self.message_user(request, f"{updated} trade(s) marked as EXPIRED.")
# #     mark_as_expired.short_description = "Mark selected trades as EXPIRED"

# #     def export_as_csv(self, request, queryset):
# #         """Export selected CashBreakoutTrade rows as CSV."""
# #         meta = self.model._meta
# #         field_names = [
# #             'id','user','account','symbol','status','candle_ts','candle_open','candle_high','candle_low','candle_close','candle_volume',
# #             'prev_day_high','entry_level','stop_level','target_level','volume_price',
# #             'quantity','entry_price','entry_time','exit_price','exit_time','exit_reason','pnl','created_at','updated_at'
# #         ]

# #         response = HttpResponse(content_type='text/csv')
# #         ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
# #         response['Content-Disposition'] = f'attachment; filename=cash_breakout_trades_{ts}.csv'
# #         writer = csv.writer(response)

# #         writer.writerow(field_names)
# #         for obj in queryset:
# #             row = []
# #             for field in field_names:
# #                 val = getattr(obj, field, '')
# #                 # Custom formatting for FKs and DateTime fields
# #                 if field == 'user' and val:
# #                     val = val.username
# #                 elif field == 'account' and val:
# #                     val = val.account_name
# #                 elif isinstance(val, datetime.datetime):
# #                     val = val.isoformat()
# #                 row.append(val)
# #             writer.writerow(row)

# #         return response
# #     export_as_csv.short_description = "Export selected Cash Breakout trades as CSV"


# # # Registering other models to make them accessible in the admin panel
# # admin.site.register(Course)
# # admin.site.register(ClassRecording)
# # admin.site.register(CustomAlgoInquiry)
# # admin.site.register(ChartinkStrategy)
# # admin.site.register(CandleStick)

# from django.contrib import admin
# from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
# from django.contrib.auth.models import User
# from django.db.models import Sum, Count
# from django.shortcuts import redirect
# from django.http import HttpResponse
# from django.contrib import messages

# import uuid
# import csv
# import datetime
# import pytz

# from .forms import SecretPhraseForm
# from .models import (
#     Account, Trade, LicenseKey, SimulationTrade, AlgoTrade, Course,
#     ClassRecording, CustomAlgoInquiry, ChartinkStrategy, UserSummary, UserProfile,
#     UserBatch, BTSTTrade, CandleStick, CashBreakoutTrade, CashBreakdownTrade # <--- ADDED CashBreakdownTrade
# )

# # --- FIX: Unregister the default User admin before registering our custom one ---
# admin.site.unregister(User)

# # --- User Admin Setup (Unchanged) ---

# class UserProfileInline(admin.StackedInline):
#     model = UserProfile
#     can_delete = False
#     verbose_name_plural = 'User Profile'
#     fk_name = 'user'

# @admin.register(User)
# class UserAdmin(BaseUserAdmin):
#     inlines = (UserProfileInline,)
#     list_display = ('username', 'email', 'first_name', 'last_name', 'is_staff', 'is_active', 'phone_number')
    
#     def phone_number(self, obj):
#         try:
#             return obj.profile.phone_number
#         except Exception:
#             return ''
#     phone_number.short_description = 'Phone Number'

#     fieldsets = (
#         (None, {'fields': ('username', 'password')}),
#         ('Personal info', {'fields': ('first_name', 'last_name', 'email')}),
#         ('Permissions', {
#             'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions'),
#         }),
#         ('Important dates', {'fields': ('last_login', 'date_joined')}),
#     )

# @admin.register(UserProfile)
# class UserProfileAdmin(admin.ModelAdmin):
#     list_display = ('user', 'phone_number')
#     search_fields = ('user__username', 'phone_number')
#     fieldsets = (
#         (None, {'fields': ('user', 'phone_number')}),
#     )


# @admin.register(UserSummary)
# class UserSummaryAdmin(admin.ModelAdmin):
#     list_display = ('username', 'email', 'total_trades', 'total_pnl')
#     search_fields = ('username', 'email')
#     change_form_template = 'admin/trading/account/change_form.html'

#     def has_add_permission(self, request):
#         return False
    
#     def has_delete_permission(self, request, obj=None):
#         return False

#     def get_queryset(self, request):
#         queryset = super().get_queryset(request).annotate(
#             total_pnl=Sum('accounts__algotrades__pnl'),
#             total_trades=Count('accounts__algotrades')
#         )
#         return queryset

#     def total_pnl(self, obj):
#         return f"₹{obj.total_pnl:.2f}" if obj.total_pnl is not None else "₹0.00"
#     total_pnl.short_description = "Total P&L"
#     total_pnl.admin_order_field = 'total_pnl'

#     def total_trades(self, obj):
#         return obj.total_trades
#     total_trades.short_description = "Total Trades"
#     total_trades.admin_order_field = 'total_trades'
    
#     def change_view(self, request, object_id, form_url='', extra_context=None):
#         user = self.get_object(request, object_id)
#         all_trades = AlgoTrade.objects.filter(account__user=user).order_by('-entry_time')
        
#         extra_context = extra_context or {}
#         extra_context['user_summary'] = user
#         extra_context['all_trades'] = all_trades
#         extra_context['total_pnl'] = all_trades.aggregate(total=Sum('pnl'))['total'] or 0
        
#         return super().change_view(request, object_id, form_url, extra_context=extra_context)

# # --- Inline for CashBreakoutTrade (Long Buy Trades) ---
# class CashBreakoutTradeInline(admin.TabularInline):
#     model = CashBreakoutTrade
#     extra = 0
#     readonly_fields = ('created_at', 'updated_at', 'entry_time', 'exit_time')
#     fields = ('symbol', 'status', 'candle_ts', 'entry_level', 'stop_level', 'target_level', 'quantity', 'entry_price', 'entry_time', 'exit_price', 'exit_time', 'pnl')
#     show_change_link = True
#     ordering = ('-created_at',)

# # --- NEW Inline for CashBreakdownTrade (Short Sell Trades) ---
# class CashBreakdownTradeInline(admin.TabularInline):
#     model = CashBreakdownTrade
#     extra = 0
#     verbose_name_plural = "Cash Breakdown Trades (Short Sell)"
#     readonly_fields = ('created_at', 'updated_at', 'entry_time', 'exit_time')
#     fields = ('symbol', 'status', 'candle_ts', 'entry_level', 'stop_level', 'target_level', 'quantity', 'entry_price', 'entry_time', 'exit_price', 'exit_time', 'pnl')
#     show_change_link = True
#     ordering = ('-created_at',)


# @admin.register(Account)
# class AccountAdmin(admin.ModelAdmin):
#     list_display = ('user', 'account_name', 'is_master', 'is_retest_active', 'is_btst_active', 'is_breakout_cash_active', 'is_breakdown_cash_active', 'algotrading_expiry','is_option_trading_active')
#     list_filter = ('is_master', 'is_algotrading_active', 'is_option_trading_active', 'is_retest_active', 'is_btst_active', 'is_breakout_cash_active', 'is_breakdown_cash_active')
#     search_fields = ('user__username', 'account_name')
#     change_form_template = 'admin/trading/account/change_form.html'
    
#     # --- UPDATED INLINES ---
#     inlines = (CashBreakoutTradeInline, CashBreakdownTradeInline) 

#     fieldsets = (
#         (None, {
#             'fields': ('user', 'account_name', 'is_master', 'api_key', 'api_secret', 'is_2fa_enabled')
#         }),
#         ('Subscription & Expiry', {
#             'fields': ('dashboard_expiry', 'algotrading_expiry', 'chartink_algo_expiry', 'full_course_expiry', 'purchased_courses')
#         }),
#         ('Manual Trading Settings', {
#             'fields': ('trade_capital', 'manual_option_lots', 'manual_option_strike_percentage', 'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage', 'cash_sl_percentage', 'telegram_option_target_percentage', 'telegram_option_sl_percentage')
#         }),
#         ('BTST Trading Engine Settings', {
#             'fields': (
#                 'is_btst_active', 'btst_capital', 'btst_timeframe', 'btst_rsi_min', 'btst_rsi_max',
#                 'btst_bollinger_upper_cross', 'btst_bollinger_lower_cross', 'btst_ltp_cross_resistance',
#                 'btst_adx_min', 'btst_adx_max', 'btst_consolidation_breakout'
#             )
#         }),
#         ('Retest Breakout Engine Settings', {
#             'fields': [
#                 'is_retest_active', 'retest_capital',
#                 'retest_max_total_trades', 'retest_max_buy_trades',
#                 'retest_timeframe', 'retest_start_time', 'retest_end_time',
#                 'retest_target_percentage', 'retest_sl_percentage', 'retest_tsl_percentage',
#                 'retest_pnl_exit_enabled', 'retest_pnl_profit_target', 'retest_pnl_stop_loss',
#                 'retest_use_sector_filter', 'retest_top_n_sectors',
#                 'retest_gainer_change_threshold', 'retest_use_sharia_compliant_stocks',
#             ]
#         }),
#         # --- BREAKOUT CASH FIELDSET (LONG BUY) ---
#         ('Breakout Cash Trading Engine Settings (Long Buy)', {
#             'fields': [
#                 'is_breakout_cash_active', 'breakout_per_trade_sl_amount',
#                 'breakout_volume_price_threshold', 'breakout_max_total_trades',
#                 'breakout_top_n_sectors',
#                 'breakout_start_time', 'breakout_entry_end_time', 'breakout_end_time',
#             ]
#         }),
#         # --- NEW BREAKDOWN CASH FIELDSET (SHORT SELL) ---
#         ('Breakdown Cash Trading Engine Settings (Short Sell)', {
#             'fields': [
#                 'is_breakdown_cash_active', 'breakdown_per_trade_sl_amount',
#                 'breakdown_volume_price_threshold', 'breakdown_max_total_trades',
#                 'breakdown_top_n_sectors',
#                 'breakdown_start_time', 'breakdown_entry_end_time', 'breakdown_end_time',
#             ]
#         }),
#         ('Cash Algotrading Engine Settings', {
#             'fields': [
#                 'is_algotrading_active', 'algotrading_capital', 'enforce_full_order',
#                 'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
#                 'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
#                 'use_sharia_compliant_stocks', 'use_sector_filter', 'top_n_sectors',
#                 'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
#                 'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage',
#                 'index_trailing_stoploss_long_percentage', 'index_trailing_stoploss_short_percentage',
#                 'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
#             ]
#         }),
#         ('Options Trading Engine Settings', {
#             'fields': [
#                 'is_option_trading_active', 'option_wallet', 'option_lots', 'option_strike_percentage',
#                 'option_max_total_trades', 'option_max_call_trades', 'option_max_put_trades',
#                 'option_max_lot_size_limit', 'option_target_percentage', 'option_sl_percentage',
#                 'option_trailing_sl_percentage', 'option_pnl_exit_enabled', 'option_pnl_profit_target',
#                 'option_pnl_stop_loss', 'option_trading_start_time', 'option_call_start_time',
#                 'option_put_start_time', 'option_trading_end_time', 'option_use_sector_filter',
#                 'option_top_n_sectors', 'option_gainer_change_threshold', 'option_loser_change_threshold',
#             ]
#         }),
#         ('Security Settings', {
#             'fields': ('secret_question', 'secret_answer_hash', 'secret_phrase')
#         }),
#     )

#     def change_view(self, request, object_id, form_url='', extra_context=None):
#         extra_context = extra_context or {}
#         account = self.get_object(request, object_id)

#         if request.user.is_superuser and account.user == request.user and account.is_master:
#             if 'set_secret_phrase' in request.POST:
#                 phrase_form = SecretPhraseForm(request.POST)
#                 if phrase_form.is_valid():
#                     phrase = phrase_form.cleaned_data['secret_phrase']
#                     account.set_secret_phrase(phrase)
#                     account.save()
#                     messages.success(request, "Your secret recovery phrase has been set successfully.")
#                     return redirect(request.path)
#                 else:
#                     messages.error(request, "Invalid secret phrase format.")
#             else:
#                 phrase_form = SecretPhraseForm()
            
#             extra_context['phrase_form'] = phrase_form
#             extra_context['has_secret_phrase'] = bool(account.secret_phrase)

#         return super().change_view(request, object_id, form_url, extra_context)

# # --- Admin registration for other models (including the new CashBreakoutTrade) ---
# @admin.register(LicenseKey)
# class LicenseKeyAdmin(admin.ModelAdmin):
#     list_display = ('key', 'plan_type', 'is_used', 'used_by', 'created_at')
#     list_filter = ('is_used', 'plan_type')
#     search_fields = ('key', 'used_by__username')
#     actions = ['generate_new_key']
    
#     fieldsets = (
#         (None, {'fields': ('plan_type', 'key')}),
#         ('Feature Durations (in days)', {'fields': ('dashboard_duration', 'algotrading_duration', 'chartink_algo_duration')}),
#         ('Status', {'fields': ('is_used', 'used_by')}),
#     )

#     def save_model(self, request, obj, form, change):
#         if not obj.key:
#             obj.key = uuid.uuid4().hex.upper()[:16]
#         super().save_model(request, obj, form, change)

#     def generate_new_key(self, request, queryset):
#         for obj in queryset:
#             obj.pk = None
#             obj.key = uuid.uuid4().hex.upper()[:16]
#             obj.is_used = False
#             obj.used_by = None
#             obj.save()
#         self.message_user(request, "Successfully created new license key(s) from selected.")
#     generate_new_key.short_description = "Generate new key(s) from selected"

# @admin.register(Trade)
# class TradeAdmin(admin.ModelAdmin):
#     list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
#     list_filter = ('status', 'trade_type')
#     search_fields = ('symbol', 'account__account_name')

# @admin.register(SimulationTrade)
# class SimulationTradeAdmin(admin.ModelAdmin):
#     list_display = ('user', 'symbol', 'status', 'entry_price', 'exit_price', 'pnl', 'exit_reason', 'entry_time')
#     list_filter = ('status', 'exit_reason')
#     search_fields = ('symbol', 'user__username')

# @admin.register(AlgoTrade)
# class AlgoTradeAdmin(admin.ModelAdmin):
#     list_display = ('account', 'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time', 'exit_time')
#     list_filter = ('status', 'transaction_type', 'account__user__username')
#     search_fields = ('symbol', 'account__user__username')
    
# @admin.register(UserBatch)
# class UserBatchAdmin(admin.ModelAdmin):
#     list_display = ('name', 'member_count', 'created_at')
#     filter_horizontal = ('members',)
#     search_fields = ('name',)

#     def member_count(self, obj):
#         return obj.members.count()
#     member_count.short_description = "Number of Members" 

# @admin.register(BTSTTrade)
# class BTSTTradeAdmin(admin.ModelAdmin):
#     list_display = ('account', 'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time')
#     list_filter = ('status', 'transaction_type', 'batch')
#     search_fields = ('symbol', 'account__user__username', 'batch__name')

# # -------------------------
# # CashBreakoutTrade admin (Long Buy)
# # -------------------------
# @admin.register(CashBreakoutTrade)
# class CashBreakoutTradeAdmin(admin.ModelAdmin):
#     list_display = ('id', 'user', 'account', 'symbol', 'status', 'candle_ts', 'entry_level', 'target_level', 'quantity', 'entry_price', 'exit_price', 'pnl')
#     list_filter = ('status', 'symbol', 'user')
#     search_fields = ('symbol', 'user__username')
#     readonly_fields = ('created_at', 'updated_at',)
#     date_hierarchy = 'created_at'
#     ordering = ('-created_at',)
#     list_per_page = 50

#     fieldsets = (
#         (None, {
#             'fields': ('user', 'account', 'symbol', 'status')
#         }),
#         ('Trigger Candle & PrevDay', {
#             'fields': ('candle_ts', ('candle_open', 'candle_high', 'candle_low', 'candle_close'), 'candle_volume', 'prev_day_high')
#         }),
#         ('Computed Levels', {
#             'fields': ('entry_level', 'stop_level', 'target_level', 'volume_price')
#         }),
#         ('Execution', {
#             'fields': ('quantity', 'entry_order_id', 'entry_price', 'entry_time', 'exit_order_id', 'exit_price', 'exit_time', 'exit_reason', 'pnl')
#         }),
#         ('Audit', {
#             'fields': ('created_at', 'updated_at')
#         })
#     )

#     actions = ['mark_as_open', 'mark_as_closed', 'mark_as_expired', 'export_as_csv']

#     def mark_as_open(self, request, queryset):
#         updated = queryset.update(status='OPEN')
#         self.message_user(request, f"{updated} trade(s) marked as OPEN.")
#     mark_as_open.short_description = "Mark selected trades as OPEN"

#     def mark_as_closed(self, request, queryset):
#         updated = queryset.update(status='CLOSED')
#         self.message_user(request, f"{updated} trade(s) marked as CLOSED.")
#     mark_as_closed.short_description = "Mark selected trades as CLOSED"

#     def mark_as_expired(self, request, queryset):
#         updated = queryset.update(status='EXPIRED')
#         self.message_user(request, f"{updated} trade(s) marked as EXPIRED.")
#     mark_as_expired.short_description = "Mark selected trades as EXPIRED"

#     def export_as_csv(self, request, queryset):
#         """Export selected CashBreakoutTrade rows as CSV."""
#         meta = self.model._meta
#         field_names = [
#             'id','user','account','symbol','status','candle_ts','candle_open','candle_high','candle_low','candle_close','candle_volume',
#             'prev_day_high','entry_level','stop_level','target_level','volume_price',
#             'quantity','entry_order_id','entry_price','entry_time','exit_order_id','exit_price','exit_time','exit_reason','pnl','created_at','updated_at'
#         ]

#         response = HttpResponse(content_type='text/csv')
#         ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
#         response['Content-Disposition'] = f'attachment; filename=cash_breakout_trades_{ts}.csv'
#         writer = csv.writer(response)

#         writer.writerow(field_names)
#         for obj in queryset:
#             row = []
#             for field in field_names:
#                 val = getattr(obj, field, '')
#                 # Custom formatting for FKs and DateTime fields
#                 if field == 'user' and val:
#                     val = val.username
#                 elif field == 'account' and val:
#                     val = val.account_name
#                 elif isinstance(val, datetime.datetime):
#                     val = val.isoformat()
#                 row.append(val)
#             writer.writerow(row)

#         return response
#     export_as_csv.short_description = "Export selected Cash Breakout trades as CSV"

# # -------------------------
# # NEW: CashBreakdownTrade admin (Short Sell)
# # -------------------------
# @admin.register(CashBreakdownTrade)
# class CashBreakdownTradeAdmin(admin.ModelAdmin):
#     list_display = ('id', 'user', 'account', 'symbol', 'status', 'candle_ts', 'entry_level', 'target_level', 'quantity', 'entry_price', 'exit_price', 'pnl')
#     list_filter = ('status', 'symbol', 'user')
#     search_fields = ('symbol', 'user__username')
#     readonly_fields = ('created_at', 'updated_at',)
#     date_hierarchy = 'created_at'
#     ordering = ('-created_at',)
#     list_per_page = 50

#     fieldsets = (
#         (None, {
#             'fields': ('user', 'account', 'symbol', 'status')
#         }),
#         ('Trigger Candle & PrevDay', {
#             # NOTE: Uses prev_day_low for breakdown trades
#             'fields': ('candle_ts', ('candle_open', 'candle_high', 'candle_low', 'candle_close'), 'candle_volume', 'prev_day_low') 
#         }),
#         ('Computed Levels', {
#             'fields': ('entry_level', 'stop_level', 'target_level', 'volume_price')
#         }),
#         ('Execution', {
#             'fields': ('quantity', 'entry_order_id', 'entry_price', 'entry_time', 'exit_order_id', 'exit_price', 'exit_time', 'exit_reason', 'pnl')
#         }),
#         ('Audit', {
#             'fields': ('created_at', 'updated_at')
#         })
#     )

#     actions = ['mark_as_open', 'mark_as_closed', 'mark_as_expired', 'export_as_csv']

#     def mark_as_open(self, request, queryset):
#         updated = queryset.update(status='OPEN')
#         self.message_user(request, f"{updated} trade(s) marked as OPEN.")
#     mark_as_open.short_description = "Mark selected trades as OPEN"

#     def mark_as_closed(self, request, queryset):
#         updated = queryset.update(status='CLOSED')
#         self.message_user(request, f"{updated} trade(s) marked as CLOSED.")
#     mark_as_closed.short_description = "Mark selected trades as CLOSED"

#     def mark_as_expired(self, request, queryset):
#         updated = queryset.update(status='EXPIRED')
#         self.message_user(request, f"{updated} trade(s) marked as EXPIRED.")
#     mark_as_expired.short_description = "Mark selected trades as EXPIRED"

#     def export_as_csv(self, request, queryset):
#         """Export selected CashBreakdownTrade rows as CSV."""
#         meta = self.model._meta
#         field_names = [
#             'id','user','account','symbol','status','candle_ts','candle_open','candle_high','candle_low','candle_close','candle_volume',
#             'prev_day_low','entry_level','stop_level','target_level','volume_price', # prev_day_low used here
#             'quantity','entry_order_id','entry_price','entry_time','exit_order_id','exit_price','exit_time','exit_reason','pnl','created_at','updated_at'
#         ]

#         response = HttpResponse(content_type='text/csv')
#         ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
#         response['Content-Disposition'] = f'attachment; filename=cash_breakdown_trades_{ts}.csv'
#         writer = csv.writer(response)

#         writer.writerow(field_names)
#         for obj in queryset:
#             row = []
#             for field in field_names:
#                 val = getattr(obj, field, '')
#                 # Custom formatting for FKs and DateTime fields
#                 if field == 'user' and val:
#                     val = val.username
#                 elif field == 'account' and val:
#                     val = val.account_name
#                 elif isinstance(val, datetime.datetime):
#                     val = val.isoformat()
#                 row.append(val)
#             writer.writerow(row)

#         return response
#     export_as_csv.short_description = "Export selected Cash Breakdown trades as CSV"


# # Registering other models to make them accessible in the admin panel
# admin.site.register(Course)
# admin.site.register(ClassRecording)
# admin.site.register(CustomAlgoInquiry)
# admin.site.register(ChartinkStrategy)
# admin.site.register(CandleStick)

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import User
from django.db.models import Sum, Count, F
from django.contrib import messages
from django.shortcuts import redirect
import uuid
from .forms import SecretPhraseForm
from .models import (
    Account, Trade, LicenseKey, SimulationTrade, AlgoTrade, Course,
    ClassRecording, CustomAlgoInquiry, ChartinkStrategy, UserSummary, UserProfile,
    UserBatch, BTSTTrade, CandleStick
)

# --- FIX: Unregister the default User admin before registering our custom one ---
admin.site.unregister(User)

# --- NEW: Inline for UserProfile ---
class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    verbose_name_plural = 'User Profile'
    fk_name = 'user'

# --- NEW: Custom User Admin to include the inline UserProfile form ---
@admin.register(User)
class UserAdmin(BaseUserAdmin):
    inlines = (UserProfileInline,)
    list_display = ('username', 'email', 'first_name', 'last_name', 'is_staff', 'is_active', 'phone_number')
    
    def phone_number(self, obj):
        return obj.profile.phone_number
    phone_number.short_description = 'Phone Number'

    # The rest of the UserAdmin configuration
    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        ('Personal info', {'fields': ('first_name', 'last_name', 'email')}),
        ('Permissions', {
            'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions'),
        }),
        ('Important dates', {'fields': ('last_login', 'date_joined')}),
    )

@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'phone_number')
    search_fields = ('user__username', 'phone_number')
    fieldsets = (
        (None, {'fields': ('user', 'phone_number')}),
    )


@admin.register(UserSummary)
class UserSummaryAdmin(admin.ModelAdmin):
    list_display = ('username', 'email', 'total_trades', 'total_pnl')
    search_fields = ('username', 'email')
    change_form_template = 'admin/trading/account/change_form.html'

    def has_add_permission(self, request):
        return False
    
    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        queryset = super().get_queryset(request).annotate(
            total_pnl=Sum('accounts__algotrades__pnl'),
            total_trades=Count('accounts__algotrades')
        )
        return queryset

    def total_pnl(self, obj):
        return f"₹{obj.total_pnl:.2f}" if obj.total_pnl is not None else "₹0.00"
    total_pnl.short_description = "Total P&L"
    total_pnl.admin_order_field = 'total_pnl'

    def total_trades(self, obj):
        return obj.total_trades
    total_trades.short_description = "Total Trades"
    total_trades.admin_order_field = 'total_trades'
    
    def change_view(self, request, object_id, form_url='', extra_context=None):
        user = self.get_object(request, object_id)
        all_trades = AlgoTrade.objects.filter(account__user=user).order_by('-entry_time')
        
        extra_context = extra_context or {}
        extra_context['user_summary'] = user
        extra_context['all_trades'] = all_trades
        extra_context['total_pnl'] = all_trades.aggregate(total=Sum('pnl'))['total'] or 0
        
        return super().change_view(request, object_id, form_url, extra_context=extra_context)

@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ('user', 'account_name', 'is_master', 'is_retest_active', 'is_btst_active', 'algotrading_expiry','is_option_trading_active')
    list_filter = ('is_master', 'is_algotrading_active', 'is_option_trading_active', 'is_retest_active', 'is_btst_active')
    search_fields = ('user__username', 'account_name')
    change_form_template = 'admin/trading/account/change_form.html'

    fieldsets = (
        (None, {
            'fields': ('user', 'account_name', 'is_master', 'api_key', 'api_secret', 'is_2fa_enabled')
        }),
        ('Subscription & Expiry', {
            'fields': ('dashboard_expiry', 'algotrading_expiry', 'chartink_algo_expiry', 'full_course_expiry', 'purchased_courses')
        }),
        ('Manual Trading Settings', {
            'fields': ('trade_capital', 'manual_option_lots', 'manual_option_strike_percentage', 'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage', 'cash_sl_percentage', 'telegram_option_target_percentage', 'telegram_option_sl_percentage')
        }),
        ('BTST Trading Engine Settings', {
            'fields': (
                'is_btst_active', 'btst_capital', 'btst_timeframe', 'btst_rsi_min', 'btst_rsi_max',
                'btst_bollinger_upper_cross', 'btst_bollinger_lower_cross', 'btst_ltp_cross_resistance',
                'btst_adx_min', 'btst_adx_max', 'btst_consolidation_breakout'
            )
        }),
        ('Retest Breakout Engine Settings', {
            'fields': [
                'is_retest_active', 'retest_capital',
                'retest_max_total_trades', 'retest_max_buy_trades',
                'retest_timeframe', 'retest_start_time', 'retest_end_time',
                'retest_target_percentage', 'retest_sl_percentage', 'retest_tsl_percentage',
                'retest_pnl_exit_enabled', 'retest_pnl_profit_target', 'retest_pnl_stop_loss',
                'retest_use_sector_filter', 'retest_top_n_sectors',
                'retest_gainer_change_threshold', 'retest_use_sharia_compliant_stocks',
            ]
        }),
        ('Cash Algotrading Engine Settings', {
            'fields': [
                'is_algotrading_active', 'algotrading_capital', 'enforce_full_order',
                'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
                'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
                'use_sharia_compliant_stocks', 'use_sector_filter', 'top_n_sectors',
                'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
                'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 'index_trailing_stoploss_percentage',
                'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
            ]
        }),
        ('Options Trading Engine Settings', {
            'fields': [
                'is_option_trading_active', 'option_wallet', 'option_lots', 'option_strike_percentage',
                'option_max_total_trades', 'option_max_call_trades', 'option_max_put_trades',
                'option_max_lot_size_limit', 'option_target_percentage', 'option_sl_percentage',
                'option_trailing_sl_percentage', 'option_pnl_exit_enabled', 'option_pnl_profit_target',
                'option_pnl_stop_loss', 'option_trading_start_time', 'option_call_start_time',
                'option_put_start_time', 'option_trading_end_time', 'option_use_sector_filter',
                'option_top_n_sectors', 'option_gainer_change_threshold', 'option_loser_change_threshold',
            ]
        }),
        ('Security Settings', {
            'fields': ('secret_question', 'secret_answer_hash', 'secret_phrase')
        }),
    )

    def change_view(self, request, object_id, form_url='', extra_context=None):
        extra_context = extra_context or {}
        account = self.get_object(request, object_id)

        if request.user.is_superuser and account.user == request.user and account.is_master:
            if 'set_secret_phrase' in request.POST:
                phrase_form = SecretPhraseForm(request.POST)
                if phrase_form.is_valid():
                    phrase = phrase_form.cleaned_data['secret_phrase']
                    account.set_secret_phrase(phrase)
                    account.save()
                    messages.success(request, "Your secret recovery phrase has been set successfully.")
                    return redirect(request.path)
            else:
                phrase_form = SecretPhraseForm()
            
            extra_context['phrase_form'] = phrase_form
            extra_context['has_secret_phrase'] = bool(account.secret_phrase)

        return super().change_view(request, object_id, form_url, extra_context)

# Admin registration for all other models
@admin.register(LicenseKey)
class LicenseKeyAdmin(admin.ModelAdmin):
    list_display = ('key', 'plan_type', 'is_used', 'used_by', 'created_at')
    list_filter = ('is_used', 'plan_type')
    search_fields = ('key', 'used_by__username')
    actions = ['generate_new_key']
    
    fieldsets = (
        (None, {'fields': ('plan_type', 'key')}),
        ('Feature Durations (in days)', {'fields': ('dashboard_duration', 'algotrading_duration', 'chartink_algo_duration')}),
        ('Status', {'fields': ('is_used', 'used_by')}),
    )

    def save_model(self, request, obj, form, change):
        if not obj.key:
            obj.key = uuid.uuid4().hex.upper()[:16]
        super().save_model(request, obj, form, change)

    def generate_new_key(self, request, queryset):
        for obj in queryset:
            obj.pk = None
            obj.key = uuid.uuid4().hex.upper()[:16]
            obj.is_used = False
            obj.used_by = None
            obj.save()
        self.message_user(request, "Successfully created new license keys from selected.")
    generate_new_key.short_description = "Generate new key(s) from selected"

@admin.register(Trade)
class TradeAdmin(admin.ModelAdmin):
    list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
    list_filter = ('status', 'trade_type')
    search_fields = ('symbol', 'account__account_name')

@admin.register(SimulationTrade)
class SimulationTradeAdmin(admin.ModelAdmin):
    list_display = ('user', 'symbol', 'status', 'entry_price', 'exit_price', 'pnl', 'exit_reason', 'entry_time')
    list_filter = ('status', 'exit_reason')
    search_fields = ('symbol', 'user__username')

@admin.register(AlgoTrade)
class AlgoTradeAdmin(admin.ModelAdmin):
    list_display = ('account', 'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time', 'exit_time')
    list_filter = ('status', 'transaction_type', 'account__user__username')
    search_fields = ('symbol', 'account__user__username')
    
# Admin registration for new BTST models
@admin.register(UserBatch)
class UserBatchAdmin(admin.ModelAdmin):
    list_display = ('name', 'member_count', 'created_at')
    filter_horizontal = ('members',)
    search_fields = ('name',)

    def member_count(self, obj):
        return obj.members.count()
    member_count.short_description = 'Member Count'

@admin.register(BTSTTrade)
class BTSTTradeAdmin(admin.ModelAdmin):
    list_display = ('account', 'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time')
    list_filter = ('status', 'transaction_type', 'batch')
    search_fields = ('symbol', 'account__user__username', 'batch__name')

# Registering other models to make them accessible in the admin panel
admin.site.register(Course)
admin.site.register(ClassRecording)
admin.site.register(CustomAlgoInquiry)
admin.site.register(ChartinkStrategy)