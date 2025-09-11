# trading/forms.py
import re

from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, SetPasswordForm
from django.contrib.auth.password_validation import validate_password
from django_otp.plugins.otp_totp.models import TOTPDevice
from .models import Account, User, CustomAlgoInquiry
import bleach
from django.conf import settings # <-- Import Django settings
from .models import ChartinkStrategy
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
        # --- FIX: Renamed fields to use 'manual_' prefix ---
        fields = [
            'trade_capital', 'manual_option_lots', 'manual_option_strike_percentage',
            'telegram_bot_token', 'telegram_chat_id', 'cash_target_percentage',
            'cash_sl_percentage', 'telegram_option_target_percentage', 'telegram_option_sl_percentage'
        ]
        labels = {
            'trade_capital': 'Manual Cash Capital (₹)',
            'manual_option_lots': 'Manual Option Lots',
            'manual_option_strike_percentage': 'Manual Strike Distance (%)',
            'telegram_bot_token': 'Telegram Bot Token',
            'telegram_chat_id': 'Telegram Chat ID',
            'cash_target_percentage': 'Telegram Cash Target (%)',
            'cash_sl_percentage': 'Telegram Cash SL (%)',
            'telegram_option_target_percentage': 'Telegram Opt Target (%)',
            'telegram_option_sl_percentage': 'Telegram Opt SL (%)',
        }

# class CustomSignupForm(UserCreationForm):
#     phone_number = forms.CharField(
#         max_length=15, 
#         required=True,
#         help_text="Enter a valid 10-digit phone number.",
#         widget=forms.TextInput(attrs={'placeholder': 'e.g. 1234567890'})
#     )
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
#         self.field_order = [
#             'username', 'password', 'password2',
#             'secret_question', 'secret_answer'
#         ]

#     def save(self, commit=True):
#         user = super().save(commit=False)
#         user.email = self.cleaned_data["username"]
#         if commit:
#             user.save()
#         return user
class CustomSignupForm(UserCreationForm):
    phone_number = forms.CharField(
        max_length=15, 
        required=True,
        help_text="Enter a valid 10-digit phone number.",
        widget=forms.TextInput(attrs={'placeholder': 'e.g. 1234567890'})
    )
    secret_question = forms.ChoiceField(choices=Account.SECRET_QUESTION_CHOICES, required=True)
    secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Answer")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "phone_number")
        field_classes = {'username': forms.EmailField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "Email Address"
        self.fields['username'].help_text = "This will be your username."
        self.field_order = [
            'username', 'password', 'password2',
            'phone_number', # Added phone number field here
            'secret_question', 'secret_answer'
        ]
    
    def clean_phone_number(self):
        # A custom validator to ensure the phone number is in a valid format.
        phone_number = self.cleaned_data.get('phone_number')
        # This regex checks for a string of 10 to 15 digits.
        if not re.match(r'^\d{10,15}$', phone_number):
            raise ValidationError("Please enter a valid phone number with 10 to 15 digits.")
        return phone_number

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

# --- NEW: A custom, secure form for setting a new password ---
class CustomSetPasswordForm(forms.Form):
    """
    A custom form for setting a new password, independent of Django's token-based system.
    """
    new_password1 = forms.CharField(
        label="New password",
        widget=forms.PasswordInput,
        strip=False,
    )
    new_password2 = forms.CharField(
        label="New password confirmation",
        strip=False,
        widget=forms.PasswordInput,
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_new_password2(self):
        password_1 = self.cleaned_data.get("new_password1")
        password_2 = self.cleaned_data.get("new_password2")
        if password_1 and password_2 and password_1 != password_2:
            raise forms.ValidationError("The two password fields didn't match.", code="password_mismatch")
        return password_2

    def clean_new_password1(self):
        password = self.cleaned_data.get("new_password1")
        validate_password(password, self.user)
        return password

    def save(self):
        password = self.cleaned_data["new_password1"]
        self.user.set_password(password)
        self.user.save()
        return self.user

# --- MODIFIED: This form now inherits from our new custom form ---
class ForgotPasswordSetPasswordForm(CustomSetPasswordForm):
    """
    Extends the custom password form to also validate the OTP token.
    """
    otp_token = forms.CharField(required=True, label="6-Digit Authenticator Code")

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
    use_sharia_compliant_stocks = forms.BooleanField(required=False, label="Use Sharia-Compliant Stock Filter")
    class Meta:
        model = Account
        fields = [
            'is_algotrading_active', 
            'algotrading_capital',
            'enforce_full_order',
             'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
            'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
            'use_sharia_compliant_stocks',
            'use_sector_filter', 'top_n_sectors',
            'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
            'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 'index_trailing_stoploss_percentage',
            'algotrading_target_percentage', 'algotrading_stoploss_percentage', 'algotrading_trailing_stoploss_percentage',
            'pnl_exit_enabled', 'pnl_profit_target_percentage', 'pnl_stoploss_percentage', 'brokerage_points_per_trade',
        ]
        widgets = {
            'is_algotrading_active': forms.CheckboxInput(attrs={'class': 'engine-toggle'}), 
            'enforce_full_order': forms.CheckboxInput(attrs={'class': 'engine-toggle'}),
            'trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'long_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'short_entry_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
        }
        labels = {
            'algotrading_capital': 'Capital per Trade (₹)',
             'enforce_full_order': 'Enforce Full Order Execution',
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
class OptionsTradingSettingsForm(forms.ModelForm):
    """
    A form for users to configure their live options trading settings.
    """
    class Meta:
        model = Account
        fields = [
            'is_option_trading_active',
            'option_wallet',
            'option_lots',
            'option_strike_percentage',
            'option_max_total_trades',
            'option_max_call_trades',
            'option_max_lot_size_limit', # --- NEW FIELD ADDED HERE ---
            'option_max_put_trades',
            'option_target_percentage',
            'option_sl_percentage',
            'option_trailing_sl_percentage',
            # --- NEW: P&L and Time fields added ---
            'option_pnl_exit_enabled',
            'option_pnl_profit_target',
            'option_pnl_stop_loss',
            'option_trading_start_time',
            'option_call_start_time',
            'option_put_start_time',
            'option_trading_end_time',
             # --- NEW: Add the advanced filter fields ---
            'option_use_sector_filter',
            'option_top_n_sectors',
            'option_gainer_change_threshold',
            'option_loser_change_threshold',
        ]
        widgets = {
            'is_option_trading_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'option_pnl_exit_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'option_use_sector_filter': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'option_trading_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'option_call_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'option_put_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'option_trading_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
        }

# --- NEW: Retest Breakout Settings Form ---
class RetestBreakoutSettingsForm(forms.ModelForm):
    """A form to configure the retest breakout trading engine."""
    class Meta:
        model = Account
        fields = [
            'is_retest_active', 'retest_capital',
            'retest_max_total_trades', 'retest_max_buy_trades',
            'retest_timeframe', 'retest_start_time', 'retest_end_time',
            'retest_target_percentage', 'retest_sl_percentage', 'retest_tsl_percentage',
            'retest_pnl_exit_enabled', 'retest_pnl_profit_target', 'retest_pnl_stop_loss',
            'retest_use_sector_filter', 'retest_top_n_sectors',
            'retest_gainer_change_threshold', 'retest_use_sharia_compliant_stocks',
        ]
        widgets = {
            'is_retest_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'retest_pnl_exit_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'retest_use_sector_filter': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'retest_use_sharia_compliant_stocks': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'retest_start_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'retest_end_time': forms.TimeInput(attrs={'type': 'time', 'step': '1'}),
            'retest_timeframe': forms.NumberInput(attrs={'type': 'number', 'step': '1', 'min': '1'}),
        }
        labels = {
            'is_retest_active': 'Enable Retest Breakout Engine',
            'retest_capital': 'Capital per Trade (₹)',
            'retest_max_total_trades': 'Max Total Trades/Day',
            'retest_max_buy_trades': 'Max Buy Trades/Day',
            'retest_timeframe': 'Candle Timeframe (mins)',
            'retest_start_time': 'Trading Start Time',
            'retest_end_time': 'Trading End Time',
            'retest_target_percentage': 'Target (%)',
            'retest_sl_percentage': 'Stop Loss (%)',
            'retest_tsl_percentage': 'Trailing SL (%)',
            'retest_pnl_exit_enabled': 'Enable P&L Based Exit',
            'retest_pnl_profit_target': 'Daily Profit Target (%)',
            'retest_pnl_stop_loss': 'Daily Stop Loss (%)',
            'retest_use_sector_filter': 'Use Top Gainer Sector Filter',
            'retest_top_n_sectors': 'Top N Sectors to Scan',
            'retest_gainer_change_threshold': 'Max % Change for Entry',
            'retest_use_sharia_compliant_stocks': 'Use Sharia-Compliant Filter',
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
    def clean_strategy_requirements(self):
        """
        Strips any dangerous HTML tags from the user's input,
        ensuring only plain text is saved to the database.
        """
        data = self.cleaned_data['strategy_requirements']
        # bleach.clean() removes all HTML tags by default
        return bleach.clean(data)
class ChartinkStrategyForm(forms.ModelForm):
    """
    A form for creating and updating Chartink-based trading strategies.
    """
    # Multiple choice field for index symbols
    selected_indices = forms.MultipleChoiceField(
        choices=[(symbol, symbol) for symbol in settings.INDEX_SYMBOLS],
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Select Sectors to Compare"
    )

    class Meta:
        model = ChartinkStrategy
        fields = [
            'strategy_name', 'direction', 'start_time', 'end_time', 
            'alert_name', 'gainer_loser_filter', 'selected_indices',
            'trade_capital', 'total_trades_per_day', 'target_percentage', 
            'stoploss_percentage', 'trailing_stoploss_percentage', 
            'index_exit_enabled', 'time_based_exit_minutes', 'chartink_conditions'
        ]
        widgets = {
            'start_time': forms.TimeInput(attrs={'type': 'time'}),
            'end_time': forms.TimeInput(attrs={'type': 'time'}),
            'chartink_conditions': forms.Textarea(attrs={
                'placeholder': "e.g., [0] 15 minute close > [0] 15 minute sma(close, 20)",
                'rows': 6
            }),
        }
        labels = {
            'strategy_name': "Strategy Name",
            'direction': "Direction of Entry",
            'start_time': "Strategy Start Time",
            'end_time': "Strategy End Time",
            'alert_name': "Chartink Alert Name (Optional)",
            'gainer_loser_filter': "Top Gainer/Loser Sector Filter",
            'selected_indices': "Select Sectors to Compare",
            'trade_capital': "Per Trade Capital",
            'total_trades_per_day': "Total Trades per Day",
            'target_percentage': "Target (%)",
            'stoploss_percentage': "Stop Loss (%)",
            'trailing_stoploss_percentage': "Trailing Stop Loss (%)",
            'index_exit_enabled': "Index-Based Exit",
            'time_based_exit_minutes': "Time-Based Exit (Minutes)",
            'chartink_conditions': "Strategy Conditions (Paste from Chartink)",
        }


    def clean_chartink_conditions(self):
        """
        Strips any dangerous HTML tags from the user's input.
        """
        data = self.cleaned_data.get('chartink_conditions', '')
        # bleach.clean() removes all HTML tags by default, preventing XSS attacks.
        return bleach.clean(data)