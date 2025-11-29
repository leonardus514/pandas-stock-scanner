from typing import Dict, List, Tuple
import pandas as pd

from . import settings as S
from .fetchers import (
    fetch_assets,
    fetch_daily_bars_batch,
    fetch_today_5m_bars_batch,
    is_market_open,
    fetch_market_hours_today,
    fetch_market_hours_for,
)
from .metrics import (
    compute_avgvol20_and_rvol,
    detect_sma_crosses_today,   # separated SMA detection
    heikin_ashi,                # HA builder
    has_flat_top_sequence,      # HA pattern
    has_flat_bottom_sequence,   # HA pattern
    detect_piercing_wick_after_cross,
    count_daily_sma_crosses,
)
from .filters import (
    keep_tradable,
    keep_exchange,
    keep_market_cap,
    has_liquidity,
    meets_rvol,
    meets_price,
    keep_symbol,
    passes_intraday_vol_floor,
)

# -----------------------------
# Internal helpers (single-responsibility)
# -----------------------------

def _fetch_and_filter_assets(progress: bool, limit_symbols: int | None) -> List:
    """Fetch tradable assets and apply symbol-level filters."""
    try:
        assets = fetch_assets()
        if progress:
            missing = sum(1 for a in assets if a.market_cap in (None, 0))
            print(f"Assets fetched: {len(assets)} | missing market_cap: {missing} | cap filter: {S.MIN_MARKET_CAP}")
    except Exception as e:
        if progress:
            print(f"Assets fetch error: {e}")
        return []

    pre = [
        a for a in assets
        if keep_tradable(a)
        and keep_exchange(a)
        and keep_market_cap(a)
        and keep_symbol(a)
    ]
    if progress:
        print(f"Universe matched: {len(pre)} of {len(getattr(S, 'SYMBOL_UNIVERSE', []))} symbols")
        print(f"Batch size: {S.BATCH_SIZE}")

    if limit_symbols:
        pre = pre[:max(0, limit_symbols)]
    return pre


def _fetch_daily_with_fallback(batch: List[str], feed: str, progress: bool,
                               sparse_fraction: float = 0.25, min_expected: int = 10) -> Dict[str, pd.DataFrame]:
    """Fetch daily bars for a batch, retry per-symbol if multi-symbol is sparse."""
    try:
        daily_data = fetch_daily_bars_batch(batch, feed)
    except Exception as e:
        if progress:
            print(f"Daily fetch error for batch: {e}")
        return {}

    # Sparse multi-symbol response? Retry per-symbol.
    if len(daily_data) < max(min_expected, int(sparse_fraction * len(batch))):
        if progress:
            print(f"Batch sparse daily ({len(daily_data)}/{len(batch)}). Retrying per-symbol...")
        merged: Dict[str, pd.DataFrame] = {}
        for sym in batch:
            try:
                d = fetch_daily_bars_batch([sym], feed)
                if d.get(sym) is not None and not d[sym].empty:
                    merged[sym] = d[sym]
            except Exception:
                pass
        daily_data = merged

    return daily_data


def _fetch_5m_with_fallback(symbols: List[str], feed: str, progress: bool,
                            sparse_fraction: float = 0.25, min_expected: int = 10,
                            allow_prev_day: bool = True,
                            market_hours: dict | None = None,
                            hours_cache: dict | None = None) -> Dict[str, pd.DataFrame]:
    """
    Fetch 5m bars once per batch.
    - Wenn allow_prev_day=True (Markt zu): erlaube Fallback innerhalb des Batch-Calls.
    - Wenn allow_prev_day=False (Markt offen): kein Fallback, keine per-symbol-Retries.
    Keine weiteren per-symbol-Retries, um Session-Mixing zu vermeiden.
    """
    if not symbols:
        return {}

    def _trim(df: pd.DataFrame) -> pd.DataFrame:
        if market_hours is None or df is None or df.empty or "time" not in df:
            return df
        df = df.copy()
        df["time_et"] = pd.to_datetime(df["time"], utc=True).dt.tz_convert("America/New_York")
        # Prefer the market_hours date if present in data; otherwise use the last available date
        target_date = market_hours.get("date")
        if target_date is not None and (df["time_et"].dt.date == target_date).any():
            session_date = target_date
        else:
            session_date = df["time_et"].dt.date.max()
        df = df[df["time_et"].dt.date == session_date]
        # Rebuild start/end on the chosen session_date
        start_ts = None
        end_ts = None
        # If the session_date differs from the market_hours date, fetch hours for that session_date
        hours = market_hours
        if session_date != market_hours.get("date"):
            if hours_cache is not None and session_date in hours_cache:
                hours = hours_cache[session_date]
            else:
                try:
                    hours = fetch_market_hours_for(session_date)
                    if hours_cache is not None:
                        hours_cache[session_date] = hours
                except Exception:
                    hours = market_hours
        try:
            start_base = hours.get("pre_open")
            if start_base is not None:
                start_ts = pd.Timestamp.combine(session_date, start_base.timetz()).tz_localize(start_base.tz)
        except Exception:
            start_ts = None
        try:
            end_base = hours.get("rth_close")
            if end_base is not None:
                end_ts = pd.Timestamp.combine(session_date, end_base.timetz()).tz_localize(end_base.tz)
        except Exception:
            end_ts = None
        if start_ts is not None:
            df = df[df["time_et"] >= start_ts]
        if end_ts is not None:
            df = df[df["time_et"] <= end_ts]
        return df.drop(columns=["time_et"])

    try:
        intraday_5m = fetch_today_5m_bars_batch(
            symbols,
            feed,
            allow_fallback=allow_prev_day,
            start_from_prev_day=False,  # immer erst heutige Session versuchen; Fallback regelt den Rest
        )
    except Exception as e:
        if progress:
            print(f"Intraday 5m fetch error for batch: {e}")
        intraday_5m = {}

    intraday_5m = {sym: _trim(df) for sym, df in intraday_5m.items() if df is not None}

    # Wenn Batch zu dünn, retry per Symbol (Fallback nur wenn allow_prev_day=True)
    if len(intraday_5m) < max(min_expected, int(sparse_fraction * max(1, len(symbols)))):
        if progress:
            print(f"Sparse 5m ({len(intraday_5m)}/{len(symbols)}). Retrying per-symbol...")
        merged5: Dict[str, pd.DataFrame] = {k: v for k, v in intraday_5m.items() if v is not None and not v.empty}
        retry_syms = [sym for sym in symbols if sym not in merged5 or merged5[sym].empty]
        for sym in retry_syms:
            try:
                d5 = fetch_today_5m_bars_batch(
                    [sym],
                    feed,
                    allow_fallback=allow_prev_day,
                    start_from_prev_day=False,  # auch im Retry erst heute, dann Fallback
                )
                df = d5.get(sym)
                df = _trim(df) if df is not None else None
                if df is not None and not df.empty:
                    merged5[sym] = df
            except Exception:
                pass
        intraday_5m = merged5

    return intraday_5m


def _evaluate_symbol(sym: str,
                     df_daily: pd.DataFrame,
                     df5_today: pd.DataFrame | None,
                     sma_periods: Tuple[int, ...],
                     sma_direction: str,
                     require_ha: bool,
                     ha_n: int,
                     ha_eps: float,
                     *,                      # <-- makes following args keyword-only (optional but nice)
                    progress: bool = False  # <-- NEW
                     ) -> Tuple[bool, Tuple[str, int, float, int, float, float | None, str] | None]:
    """
    Per-symbol evaluation:
      - liquidity & rvol
      - price window
      - optional SMA-cross filter (intraday vs daily SMA levels)
      - optional HA flat-run confirmation
    Returns (keep, row_tuple | None).
    """
    # Liquidity & RVOL metrics
    avg20, rvol = compute_avgvol20_and_rvol(df_daily)
    if not has_liquidity(avg20) or not meets_rvol(rvol):
        return False, None

    last_close = float(df_daily["close"].iloc[-1])
    if not meets_price(last_close):
        return False, None

    break_str = ""

    if sma_periods:
        # --- Daily SMA chop filter (last N completed days) ---
        max_chops = getattr(S, "MAX_SMA_CHOPS", None)
        lookback_chop = int(getattr(S, "SMA_CHOP_LOOKBACK_DAYS", 20))
        if max_chops is not None:
            chop_counts = count_daily_sma_crosses(
                df_daily, sma_periods, lookback_days=lookback_chop
            )
            # Drop if any SMA period exceeds the max chops threshold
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
                return False, None

        if df5_today is None or df5_today.empty:
            return False, None
        
        # Intraday per-bar volume floor (optional)
        min_bar_vol = int(getattr(S, "MIN_5M_BAR_VOLUME", 0))
        if min_bar_vol > 0:
            ok, details = passes_intraday_vol_floor(
                df5_today,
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
                    ts_str = ts.tz_convert("America/New_York").strftime("%H:%M") if ts is not None and ts.tzinfo else (
                        ts.strftime("%H:%M") if ts is not None else "unknown"
                    )
                    print(
                        f"Dropped {sym}: 5m vol floor fail — first low bar at {ts_str} "
                        f"vol={int(vol) if vol is not None else 'unknown'} (< {min_bar_vol}); "
                        f"{low_cnt}/{total} bars low ({got_frac:.1%} > allow {allow_frac:.1%})."
                    )
                return False, None


        crossed, tags, bull_hit, bear_hit = detect_sma_crosses_today(
            df_daily=df_daily,
            df5_today=df5_today,
            periods=sma_periods,
            direction=sma_direction,
        )
        if not crossed:
            return False, None

        ha_end_bull = None
        ha_end_bear = None

        if require_ha:
            ha = heikin_ashi(df5_today)
            ha_ok = False
            ha_note_parts = []

            if bull_hit:
                ok, t0, t1 = has_flat_bottom_sequence(ha, n=ha_n, eps=ha_eps)
                if ok:
                    ha_ok = True
                    ha_end_bull = t1
                    ha_note_parts.append(f"HA {ha_n} flat-bottom {t0.strftime('%H:%M')}-{t1.strftime('%H:%M')}")

            if bear_hit:
                ok, t0, t1 = has_flat_top_sequence(ha, n=ha_n, eps=ha_eps)
                if ok:
                    ha_ok = True
                    ha_end_bear = t1
                    ha_note_parts.append(f"HA {ha_n} flat-top {t0.strftime('%H:%M')}-{t1.strftime('%H:%M')}")

            if not ha_ok:
                return False, None

            ha_note = " | " + " | ".join(ha_note_parts) if ha_note_parts else ""
            break_str = ",".join(tags) + ha_note
        else:
            break_str = ",".join(tags)

        # --- Wick-pierce confirmation (post-cross) ---
        require_pierce = bool(getattr(S, "REQUIRE_SMA_PIERCE", False))
        if require_pierce:
            min_by_side = None
            if bool(getattr(S, "REQUIRE_HA_BEFORE_PIERCE", False)) and require_ha:
                min_by_side = {"bull": ha_end_bull, "bear": ha_end_bear}

            pierce_ok, pierce_tags = detect_piercing_wick_after_cross(
                df_daily=df_daily,
                df5_today=df5_today,
                periods=sma_periods,
                direction=sma_direction,
                lookahead=int(getattr(S, "PIERCE_LOOKAHEAD", 12)),
                eps=float(getattr(S, "PIERCE_EPS", 1e-4)),
                delay=int(getattr(S, "PIERCE_DELAY", 0)),
                travel_pct=float(getattr(S, "PIERCE_TRAVEL_PCT", 0.0)),
                lock_first_cross=bool(getattr(S, "PIERCE_LOCK_FIRST_CROSS", True)),
                min_pierce_ts_by_side=min_by_side,   #per-side gating
                require_same_side_ha=True,
                min_separation_bars=int(getattr(S, "PIERCE_MIN_SEPARATION_BARS", 0)),
            )
            if not pierce_ok:
                if progress:
                    print(
                        f"Dropped {sym}: no pierce within lookahead={S.PIERCE_LOOKAHEAD}, "
                        f"delay={S.PIERCE_DELAY}, travel_pct={S.PIERCE_TRAVEL_PCT:.3%}"
                        + (" (HA-before-pierce enforced)" if min_by_side is not None else "")
                    )
                return False, None

            pierce_note = (" | pierce " + ",".join(pierce_tags)) if pierce_tags else ""
            break_str = break_str + pierce_note


    last_vol = int(df_daily["volume"].iloc[-1])
    # row: (symbol, avg20, last_close, last_vol, rvol, market_cap, sma_breaks)
    return True, (sym, avg20, last_close, last_vol, rvol, None, break_str)


def _finalize_results(candidates: List[Tuple[str, int, float, int, float, float | None, str]],
                      symbols: List[str],
                      evaluated_daily: set,
                      evaluated_5m: set,
                      progress: bool) -> pd.DataFrame:
    """Sort, log coverage, and format final DataFrame."""
    if not candidates:
        if progress:
            print("No symbols met the post-bar filters.")
        return pd.DataFrame()

    # Sort by today's activity (RVOL), then baseline liquidity (avg20)
    candidates.sort(key=lambda x: (x[4], x[1]), reverse=True)
    top = candidates[: S.RETURN_ROWS]

    df = pd.DataFrame(
        top,
        columns=["symbol", "avg_vol_20d", "last_close", "last_vol", "rvol", "market_cap", "sma_breaks"],
    )

    if progress:
        uni_sz = len(getattr(S, "SYMBOL_UNIVERSE", [])) or len(symbols)
        print(
            f"\nCoverage — universe: {uni_sz}, "
            f"evaluated daily: {len(evaluated_daily)}, "
            f"evaluated 5m: {len(evaluated_5m)}, "
            f"kept: {len(candidates)}"
        )

    return df.reset_index(drop=True)


# -----------------------------
# Public API (unchanged signature)
# -----------------------------

def build_active_watchlist(limit_symbols: int | None = None, progress: bool = True) -> pd.DataFrame:
    """
    Build an 'active today' watchlist using Alpaca bars.

    Base filters:
      - MIN_AVG_VOL_20D (IEX-only volume unless using SIP)
      - MIN_RVOL
      - MIN_PRICE / MAX_PRICE
      - MIN_MARKET_CAP
      - EXCHANGES (if set)
      - SYMBOL_UNIVERSE (if set)

    Optional "crossed today" SMA filter (if S.SMA_PERIODS is non-empty):
      - Compute DAILY SMA levels from completed days (exclude today)
      - Check today's 5-minute bars for an intraday cross vs those fixed levels
      - Direction controlled by S.SMA_DIRECTION in {"above","below","either"} (default "either")
      - Optional HA run requirement (5 flat-bottom for bullish / 5 flat-top for bearish) if S.REQUIRE_HA_RUN=True
    """
    # constants for sparse multi-symbol fallbacks (configurable via settings)
    SPARSE_FRACTION = getattr(S, "SPARSE_5M_FRACTION", 0.25)
    MIN_EXPECTED = getattr(S, "MIN_5M_EXPECTED_BATCH", 10)

    # 1) assets
    pre = _fetch_and_filter_assets(progress, limit_symbols)
    if not pre:
        if progress:
            print("No assets after pre-bar filters (check EXCHANGES / SYMBOL_UNIVERSE / MIN_MARKET_CAP).")
        return pd.DataFrame()

    sym_to_mcap = {a.symbol: a.market_cap for a in pre}
    symbols: List[str] = [a.symbol for a in pre]

    # Determine whether to allow prev-day fallback for intraday 5m:
    # Wenn Markt offen -> immer heutige Session verwenden (kein Fallback).
    # Wenn Markt zu -> erlaube Fallback auf letzten verfügbaren Tag.
    allow_prev_day_intraday = not is_market_open()
    if progress:
        print(f"Intraday 5m fallback to prior session: {allow_prev_day_intraday}")
    market_hours = fetch_market_hours_today()
    hours_cache: dict = {}

    # knobs
    sma_periods = tuple(getattr(S, "SMA_PERIODS", ()))
    sma_direction = getattr(S, "SMA_DIRECTION", "either").lower().strip()
    require_ha   = bool(getattr(S, "REQUIRE_HA_RUN", False))
    ha_n         = int(getattr(S, "HA_FLAT_N", 5))
    ha_eps       = float(getattr(S, "HA_EPS", 1e-6))

    candidates: List[Tuple[str, int, float, int, float, float | None, str]] = []
    evaluated_daily: set = set()
    evaluated_5m: set = set()

    # 2) batches
    n = len(symbols)
    total_batches = max(1, (n + S.BATCH_SIZE - 1) // S.BATCH_SIZE)

    for i in range(0, n, S.BATCH_SIZE):
        batch = symbols[i: i + S.BATCH_SIZE]

        # 2a) daily with fallback
        daily_data = _fetch_daily_with_fallback(batch, S.FEED, progress, SPARSE_FRACTION, MIN_EXPECTED)
        evaluated_daily.update(daily_data.keys())

        # 2b) 5m with fallback (only if SMA filtering is requested)
        intraday_5m: Dict[str, pd.DataFrame] = {}
        if sma_periods:
            intraday_5m = _fetch_5m_with_fallback(
                list(daily_data.keys()),
                S.FEED,
                progress,
                SPARSE_FRACTION,
                MIN_EXPECTED,
                allow_prev_day=allow_prev_day_intraday,
                market_hours=market_hours,
                hours_cache=hours_cache,
            )
            evaluated_5m.update(intraday_5m.keys())

            # debug: which symbols still lack 5m
            if progress and sma_periods:
                missing_5m = [s for s in daily_data.keys() if s not in intraday_5m or intraday_5m[s].empty]
                if missing_5m:
                    preview = ", ".join(missing_5m[:10])
                    suffix = " ..." if len(missing_5m) > 10 else ""
                    print(f"No 5m data for: {preview}{suffix}")

        # 2c) evaluate each symbol
        for sym, df_daily in daily_data.items():
            if df_daily is None or df_daily.empty:
                continue

            df5 = intraday_5m.get(sym) if sma_periods else None
            keep, row = _evaluate_symbol(
                sym=sym,
                df_daily=df_daily,
                df5_today=df5,
                sma_periods=sma_periods,
                sma_direction=sma_direction,
                require_ha=require_ha,
                ha_n=ha_n,
                ha_eps=ha_eps,
                progress=progress,
            )
            if keep and row is not None:
                # add market cap (kept from earlier)
                row = (row[0], row[1], row[2], row[3], row[4], sym_to_mcap.get(sym), row[6])
                candidates.append(row)

        # progress log per batch
        if progress:
            print(
                f"Batch {(i // S.BATCH_SIZE) + 1}/{total_batches}: "
                f"daily={len(daily_data)} "
                f"intraday5m={(len(intraday_5m) if sma_periods else 0)} "
                f"kept={len(candidates)}"
            )
            print(f"Processed batch {(i // S.BATCH_SIZE) + 1}/{total_batches}  (matches so far: {len(candidates)})")

    # 3) finalize DF
    return _finalize_results(candidates, symbols, evaluated_daily, evaluated_5m, progress)
