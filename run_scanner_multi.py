# run_scanner_multi.py

from datetime import datetime
import time
import pandas as pd

from watchlist.core import build_universe_snapshot
from watchlist.scanners import (
    momentum_breakout_scanner,
    run_spec,
)
from watchlist import settings as S
from notifier import notify


SCANNERS = {
    "momentum_breakout": momentum_breakout_scanner,

    # "spec_relative_weakness": lambda uni, progress=False: run_spec(
    #     [
    #         ("rrs_daily_side", {
    #             "len_d": 12,
    #             "min_rrs_strong": None,
    #             "max_rrs_weak": -2,
    #             "avg_window": 5,
    #             "min_rrs_strong_avg": None,
    #             "max_rrs_weak_avg": None,
    #             "len_5m": 12,
    #             "min_rrs_5m_strong": None,
    #             "max_rrs_5m_weak": None,
    #             "avg_window_5m": 10,
    #             "min_rrs_5m_strong_avg": None,
    #             "max_rrs_5m_weak_avg": None,
    #         }),
    #         ("ha_flat_run", {"require": True, "n": 5, "eps": 0.0, "force_side": ["bear"], "require_body_side": True}),
    #         ("prev_day_wick_pierce", {
    #              "side": "bear",   # bear -> body below yesterday's low, wick up into it
    #              "eps": 0,
    #              "require_ha_flat_before": True,
    #              "debug": True,
    #          }),
    #     ],
    #     uni,
    #     progress=False,
    #     apply_base_filters=False,
    # ),

    "spec_prev_day": lambda uni, progress=False: run_spec(
        [
            ("rrs_daily_side", {
                "len_d": 12,
                "min_rrs_strong": 1,
                "max_rrs_weak": None,
                "avg_window": 5,
                "min_rrs_strong_avg": None,
                "max_rrs_weak_avg": None,
                "len_5m": 12,
                "min_rrs_5m_strong": None,
                "max_rrs_5m_weak": None,
                "avg_window_5m": 10,
                "min_rrs_5m_strong_avg": None,
                "max_rrs_5m_weak_avg": None,
            }),
            ("ha_flat_run", {"require": True, "n": 5, "eps": 0.0, "force_side": ["bull"], "require_body_side": True}),
            ("prev_day_wick_pierce", {
                 "side": "bull",
                 "eps": 0,
                 "require_ha_flat_before": True,
                 "debug": True,
             }),
             ("avg_vol", {"days": 20, "exclude_today": True, "min_avg_vol": 1_000_000}),
             ("intraday_vol_floor", {"min_per_bar": 8000, "allow_fraction": 0.1}),
             ("vwap_consecutive", {
                "side": "below", "min_consecutive": 2, 
                "rth_only": True, 
                "inclusive": True, #ein Close exakt auf VWAP zählt als „auf der Seite“
                "filter_only_before_vwap_pierce": False,
            }),
        ],
        uni,
        progress=False,
        apply_base_filters=False,
    ),

    "spec_vwap_bounce_bullish": lambda uni, progress=False: run_spec(
        [
            ("ha_flat_run", {"require": True, "n": 4, "eps": 0.0, "force_side": ["bull"], "require_body_side": True}),
            ("wick_pierce_vwap", {"side": "bull", "rth_only": True, "eps": 1e-4, "require_ha_flat_before": True}),
            ("avg_vol", {"days": 20, "exclude_today": True, "min_avg_vol": 1_000_000}),
            ("intraday_vol_floor", {"min_per_bar": 8000, "allow_fraction": 0.1}), #allow_fraction 0.2 = bis zu 20 % der Bars dürfen unter min_per_bar liegen
            ("vwap_consecutive", {
                "side": "below", "min_consecutive": 2, 
                "rth_only": True, 
                "inclusive": True, #ein Close exakt auf VWAP zählt als „auf der Seite“
                "filter_only_before_vwap_pierce": True,
            }),
            # ("rrs_daily_side", {
            #     "len_d": 12,
            #     "min_rrs_strong": 1,
            #     "max_rrs_weak": None,
            #     "avg_window": 5,
            #     "min_rrs_strong_avg": None,
            #     "max_rrs_weak_avg": None,
            #     "len_5m": 12,
            #     "min_rrs_5m_strong": None,
            #     "max_rrs_5m_weak": None,
            #     "avg_window_5m": 10,
            #     "min_rrs_5m_strong_avg": None,
            #     "max_rrs_5m_weak_avg": None,
            # }),
            ("momentum_break", {"days": 20, "min_break_pct": 0.01, "side": "bull"}),
        ],
        uni,
        progress=False,
        apply_base_filters=False,
    ),


    "spec_sma_ha_pierce": lambda uni, progress=False: run_spec(
         [
            ("sma_chop", {"periods": (50, 100, 200), "max_chops": 4, "lookback_days": 20}),
            ("intraday_vol_floor", {"min_per_bar": 0, "allow_fraction": 0.5}),
            ("sma_cross", {"periods": (50, 100, 200), "direction": "either"}),
            ("ha_flat_run", {"require": True, "n": 5, "eps": 0.0}),
            ("wick_pierce", {"lookahead": 78, "delay": 3, "travel_pct": 0.004, "lock_first_cross": False, "require_ha_before_pierce": True, "require_same_side_ha": True, "min_separation_bars": 2}),
            ("avg_vol", {"days": 20, "exclude_today": True, "min_avg_vol": 1_000_000}),
            ("intraday_vol_floor", {"min_per_bar": 5000, "allow_fraction": 0.1})
         ],
         uni,
         progress=False
    ), 

    "spec_vwap_bounce_bearish": lambda uni, progress=False: run_spec(
        [
            ("ha_flat_run", {"require": True, "n": 4, "eps": 0.0, "force_side": ["bear"], "require_body_side": True}),
            ("wick_pierce_vwap", {"side": "bear", "rth_only": True, "eps": 1e-4, "require_ha_flat_before": True}),
            ("avg_vol", {"days": 20, "exclude_today": True, "min_avg_vol": 1_000_000}),
            ("intraday_vol_floor", {"min_per_bar": 8000, "allow_fraction": 0.1}), #allow_fraction 0.2 = bis zu 20 % der Bars dürfen unter min_per_bar liegen
            ("vwap_consecutive", {
                "side": "above", "min_consecutive": 2, 
                "rth_only": True, 
                "inclusive": True, #ein Close exakt auf VWAP zählt als „auf der Seite“
                "filter_only_before_vwap_pierce": True,
            }),
            ("rrs_daily_side", {
                "len_d": 12,
                "min_rrs_strong": None,
                "max_rrs_weak": -1,
                "avg_window": 5,
                "min_rrs_strong_avg": None,
                "max_rrs_weak_avg": None,
                "len_5m": 12,
                "min_rrs_5m_strong": None,
                "max_rrs_5m_weak": None,
                "avg_window_5m": 10,
                "min_rrs_5m_strong_avg": None,
                "max_rrs_5m_weak_avg": None,
            }),
            ("momentum_break", {"days": 20, "min_break_pct": 0.01, "side": "bear"}),
        ],
        uni,
        progress=False,
        apply_base_filters=False,
    ),

    # "spec_gap_test": lambda uni, progress=False: run_spec(
    #     [
    #         ("gap_5m", {
    #             "direction": "either",    # "up", "down", or "either"
    #             "min_gap_pct": 0.01,      # 2% gap threshold
    #             "min_count": 1,           # how many such gaps required
    #             "reject": False,           # uncomment to exclude symbols with such gaps
    #             # "max_count": 0,         # optional cap on allowed gaps
    #             # Optional: "min_gap_up_pct": ..., "min_gap_down_pct": ...
    #         }),
    #     ],
    #     uni,
    #     progress=False,
    #     apply_base_filters=False,
    # ),

}


def configure_settings():
    # same as before - your global knobs
    S.MIN_MARKET_CAP = None
    S.MIN_RVOL = 0.0
    S.MIN_AVG_VOL_20D = 0

    S.SMA_PERIODS = (50, 100, 200)
    S.SMA_DIRECTION = "either"
    S.BATCH_SIZE = 10
    S.SPARSE_5M_FRACTION = 0.25  # require at least this fraction of symbols to return 5m bars
    S.MIN_5M_EXPECTED_BATCH = 10   # or at least this many symbols

    S.REQUIRE_HA_RUN = True
    S.HA_FLAT_N = 5
    S.HA_EPS = 0.0
    S.REQUIRE_HA_BEFORE_PIERCE = True

    S.REQUIRE_SMA_PIERCE = True
    S.PIERCE_LOOKAHEAD = 78   # full day
    S.PIERCE_DELAY = 3
    S.PIERCE_EPS = 0.005
    S.PIERCE_TRAVEL_PCT = 0.004
    S.PIERCE_LOCK_FIRST_CROSS = False

    S.MIN_5M_BAR_VOLUME = 0
    S.ALLOW_LOW_VOL_FRACTION = 0.5

    S.SMA_CHOP_LOOKBACK_DAYS = 20
    S.MAX_SMA_CHOPS = 4
    S.LOOKBACK_DAYS = 400
    S.RETURN_ROWS = 30

    S.PIERCE_MIN_SEPARATION_BARS = 2

    # Daily Chart RW/RS
    S.RRS_LENGTH = 12
    S.MIN_RRS_STRONG = None      # keep if rrs >= this
    S.MAX_RRS_WEAK = None      # keep if rrs <= this
    #Average Relative Strength/Weakness
    S.RRS_AVG_WINDOW_DAYS = 30  # lookback for average RS/RW checks
    S.MIN_RRS_STRONG_AVG = None  # require avg RS >= this (set None to disable)
    S.MAX_RRS_WEAK_AVG = -3    # require avg RS <= this (set None to disable)
    # 5 Minute Chart RW/RS
    S.RRS_5M_LENGTH = 12
    S.MIN_RRS_5M_STRONG = None #kann None sein
    S.MAX_RRS_5M_WEAK = None


def send_notification(scanner_name: str, new_symbols: list[str]):
    if not new_symbols:
        return
    title = f"Scanner [{scanner_name}]: New Stocks Found"
    if len(new_symbols) <= 4:
        msg = ", ".join(new_symbols)
    else:
        msg = ", ".join(new_symbols[:4]) + f" ... (+{len(new_symbols) - 4} more)"
    notify(title, msg, timeout=10)


def main():
    configure_settings()
    pd.set_option("display.width", 160)
    pd.set_option("display.max_colwidth", None)

    scan_interval_sec = 5 * 60
    limit_symbols_to = 1000

    # track per-scanner seen symbols
    seen: dict[str, set[str]] = {name: set() for name in SCANNERS}

    print("Starting multi-scanner loop. Ctrl+C to stop.\n")

    try:
        while True:
            run_start = datetime.now()
            print("=" * 70)
            print(f"Run at {run_start:%Y-%m-%d %H:%M:%S}")

            # 1) build universe ONCE
            uni = build_universe_snapshot(limit_symbols=limit_symbols_to, progress=True)

            # 2) run each scanner on the same data
            for name, scanner in SCANNERS.items():
                print(f"\n--- Scanner: {name} ---")
                df = scanner(uni, progress=True)
                if df.empty:
                    print("  No matches.")
                    continue

                symbols_now = set(df["symbol"].tolist()) if "symbol" in df.columns else set()
                new_syms = sorted(symbols_now - seen[name])

                print(f"  Current: {', '.join(sorted(symbols_now))}")
                if new_syms:
                    print(f"  NEW: {', '.join(new_syms)}")
                    if name == "spec_vwap_bounce_bullish":
                        for sym in new_syms:
                            row = df[df["symbol"] == sym].iloc[0]
                            ha_start = row.get("ha_flat_start", None)
                            ha_end = row.get("ha_flat_end", None)
                            pierce_ts = row.get("vwap_pierce_ts", None)
                            pierce_lvl = row.get("vwap_pierce_level", None)
                            print(f"    {sym}: HA flat {ha_start} - {ha_end} | VWAP pierce @{pierce_ts} lvl={pierce_lvl}")
                    send_notification(name, new_syms)
                else:
                    print("  No new symbols.")

                seen[name] |= symbols_now

            run_end = datetime.now()
            print("=" * 70)
            print(f"Run finished at {run_end:%Y-%m-%d %H:%M:%S}")
            print(f"Sleeping {scan_interval_sec} seconds...\n")
            time.sleep(scan_interval_sec)

    except KeyboardInterrupt:
        print("\nScanner stopped by user.")


if __name__ == "__main__":
    main()
