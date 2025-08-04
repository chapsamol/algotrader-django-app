import logging
import threading
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User # <-- FIX: This import was missing
from trading.models import Account
from trading.utils import get_kite

# Import the main functions from your other worker files
from trading.management.commands.run_iv_scanner import iv_scanner_main

from trading.management.commands.run_backtester_worker import backtester_main
from trading import websockets, simulation
from trading.management.commands.update_backtests import backtester_updater_main
logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Starts all background services (WebSocket, IV Scanner, Backtester, etc.) in separate threads.'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS("Starting Consolidated Background Worker..."))

        # Find the superuser's master account to get the primary API credentials
        master_account = Account.objects.filter(is_master=True, user__is_superuser=True).first()
        if not master_account or not master_account.access_token:
            self.stdout.write(self.style.ERROR("Master account not connected. Cannot start services."))
            return
            
        kite = get_kite(master_account)
        if not kite:
            self.stdout.write(self.style.ERROR("Failed to initialize Kite connection."))
            return

        # Define the target function for each service
        services = {
            "WebSockets": lambda: websockets.start_websocket_thread(master_account),
            "IV_Scanner": lambda: iv_scanner_main(kite),
            "Backtester": lambda: backtester_main(kite),
            "Simulation": lambda: simulation.start_simulation(master_account.user),
            "Backtester_Updater": lambda: backtester_updater_main(kite),
        }

        # Create and start a thread for each service
        threads = []
        for name, target_func in services.items():
            thread = threading.Thread(target=target_func, daemon=True)
            threads.append(thread)
            thread.start()
            self.stdout.write(self.style.SUCCESS(f"Started {name} service thread."))

        self.stdout.write(self.style.SUCCESS("All background services are running."))
        
        # Keep the main worker process alive by waiting for threads to complete
        for thread in threads:
            thread.join()