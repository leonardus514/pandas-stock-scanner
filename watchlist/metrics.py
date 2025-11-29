from typing import Dict, Iterable, List, Optional, Tuple
import numpy as np
import pandas as pd

EPS = 1e-6
HA_EPS = 1e-6

# ----------------------------
# Average Volume 20days + RVOL metrics
# ----------------------------
def compute_avgvol20_and_rvol(df: pd.DataFrame) -> Tuple[int, float]:
    """
    Returns (avg_vol_20d_excl_today and rvol) using last 20 full days.
    If not enough history, returns (0, 0.0).
    """
    if len(df) < 21:
        return 0, 0.0

    hist_vol = df["volume"].iloc[:-1].tail(20)  # exclude latest (potentially partial)
    if len(hist_vol) < 20:
        return 0, 0.0

    avg20 = float(hist_vol.mean())
    today_vol = float(df["volume"].iloc[-1])
    rvol = (today_vol / avg20) if avg20 > 0 else 0.0
    return int(avg20), float(rvol)

# ----------------------------
# Daily SMA helpers
# ----------------------------
def daily_sma_levels_excl_today(df_daily: pd.DataFrame, periods: Iterable[int]) -> Dict[int, float]:
    """
    Return {period: SMA_value} computed on CLOSES EXCLUDING today.
    Requires at least 'period' completed daily bars.
    """
    out: Dict[int, float] = {}
    closes = df_daily["close"].iloc[:-1]
    for p in periods:
        if p and len(closes) >= p:
            out[p] = float(closes.rolling(p, min_periods=p).mean().iloc[-1])
    return out

def crossed_intraday_today_vs_level(df_5m_today: pd.DataFrame, level: float) -> Tuple[bool, bool]:
    """
    Did today's 5-min closes cross a fixed level?
      bullish: close crosses from <= level to > level
      bearish: close crosses from >= level to < level
    """
    if df_5m_today is None or df_5m_today.empty or "close" not in df_5m_today:
        return False, False
    c = df_5m_today["close"].astype(float).to_numpy()
    if len(c) < 2:
        return False, False
    prev, curr = c[:-1], c[1:]
    bull = ((prev <= level + EPS) & (curr >  level + EPS)).any()
    bear = ((prev >= level - EPS) & (curr <  level - EPS)).any()
    return bool(bull), bool(bear)

def detect_sma_crosses_today(
    df_daily: pd.DataFrame,
    df5_today: pd.DataFrame,
    periods: Iterable[int],
    direction: str = "either",
) -> Tuple[bool, List[str], bool, bool]:
    """
    Detect intraday (5m) SMA crosses vs daily SMA levels (computed excl today).

    Returns:
      keep, tags, bull_hit, bear_hit
    where:
      - keep: whether any cross in the requested direction(s) occurred
      - tags: like ["50↑","200↓"]
      - bull_hit: at least one bullish cross occurred
      - bear_hit: at least one bearish cross occurred
    """
    levels = daily_sma_levels_excl_today(df_daily, periods)
    if not levels:
        return False, [], False, False
    direction = (direction or "either").lower().strip()

    tags: List[str] = []
    bull_hit = bear_hit = False

    for p in sorted(levels.keys()):
        bull, bear = crossed_intraday_today_vs_level(df5_today, levels[p])
        if direction == "above":
            if bull:
                bull_hit = True; tags.append(f"{p}\u2191")
        elif direction == "below":
            if bear:
                bear_hit = True; tags.append(f"{p}\u2193")
        else:  # either
            if bull:
                bull_hit = True; tags.append(f"{p}\u2191")
            if bear:
                bear_hit = True; tags.append(f"{p}\u2193")

    keep = len(tags) > 0
    return keep, tags, bull_hit, bear_hit

# ----------------------------
# Heikin-Ashi + flat-run
# ----------------------------
def heikin_ashi(df5: pd.DataFrame) -> pd.DataFrame:
    """Build Heikin-Ashi candles from regular 5m OHLCV."""
    o = df5["open"].astype(float).to_numpy()
    h = df5["high"].astype(float).to_numpy()
    l = df5["low"].astype(float).to_numpy()
    c = df5["close"].astype(float).to_numpy()

    ha_close = (o + h + l + c) / 4.0
    ha_open = np.empty_like(ha_close)
    ha_open[0] = (o[0] + c[0]) / 2.0
    for i in range(1, len(ha_open)):
        ha_open[i] = (ha_open[i-1] + ha_close[i-1]) / 2.0

    ha_high = np.maximum.reduce([h, ha_open, ha_close])
    ha_low  = np.minimum.reduce([l, ha_open, ha_close])

    out = df5.copy()
    out["ha_open"], out["ha_close"], out["ha_high"], out["ha_low"] = ha_open, ha_close, ha_high, ha_low
    return out

def _restrict_to_rth(ha: pd.DataFrame) -> pd.DataFrame:
    """
    Restrict a DataFrame with a 'time' column (UTC) to Regular Trading Hours
    09:30–16:00 America/New_York.
    """
    if "time" not in ha.columns or ha.empty:
        return ha

    df = ha.copy()

    # Ensure tz-aware UTC
    if not pd.api.types.is_datetime64_any_dtype(df["time"]):
        df["time"] = pd.to_datetime(df["time"], utc=True)
    elif df["time"].dt.tz is None:
        df["time"] = df["time"].dt.tz_localize("UTC")

    time_et = df["time"].dt.tz_convert("America/New_York")
    t = time_et.dt.time

    rth_start = pd.to_datetime("09:30").time()
    rth_end   = pd.to_datetime("16:00").time()

    mask = (t >= rth_start) & (t < rth_end)
    return df.loc[mask]

def has_flat_top_sequence(ha: pd.DataFrame, n: int = 5, eps: float = 1e-3) -> Tuple[bool, Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """Flat top = no upper wick => ha_high == max(ha_open, ha_close) within eps."""
    if "time" in ha.columns:
        ha = ha.sort_values("time")
        # NEW: restrict to Regular Trading Hours only
        ha = _restrict_to_rth(ha)

    if ha.empty:
        return False, None, None

    top = np.maximum(ha["ha_open"].to_numpy(dtype=float), ha["ha_close"].to_numpy(dtype=float))
    cond = (ha["ha_high"].to_numpy(dtype=float) - top)
    idx = (np.abs(cond) <= eps).astype(int)
    if len(idx) < n:
        return False, None, None
    run = np.convolve(idx, np.ones(n, dtype=int), mode="valid")
    if not (run == n).any():
        return False, None, None
    pos = int(np.argmax(run == n))
    return True, pd.Timestamp(ha["time"].iloc[pos]), pd.Timestamp(ha["time"].iloc[pos + n - 1])

def has_flat_bottom_sequence(ha: pd.DataFrame, n: int = 5, eps: float = 1e-3) -> Tuple[bool, Optional[pd.Timestamp], Optional[pd.Timestamp]]:
    """Flat bottom = no lower wick => min(ha_open, ha_close) == ha_low within eps."""
    if "time" in ha.columns:
        ha = ha.sort_values("time")
        # NEW: restrict to Regular Trading Hours only
        ha = _restrict_to_rth(ha)

    if ha.empty:
        return False, None, None

    bot = np.minimum(ha["ha_open"].to_numpy(dtype=float), ha["ha_close"].to_numpy(dtype=float))
    cond = (bot - ha["ha_low"].to_numpy(dtype=float))
    idx = (np.abs(cond) <= eps).astype(int)
    if len(idx) < n:
        return False, None, None
    run = np.convolve(idx, np.ones(n, dtype=int), mode="valid")
    if not (run == n).any():
        return False, None, None
    pos = int(np.argmax(run == n))
    return True, pd.Timestamp(ha["time"].iloc[pos]), pd.Timestamp(ha["time"].iloc[pos + n - 1])

# ----------------------------
# Wick-Pierce Logic
# ----------------------------
def _find_cross_indices(c: np.ndarray, level: float) -> tuple[np.ndarray, np.ndarray]:
    """
    Return (bull_indices, bear_indices) for close[] crossing a fixed level.
    Indices refer to the bar where the cross is 'confirmed' (curr bar).
    """
    if len(c) < 2:
        return np.array([], dtype=int), np.array([], dtype=int)
    prev, curr = c[:-1], c[1:]
    bull = np.where((prev <= level + EPS) & (curr > level + EPS))[0] + 1
    bear = np.where((prev >= level - EPS) & (curr < level - EPS))[0] + 1
    return bull, bear


def _wick_pierces_level(o: float, h: float, l: float, c: float,
                        level: float, side: str, eps: float) -> bool:
    """
    True iff the wick touches/crosses level but the body does NOT include level.
    side in {"bull","bear"} means what *side* we expect the body to end up on
    after the cross.
    """
    # --- NEU: alles auf 2 Dezimalstellen runden ---
    #o = round(float(o), 2)
    #h = round(float(h), 2)
    #l = round(float(l), 2)
    #c = round(float(c), 2)
    #level = round(float(level), 2)

    # must encompass the level in the high-low range
    if not (l - eps <= level <= h + eps):
        return False

    body_lo = min(o, c)
    body_hi = max(o, c)

    if side == "bull":
        # body strictly above the level (no overlap)
        return body_lo >= level + eps
    else:  # side == "bear"
        # body strictly below the level (no overlap)
        return body_hi <= level - eps

def detect_piercing_wick_after_cross(
    df_daily: pd.DataFrame,
    df5_today: pd.DataFrame,
    periods: Iterable[int],
    direction: str = "either",
    lookahead: int = 12,
    eps: float = 1e-4,
    delay: int = 0,
    travel_pct: float = 0.0,
    lock_first_cross: bool = True,
    min_pierce_ts_by_side: Optional[dict[str, pd.Timestamp]] = None,
    require_same_side_ha: bool = True,
    # NEW: how many consecutive "clean separation" bars required after the cross
    min_separation_bars: int = 0,
) -> tuple[bool, list[str]]:
    """
    After an intraday cross vs daily SMA, search for a wick-only 'pierce' back into that SMA.

    Extra semantics:
      - delay is always counted from the cross bar (index i)
      - if travel_pct > 0, price must first travel that fraction away from the SMA
      - if min_separation_bars > 0, then BEFORE the pierce there must exist a run
        of at least `min_separation_bars` consecutive candles, after the cross,
        that are fully away from the SMA on the 'side' of the cross
        (bull: entire candle above; bear: entire candle below; no body or wick touch).
    """
    if df5_today is None or df5_today.empty:
        return False, []

    df5_today = df5_today.sort_values("time")
    levels = daily_sma_levels_excl_today(df_daily, periods)
    if not levels:
        return False, []

    # normalize per-side timestamps to tz-aware UTC
    if min_pierce_ts_by_side:
        normed: dict[str, Optional[pd.Timestamp]] = {}
        for side_key in ("bull", "bear"):
            ts = min_pierce_ts_by_side.get(side_key)
            if ts is None:
                normed[side_key] = None
                continue
            if not isinstance(ts, pd.Timestamp):
                ts = pd.Timestamp(ts)
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            else:
                ts = ts.tz_convert("UTC")
            normed[side_key] = ts
        min_pierce_ts_by_side = normed

    direction = (direction or "either").lower().strip()

    c = df5_today["close"].astype(float).to_numpy()
    o = df5_today["open"].astype(float).to_numpy()
    h = df5_today["high"].astype(float).to_numpy()
    l = df5_today["low"].astype(float).to_numpy()

    tags: list[str] = []

    for p in sorted(levels.keys()):
        lvl = levels[p]

        bull_idx, bear_idx = _find_cross_indices(c, lvl)
        allowed_bull = list(bull_idx) if direction in ("either", "above") else []
        allowed_bear = list(bear_idx) if direction in ("either", "below") else []

        idx_to_check: list[tuple[int, str]] = []
        if lock_first_cross:
            if allowed_bull:
                idx_to_check.append((allowed_bull[0], "bull"))
            if allowed_bear:
                idx_to_check.append((allowed_bear[0], "bear"))
            idx_to_check.sort(key=lambda t: t[0])
        else:
            idx_to_check = [(i, "bull") for i in allowed_bull] + [(i, "bear") for i in allowed_bear]

        # Precompute "clean separation" masks for this SMA level:
        # bull: entire candle above SMA (no touch) => low > lvl + eps
        # bear: entire candle below SMA (no touch) => high < lvl - eps
        above_no_touch = (l > lvl + eps)
        below_no_touch = (h < lvl - eps)

        for i, side in idx_to_check:
            found = False

            # 1) optional travel requirement (based on CLOSE)
            i_travel = i
            if travel_pct > 0.0:
                j_end = min(len(c) - 1, i + lookahead)
                i_travel = None
                if side == "bull":
                    threshold = lvl * (1.0 + abs(travel_pct))
                    for k in range(i, j_end + 1):
                        if c[k] >= threshold:
                            i_travel = k
                            break
                else:
                    threshold = lvl * (1.0 - abs(travel_pct))
                    for k in range(i, j_end + 1):
                        if c[k] <= threshold:
                            i_travel = k
                            break
                if i_travel is None:
                    # never travelled far enough -> no pierce allowed
                    continue

            # 2) search window after delay
            # delay is ALWAYS anchored to the CROSS bar `i`,
            # but we never allow a pierce on/before the travel bar.
            base_j0 = i + max(1, delay)
            if i_travel is not None:
                base_j0 = max(base_j0, i_travel + 1)

            j0 = min(base_j0, len(c) - 1)
            j1 = min(len(c) - 1, i + lookahead)
            if j1 < j0:
                continue

            cross_ts = df5_today["time"].iloc[i]

            side_min_ts = None
            if min_pierce_ts_by_side:
                side_min_ts = min_pierce_ts_by_side.get(side)

            # Require same-side HA and timestamp if configured
            if require_same_side_ha and (min_pierce_ts_by_side is not None) and (side_min_ts is None):
                continue

            # 3) Precompute where we have had enough "clean separation" so far
            #    (per side, after the cross).
            has_sep_up_to = None
            if min_separation_bars > 0:
                mask = above_no_touch if side == "bull" else below_no_touch
                has_sep_up_to = np.zeros(len(c), dtype=bool)
                run = 0
                # start counting separation after the cross bar
                for k in range(i + 1, len(c)):
                    if mask[k]:
                        run += 1
                    else:
                        run = 0
                    if run >= min_separation_bars:
                        has_sep_up_to[k] = True
                    # propagate "once true, stay true" forward
                    if k > 0 and has_sep_up_to[k - 1]:
                        has_sep_up_to[k] = True

            # 4) Wick-only pierce happening after:
            #    - HA run (side_min_ts), if required
            #    - travel_pct, if required
            #    - separation run (min_separation_bars), if required
            for j in range(j0, j1 + 1):
                pierce_ts = df5_today["time"].iloc[j]

                if side_min_ts is not None and pierce_ts < side_min_ts:
                    continue

                # enforce "separation run before pierce"
                if min_separation_bars > 0 and has_sep_up_to is not None:
                    # we want the separation run to be fully BEFORE the pierce candle,
                    # so check has_sep_up_to at j-1
                    if j == 0 or not has_sep_up_to[j - 1]:
                        continue

                if _wick_pierces_level(o[j], h[j], l[j], c[j], lvl, side, eps):
                    tags.append(
                        f"{p}{'↑' if side=='bull' else '↓'}⟂@{pierce_ts.strftime('%H:%M')} (cross@{cross_ts.strftime('%H:%M')})"
                    )
                    found = True
                    break

            if found:
                break

    return (len(tags) > 0), tags

def count_daily_sma_crosses(
    df_daily: pd.DataFrame,
    periods: Iterable[int],
    lookback_days: int = 20,
) -> Dict[int, Dict[str, int]]:
    """
    Count how many daily *cross events* occurred in the last `lookback_days`
    completed sessions (excludes today) for each SMA period.

    A cross is registered on day i when close[i] is on the opposite side of the
    SMA (computed EXCLUDING day i) compared with close[i-1] vs its own SMA
    (also excluding day i-1). We also split into up/down counts.

    Returns: {period: {"total": n, "up": u, "down": d}}
    """
    if df_daily is None or df_daily.empty or "close" not in df_daily:
        return {int(p): {"total": 0, "up": 0, "down": 0} for p in periods}

    closes = df_daily["close"].to_numpy(dtype=float)
    N = len(closes)
    # last completed day index (exclude “today”)
    last_complete = N - 2
    if last_complete < 1:
        return {int(p): {"total": 0, "up": 0, "down": 0} for p in periods}

    # window where we *register* crosses (last `lookback_days` completed days)
    i_start = max(1, last_complete - lookback_days + 1)   # inclusive
    i_end   = last_complete                                # inclusive

    out: Dict[int, Dict[str, int]] = {}
    # precompute rolling means EXCLUDING the current bar:
    # sma_prev[i] = mean of closes[ max(0, i-p) : i ] for each period p
    for p in sorted(set(int(x) for x in periods if x)):
        up = down = total = 0
        # We need at least p closes before day i to get a valid SMA_prev[i]
        # i must be >= p to have p prior closes
        for i in range(max(i_start, p), i_end + 1):
            # SMA used to evaluate day i: closes[i-p : i]
            sma_i = closes[i-p:i].mean() if i - p >= 0 else np.nan
            # SMA used to evaluate day i-1: closes[i-1-p : i-1]
            j = i - 1
            sma_j = closes[j-p:j].mean() if j - p >= 0 else np.nan
            if np.isnan(sma_i) or np.isnan(sma_j):
                continue

            prev_above = closes[j] > sma_j + EPS
            curr_above = closes[i] > sma_i + EPS
            prev_below = closes[j] < sma_j - EPS
            curr_below = closes[i] < sma_i - EPS

            crossed = (prev_above and curr_below) or (prev_below and curr_above)
            if not crossed:
                continue

            total += 1
            if curr_above:
                up += 1      # crossed up (bear->bull)
            elif curr_below:
                down += 1    # crossed down (bull->bear)

        out[p] = {"total": total, "up": up, "down": down}

    return out

def compute_atr(df: pd.DataFrame, length: int) -> Optional[float]:
    if len(df) < length + 1:
        return None
    h = df["high"].astype(float)
    l = df["low"].astype(float)
    c = df["close"].astype(float)
    prev_c = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    atr = tr.rolling(length, min_periods=length).mean()
    # mirror Pine atr(length)[1]: use the last *completed* value
    val = atr.iloc[-2] if len(atr) >= 2 else atr.iloc[-1]
    return float(val) if pd.notna(val) else None

def compute_vwap(df: pd.DataFrame) -> Optional[pd.Series]:
    """
    Compute running intraday VWAP series from OHLCV.

    Uses typical price ((high + low + close) / 3) weighted by volume with
    cumulative sums. Returns None if required columns are missing.
    """
    needed = {"high", "low", "close", "volume"}
    if not needed.issubset(df.columns):
        return None
    price = (df["high"].astype(float) + df["low"].astype(float) + df["close"].astype(float)) / 3.0
    vol = df["volume"].astype(float)
    vol_cum = vol.cumsum()
    # avoid divide-by-zero; mask zero cumulative volume
    vwap = (price * vol).cumsum() / vol_cum.replace({0.0: pd.NA})
    return vwap

def compute_prev_day_high_low(df: pd.DataFrame) -> tuple[Optional[float], Optional[float]]:
    """
    Return (yesterday_high, yesterday_low) from a daily OHLCV DataFrame.
    Expects at least two rows (yesterday + today). Returns (None, None) if
    insufficient data or required columns are missing.
    """
    if df is None or df.empty or len(df) < 2:
        return None, None
    if not {"high", "low"}.issubset(df.columns):
        return None, None
    prev = df.iloc[-2]
    return float(prev["high"]), float(prev["low"])

def compute_real_relative_strength(
    df_symbol: pd.DataFrame,
    df_bench: pd.DataFrame,
    length: int = 12,
) -> Optional[float]:
    if len(df_symbol) < length + 1 or len(df_bench) < length + 1:
        return None
    sym_close = df_symbol["close"].astype(float)
    bench_close = df_bench["close"].astype(float)
    sym_move = sym_close.iloc[-1] - sym_close.iloc[-(length + 1)]
    bench_move = bench_close.iloc[-1] - bench_close.iloc[-(length + 1)]
    sym_atr = compute_atr(df_symbol, length)
    bench_atr = compute_atr(df_bench, length)
    if not sym_atr or not bench_atr:
        return None
    power_index = bench_move / bench_atr
    return float((sym_move - power_index * sym_atr) / sym_atr)
