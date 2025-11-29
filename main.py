import pandas as pd
from watchlist import build_active_watchlist
from watchlist import settings as S

if __name__ == "__main__":
    # Optional tweaks
    S.MIN_MARKET_CAP = None  # $1B
    S.MIN_RVOL = 0.0
    S.MIN_AVG_VOL_20D = 0#1_000
    # New: SMA break scan
    S.SMA_PERIODS = (50, 100, 200)  # choose any subset, e.g. (50,) or (50,200)
    S.SMA_DIRECTION = "either"      # "above" | "below" | "either"
    limit_symbols_to=1000
    S.BATCH_SIZE = 10   # try 25 or 50; 150 is too big for IEX free
    #HA run
    S.REQUIRE_HA_RUN = True
    S.HA_FLAT_N = 5
    S.HA_EPS = 0.0000 #1e-3 (≈ 0.001, very small tolerance) #tolerance wicks on HA candles
    S.REQUIRE_HA_BEFORE_PIERCE = True   # Require that the HA flat run (bottom for bull / top for bear) completes BEFORE a wick-pierce is allowed to qualify

    #Wick Pierce
    S.REQUIRE_SMA_PIERCE = True
    S.PIERCE_LOOKAHEAD = 78 #How long to keep looking after the cross (e.g. 12 bars).
    S.PIERCE_DELAY = 3  #Minimum number of bars to wait after the cross before looking for a pierce (e.g. skip the next 3 bars).
    S.PIERCE_EPS = 0.005 #= half of one cent #1e-4 #0.001--> ~0.1 cent tolerance#1e-3 #1e-2 #Small tolerance when checking wick proximity. (Wick darf 1 Cent vom SMA weg sein)
    S.PIERCE_TRAVEL_PCT = 0.004   # 0.4% #How far price must travel (in %) from the cross before a pierce counts (so you can filter out tiny wiggles).
    #Lock First Cross
    S.PIERCE_LOCK_FIRST_CROSS = False  # Only check wick retests for the first cross side per SMA that day
    #5 Minute Bars Volume
    S.MIN_5M_BAR_VOLUME = 0           # drop anything with <1k on any 5m bar
    S.ALLOW_LOW_VOL_FRACTION = 0.5       # 0.05 --> up to 5% of the 5-minute bars are allowed to be under the threshold
    # --- SMA “chop” filter on daily bars (exclude today) ---
    S.SMA_CHOP_LOOKBACK_DAYS = 20   # how many completed days to inspect
    S.MAX_SMA_CHOPS = 4   # e.g., 2 -> drop if >2 crosses on ANY requested SMA

    # IMPORTANT: ensure enough lookback to compute SMA200
    S.LOOKBACK_DAYS = 400

    #Seperation Bars
    S.PIERCE_MIN_SEPARATION_BARS = 2  # How many consecutive bars after the cross must be fully away from the SMA (no touch by wick or body) before a wick pierce is allowed.


    watch = build_active_watchlist(limit_symbols=limit_symbols_to, progress=True)
    if watch.empty:
        print("No matches — try lowering thresholds.")
    else:
        pd.set_option("display.width", 160)
        pd.set_option("display.max_colwidth", None)
        print(f"\n=== ACTIVE WATCHLIST (Top {S.RETURN_ROWS}) ===")
        print(watch)
        print("\nTickers:", ", ".join(watch["symbol"].tolist()))
