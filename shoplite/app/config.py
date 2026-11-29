"""Runtime configuration, read from environment variables."""
import os

DB_PATH = os.environ.get("DB_PATH", "data/shop.db")
LOG_PATH = os.environ.get("LOG_PATH", "logs/app.log")
FLAGS_PATH = os.environ.get("FLAGS_PATH", "config/flags.json")
POOL_SIZE = int(os.environ.get("POOL_SIZE", "8"))
POOL_TIMEOUT = float(os.environ.get("POOL_TIMEOUT", "2"))
PAYMENT_MAX_RETRIES = int(os.environ.get("PAYMENT_MAX_RETRIES", "3"))
# tests set this so unhandled errors surface with their real traceback
RAISE_ERRORS = os.environ.get("SHOPLITE_RAISE_ERRORS") == "1"
