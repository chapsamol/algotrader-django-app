from django import forms
from .models import Account
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from .models import Account

class CustomUserCreationForm(UserCreationForm):
    email = forms.EmailField(required=True)
    class Meta(UserCreationForm.Meta):
        model = User
        fields = UserCreationForm.Meta.fields + ('email',)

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

class LicenseKeyForm(forms.Form):
    license_key = forms.CharField(label="License Key", max_length=100)
class AlgoTradingSettingsForm(forms.ModelForm):
    class Meta:
        model = Account
        fields = [
            'algotrading_capital',
            'algotrading_target_percentage',
            'algotrading_stoploss_percentage',
            'algotrading_trailing_stoploss_percentage',
        ]
        labels = {
            'algotrading_capital': 'Per-Trade Capital (₹)',
            'algotrading_target_percentage': 'Target (%)',
            'algotrading_stoploss_percentage': 'Stop Loss (%)',
            'algotrading_trailing_stoploss_percentage': 'Trailing Stop Loss (%)',
        }
# class QRCodeUploadForm(forms.Form):
#     qr_code_image = forms.ImageField(label="Upload UPI QR Code")
