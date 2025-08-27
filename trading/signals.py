# trading/signals.py

from django.db.models.signals import post_save
from django.dispatch import receiver
from django.contrib.auth.models import User
from .models import Account

@receiver(post_save, sender=User)
def create_user_account(sender, instance, created, **kwargs):
    """
    A signal to automatically create an Account whenever a new User is created.
    """
    if created:
        # Check if the user is a superuser and set the 'is_master' flag accordingly
        is_master_account = instance.is_superuser
        Account.objects.create(user=instance, account_name=f"{instance.username}-account", is_master=is_master_account)