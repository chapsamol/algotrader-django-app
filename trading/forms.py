from django import forms
from .models import Account
from django import forms
from django.contrib.auth.forms import AuthenticationForm, SetPasswordForm, UserCreationForm as DjangoUserCreationForm
from django.contrib.auth.models import User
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


class CustomSignupForm(DjangoUserCreationForm):
    """
    A custom form for user signup that uses email as the username,
    removes password restrictions, and includes a secret question.
    """
    email = forms.EmailField(required=True, label="Email Address", help_text="This will be your username.")
    secret_question = forms.ChoiceField(choices=SECRET_QUESTION_CHOICES, required=True)
    secret_answer = forms.CharField(widget=forms.TextInput, required=True, label="Your Secret Answer")

    class Meta(DjangoUserCreationForm.Meta):
        model = User
        fields = ("email",)  # We only need email from the user initially

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The default form has a 'username' field. We remove it and use 'email' instead.
        if 'username' in self.fields:
            del self.fields['username']

        # Reorder the fields for a more intuitive flow
        self.fields.keyOrder = [
            'email', 'password', 'password2',
            'secret_question', 'secret_answer'
        ]

    def save(self, commit=True):
        user = super().save(commit=False)
        # Set both the username and email to the entered email address
        user.username = self.cleaned_data["email"]
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user


class CustomAuthenticationForm(AuthenticationForm):
    """A custom form for user login that labels the username field as 'Email'."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "Email Address"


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
