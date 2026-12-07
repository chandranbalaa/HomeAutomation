import os
from pathlib import Path
from dotenv import load_dotenv

HOME_BOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(HOME_BOT_DIR / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

QBIT_HOST = os.getenv("QBIT_HOST")
QBIT_PORT = int(os.getenv("QBIT_PORT"))
QBIT_USER = os.getenv("QBIT_USER")
QBIT_PASSWORD = os.getenv("QBIT_PASSWORD")
QBIT_SAVE_PATH = os.getenv("QBIT_SAVE_PATH")
QBIT_CATEGORY = os.getenv("QBIT_CATEGORY")

DB_PATH = os.getenv("DB_PATH")

FIRESTICK_IP = os.getenv("FIRESTICK_IP")
LOG_PATH = os.getenv("LOG_PATH")
