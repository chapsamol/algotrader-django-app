import time
import logging
import threading
from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from trading.models import Account
from trading.websockets import start_websocket_thread

logger = logging.getLogger(__name__)

class Command(BaseCommand):
    help = 'Manages the Master WebSocket service based on Superuser connection'

    def handle(self, *args, **options):
        logger.info("Starting Master WebSocket Service Manager...")
        
        websocket_started = False

        # Persistent monitor loop for the Master WebSocket
        # This worker now ONLY handles the WebSocket connection for the Superuser
        while True:
            try:
                # Identify Master Account (Superuser)
                master_user = User.objects.filter(is_superuser=True).first()
                if not master_user:
                    logger.error("No Superuser found in DB. Waiting 60s...")
                    time.sleep(60)
                    continue

                master_account = Account.objects.filter(
                    user=master_user, 
                    access_token__isnull=False
                ).first()

                # Start WebSocket only if Master is connected and not already running
                if master_account and not websocket_started:
                    logger.info(f"Master account {master_user.username} is connected. Starting WebSocket...")
                    start_websocket_thread(master_account)
                    websocket_started = True
                elif not master_account:
                    if websocket_started:
                        logger.warning("Master account token expired or missing. WebSocket might be stale.")
                        # Resetting allows the manager to restart the WS once a new token is found
                        websocket_started = False 
                    else:
                        logger.warning("Waiting for Superuser login to authorize Master WebSocket...")

                # Maintain the process loop to keep the Heroku worker alive
                time.sleep(30)
                
            except Exception as e:
                logger.error(f"Service Manager Loop Error: {e}")
                time.sleep(10)