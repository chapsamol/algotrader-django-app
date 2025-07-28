from django.contrib import admin
from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade
import uuid
from .forms import SecretPhraseForm
from django.contrib import messages
from django.shortcuts import redirect
@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ('user', 'account_name', 'is_master', 'subscription_expiry', 'access_token')
    list_filter = ('is_master',)
    search_fields = ('user__username', 'account_name')
    # Use our custom template for the "Change" page
    change_form_template = 'admin/trading/account/change_form.html'

    def change_view(self, request, object_id, form_url='', extra_context=None):
        """
        Overrides the default 'change' view to add the secret phrase form
        for the superuser's master account.
        """
        extra_context = extra_context or {}
        account = self.get_object(request, object_id)

        # Only show the form if the user is a superuser AND is editing their own master account
        if request.user.is_superuser and account.user == request.user and account.is_master:
            if 'set_secret_phrase' in request.POST:
                phrase_form = SecretPhraseForm(request.POST)
                if phrase_form.is_valid():
                    phrase = phrase_form.cleaned_data['secret_phrase']
                    account.set_secret_phrase(phrase)
                    account.save()
                    messages.success(request, "Your secret recovery phrase has been set successfully.")
                    return redirect(request.path) # Redirect to prevent form resubmission
            else:
                phrase_form = SecretPhraseForm()
            
            extra_context['phrase_form'] = phrase_form
            extra_context['has_secret_phrase'] = bool(account.secret_phrase)

        return super().change_view(request, object_id, form_url, extra_context)


@admin.register(Trade)
class TradeAdmin(admin.ModelAdmin):
    list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
    list_filter = ('status', 'trade_type')
    search_fields = ('symbol', 'account__account_name')


@admin.register(LicenseKey)
class LicenseKeyAdmin(admin.ModelAdmin):
    list_display = ('key', 'duration_days', 'is_used', 'used_by', 'created_at')
    list_filter = ('is_used', 'duration_days')
    search_fields = ('key', 'used_by__username')

    def save_model(self, request, obj, form, change):
        if not obj.key:
            obj.key = uuid.uuid4().hex
        super().save_model(request, obj, form, change)


@admin.register(SimulationTrade)
class SimulationTradeAdmin(admin.ModelAdmin):
    list_display = ('user', 'symbol', 'status', 'entry_price', 'exit_price', 'pnl', 'exit_reason', 'entry_time')
    list_filter = ('status', 'exit_reason')
    search_fields = ('symbol', 'user__username')


@admin.register(AlgoTrade)
class AlgoTradeAdmin(admin.ModelAdmin):
    list_display = (
    'symbol', 'transaction_type', 'entry_price', 'exit_price', 'status', 'pnl', 'entry_time', 'exit_time')
    list_filter = ('status', 'transaction_type')
    search_fields = ('symbol',)