import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

APP_NAME = os.getenv("APP_NAME", "ELBM PREDICT")
WINNER_UPCOMING_URL = os.getenv(
    "WINNER_UPCOMING_URL",
    "https://winner.bet/en/sportsbook/upcoming"
)
HEADLESS = os.getenv("HEADLESS", "true").lower() == "true"
PAGE_TIMEOUT_MS = int(os.getenv("PAGE_TIMEOUT_MS", "60000"))
NAVIGATION_WAIT_MS = int(os.getenv("NAVIGATION_WAIT_MS", "7000"))
SCRAPE_INTERVAL_MINUTES = int(os.getenv("SCRAPE_INTERVAL_MINUTES", "15"))
DATABASE_PATH = BASE_DIR / os.getenv("DATABASE_PATH", "data/elbm_predict.db")
EVENT_CARD_SELECTOR = os.getenv("EVENT_CARD_SELECTOR", "").strip()
SOCCER_BUTTON_SELECTOR = os.getenv("SOCCER_BUTTON_SELECTOR", "").strip()
