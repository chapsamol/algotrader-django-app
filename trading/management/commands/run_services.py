from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading import websockets, simulation
from trading.models import Account
import time


class Command(BaseCommand):
    help = 'Starts the Kite Connect WebSocket and Simulation clients'

    def handle(self, *args, **options):
        self.stdout.write("Searching for superuser's master account to start services...")

        superuser = User.objects.filter(is_superuser=True).first()
        if not superuser:
            self.stdout.write("No superuser found. Cannot start worker services.")
            return

        master_account = Account.objects.filter(user=superuser, is_master=True).first()

        if master_account and master_account.access_token:
            self.stdout.write("Master account found. Starting WebSocket and Simulation...")
            websockets.start_websocket(master_account.api_key, master_account.access_token)
            simulation.start_simulation(superuser)

            # Keep the worker alive
            while True:
                time.sleep(60)
        else:
            self.stdout.write("Master account for superuser not found or is not connected. Worker will not start.")