- Python/Pandas Alpaca scanner framework with a spec-driven pipeline: mix and match criteria (VWAP wick pierces, relative strength/weakness, HA flat runs, SMA crosses, momentum breakouts) to assemble new scanners on the fly. Includes intraday/daily fetch fallbacks, early-close awareness via the calendar API, volume/liquidity filters, and built-in VWAP/session debug tools.

- Setup: Python-Version, pip install -r requirements.txt, .env mit Alpaca Keys/URLs

- Start: python run_scanner_multi.py

- Konfig: Hinweis auf watchlist/settings.py und Specs in run_scanner_multi.py