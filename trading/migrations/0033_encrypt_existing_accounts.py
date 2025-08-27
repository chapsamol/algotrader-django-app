# trading/migrations/000X_encrypt_existing_accounts.py

from django.db import migrations

def encrypt_existing_data(apps, schema_editor):
    """
    Finds all existing Account objects and re-saves them.
    This forces the django-cryptography library to encrypt the
    api_key, api_secret, and other encrypted fields.
    """
    Account = apps.get_model('trading', 'Account')
    for account in Account.objects.all():
        # Just saving the model will trigger the encryption
        account.save()

class Migration(migrations.Migration):

    dependencies = [
        # Replace '000Y_previous_migration' with the name of your LAST migration file
        ('trading', '000Y_previous_migration'),
    ]

    operations = [
        migrations.RunPython(encrypt_existing_data),
    ]