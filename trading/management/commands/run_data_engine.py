import logging
import threading
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading.models import Account
from trading.data_preparation_engine import CandleDataEngine
from trading.utils import get_kite

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Starts the CandleDataEngine in a separate process.'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Data Engine Service..."))
        
        try:
            superuser = User.objects.get(is_superuser=True)
            master_account = Account.objects.get(user=superuser, is_master=True)
        except (User.DoesNotExist, Account.DoesNotExist):
            self.stdout.write(self.style.ERROR("Superuser account not found. Cannot start service."))
            return
            
        kite = get_kite(master_account)
        if not kite:
            self.stdout.write(self.style.ERROR("Failed to initialize Kite connection. Cannot start service."))
            return
        
        engine = CandleDataEngine(kite)
        engine.run()
