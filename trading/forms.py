# from django import forms
# from .models import Account
# from django import forms
# from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, SetPasswordForm
# from django.contrib.auth.models import User
# from .models import Account
# SECRET_QUESTION_CHOICES = [
#     ('pet', 'What was the name of your first pet?'),
#     ('city', 'In what city were you born?'),
#     ('mother', "What is your mother's maiden name?"),
# ]

# class AccountForm(forms.ModelForm):
#     # Make the api_secret not required in the form itself
#     api_secret = forms.CharField(widget=forms.PasswordInput(render_value=True), required=False)
#     class Meta:
#         model = Account
#         fields = ['account_name', 'api_key', 'api_secret']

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
#     A custom SetPasswordForm that also validates the secret answer.
#     """
#     secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Secret Answer")

#     def __init__(self, user, *args, **kwargs):
#         super().__init__(user, *args, **kwargs)
#         self.user = user

#     def clean_secret_answer(self):
#         answer = self.cleaned_data.get('secret_answer')
#         try:
#             account = Account.objects.get(user=self.user)
#             if not account.check_secret_answer(answer):
#                 raise forms.ValidationError("Your secret answer is incorrect.", code='invalid_answer')
#         except Account.DoesNotExist:
#             raise forms.ValidationError("No account found for this user to verify the secret answer.",
#                                         code='no_account')
#         return answer


# class LicenseKeyForm(forms.Form):
#     license_key = forms.CharField(label="License Key", max_length=100)
# class AlgoTradingSettingsForm(forms.ModelForm):
#     class Meta:
#         model = Account
#         fields = [
#             'algotrading_capital', 'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
#             'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
#             'use_sector_filter', 'top_n_sectors',
#             'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
#             'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 'index_trailing_stoploss_percentage',
#             'algotrading_target_percentage', 'algotrading_stoploss_percentage', 'algotrading_trailing_stoploss_percentage',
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
#         }

from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm, SetPasswordForm
from django.contrib.auth.models import User
from django.contrib.auth import authenticate
from .models import Account

SECRET_QUESTION_CHOICES = [
    ('pet', 'What was the name of your first pet?'),
    ('city', 'In what city were you born?'),
    ('mother', "What is your mother's maiden name?"),
]

class AccountForm(forms.ModelForm):
    # Make the api_secret not required in the form itself
    api_secret = forms.CharField(widget=forms.PasswordInput(render_value=True), required=False)
    class Meta:
        model = Account
        fields = ['account_name', 'api_key', 'api_secret']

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
    """
    A custom form for user signup that uses email as the username,
    removes password restrictions, and includes a secret question.
    """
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
        
        # Set the display order correctly
        self.field_order = [
            'username',
            'password',
            'password2',
            'secret_question',
            'secret_answer'
        ]

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["username"]
        if commit:
            user.save()
        return user

class CustomAuthenticationForm(AuthenticationForm):
    """A custom form for user login that labels the username field as 'Email'."""
    def __init__(self, request=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request  # Store the request object
        self.fields['username'].label = "Email Address"

    def clean(self):
        username = self.cleaned_data.get('username')
        password = self.cleaned_data.get('password')

        if username is not None and password:
            self.user_cache = authenticate(
                request=self.request,  # Pass request to authenticate
                username=username,
                password=password,
            )
            if self.user_cache is None:
                raise self.get_invalid_login_error()
            else:
                self.confirm_login_allowed(self.user_cache)

        return self.cleaned_data

class ForgotPasswordStep1Form(forms.Form):
    """Form to get the user's username for the first step of password reset."""
    username = forms.CharField(max_length=150, label="Username (Your Email Address)")

class ForgotPasswordStep2Form(SetPasswordForm):
    """
    A custom SetPasswordForm that also validates the secret answer.
    """
    secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Secret Answer")

    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        self.user = user

    def clean_secret_answer(self):
        answer = self.cleaned_data.get('secret_answer')
        try:
            account = Account.objects.get(user=self.user)
            if not account.check_secret_answer(answer):
                raise forms.ValidationError("Your secret answer is incorrect.", code='invalid_answer')
        except Account.DoesNotExist:
            raise forms.ValidationError("No account found for this user to verify the secret answer.",
                                        code='no_account')
        return answer

class LicenseKeyForm(forms.Form):
    license_key = forms.CharField(label="License Key", max_length=100)

class AlgoTradingSettingsForm(forms.ModelForm):
    class Meta:
        model = Account
        fields = [
            'algotrading_capital', 'max_total_trades_per_day', 'max_buy_trades_per_day', 'max_sell_trades_per_day',
            'top_n_candidates', 'gainer_change_threshold', 'loser_change_threshold',
            'use_sector_filter', 'top_n_sectors',
            'trading_start_time', 'trading_end_time', 'long_entry_start_time', 'short_entry_start_time',
            'use_index_exit', 'index_target_percentage', 'index_stoploss_percentage', 'index_trailing_stoploss_percentage',
            'algotrading_target_percentage', 'algotrading_stoploss_percentage', 'algotrading_trailing_stoploss_percentage',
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
            'use_sector_filter': 'Enable Sector Filter',
            'top_n_sectors': 'Top N Sectors to Scan',
            'use_index_exit': 'Enable Index-based Exit',
            'index_target_percentage': 'Index Target (%)',
            'index_stoploss_percentage': 'Index Stop Loss (%)',
            'index_trailing_stoploss_percentage': 'Index Trailing SL (%)',
            'algotrading_target_percentage': 'Stock Target (%)',
            'algotrading_stoploss_percentage': 'Stock Stop Loss (%)',
            'algotrading_trailing_stoploss_percentage': 'Stock Trailing SL (%)',
        }