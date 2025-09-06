# trading/migrations/0002_encrypt_existing_accounts.py

from django.db import migrations

def encrypt_existing_data(apps, schema_editor):
    """
    Finds all existing Account objects and re-saves them one by one.
    This forces the django-cryptography library to encrypt any fields
    that are wrapped with the encrypt() function.
    """
    Account = apps.get_model('trading', 'Account')
    for account in Account.objects.all():
        # Just saving the model will trigger the encryption on the correct fields
        account.save()

class Migration(migrations.Migration):

    dependencies = [
        # This MUST match the name of your previous migration file.
        # After a reset, this is almost always '0001_initial'.
        ('trading', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(encrypt_existing_data),
    ]