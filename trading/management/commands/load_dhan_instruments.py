# trading/management/commands/load_dhan_instruments.py

import logging
import json
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading.models import Account
from trading.utils import get_redis_connection
from dhanhq import dhanhq

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Fetches the full list of tradable instruments from Dhan and caches it in Redis.'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Dhan instrument caching process..."))

        redis_client = get_redis_connection()
        if not redis_client:
            self.stdout.write(self.style.ERROR("Could not connect to Redis. Aborting."))
            return

        try:
            # Fetch the superuser's account to get API credentials
            superuser = User.objects.get(is_superuser=True)
            master_account = superuser.account
            
            if not master_account.dhan_client_id or not master_account.access_token:
                self.stdout.write(self.style.ERROR("Superuser Dhan credentials are not configured in the admin panel."))
                return

        except (User.DoesNotExist, Account.DoesNotExist):
            self.stdout.write(self.style.ERROR("A superuser with a configured Account is required to fetch instruments."))
            return

        try:
            # Initialize the Dhan client
            dhan = dhanhq(master_account.dhan_client_id, master_account.access_token)

            self.stdout.write("Fetching security list from Dhan API...")
            
            # Fetch the instrument list (this can take a few seconds)
            # The API returns a list of dictionaries
            instrument_list = dhan.fetch_security_list()

            if not instrument_list or instrument_list.get('status') != 'success':
                 self.stdout.write(self.style.ERROR("Failed to fetch a valid instrument list from Dhan."))
                 return

            # Serialize the list of instruments to a JSON string
            instruments_json = json.dumps(instrument_list['data'])

            # Save the JSON string to Redis with a 24-hour expiry
            redis_client.set('dhan_instruments', instruments_json, ex=86400) # 86400 seconds = 24 hours

            self.stdout.write(self.style.SUCCESS(f"Successfully cached {len(instrument_list['data'])} Dhan instruments in Redis."))

        except Exception as e:
            self.stdout.write(self.style.ERROR(f"An error occurred: {e}"))