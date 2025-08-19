
from django.contrib import admin
from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade, Course, ClassRecording
import uuid
from .forms import SecretPhraseForm
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse
from django_otp.admin import OTPAdminSite

# --- NEW: Register the Course and ClassRecording models ---
class CustomOTPAdminSite(OTPAdminSite):
    
    def login(self, request, extra_context=None):
        """
        Intercepts the login process after username/password/OTP are verified.
        """
        # First, run the standard OTP login process
        response = super().login(request, extra_context)
        
        # If the user is now authenticated and verified, proceed to the third factor
        if request.user.is_authenticated and request.user.is_verified():
            request.session['admin_2fa_verified'] = True
            return redirect('admin_phrase_verify')
            
        return response

    def has_permission(self, request):
        """
        The final gatekeeper. Only allows access if all 3 factors are verified.
        """
        if request.user.is_authenticated and request.user.is_superuser:
            # Allow access to the phrase verification page itself
            if request.path == reverse('admin_phrase_verify'):
                return True
            
            # For all other admin pages, require the final 3FA flag
            if request.session.get('admin_3fa_verified'):
                return True
        
        return False
@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ('title', 'price', 'is_demo_course')
    search_fields = ('title',)

@admin.register(ClassRecording)
class ClassRecordingAdmin(admin.ModelAdmin):
    list_display = ('title', 'course_title', 'created_at')
    # Filter by the related Course model
    list_filter = ('course',)
    search_fields = ('title', 'course__title')

    def course_title(self, obj):
        # A helper method to display the course title in the list view
        return obj.course.title
    course_title.short_description = 'Course' # Sets the column header name

# --- Existing Admin Configurations ---

@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ('user', 'broker', 'dashboard_expiry', 'algotrading_expiry', 'chartink_algo_expiry')
    list_filter = ('broker',)
    search_fields = ('user__username',)
    # list_display = ('user', 'account_name', 'is_master', 'subscription_expiry', 'access_token')
    # list_filter = ('is_master',)
    # search_fields = ('user__username', 'account_name')
    # Use our custom template for the "Change" page
    change_form_template = 'admin/trading/account/change_form.html'

    # def change_view(self, request, object_id, form_url='', extra_context=None):
    #     """
    #     Overrides the default 'change' view to add the secret phrase form
    #     for the superuser's master account.
    #     """
    #     extra_context = extra_context or {}
    #     account = self.get_object(request, object_id)

    #     # Only show the form if the user is a superuser AND is editing their own master account
    #     if request.user.is_superuser and account.user == request.user and account.is_master:
    #         if 'set_secret_phrase' in request.POST:
    #             phrase_form = SecretPhraseForm(request.POST)
    #             if phrase_form.is_valid():
    #                 phrase = phrase_form.cleaned_data['secret_phrase']
    #                 account.set_secret_phrase(phrase)
    #                 account.save()
    #                 messages.success(request, "Your secret recovery phrase has been set successfully.")
    #                 return redirect(request.path) # Redirect to prevent form resubmission
    #         else:
    #             phrase_form = SecretPhraseForm()
            
    #         extra_context['phrase_form'] = phrase_form
    #         extra_context['has_secret_phrase'] = bool(account.secret_phrase)

    #     return super().change_view(request, object_id, form_url, extra_context)
    def change_view(self, request, object_id, form_url='', extra_context=None):
        extra_context = extra_context or {}
        account = self.get_object(request, object_id)

        # --- SIMPLIFIED: Logic now just checks if the user is a superuser ---
        if account.user.is_superuser:
            if 'set_secret_phrase' in request.POST:
                phrase_form = SecretPhraseForm(request.POST)
                if phrase_form.is_valid():
                    phrase = phrase_form.cleaned_data['secret_phrase']
                    account.set_secret_phrase(phrase)
                    account.save()
                    messages.success(request, "The secret recovery phrase has been set successfully.")
                    return redirect(request.path)
            else:
                phrase_form = SecretPhraseForm()
            
            extra_context['phrase_form'] = phrase_form
            extra_context['has_secret_phrase'] = bool(account.secret_phrase)

        return super().change_view(request, object_id, form_url, extra_context)


# @admin.register(Trade)
# class TradeAdmin(admin.ModelAdmin):
#     list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
#     list_filter = ('status', 'trade_type')
#     search_fields = ('symbol', 'account__account_name')

@admin.register(Trade)
class TradeAdmin(admin.ModelAdmin):
    list_display = ('account', 'symbol', 'trade_type', 'status', 'entry_price', 'exit_price', 'timestamp')
    list_filter = ('status', 'trade_type')
    # --- MODIFIED: Search by user's username instead of account_name ---
    search_fields = ('symbol', 'account__user__username')

@admin.register(LicenseKey)
class LicenseKeyAdmin(admin.ModelAdmin):
    list_display = ('key', 'plan_type', 'course', 'is_used', 'used_by', 'created_at')
    list_filter = ('is_used', 'plan_type')
    search_fields = ('key', 'used_by__username')
    
    # Organize the form for easy key creation
    fieldsets = (
        (None, {
            'fields': ('plan_type', 'course', 'key')
        }),
        ('Feature Durations (in days)', {
            'fields': ('dashboard_duration', 'algotrading_duration', 'chartink_algo_duration')
        }),
        ('Status', {
            'fields': ('is_used', 'used_by')
        }),
    )

    def save_model(self, request, obj, form, change):
        if not obj.key:
            import uuid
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
    search_fields = ('symbol','account__user__username')
