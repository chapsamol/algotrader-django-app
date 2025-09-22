# # from django.contrib import admin
# # from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade,Course, ClassRecording, CustomAlgoInquiry, ChartinkStrategy, UserSummary,UserProfile,CandleStick
# # import uuid
# # from .forms import SecretPhraseForm
# # from django.contrib import messages
# # from django.shortcuts import redirect
# # from django.urls import reverse
# # from django.db.models import Sum, Count
# # # The Course and ClassRecording models are no longer needed in the admin
# # # as the subscription model has been simplified.
# # @admin.register(UserSummary)
# # class UserSummaryAdmin(admin.ModelAdmin):
# #     list_display = ('username', 'email', 'total_trades', 'total_pnl')
# #     search_fields = ('username', 'email')
# #     change_form_template = 'admin/trading/account/change_form.html'

# #     # Disable add and delete functionality for this proxy model
# #     def has_add_permission(self, request):
# #         return False
    
# #     def has_delete_permission(self, request, obj=None):
# #         return False

# #     def get_queryset(self, request):
# #         # Annotate the queryset with the calculated P&L and trade count
# #         queryset = super().get_queryset(request).annotate(
# #             total_pnl=Sum('accounts__algotrades__pnl'),
# #             total_trades=Count('accounts__algotrades')
# #         )
# #         return queryset

# #     def total_pnl(self, obj):
# #         # Format the P&L for display in the admin list
# #         return f"₹{obj.total_pnl:.2f}" if obj.total_pnl is not None else "₹0.00"
# #     total_pnl.short_description = "Total P&L"
# #     total_pnl.admin_order_field = 'total_pnl'

# #     def total_trades(self, obj):
# #         return obj.total_trades
# #     total_trades.short_description = "Total Trades"
# #     total_trades.admin_order_field = 'total_trades'
    
# #     def change_view(self, request, object_id, form_url='', extra_context=None):
# #         # This method prepares the data for the custom detail template
# #         user = self.get_object(request, object_id)
# #         all_trades = AlgoTrade.objects.filter(account__user=user).order_by('-entry_time')
        
# #         extra_context = extra_context or {}
# #         extra_context['user_summary'] = user
# #         extra_context['all_trades'] = all_trades
# #         extra_context['total_pnl'] = all_trades.aggregate(total=Sum('pnl'))['total'] or 0
        
# #         return super().change_view(request, object_id, form_url, extra_context=extra_context)

# # @admin.register(Account)
# # class AccountAdmin(admin.ModelAdmin):
# #     list_display = ('user', 'account_name', 'is_master', 'dashboard_expiry', 'algotrading_expiry', 'chartink_algo_expiry', 'full_course_expiry')
# #     list_filter = ('is_master',)
# #     search_fields = ('user__username', 'account_name')
# #     change_form_template = 'admin/trading/account/change_form.html'
    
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
# #             else:
# #                 phrase_form = SecretPhraseForm()
            
# #             extra_context['phrase_form'] = phrase_form
# #             extra_context['has_secret_phrase'] = bool(account.secret_phrase)

# #         return super().change_view(request, object_id, form_url, extra_context)

# # @admin.register(LicenseKey)
# # class LicenseKeyAdmin(admin.ModelAdmin):
# #     # Removed 'course' from list_display as it's no longer a primary feature
# #     list_display = ('key', 'plan_type', 'is_used', 'used_by', 'created_at')
# #     list_filter = ('is_used', 'plan_type')
# #     search_fields = ('key', 'used_by__username')
# #     actions = ['generate_new_key']
    
# #     fieldsets = (
# #         # Simplified the form by removing the direct course link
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
# # # Registering other models to make them accessible in the admin panel
# # admin.site.register(Course)
# # admin.site.register(ClassRecording)
# # admin.site.register(CustomAlgoInquiry)
# # admin.site.register(ChartinkStrategy)

# # @admin.register(UserProfile)
# # class UserProfileAdmin(admin.ModelAdmin):
# #     list_display = ('user', 'phone_number')
# #     search_fields = ('user__username', 'phone_number')

# from django.contrib import admin
# from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade, Course, ClassRecording, CustomAlgoInquiry, ChartinkStrategy, UserSummary, UserProfile, UserBatch, BTSTTrade, CandleStick
# import uuid
# from .forms import SecretPhraseForm, RetestBreakoutSettingsForm
# from django.contrib import messages
# from django.shortcuts import redirect
# from django.urls import reverse
# from django.db.models import Sum, Count
# from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
# from django.contrib.auth.models import User


# @admin.register(UserProfile)
# class UserProfileAdmin(admin.ModelAdmin):
#     list_display = ('user', 'phone_number',)
#     search_fields = ('user__username', 'phone_number',)
#     fieldsets = (
#         (None, {'fields': ('user', 'phone_number')}),
#     )

# @admin.register(UserSummary)
# class UserSummaryAdmin(admin.ModelAdmin):
#     list_display = ('username', 'email', 'total_trades', 'total_pnl')
#     search_fields = ('username', 'email')
#     change_form_template = 'admin/trading/account/change_form.html'

#     # Disable add and delete functionality for this proxy model
#     def has_add_permission(self, request):
#         return False
    
#     def has_delete_permission(self, request, obj=None):
#         return False

#     def get_queryset(self, request):
#         # Annotate the queryset with the calculated P&L and trade count
#         queryset = super().get_queryset(request).annotate(
#             total_pnl=Sum('accounts__algotrades__pnl'),
#             total_trades=Count('accounts__algotrades')
#         )
#         return queryset

#     def total_pnl(self, obj):
#         # Format the P&L for display in the admin list
#         return f"₹{obj.total_pnl:.2f}" if obj.total_pnl is not None else "₹0.00"
#     total_pnl.short_description = "Total P&L"
#     total_pnl.admin_order_field = 'total_pnl'

#     def total_trades(self, obj):
#         return obj.total_trades
#     total_trades.short_description = "Total Trades"
#     total_trades.admin_order_field = 'total_trades'
    
#     def change_view(self, request, object_id, form_url='', extra_context=None):
#         # This method prepares the data for the custom detail template
#         user = self.get_object(request, object_id)
#         all_trades = AlgoTrade.objects.filter(account__user=user).order_by('-entry_time')
        
#         extra_context = extra_context or {}
#         extra_context['user_summary'] = user
#         extra_context['all_trades'] = all_trades
#         extra_context['total_pnl'] = all_trades.aggregate(total=Sum('pnl'))['total'] or 0
        
#         return super().change_view(request, object_id, form_url, extra_context=extra_context)

# @admin.register(Account)
# class AccountAdmin(admin.ModelAdmin):
#     list_display = ('user', 'account_name', 'is_master', 'dashboard_expiry', 'algotrading_expiry', 'chartink_algo_expiry', 'full_course_expiry')
#     list_filter = ('is_master',)
#     search_fields = ('user__username', 'account_name')
#     change_form_template = 'admin/trading/account/change_form.html'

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
#         ('Cash Algotrading Engine Settings', {
#             'fields': [
#                 'is_algotrading_active', 'algotrading_capital', 'enforce_full_order',
#                 'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
#                 'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
#                 'use_sharia_compliant_stocks', 'use_sector_filter', 'top_n_sectors',
#                 'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
#                 'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 'index_trailing_stoploss_percentage',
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
#             else:
#                 phrase_form = SecretPhraseForm()
            
#             extra_context['phrase_form'] = phrase_form
#             extra_context['has_secret_phrase'] = bool(account.secret_phrase)

#         return super().change_view(request, object_id, form_url, extra_context)

# @admin.register(LicenseKey)
# class LicenseKeyAdmin(admin.ModelAdmin):
#     # Removed 'course' from list_display as it's no longer a primary feature
#     list_display = ('key', 'plan_type', 'is_used', 'used_by', 'created_at')
#     list_filter = ('is_used', 'plan_type')
#     search_fields = ('key', 'used_by__username')
#     actions = ['generate_new_key']
    
#     fieldsets = (
#         # Simplified the form by removing the direct course link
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
#         self.message_user(request, "Successfully created new license keys from selected.")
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
# # Registering other models to make them accessible in the admin panel
# admin.site.register(Course)
# admin.site.register(ClassRecording)
# admin.site.register(CustomAlgoInquiry)
# admin.site.register(ChartinkStrategy)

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
