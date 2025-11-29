# watchlist/scanners.py

from typing import Protocol
import pandas as pd
from .core import UniverseSnapshot, SymbolContext
from .filters import has_liquidity, meets_rvol, meets_price, passes_intraday_vol_floor
from .metrics import (
    compute_avgvol20_and_rvol,
    detect_sma_crosses_today,
    heikin_ashi,
    has_flat_top_sequence,
    has_flat_bottom_sequence,
    detect_piercing_wick_after_cross,
    count_daily_sma_crosses, 
    compute_real_relative_strength,
    compute_prev_day_high_low,
    _wick_pierces_level,
    _restrict_to_rth,
    compute_vwap,
)
from . import settings as S
from .fetchers import fetch_market_hours_for
from .filters import has_liquidity, meets_rvol, meets_price, passes_intraday_vol_floor


def _rolling_rrs_average(df_sym: pd.DataFrame, df_bench: pd.DataFrame, length: int, window: int) -> float | None:
    """
    Compute the mean of the last `window` daily RRS values, each using the same
    length. Uses completed sessions only; returns None if not enough data.
    """
    if window is None or window <= 0:
        return None
    if len(df_sym) < length + window or len(df_bench) < length + window:
        return None
    start = len(df_sym) - window
    vals: list[float] = []
    for i in range(start, len(df_sym)):
        rrs_i = compute_real_relative_strength(df_sym.iloc[: i + 1], df_bench.iloc[: i + 1], length)
        if rrs_i is None:
            return None
        vals.append(float(rrs_i))
    return sum(vals) / len(vals) if vals else None


class Scanner(Protocol):
    name: str
    def __call__(self, uni: UniverseSnapshot, *, progress: bool = False) -> pd.DataFrame: ...


# --- Scanner 1: your current SMA + HA + pierce logic ------------------------

def sma_ha_pierce_scanner(uni: UniverseSnapshot, *, progress: bool = False) -> pd.DataFrame:
    sma_periods = tuple(getattr(S, "SMA_PERIODS", ()))
    sma_direction = getattr(S, "SMA_DIRECTION", "either").lower().strip()
    require_ha   = bool(getattr(S, "REQUIRE_HA_RUN", False))
    ha_n         = int(getattr(S, "HA_FLAT_N", 5))
    ha_eps       = float(getattr(S, "HA_EPS", 1e-6))
    min_sep_bars = int(getattr(S, "PIERCE_MIN_SEPARATION_BARS", 0))

    candidates = []

    for sym in uni.symbols:
        ctx: SymbolContext = uni.contexts[sym]
        df_daily = ctx.df_daily
        df5 = ctx.df_5m

        # --- same head as _evaluate_symbol -------------------------
        avg20, rvol = compute_avgvol20_and_rvol(df_daily)
        if not has_liquidity(avg20) or not meets_rvol(rvol):
            continue

        last_close = float(df_daily["close"].iloc[-1])
        if not meets_price(last_close):
            continue

        break_str = ""

        if sma_periods:
            # --- SMA chop filter (daily) ---
            max_chops = getattr(S, "MAX_SMA_CHOPS", None)
            lookback_chop = int(getattr(S, "SMA_CHOP_LOOKBACK_DAYS", 20))
            if max_chops is not None:
                chop_counts = count_daily_sma_crosses(
                    df_daily, sma_periods, lookback_days=lookback_chop
                )
                if any(v["total"] > int(max_chops) for v in chop_counts.values()):
                    if progress:
                        parts = [
                            f"{p}:{v['total']}(↑{v['up']}/↓{v['down']})"
                            for p, v in sorted(chop_counts.items())
                        ]
                        print(
                            f"Dropped {sym}: SMA chop in last {lookback_chop}d — "
                            + ", ".join(parts)
                            + f" > {int(max_chops)} on at least one period."
                        )
                    continue

            if df5 is None or df5.empty:
                continue

            # --- intraday 5m volume floor (same as _evaluate_symbol) ---
            min_bar_vol = int(getattr(S, "MIN_5M_BAR_VOLUME", 0))
            if min_bar_vol > 0:
                ok, details = passes_intraday_vol_floor(
                    df5,
                    min_per_bar=min_bar_vol,
                    allow_fraction=float(getattr(S, "ALLOW_LOW_VOL_FRACTION", 0.0)),
                    rth_only=True,
                    return_details=True,
                )
                if not ok:
                    if progress:
                        ts = details.get("first_low_ts")
                        vol = details.get("first_low_vol")
                        low_cnt = details.get("low_count")
                        total = details.get("total")
                        allow_frac = details.get("allow_fraction", 0.0)
                        got_frac = details.get("low_fraction", 0.0)
                        if ts is not None and ts.tzinfo:
                            ts_str = ts.tz_convert("America/New_York").strftime("%H:%M")
                        elif ts is not None:
                            ts_str = ts.strftime("%H:%M")
                        else:
                            ts_str = "unknown"
                        print(
                            f"Dropped {sym}: 5m vol floor fail — first low bar at {ts_str} "
                            f"vol={int(vol) if vol is not None else 'unknown'} (< {min_bar_vol}); "
                            f"{low_cnt}/{total} bars low ({got_frac:.1%} > allow {allow_frac:.1%})."
                        )
                    continue

            # --- SMA cross (same as before) ---
            crossed, tags, bull_hit, bear_hit = detect_sma_crosses_today(
                df_daily=df_daily,
                df5_today=df5,
                periods=sma_periods,
                direction=sma_direction,
            )
            if not crossed:
                continue

            ha_end_bull = None
            ha_end_bear = None

            # --- HA flat run (same semantics as _evaluate_symbol) ---
            if require_ha:
                ha = heikin_ashi(df5)
                ha_ok = False
                note_parts = []

                if bull_hit:
                    ok, t0, t1 = has_flat_bottom_sequence(ha, n=ha_n, eps=ha_eps)
                    if ok:
                        ha_ok = True
                        ha_end_bull = t1
                        note_parts.append(
                            f"HA {ha_n} flat-bottom {t0.strftime('%H:%M')}-{t1.strftime('%H:%M')}"
                        )

                if bear_hit:
                    ok, t0, t1 = has_flat_top_sequence(ha, n=ha_n, eps=ha_eps)
                    if ok:
                        ha_ok = True
                        ha_end_bear = t1
                        note_parts.append(
                            f"HA {ha_n} flat-top {t0.strftime('%H:%M')}-{t1.strftime('%H:%M')}"
                        )

                if not ha_ok:
                    continue

                break_str = ",".join(tags) + (" | " + " | ".join(note_parts) if note_parts else "")
            else:
                break_str = ",".join(tags)

            # --- Wick pierce (same params as _evaluate_symbol) ---
            require_pierce = bool(getattr(S, "REQUIRE_SMA_PIERCE", False))
            if require_pierce:
                min_by_side = None
                if bool(getattr(S, "REQUIRE_HA_BEFORE_PIERCE", False)) and require_ha:
                    min_by_side = {"bull": ha_end_bull, "bear": ha_end_bear}

                pierce_ok, pierce_tags = detect_piercing_wick_after_cross(
                    df_daily=df_daily,
                    df5_today=df5,
                    periods=sma_periods,
                    direction=sma_direction,
                    lookahead=int(getattr(S, "PIERCE_LOOKAHEAD", 12)),
                    eps=float(getattr(S, "PIERCE_EPS", 1e-4)),
                    delay=int(getattr(S, "PIERCE_DELAY", 0)),
                    travel_pct=float(getattr(S, "PIERCE_TRAVEL_PCT", 0.0)),
                    lock_first_cross=bool(getattr(S, "PIERCE_LOCK_FIRST_CROSS", True)),
                    min_pierce_ts_by_side=min_by_side,
                    require_same_side_ha=True,
                    min_separation_bars=min_sep_bars,
                )
                if not pierce_ok:
                    if progress:
                        print(
                            f"Dropped {sym}: no pierce within lookahead={S.PIERCE_LOOKAHEAD}, "
                            f"delay={S.PIERCE_DELAY}, travel_pct={S.PIERCE_TRAVEL_PCT:.3%}"
                            + (" (HA-before-pierce enforced)" if min_by_side is not None else "")
                        )
                    continue
                if pierce_tags:
                    break_str += " | pierce " + ",".join(pierce_tags)

        # build final row
        last_vol = int(df_daily["volume"].iloc[-1])
        candidates.append(
            (sym, avg20, last_close, last_vol, rvol, ctx.market_cap, break_str)
        )

    if not candidates:
        return pd.DataFrame()

    candidates.sort(key=lambda x: (x[4], x[1]), reverse=True)
    top = candidates[: S.RETURN_ROWS]

    return pd.DataFrame(
        top,
        columns=["symbol", "avg_vol_20d", "last_close", "last_vol", "rvol", "market_cap", "sma_breaks"],
    ).reset_index(drop=True)


def momentum_breakout_scanner(uni: UniverseSnapshot, *, progress: bool = False) -> pd.DataFrame:
    """
    Example second scanner:
      - No HA, no SMA
      - Looks for today's high breaking above the last N days' high by X%
    """
    N = 20
    min_break_pct = 0.01  # 1%

    rows = []

    for sym in uni.symbols:
        ctx = uni.contexts[sym]
        df = ctx.df_daily
        if len(df) < N + 1:
            continue

        hist = df.iloc[-(N+1):-1]  # last N days excluding today
        today = df.iloc[-1]

        prev_max_high = float(hist["high"].max())
        today_high = float(today["high"])

        if prev_max_high <= 0:
            continue

        break_pct = (today_high / prev_max_high) - 1.0
        if break_pct >= min_break_pct:
            rows.append((
                sym,
                prev_max_high,
                today_high,
                break_pct,
                ctx.market_cap,
            ))

    if not rows:
        return pd.DataFrame()

    rows.sort(key=lambda r: r[3], reverse=True)
    return pd.DataFrame(
        rows,
        columns=["symbol", "prev_max_high", "today_high", "break_pct", "market_cap"],
    )

def relative_strength_scanner(uni: UniverseSnapshot, *, progress: bool = False) -> pd.DataFrame:
    """
    Unified RS/RW scanner:
      - Computes daily RRS and intraday (5m) RRS.
      - If 5m thresholds are set (not None), a symbol must meet BOTH daily and 5m thresholds
        for the same side (strong or weak).
      - If 5m thresholds are disabled (set to None), only daily thresholds apply.
    """
    bench_d = getattr(uni, "benchmarks", {}).get("SPY")
    bench_5m = getattr(uni, "benchmarks_5m", {}).get("SPY")

    len_d = int(getattr(S, "RRS_LENGTH", 12))
    len_5m = int(getattr(S, "RRS_5M_LENGTH", 12))
    avg_window = int(getattr(S, "RRS_AVG_WINDOW_DAYS", 30))

    min_strong_d = getattr(S, "MIN_RRS_STRONG", getattr(S, "MIN_RRS", None))
    max_weak_d = getattr(S, "MAX_RRS_WEAK", None)
    min_strong_avg = getattr(S, "MIN_RRS_STRONG_AVG", None)
    max_weak_avg = getattr(S, "MAX_RRS_WEAK_AVG", None)
    min_strong_5m = getattr(S, "MIN_RRS_5M_STRONG", None)
    max_weak_5m = getattr(S, "MAX_RRS_5M_WEAK", None)
    use_5m = (min_strong_5m is not None) or (max_weak_5m is not None)

    if bench_d is None or bench_d.empty:
        if progress:
            print("Missing SPY daily data; skipping RRS scanner.")
        return pd.DataFrame()
    if use_5m and (bench_5m is None or bench_5m.empty):
        if progress:
            print("Missing SPY 5m data; disable 5m thresholds or ensure 5m fetch works.")
        return pd.DataFrame()

    rows = []

    for sym in uni.symbols:
        ctx = uni.contexts[sym]
        df_d = ctx.df_daily
        df_5m = getattr(ctx, "df_5m", None)
        if use_5m and (df_5m is None or df_5m.empty):
            continue

        rrs_d = compute_real_relative_strength(df_d, bench_d, len_d)
        avg_rrs_d = _rolling_rrs_average(df_d, bench_d, len_d, avg_window) if (min_strong_avg is not None or max_weak_avg is not None) else None
        rrs_5 = compute_real_relative_strength(df_5m, bench_5m, len_5m) if use_5m else None
        if rrs_d is None or (use_5m and rrs_5 is None):
            continue
        
        if progress:
            if use_5m:
                print(f"{sym}: rrs_d={rrs_d:.2f} rrs_5m={rrs_5:.2f}" + (f" rrs_avg{avg_window}d={avg_rrs_d:.2f}" if avg_rrs_d is not None else ""))
            else:
                print(f"{sym}: rrs_d={rrs_d:.2f}" + (f" rrs_avg{avg_window}d={avg_rrs_d:.2f}" if avg_rrs_d is not None else ""))

        last_close = df_d["close"].iloc[-1] if "close" in df_d else None

        # Only classify as strong/weak when the corresponding thresholds are configured.
        # This prevents "everything else" from being labeled weak when weak thresholds are disabled.
        is_strong = False
        strong_checks = [
            (min_strong_d, rrs_d, "min"),
            (min_strong_avg, avg_rrs_d, "min"),
            (min_strong_5m if use_5m else None, rrs_5, "min"),
        ]
        if any(th is not None for th, _, _ in strong_checks):
            is_strong = all(
                (th is None)
                or (val is not None and (val >= float(th) if mode == "min" else val <= float(th)))
                for th, val, mode in strong_checks
            )

        is_weak = False
        weak_checks = [
            (max_weak_d, rrs_d, "max"),
            (max_weak_avg, avg_rrs_d, "max"),
            (max_weak_5m if use_5m else None, rrs_5, "max"),
        ]
        if any(th is not None for th, _, _ in weak_checks):
            is_weak = all(
                (th is None)
                or (val is not None and (val <= float(th) if mode == "max" else val >= float(th)))
                for th, val, mode in weak_checks
            )

        if is_strong:
            rows.append((sym, "strong", rrs_d, rrs_5, avg_rrs_d, ctx.market_cap, last_close))
        elif is_weak:
            rows.append((sym, "weak", rrs_d, rrs_5, avg_rrs_d, ctx.market_cap, last_close))

    if not rows:
        return pd.DataFrame()

    strong_rows = [r for r in rows if r[1] == "strong"]
    weak_rows = [r for r in rows if r[1] == "weak"]
    strong_rows.sort(key=lambda x: x[2], reverse=True)  # highest daily RRS first
    weak_rows.sort(key=lambda x: x[2])                  # most negative daily RRS first

    return pd.DataFrame(
        strong_rows + weak_rows,
        columns=["symbol", "side", "rrs_daily", "rrs_5m", f"rrs_avg_{avg_window}d", "market_cap", "last_close"],
    )


# ----------------------------
# Composable criteria + spec runner (lightweight)
# ----------------------------

def _crit_rrs_strong(ctx: SymbolContext, env: dict, params: dict, state: dict):
    bench_d = env.get("bench_d")
    if bench_d is None or bench_d.empty:
        return False, "", {}
    df_d = ctx.df_daily
    length = int(params.get("len", getattr(S, "RRS_LENGTH", 12)))
    min_rrs = params.get("min_rrs", getattr(S, "MIN_RRS_STRONG", None))
    min_rrs_avg = params.get("min_rrs_avg", getattr(S, "MIN_RRS_STRONG_AVG", None))
    avg_window = params.get("avg_window", getattr(S, "RRS_AVG_WINDOW_DAYS", 30))

    rrs_d = compute_real_relative_strength(df_d, bench_d, length)
    if rrs_d is None:
        return False, "", {}
    avg_rrs = None
    if min_rrs_avg is not None:
        avg_rrs = _rolling_rrs_average(df_d, bench_d, length, avg_window)
        if avg_rrs is None:
            return False, "", {}

    if (min_rrs is not None and rrs_d < float(min_rrs)) or (
        min_rrs_avg is not None and avg_rrs < float(min_rrs_avg)
    ):
        return False, "", {}

    tag = f"rrs={rrs_d:.2f}" + (f"/avg{avg_window}={avg_rrs:.2f}" if avg_rrs is not None else "")
    state["rrs_daily"] = rrs_d
    if avg_rrs is not None:
        state[f"rrs_avg_{avg_window}d"] = avg_rrs
    return True, tag, {}

def _crit_rrs_side(ctx: SymbolContext, env: dict, params: dict, state: dict):
    """
    Mirror relative_strength_scanner: determine strong/weak side based on daily RRS,
    optional average window, and optional 5m thresholds. Uses defaults from settings
    unless overridden via params.
    """
    bench_d = env.get("bench_d")
    bench_5m = env.get("bench_5m")
    if bench_d is None or bench_d.empty:
        return False, "", {}

    len_d = int(params.get("len_d", getattr(S, "RRS_LENGTH", 12)))
    len_5m = int(params.get("len_5m", getattr(S, "RRS_5M_LENGTH", 12)))
    avg_window = params.get("avg_window", getattr(S, "RRS_AVG_WINDOW_DAYS", 30))
    avg_window_5m = params.get("avg_window_5m", None)

    min_strong_d = params.get("min_rrs_strong", getattr(S, "MIN_RRS_STRONG", getattr(S, "MIN_RRS", None)))
    max_weak_d = params.get("max_rrs_weak", getattr(S, "MAX_RRS_WEAK", None))
    min_strong_avg = params.get("min_rrs_strong_avg", getattr(S, "MIN_RRS_STRONG_AVG", None))
    max_weak_avg = params.get("max_rrs_weak_avg", getattr(S, "MAX_RRS_WEAK_AVG", None))
    min_strong_5m = params.get("min_rrs_5m_strong", getattr(S, "MIN_RRS_5M_STRONG", None))
    max_weak_5m = params.get("max_rrs_5m_weak", getattr(S, "MAX_RRS_5M_WEAK", None))
    min_strong_5m_avg = params.get("min_rrs_5m_strong_avg", None)
    max_weak_5m_avg = params.get("max_rrs_5m_weak_avg", None)

    use_5m = (min_strong_5m is not None) or (max_weak_5m is not None) or (min_strong_5m_avg is not None) or (max_weak_5m_avg is not None)
    if use_5m and (bench_5m is None or bench_5m.empty):
        return False, "", {}

    df_d = ctx.df_daily
    df_5m = getattr(ctx, "df_5m", None)
    if use_5m and (df_5m is None or df_5m.empty):
        return False, "", {}

    rrs_d = compute_real_relative_strength(df_d, bench_d, len_d)
    rrs_5 = compute_real_relative_strength(df_5m, bench_5m, len_5m) if use_5m else None
    if rrs_d is None or (use_5m and rrs_5 is None):
        return False, "", {}

    avg_rrs_d = None
    if min_strong_avg is not None or max_weak_avg is not None:
        avg_rrs_d = _rolling_rrs_average(df_d, bench_d, len_d, avg_window)
        if avg_rrs_d is None:
            return False, "", {}

    avg_rrs_5m = None
    if (min_strong_5m_avg is not None or max_weak_5m_avg is not None) and use_5m:
        avg_rrs_5m = _rolling_rrs_average(df_5m, bench_5m, len_5m, int(avg_window_5m or 0))
        if avg_rrs_5m is None:
            return False, "", {}

    if env.get("progress"):
        sym = env.get("sym", "")
        avg_part = f" avg{avg_window}d={avg_rrs_d:.2f}" if avg_rrs_d is not None else " avg=NA"
        rrs5_part = f" rrs_5m={rrs_5:.2f}" if rrs_5 is not None else ""
        avg5_part = f" avg5m={avg_rrs_5m:.2f}" if avg_rrs_5m is not None else ""
        print(f"{sym}: rrs_d={rrs_d:.2f}{avg_part}{rrs5_part}{avg5_part}")

    side = None
    if min_strong_d is not None or min_strong_avg is not None or min_strong_5m is not None or min_strong_5m_avg is not None:
        strong_ok = True
        if min_strong_d is not None and rrs_d < float(min_strong_d):
            strong_ok = False
        if use_5m and min_strong_5m is not None and rrs_5 < float(min_strong_5m):
            strong_ok = False
        if min_strong_avg is not None and (avg_rrs_d is None or avg_rrs_d < float(min_strong_avg)):
            strong_ok = False
        if use_5m and min_strong_5m_avg is not None and (avg_rrs_5m is None or avg_rrs_5m < float(min_strong_5m_avg)):
            strong_ok = False
        if strong_ok:
            side = "strong"

    if side is None and (max_weak_d is not None or max_weak_avg is not None or max_weak_5m is not None or max_weak_5m_avg is not None):
        weak_ok = True
        if max_weak_d is not None and rrs_d > float(max_weak_d):
            weak_ok = False
        if use_5m and max_weak_5m is not None and rrs_5 > float(max_weak_5m):
            weak_ok = False
        if max_weak_avg is not None and (avg_rrs_d is None or avg_rrs_d > float(max_weak_avg)):
            weak_ok = False
        if use_5m and max_weak_5m_avg is not None and (avg_rrs_5m is None or avg_rrs_5m > float(max_weak_5m_avg)):
            weak_ok = False
        if weak_ok:
            side = "weak"

    if side is None:
        return False, "", {}

    state["side"] = side
    state["rrs_daily"] = rrs_d
    if rrs_5 is not None:
        state["rrs_5m"] = rrs_5
    if avg_rrs_d is not None:
        state[f"rrs_avg_{avg_window}d"] = avg_rrs_d
    if avg_rrs_5m is not None:
        state["rrs_avg_5m"] = avg_rrs_5m
    tag = f"{side} rrs_d={rrs_d:.2f}" + (f" rrs_5m={rrs_5:.2f}" if rrs_5 is not None else "")
    if avg_rrs_d is not None:
        tag += f" rrs_avg{avg_window}d={avg_rrs_d:.2f}"
    return True, tag, {}

def _crit_sma_cross(ctx: SymbolContext, env: dict, params: dict, state: dict):
    df_d = ctx.df_daily
    df5 = ctx.df_5m
    periods = tuple(params.get("periods", getattr(S, "SMA_PERIODS", (50, 200))))
    direction = (params.get("direction", getattr(S, "SMA_DIRECTION", "either")) or "either").lower()
    if not periods or df5 is None or df5.empty:
        return False, "", {}
    crossed, tags, bull_hit, bear_hit = detect_sma_crosses_today(df_d, df5, periods=periods, direction=direction)
    if not crossed:
        return False, "", {}
    state["sma_cross_bull"] = bull_hit
    state["sma_cross_bear"] = bear_hit
    return True, ",".join(tags), {}


def _crit_wick_pierce(ctx: SymbolContext, env: dict, params: dict, state: dict):
    df_d = ctx.df_daily
    df5 = ctx.df_5m
    periods = tuple(params.get("periods", getattr(S, "SMA_PERIODS", (50, 200))))
    direction = (params.get("direction", getattr(S, "SMA_DIRECTION", "either")) or "either").lower()
    if df5 is None or df5.empty or not periods:
        return False, "", {}
    pierce_ok, pierce_tags = detect_piercing_wick_after_cross(
        df_daily=df_d,
        df5_today=df5,
        periods=periods,
        direction=direction,
        lookahead=int(params.get("lookahead", getattr(S, "PIERCE_LOOKAHEAD", 12))),
        eps=float(params.get("eps", getattr(S, "PIERCE_EPS", 1e-4))),
        delay=int(params.get("delay", getattr(S, "PIERCE_DELAY", 0))),
        travel_pct=float(params.get("travel_pct", getattr(S, "PIERCE_TRAVEL_PCT", 0.0))),
        lock_first_cross=bool(params.get("lock_first_cross", getattr(S, "PIERCE_LOCK_FIRST_CROSS", True))),
        min_pierce_ts_by_side=state.get("ha_end_ts") if params.get("require_ha_before_pierce") else None,
        require_same_side_ha=bool(params.get("require_same_side_ha", False)),
        min_separation_bars=int(params.get("min_separation_bars", getattr(S, "PIERCE_MIN_SEPARATION_BARS", 0))),
    )
    if not pierce_ok:
        return False, "", {}
    return True, ",".join(pierce_tags), {}

def _crit_prev_day_wick_pierce(ctx: SymbolContext, env: dict, params: dict, state: dict):
    """
    Wick pierce vs. yesterday's daily high/low using today's intraday bars.
      - side="bear": pierce yesterday's LOW with body below it (wick up into the low)
      - side="bull": pierce yesterday's HIGH with body above it (wick down into the high)
    """
    df_d = ctx.df_daily
    df5 = ctx.df_5m
    if df5 is None or df5.empty or df_d is None or len(df_d) < 2:
        return False, "", {}

    prev_high, prev_low = compute_prev_day_high_low(df_d)
    if prev_high is None or prev_low is None:
        return False, "", {}

    side_param = (params.get("side", "bear") or "bear").lower()
    eps = float(params.get("eps", getattr(S, "PIERCE_EPS", 1e-4)))
    debug = bool(params.get("debug", False)) and env.get("progress")
    if side_param == "bull":
        level = prev_high
        side = "bull"  # body above yesterday's high, wick down into it
        tag_label = "high"
    else:
        level = prev_low
        side = "bear"  # body below yesterday's low, wick up into it
        tag_label = "low"

    o = df5["open"].to_numpy(dtype=float)
    h = df5["high"].to_numpy(dtype=float)
    l = df5["low"].to_numpy(dtype=float)
    c = df5["close"].to_numpy(dtype=float)

    hit = False
    pierce_ts = None
    for i in range(len(df5)):
        if _wick_pierces_level(o[i], h[i], l[i], c[i], level, side, eps):
            hit = True
            pierce_ts = df5["time"].iloc[i] if "time" in df5 else None
            if debug:
                print(
                    f"{env.get('sym','')}: prev_day_wick_pierce side={side_param} "
                    f"level={level:.4f} hit@{pierce_ts} ohlc=({o[i]:.4f},{h[i]:.4f},{l[i]:.4f},{c[i]:.4f})"
                )
            if params.get("require_ha_flat_before") and "ha_end_ts" in state:
                end_ts = state["ha_end_ts"].get("bear" if side_param == "bear" else "bull")
                if end_ts is not None and pierce_ts is not None and pierce_ts < end_ts:
                    hit = False
                    pierce_ts = None
                    continue
            break

    if not hit:
        return False, "", {}

    tag = f"pierce_prev_{tag_label}"
    if pierce_ts is not None:
        try:
            ts_str = pierce_ts.tz_convert("America/New_York").strftime("%H:%M")
        except Exception:
            ts_str = str(pierce_ts)
        tag += f"@{ts_str}"
    state[tag] = True
    return True, tag, {}


def _crit_sma_chop(ctx: SymbolContext, env: dict, params: dict, state: dict):
    df_d = ctx.df_daily
    periods = tuple(params.get("periods", getattr(S, "SMA_PERIODS", ())))
    max_chops = params.get("max_chops", getattr(S, "MAX_SMA_CHOPS", None))
    lookback = int(params.get("lookback_days", getattr(S, "SMA_CHOP_LOOKBACK_DAYS", 20)))
    if max_chops is None or not periods:
        return True, "", {}
    chops = count_daily_sma_crosses(df_d, periods, lookback_days=lookback)
    over = any(v["total"] > int(max_chops) for v in chops.values())
    if over:
        return False, "", {}
    return True, "", {}


def _crit_intraday_vol_floor(ctx: SymbolContext, env: dict, params: dict, state: dict):
    df5 = ctx.df_5m
    min_bar = int(params.get("min_per_bar", getattr(S, "MIN_5M_BAR_VOLUME", 0)))
    allow_frac = float(params.get("allow_fraction", getattr(S, "ALLOW_LOW_VOL_FRACTION", 0.0)))
    if min_bar <= 0:
        return True, "", {}
    if df5 is None or df5.empty:
        return False, "", {}
    # Derive session date from data and fetch matching market hours (with cache)
    cache = env.setdefault("market_hours_cache", {})
    df_tmp = df5.copy()
    df_tmp["time"] = pd.to_datetime(df_tmp["time"], utc=True)
    df_tmp["time_et"] = df_tmp["time"].dt.tz_convert("America/New_York")
    session_date = df_tmp["time_et"].dt.date.max()
    hours = cache.get(session_date)
    if hours is None:
        try:
            hours = fetch_market_hours_for(session_date)
            cache[session_date] = hours
        except Exception:
            hours = {}
    rth_open = hours.get("rth_open")
    rth_close = hours.get("rth_close")
    ok = passes_intraday_vol_floor(
        df5,
        min_per_bar=min_bar,
        allow_fraction=allow_frac,
        rth_only=True,
        rth_open=rth_open,
        rth_close=rth_close,
        return_details=False,
    )
    return (ok, "", {})


def _crit_vwap_5m(ctx: SymbolContext, env: dict, params: dict, state: dict):
    """
    Compute intraday VWAP from 5m bars. Stores the last VWAP in state and tags it.
    Optional param: rth_only (default True) to restrict to Regular Trading Hours.
    """
    df5 = ctx.df_5m
    if df5 is None or df5.empty:
        return False, "", {}
    rth_only = bool(params.get("rth_only", True))
    df = _restrict_to_rth(df5) if rth_only else df5
    if df is None or df.empty:
        return False, "", {}
    vwap_series = compute_vwap(df)
    if vwap_series is None or vwap_series.empty:
        return False, "", {}
    last_vwap = float(vwap_series.iloc[-1])
    state["vwap_5m"] = last_vwap
    return True, f"vwap_5m={last_vwap:.4f}", {}

def _crit_wick_pierce_vwap(ctx: SymbolContext, env: dict, params: dict, state: dict):
    """
    Wick pierce against dynamic VWAP on 5m bars.
      - side="bull": body above VWAP, wick down into it
      - side="bear": body below VWAP, wick up into it
    Params:
      - rth_only (default False): restrict bars used for VWAP to RTH
      - eps (default settings.PIERCE_EPS): tolerance
    """
    df5 = ctx.df_5m
    if df5 is None or df5.empty:
        return False, "", {}
    rth_only = bool(params.get("rth_only", False))
    eps = float(params.get("eps", getattr(S, "PIERCE_EPS", 1e-4)))
    side = (params.get("side", "bull") or "bull").lower()
    require_ha_before = bool(params.get("require_ha_flat_before", False))

    df = _restrict_to_rth(df5) if rth_only else df5
    if df is None or df.empty:
        return False, "", {}
    vwap_series = compute_vwap(df)
    if vwap_series is None or vwap_series.empty:
        return False, "", {}

    df = df.sort_values("time").reset_index(drop=True)
    vwap_series = vwap_series.reset_index(drop=True)

    hit_ts = None
    hit_level = None
    for i, row in df.iterrows():
        lvl = vwap_series.iloc[i]
        if pd.isna(lvl):
            continue
        o, h, l, c = map(float, (row["open"], row["high"], row["low"], row["close"]))
        if _wick_pierces_level(o, h, l, c, float(lvl), side, eps):
            ts = row["time"]
            # enforce HA flat completion before pierce if requested
            if require_ha_before and "ha_end_ts" in state:
                end_ts = state["ha_end_ts"].get("bull" if side == "bull" else "bear")
                if end_ts is not None and ts <= end_ts:
                    continue
            hit_ts = ts
            hit_level = float(lvl)
            break

    if hit_ts is None:
        return False, "", {}

    tag = f"vwap_pierce_{side}@{hit_ts}"
    state["vwap_pierce_ts"] = hit_ts
    state["vwap_pierce_level"] = hit_level
    state["vwap_pierce_side"] = side
    return True, tag, {}

def _crit_vwap_consecutive(ctx: SymbolContext, env: dict, params: dict, state: dict):
    """
    Check consecutive closes relative to VWAP anywhere in the current session.
    If ANY streak of closes on the given side reaches the threshold, fail.

    Params:
      - side: "below" (default) or "above"
      - min_consecutive: threshold to reject (default 3)
      - rth_only: restrict to Regular Trading Hours (default False)
      - inclusive: if True (default), treat close == vwap as on the same side
      - ignore_before_vwap_pierce: if True, only count bars at/after vwap_pierce_ts (if present)
      - filter_only_before_vwap_pierce: if True, only count bars strictly before vwap_pierce_ts (if present)
    """
    df5 = ctx.df_5m
    if df5 is None or df5.empty:
        return False, "", {}

    side = (params.get("side", "below") or "below").lower()
    min_consec = int(params.get("min_consecutive", 3))
    rth_only = bool(params.get("rth_only", False))
    inclusive = bool(params.get("inclusive", True))

    df = _restrict_to_rth(df5) if rth_only else df5
    if df is None or df.empty:
        return False, "", {}

    # Limit to the latest session date to avoid mixing prior days
    df = df.sort_values("time").reset_index(drop=True)
    if "time" not in df or df.empty:
        return False, "", {}
    times = pd.to_datetime(df["time"], utc=True)
    last_date = times.dt.tz_convert("America/New_York").dt.date.iloc[-1]
    mask = times.dt.tz_convert("America/New_York").dt.date == last_date
    df = df.loc[mask].reset_index(drop=True)
    if df.empty:
        return False, "", {}

    vwap_series = compute_vwap(df)
    if vwap_series is None or vwap_series.empty:
        return False, "", {}

    vwap_series = vwap_series.reset_index(drop=True)

    closes = df["close"].to_numpy(dtype=float)
    vwaps = vwap_series.to_numpy(dtype=float)
    times = pd.to_datetime(df["time"], utc=True).to_numpy()

    # Optional: restrict window relative to a recorded VWAP pierce
    ignore_before_pierce = bool(params.get("ignore_before_vwap_pierce", False))
    filter_before_pierce = bool(params.get("filter_only_before_vwap_pierce", False))
    if ("vwap_pierce_ts" in state) and (state["vwap_pierce_ts"] is not None):
        pierce_ts = pd.to_datetime(state["vwap_pierce_ts"], utc=True)
        if filter_before_pierce:
            mask = times < pierce_ts
            closes = closes[mask]
            vwaps = vwaps[mask]
        elif ignore_before_pierce:
            mask = times >= pierce_ts
            closes = closes[mask]
            vwaps = vwaps[mask]

    # Build boolean series of closes vs vwap and find max streak anywhere in the session
    conds = []
    for c, v in zip(closes, vwaps):
        if pd.isna(v):
            conds.append(False)
            continue
        if side in ("below", "under", "bear"):
            conds.append(c <= v if inclusive else c < v)
        else:
            conds.append(c >= v if inclusive else c > v)

    max_streak = 0
    cur = 0
    for flag in conds:
        if flag:
            cur += 1
            max_streak = max(max_streak, cur)
        else:
            cur = 0

    state["vwap_consecutive_max"] = max_streak
    ok = max_streak < min_consec  # fail if any streak meets/exceeds threshold
    tag = f"vwap_{side}_maxstreak={max_streak}"
    return ok, tag, {}


def _crit_momentum_break(ctx: SymbolContext, env: dict, params: dict, state: dict):
    """
    Daily breakout/breakdown check vs prior N completed days.
    Params:
      - days: lookback window (default 20)
      - min_break_pct: required % move vs prior high/low (default 0.01 = 1%)
      - side: "bull" (new high) or "bear" (new low), default "bull"
    """
    df = ctx.df_daily
    days = int(params.get("days", 20))
    min_break_pct = float(params.get("min_break_pct", 0.01))
    side = (params.get("side", "bull") or "bull").lower()
    if df is None or len(df) < days + 1:
        return False, "", {}
    hist = df.iloc[-(days + 1):-1]  # last N completed days
    today = df.iloc[-1]

    if side == "bear":
        prev_ref = float(hist["low"].min())
        today_ref = float(today["low"])
        if prev_ref <= 0:
            return False, "", {}
        break_pct = (today_ref / prev_ref) - 1.0
        ok = break_pct <= -abs(min_break_pct)
    else:
        prev_ref = float(hist["high"].max())
        today_ref = float(today["high"])
        if prev_ref <= 0:
            return False, "", {}
        break_pct = (today_ref / prev_ref) - 1.0
        ok = break_pct >= abs(min_break_pct)

    if not ok:
        return False, "", {}

    tag = f"mom_{side}_break={break_pct:.2%} vs {days}d"
    state["mom_break_pct"] = break_pct
    state["mom_break_ref"] = prev_ref
    state["mom_break_today"] = today_ref
    return True, tag, {}


def _crit_avg_vol(ctx: SymbolContext, env: dict, params: dict, state: dict):
    """
    Require average daily volume over a configurable window.
    Params:
      - days: lookback window (default 20)
      - exclude_today: if True, drop the latest row before computing (default True)
      - min_avg_vol: pass only if average >= this (optional)
      - max_avg_vol: pass only if average <= this (optional)
    """
    df_d = ctx.df_daily
    if df_d is None or df_d.empty or "volume" not in df_d:
        return False, "", {}

    days = int(params.get("days", 20))
    exclude_today = bool(params.get("exclude_today", True))
    min_avg = params.get("min_avg_vol", None)
    max_avg = params.get("max_avg_vol", None)

    vol_series = df_d["volume"]
    if exclude_today and len(vol_series) > 0:
        vol_series = vol_series.iloc[:-1]

    if len(vol_series) < days:
        return False, "", {}

    avg_vol = float(vol_series.tail(days).mean())
    if (min_avg is not None and avg_vol < float(min_avg)) or (max_avg is not None and avg_vol > float(max_avg)):
        return False, "", {}

    state[f"avg_vol_{days}d"] = avg_vol
    return True, f"avg_vol{days}d={int(avg_vol)}", {}


def _crit_gap_5m(ctx: SymbolContext, env: dict, params: dict, state: dict):
    """
    Detect gaps between consecutive 5m bars during RTH.
    - direction: "up" | "down" | "either"
    - min_gap_pct: absolute threshold (if per-side thresholds not provided)
    - min_gap_up_pct / min_gap_down_pct: optional side-specific thresholds
    - min_count: how many gaps (matching the direction) required
    - max_count: optional max allowed (used to reject "too gappy" names)
    - reject: if True, fail when counts meet/exceed thresholds instead of pass
    """
    df5 = ctx.df_5m
    if df5 is None or df5.empty or "time" not in df5 or "open" not in df5 or "close" not in df5:
        return False, "", {}

    df = df5.copy()
    df = _restrict_to_rth(df)
    df = df.sort_values("time")
    if len(df) < 2:
        return False, "", {}

    o = df["open"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
    prev_close = c[:-1]
    curr_open = o[1:]
    gap_pct = (curr_open / prev_close) - 1.0

    min_gap_pct = float(params.get("min_gap_pct", 0.01))
    min_gap_up_pct = float(params.get("min_gap_up_pct", min_gap_pct))
    min_gap_down_pct = float(params.get("min_gap_down_pct", min_gap_pct))
    direction = (params.get("direction", "either") or "either").lower()
    min_count = int(params.get("min_count", 1))
    max_count_param = params.get("max_count", None)
    max_count = int(max_count_param) if max_count_param is not None else None
    reject = bool(params.get("reject", False))

    up_hits = (gap_pct >= min_gap_up_pct).sum()
    down_hits = (gap_pct <= -min_gap_down_pct).sum()

    if direction == "up":
        ok = up_hits >= min_count
    elif direction == "down":
        ok = down_hits >= min_count
    else:  # either
        ok = (up_hits + down_hits) >= min_count

    total_hits = up_hits + down_hits if direction == "either" else (up_hits if direction == "up" else down_hits)
    if max_count is not None:
        ok = ok and (total_hits <= max_count)

    if reject:
        ok = not ok

    if not ok:
        return False, "", {}

    tag = f"gap5m up:{up_hits} down:{down_hits} >= {min_count} @>{min_gap_up_pct:.2%}/<{min_gap_down_pct:.2%}"
    if max_count is not None:
        tag += f" <= {max_count}"
    if reject:
        tag = "reject_" + tag
    return True, tag, {}

def _crit_ha_flat(ctx: SymbolContext, env: dict, params: dict, state: dict):
    if not params.get("require", False):
        return True, "", {}
    df5 = ctx.df_5m
    if df5 is None or df5.empty:
        return False, "", {}
    ha = heikin_ashi(df5)
    n = int(params.get("n", getattr(S, "HA_FLAT_N", 5)))
    eps = float(params.get("eps", getattr(S, "HA_EPS", 1e-6)))
    require_body_side = bool(params.get("require_body_side", False))
    bull_hit = state.get("sma_cross_bull", False)
    bear_hit = state.get("sma_cross_bear", False)
    force_side = params.get("force_side")
    if force_side:
        sides = force_side if isinstance(force_side, (list, tuple, set)) else [force_side]
        sides = [str(s).lower() for s in sides]
        # If force_side is provided, only consider those sides (ignore SMA cross flags for the others)
        bull_hit = ("bull" in sides)
        bear_hit = ("bear" in sides)
    note_parts = []
    ha_end_ts = {}
    ha_ok = False
    if bull_hit:
        ok, t0, t1 = has_flat_bottom_sequence(ha, n=n, eps=eps)
        if ok:
            # optional: enforce bull bodies for the run
            if require_body_side and "time" in ha.columns:
                segment = ha[(ha["time"] >= t0) & (ha["time"] <= t1)]
                bodies_ok = (segment["ha_close"] >= segment["ha_open"]).all()
                ok = ok and bodies_ok
            if ok:
                ha_ok = True
                ha_end_ts["bull"] = t1
                state["ha_flat_start"] = t0
                state["ha_flat_end"] = t1
                state["ha_flat_side"] = "bull"
                note_parts.append(f"HA{n} flat-bot {t0.strftime('%H:%M')}-{t1.strftime('%H:%M')}")
    if bear_hit:
        ok, t0, t1 = has_flat_top_sequence(ha, n=n, eps=eps)
        if ok:
            # optional: enforce bear bodies for the run
            if require_body_side and "time" in ha.columns:
                segment = ha[(ha["time"] >= t0) & (ha["time"] <= t1)]
                bodies_ok = (segment["ha_close"] <= segment["ha_open"]).all()
                ok = ok and bodies_ok
            if ok:
                ha_ok = True
                ha_end_ts["bear"] = t1
                state["ha_flat_start"] = t0
                state["ha_flat_end"] = t1
                state["ha_flat_side"] = "bear"
                note_parts.append(f"HA{n} flat-top {t0.strftime('%H:%M')}-{t1.strftime('%H:%M')}")
    if env.get("progress"):
        sym = env.get("sym", "")
        side_str = ("bull" if bull_hit else "") + (" bear" if bear_hit else "")
        print(f"{sym}: ha_flat {'OK' if ha_ok else 'fail'} sides[{side_str.strip()}]")
    if not ha_ok:
        return False, "", {}
    state["ha_end_ts"] = ha_end_ts
    return True, " | ".join(note_parts), {}


CRITERIA = {
    "rrs_strong": _crit_rrs_strong,
    "rrs_daily_side": _crit_rrs_side,
    "sma_cross": _crit_sma_cross,
    "wick_pierce": _crit_wick_pierce,
    "prev_day_wick_pierce": _crit_prev_day_wick_pierce,
    "sma_chop": _crit_sma_chop,
    "intraday_vol_floor": _crit_intraday_vol_floor,
    "avg_vol": _crit_avg_vol,
    "gap_5m": _crit_gap_5m,
    "ha_flat_run": _crit_ha_flat,
    "vwap_5m": _crit_vwap_5m,
    "vwap_consecutive": _crit_vwap_consecutive,
    "wick_pierce_vwap": _crit_wick_pierce_vwap,
    "momentum_break": _crit_momentum_break,
}


def run_spec(spec: list[tuple[str, dict]], uni: UniverseSnapshot, *, progress: bool = False, apply_base_filters: bool = True) -> pd.DataFrame:
    """
    Generic runner: applies all criteria in `spec` (AND semantics) and returns matches.
    spec = [("rrs_strong", {...}), ("sma_cross", {...}), ...]
    """
    bench_d = getattr(uni, "benchmarks", {}).get("SPY")
    bench_5m = getattr(uni, "benchmarks_5m", {}).get("SPY")
    mh = getattr(uni, "market_hours", {}) or {}
    mh_cache = getattr(uni, "market_hours_cache", {}) or {}
    env = {
        "bench_d": bench_d,
        "bench_5m": bench_5m,
        "progress": progress,
        "rth_open": mh.get("rth_open"),
        "rth_close": mh.get("rth_close"),
        "pre_open": mh.get("pre_open"),
        "market_hours_cache": mh_cache,
    }

    if not spec:
        return pd.DataFrame()

    rows = []
    extras_keys: set[str] = set()

    for sym in uni.symbols:
        ctx = uni.contexts[sym]
        env["sym"] = sym
        df_d = ctx.df_daily
        # Basic liquidity/price/rvol gates (reuse your existing helpers)
        avg20, rvol = compute_avgvol20_and_rvol(df_d)
        if apply_base_filters:
            if not has_liquidity(avg20) or not meets_rvol(rvol):
                continue
            last_close = float(df_d["close"].iloc[-1])
            if not meets_price(last_close):
                continue
        else:
            last_close = float(df_d["close"].iloc[-1]) if "close" in df_d else None

        tags = []
        state: dict = {}
        ok_all = True
        for name, params in spec:
            fn = CRITERIA.get(name)
            if fn is None:
                ok_all = False
                break
            ok, tag, extra = fn(ctx, env, params or {}, state)
            if not ok:
                ok_all = False
                break
            if tag:
                tags.append(tag)
            if extra:
                state.update(extra)
        if not ok_all:
            continue

        row = {
            "symbol": sym,
            "market_cap": ctx.market_cap,
            "last_close": last_close,
            "tags": " | ".join(tags),
            "avg_vol_20d": avg20,
            "rvol": rvol,
        }
        row.update({k: v for k, v in state.items() if not k.endswith("_bear") and not k.endswith("_bull")})
        extras_keys |= set(row.keys()) - {"symbol", "market_cap", "last_close", "avg_vol_20d", "rvol", "tags"}
        rows.append(row)

    if not rows:
        return pd.DataFrame()

    cols = ["symbol", "market_cap", "last_close", "avg_vol_20d", "rvol", "tags"] + sorted(extras_keys)
    df = pd.DataFrame(rows, columns=cols)
    # sort like main watchlist: rvol desc, then avg20 desc (no row cap here)
    df = df.sort_values(by=["rvol", "avg_vol_20d"], ascending=[False, False])
    return df.reset_index(drop=True)


def relative_strength_and_pierce_scanner(uni: UniverseSnapshot, *, progress: bool = False) -> pd.DataFrame:
    """
    Lightweight composition: intersect RS-strong results with the existing SMA+HA+pierce scanner.
    Keeps current behavior intact and lets you combine RS with wick pierce without refactoring everything.
    """
    df_rrs = relative_strength_scanner(uni, progress=progress)
    df_pierce = sma_ha_pierce_scanner(uni, progress=progress)

    if df_rrs.empty or df_pierce.empty:
        return pd.DataFrame()

    # Only keep strong side from RS
    strong_rrs = df_rrs[df_rrs["side"] == "strong"] if "side" in df_rrs else df_rrs
    set_rrs = set(strong_rrs["symbol"]) if "symbol" in strong_rrs else set()
    set_pierce = set(df_pierce["symbol"]) if "symbol" in df_pierce else set()

    sym_keep = sorted(set_rrs & set_pierce)
    if not sym_keep:
        return pd.DataFrame()

    pierce_tags = {row["symbol"]: row.get("sma_breaks", "") for _, row in df_pierce.iterrows()} if "sma_breaks" in df_pierce else {}
    rows = []
    avg_col = next((c for c in strong_rrs.columns if str(c).startswith("rrs_avg_")), None)
    for _, row in strong_rrs.iterrows():
        sym = row["symbol"]
        if sym not in sym_keep:
            continue
        rows.append(
            (
                sym,
                row.get("rrs_daily"),
                row.get("rrs_5m"),
                row.get(avg_col, None),
                row.get("market_cap"),
                row.get("last_close"),
                pierce_tags.get(sym, ""),
            )
        )

    if not rows:
        return pd.DataFrame()

    rows.sort(key=lambda x: x[1] if x[1] is not None else -1e9, reverse=True)
    return pd.DataFrame(
        rows,
        columns=["symbol", "rrs_daily", "rrs_5m", "rrs_avg", "market_cap", "last_close", "sma_breaks"],
    )
