# config.py
import os
from dotenv import load_dotenv

load_dotenv()

ALPACA_KEY    = os.getenv("ALPACA_KEY", "")
ALPACA_SECRET = os.getenv("ALPACA_SECRET", "")
ALPACA_DATA   = os.getenv("ALPACA_BASE", "https://data.alpaca.markets/v2")
ALPACA_TRADE  = os.getenv("ALPACA_TRADE", "https://paper-api.alpaca.markets/v2")

HEADERS = {
    "APCA-API-KEY-ID": ALPACA_KEY,
    "APCA-API-SECRET-KEY": ALPACA_SECRET,
}
