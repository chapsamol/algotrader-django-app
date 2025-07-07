from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading import websockets, simulation
from trading.models import Account
import time
import threading


class Command(BaseCommand):
    help = 'Starts the Kite Connect WebSocket and Simulation clients'

    def handle(self, *args, **options):
        self.stdout.write("Searching for superuser's master account to start services...")

        superuser = User.objects.filter(is_superuser=True).first()
        if not superuser:
            self.stdout.write(self.style.ERROR("No superuser found. Cannot start worker services."))
            return

        master_account = Account.objects.filter(user=superuser, is_master=True).first()

        if master_account and master_account.access_token:
            self.stdout.write(self.style.SUCCESS("Master account found. Starting services..."))

            # Start WebSocket in a separate thread
            ws_thread = threading.Thread(
                target=websockets.start_websocket_thread,
                args=(master_account.api_key, master_account.access_token),
                daemon=True
            )
            ws_thread.start()

            # Start Simulation in a separate thread
            sim_thread = threading.Thread(
                target=simulation.start_simulation,
                args=(superuser,),
                daemon=True
            )
            sim_thread.start()

            self.stdout.write(self.style.SUCCESS("WebSocket and Simulation services are running in the background."))

            # Keep the main worker process alive
            while True:
                time.sleep(60)
        else:
            self.stdout.write(self.style.WARNING(
                "Master account for superuser not found or is not connected. Worker will not start."))
