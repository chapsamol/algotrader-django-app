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
        fields = ['trade_capital', 'option_lots', 'option_strike_percentage']
        labels = {
            'trade_capital': 'Per-Trade Capital for Cash (₹)',
            'option_lots': 'Number of Lots for Options',
            'option_strike_percentage': 'Option Strike Distance (%)'
        }

class LicenseKeyForm(forms.Form):
    license_key = forms.CharField(label="License Key", max_length=100)

class QRCodeUploadForm(forms.Form):
    qr_code_image = forms.ImageField(label="Upload UPI QR Code")