# from django import forms
# from .models import Account
# from django import forms
# from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, SetPasswordForm
# from django.contrib.auth.models import User
# from .models import Account
# from .models import CustomAlgoInquiry

# PLACEHOLDER_SECRET = '••••••••••••••••••••SECRET••••••••••••••••••••'
# SECRET_QUESTION_CHOICES = [
#     ('pet', 'What was the name of your first pet?'),
#     ('city', 'In what city were you born?'),
#     ('mother', "What is your mother's maiden name??"),
# ]

# class AccountForm(forms.ModelForm):
#     # Make the api_secret not required in the form itself
#     api_secret = forms.CharField(widget=forms.PasswordInput(render_value=True), required=False)
#     # This is a constant we will use as a placeholder
   
#     class Meta:
#         model = Account
#         fields = ['account_name', 'api_key', 'api_secret']
#         widgets = {
#             # All sensitive fields now use a password input to be hidden visually
#             'api_key': forms.PasswordInput(render_value=True),
#             'api_secret': forms.PasswordInput(render_value=True),
            
#         }
#     def __init__(self, *args, **kwargs):
#         super().__init__(*args, **kwargs)
#         # If we are editing an existing account, replace the real keys with a placeholder
#         if self.instance and self.instance.pk:
#             if self.instance.api_key:
#                 self.initial['api_key'] = PLACEHOLDER_SECRET
#             if self.instance.api_secret:
#                 self.initial['api_secret'] = PLACEHOLDER_SECRET
            

#     def clean(self):
#         """
#         This method is called when the form is submitted. It ensures that
#         if the user didn't change a key, the old one is kept.
#         """
#         cleaned_data = super().clean()
        
#         # List of all sensitive fields
#         sensitive_fields = [
#             'api_key', 'api_secret'
#         ]
        
#         for field_name in sensitive_fields:
#             # If the submitted value is the placeholder, it means the user did not
#             # want to change it. We tell the form to ignore this field by removing
#             # it from the cleaned data.
#             if cleaned_data.get(field_name) == PLACEHOLDER_SECRET:
#                 cleaned_data.pop(field_name, None)
        
#         return cleaned_data

# class TradingSettingsForm(forms.ModelForm):
#     class Meta:
#         model = Account
#         fields = [
#             'trade_capital', 'option_lots', 'option_strike_percentage',
#             'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage',
#             'cash_sl_percentage', 'option_target_percentage', 'option_sl_percentage'
#         ]

#         labels = {
#             'trade_capital': 'Per-Trade Capital for Cash (₹)',
#             'option_lots': 'Number of Lots for Options',
#             'option_strike_percentage': 'Option Strike Distance (%)',
#             'telegram_bot_token': 'Telegram Bot Token',
#             'telegram_chat_id': 'Telegram Chat ID',
#             'cash_target_percentage': 'Cash Target (%)',
#             'cash_sl_percentage': 'Cash Stop Loss (%)',
#             'option_target_percentage': 'Option Target (%)',
#             'option_sl_percentage': 'Option Stop Loss (%)',
#         }


# class CustomSignupForm(UserCreationForm):
#     """
#     A custom form for user signup that uses email as the username,
#     removes password restrictions, and includes a secret question.
#     """
#     secret_question = forms.ChoiceField(choices=Account.SECRET_QUESTION_CHOICES, required=True)
#     secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Answer")

#     class Meta(UserCreationForm.Meta):
#         model = User
#         fields = ("username",)
#         field_classes = {'username': forms.EmailField}

#     def __init__(self, *args, **kwargs):
#         super().__init__(*args, **kwargs)
#         self.fields['username'].label = "Email Address"
#         self.fields['username'].help_text = "This will be your username."
        
#         # FIX: Use self.field_order to set the display order correctly
#         self.field_order = [
#             'username',
#             'password',
#             'password2',
#             'secret_question',
#             'secret_answer'
#         ]

#     def save(self, commit=True):
#         user = super().save(commit=False)
#         user.email = self.cleaned_data["username"]
#         if commit:
#             user.save()
#         return user


# class CustomAuthenticationForm(AuthenticationForm):
#     """A custom form for user login that labels the username field as 'Email'."""

#     def __init__(self, *args, **kwargs):
#         super().__init__(*args, **kwargs)
#         self.fields['username'].label = "Email Address"


# class ForgotPasswordStep1Form(forms.Form):
#     """Form to get the user's username for the first step of password reset."""
#     username = forms.CharField(max_length=150, label="Username (Your Email Address)")


# class ForgotPasswordStep2Form(SetPasswordForm):
#     """
#     A custom SetPasswordForm that also validates the secret answer and OTP token.
#     """
#     secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Secret Answer")
#     otp_token = forms.CharField(required=True, label="6-Digit Authenticator Code")

#     def __init__(self, user, *args, **kwargs):
#         super().__init__(user, *args, **kwargs)
#         self.user = user
#         self.account = Account.objects.filter(user=user).first()

#     def clean_secret_answer(self):
#         answer = self.cleaned_data.get('secret_answer')
#         if not self.account or not self.account.check_secret_answer(answer):
#             raise forms.ValidationError("Your secret answer is incorrect.", code='invalid_answer')
#         return answer

#     def clean_otp_token(self):
#         token = self.cleaned_data.get('otp_token')
#         device = TOTPDevice.objects.filter(user=self.user, confirmed=True).first()
#         if not device or not device.verify_token(token):
#             raise forms.ValidationError("The 6-digit code is invalid.", code='invalid_token')
#         return token

# class SecretPhraseForm(forms.Form):
#     """A form for the superuser to set their 15-word secret recovery phrase."""
#     secret_phrase = forms.CharField(
#         widget=forms.Textarea(attrs={'rows': 3, 'cols': 40, 'class': 'vLargeTextField'}),
#         help_text="Enter your 15-word recovery phrase, separated by spaces. Store this phrase in a secure location.",
#         label="Secret Recovery Phrase"
#     )

#     def clean_secret_phrase(self):
#         """Validates that the phrase contains exactly 15 words."""
#         phrase = self.cleaned_data.get('secret_phrase', '').strip()
#         if len(phrase.split()) != 15:
#             raise forms.ValidationError("The secret phrase must contain exactly 15 words.")
#         return phrase

# class LicenseKeyForm(forms.Form):
#     license_key = forms.CharField(label="License Key", max_length=100)
# class AlgoTradingSettingsForm(forms.ModelForm):
#     use_sector_filter = forms.BooleanField(required=False, label="Enable Sector Filter")
#     use_index_exit = forms.BooleanField(required=False, label="Enable Index-based Exit")
#     pnl_exit_enabled = forms.BooleanField(required=False, label="Enable P&L Based Exit")
#     class Meta:
#         model = Account
#         fields = [
#             'algotrading_capital', 'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
#             'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
#             'use_sector_filter', 'top_n_sectors',
#             'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
#             'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 'index_trailing_stoploss_percentage',
#             'algotrading_target_percentage', 'algotrading_stoploss_percentage', 'algotrading_trailing_stoploss_percentage',
#             'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
#         ]
#         widgets = {
#             'trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'long_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#             'short_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
#         }
#         # You can add more labels here if needed
#         labels = {
#             'algotrading_capital': 'Capital per Trade (₹)',
#             'top_n_candidates': 'Top N Stocks to Scan',
#             'gainer_change_threshold': 'Gainer Max % Change',
#             'loser_change_threshold': 'Loser Min % Change',
#             'use_sector_filter': 'Enable Sector Filter',
#             'top_n_sectors': 'Top N Sectors to Scan',
#             'use_index_exit': 'Enable Index-based Exit',
#             'index_target_percentage': 'Index Target (%)',
#             'index_stoploss_percentage': 'Index Stop Loss (%)',
#             'index_trailing_stoploss_percentage': 'Index Trailing SL (%)',
#             'algotrading_target_percentage': 'Stock Target (%)',
#             'algotrading_stoploss_percentage': 'Stock Stop Loss (%)',
#             'algotrading_trailing_stoploss_percentage': 'Stock Trailing SL (%)',
#             # --- NEW: Add labels for the new fields ---
#             'pnl_profit_target_percentage': 'Daily Profit Target (%)',
#             'pnl_stoploss_percentage': 'Daily Stop Loss (%)',
#             'brokerage_points_per_trade': 'Brokerage per Trade (₹)',
#         }

# class CustomAlgoInquiryForm(forms.ModelForm):
#     """A form for capturing custom algo development inquiries."""
#     class Meta:
#         model = CustomAlgoInquiry
#         fields = ['email', 'strategy_requirements']
#         widgets = {
#             'strategy_requirements': forms.Textarea(attrs={
#                 'rows': 8,
#                 'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
#                 'placeholder': "Describe your entry conditions, exit rules, stop loss, target, and any indicators you use..."
#             }),
#             'email': forms.EmailInput(attrs={
#                 'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
#                 'placeholder': 'you@example.com'
#             })
#         }
#         labels = {
#             'strategy_requirements': 'Your Strategy Requirements',
#             'email': 'Your Email Address'
#         }
from django import forms
from .models import Account, CustomAlgoInquiry
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, SetPasswordForm
from django.contrib.auth.models import User
from django_otp.plugins.otp_totp.models import TOTPDevice

PLACEHOLDER_SECRET = '••••••••••••••••••••SECRET••••••••••••••••••••'

class AccountForm(forms.ModelForm):
    api_secret = forms.CharField(widget=forms.PasswordInput(render_value=True), required=False)
    
    class Meta:
        model = Account
        fields = ['account_name', 'api_key', 'api_secret']
        widgets = {
            'api_key': forms.PasswordInput(render_value=True),
            'api_secret': forms.PasswordInput(render_value=True),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            if self.instance.api_key:
                self.initial['api_key'] = PLACEHOLDER_SECRET
            if self.instance.api_secret:
                self.initial['api_secret'] = PLACEHOLDER_SECRET

    def clean(self):
        cleaned_data = super().clean()
        sensitive_fields = ['api_key', 'api_secret']
        for field_name in sensitive_fields:
            if cleaned_data.get(field_name) == PLACEHOLDER_SECRET:
                cleaned_data.pop(field_name, None)
        return cleaned_data

class TradingSettingsForm(forms.ModelForm):
    class Meta:
        model = Account
        fields = [
            'trade_capital', 'option_lots', 'option_strike_percentage',
            'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage',
            'cash_sl_percentage', 'option_target_percentage', 'option_sl_percentage'
        ]
        labels = {
            'trade_capital': 'Per-Trade Capital for Cash (₹)',
            'option_lots': 'Number of Lots for Options',
            'option_strike_percentage': 'Option Strike Distance (%)',
            'telegram_bot_token': 'Telegram Bot Token',
            'telegram_chat_id': 'Telegram Chat ID',
            'cash_target_percentage': 'Cash Target (%)',
            'cash_sl_percentage': 'Cash Stop Loss (%)',
            'option_target_percentage': 'Option Target (%)',
            'option_sl_percentage': 'Option Stop Loss (%)',
        }

class CustomSignupForm(UserCreationForm):
    secret_question = forms.ChoiceField(choices=Account.SECRET_QUESTION_CHOICES, required=True)
    secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Answer")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username",)
        field_classes = {'username': forms.EmailField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "Email Address"
        self.fields['username'].help_text = "This will be your username."
        self.field_order = [
            'username', 'password', 'password2',
            'secret_question', 'secret_answer'
        ]

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["username"]
        if commit:
            user.save()
        return user

class CustomAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "Email Address"

class ForgotPasswordStep1Form(forms.Form):
    username = forms.CharField(max_length=150, label="Username (Your Email Address)")

# --- NEW: Form for Step 2 (Secret Answer Verification) ---
class ForgotPasswordSecretAnswerForm(forms.Form):
    """A simple form to verify only the user's secret answer."""
    secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Secret Answer")

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.account = Account.objects.filter(user=user).first()

    def clean_secret_answer(self):
        answer = self.cleaned_data.get('secret_answer')
        if not self.account or not self.account.check_secret_answer(answer):
            raise forms.ValidationError("Your secret answer is incorrect.", code='invalid_answer')
        return answer

# --- NEW: Form for Step 3 (Final Password + OTP Confirmation) ---
class ForgotPasswordSetPasswordForm(SetPasswordForm):
    """
    A custom SetPasswordForm that also validates the OTP token for users
    who already have 2FA enabled.
    """
    otp_token = forms.CharField(required=True, label="6-Digit Authenticator Code")

    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        self.user = user

    def clean_otp_token(self):
        token = self.cleaned_data.get('otp_token')
        device = TOTPDevice.objects.filter(user=self.user, confirmed=True).first()
        if not device or not device.verify_token(token):
            raise forms.ValidationError("The 6-digit code is invalid.", code='invalid_token')
        return token

class SecretPhraseForm(forms.Form):
    secret_phrase = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3, 'cols': 40, 'class': 'vLargeTextField'}),
        help_text="Enter your 15-word recovery phrase, separated by spaces. Store this phrase in a secure location.",
        label="Secret Recovery Phrase"
    )

    def clean_secret_phrase(self):
        phrase = self.cleaned_data.get('secret_phrase', '').strip()
        if len(phrase.split()) != 15:
            raise forms.ValidationError("The secret phrase must contain exactly 15 words.")
        return phrase

class LicenseKeyForm(forms.Form):
    license_key = forms.CharField(label="License Key", max_length=100)

class AlgoTradingSettingsForm(forms.ModelForm):
    use_sector_filter = forms.BooleanField(required=False, label="Enable Sector Filter")
    use_index_exit = forms.BooleanField(required=False, label="Enable Index-based Exit")
    pnl_exit_enabled = forms.BooleanField(required=False, label="Enable P&L Based Exit")
    class Meta:
        model = Account
        fields = [
            'algotrading_capital', 'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
            'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
            'use_sector_filter', 'top_n_sectors',
            'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
            'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 'index_trailing_stoploss_percentage',
            'algotrading_target_percentage', 'algotrading_stoploss_percentage', 'algotrading_trailing_stoploss_percentage',
            'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
        ]
        widgets = {
            'trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'long_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'short_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
        }
        labels = {
            'algotrading_capital': 'Capital per Trade (₹)',
            'top_n_candidates': 'Top N Stocks to Scan',
            'gainer_change_threshold': 'Gainer Max % Change',
            'loser_change_threshold': 'Loser Min % Change',
            'top_n_sectors': 'Top N Sectors to Scan',
            'index_target_percentage': 'Index Target (%)',
            'index_stoploss_percentage': 'Index Stop Loss (%)',
            'index_trailing_stoploss_percentage': 'Index Trailing SL (%)',
            'algotrading_target_percentage': 'Stock Target (%)',
            'algotrading_stoploss_percentage': 'Stock Stop Loss (%)',
            'algotrading_trailing_stoploss_percentage': 'Stock Trailing SL (%)',
            'pnl_profit_target_percentage': 'Daily Profit Target (%)',
            'pnl_stoploss_percentage': 'Daily Stop Loss (%)',
            'brokerage_points_per_trade': 'Brokerage per Trade (₹)',
        }

class CustomAlgoInquiryForm(forms.ModelForm):
    class Meta:
        model = CustomAlgoInquiry
        fields = ['email', 'strategy_requirements']
        widgets = {
            'strategy_requirements': forms.Textarea(attrs={
                'rows': 8,
                'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
                'placeholder': "Describe your entry conditions, exit rules, stop loss, target, and any indicators you use..."
            }),
            'email': forms.EmailInput(attrs={
                'class': 'mt-1 block w-full rounded-md bg-gray-800 border-gray-600 text-white focus:border-blue-500 focus:ring-blue-500',
                'placeholder': 'you@example.com'
            })
        }
        labels = {
            'strategy_requirements': 'Your Strategy Requirements',
            'email': 'Your Email Address'
        }
