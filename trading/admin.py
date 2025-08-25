from django.contrib import admin
from .models import Account, Trade, LicenseKey, SimulationTrade, AlgoTrade, Course, ClassRecording
import uuid
from .forms import SecretPhraseForm
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse

@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ('title', 'price', 'is_demo_course')
    search_fields = ('title',)

@admin.register(ClassRecording)
class ClassRecordingAdmin(admin.ModelAdmin):
    list_display = ('title', 'course_title', 'created_at')
    list_filter = ('course',)
    search_fields = ('title', 'course__title')

    def course_title(self, obj):
        return obj.course.title
    course_title.short_description = 'Course'

@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    # --- FIX: Display new granular expiry dates for clarity ---
    list_display = ('user', 'account_name', 'is_master', 'dashboard_expiry', 'algotrading_expiry', 'chartink_algo_expiry', 'full_course_expiry')
    list_filter = ('is_master',)
    search_fields = ('user__username', 'account_name')
    change_form_template = 'admin/trading/account/change_form.html'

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

@admin.register(LicenseKey)
class LicenseKeyAdmin(admin.ModelAdmin):
    list_display = ('key', 'plan_type', 'course', 'is_used', 'used_by', 'created_at')
    list_filter = ('is_used', 'plan_type')
    search_fields = ('key', 'used_by__username')
    actions = ['generate_new_key']
    
    fieldsets = (
        (None, {'fields': ('plan_type', 'course', 'key')}),
        ('Feature Durations (in days)', {'fields': ('dashboard_duration', 'algotrading_duration', 'chartink_algo_duration')}),
        ('Status', {'fields': ('is_used', 'used_by')}),
    )

    def save_model(self, request, obj, form, change):
        if not obj.key:
            obj.key = uuid.uuid4().hex.upper()[:16]
        super().save_model(request, obj, form, change)

    def generate_new_key(self, request, queryset):
        for obj in queryset:
            obj.pk = None # This creates a new object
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
