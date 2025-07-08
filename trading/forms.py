from django import forms
from .models import Account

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

# class QRCodeUploadForm(forms.Form):
#     qr_code_image = forms.ImageField(label="Upload UPI QR Code")
