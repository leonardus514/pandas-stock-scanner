from .models import Asset
from . import settings as S
import pandas as pd


# --- asset-level (pre-bars) ---
def keep_tradable(a: Asset) -> bool:
    return a.tradable and bool(a.symbol)


def keep_exchange(a: Asset) -> bool:
    return (not S.EXCHANGES) or (a.exchange in S.EXCHANGES)

def keep_symbol(a: 'Asset') -> bool:
    """Keep only if in SYMBOL_UNIVERSE (if it's defined)."""
    allowed = getattr(S, "SYMBOL_UNIVERSE", set())
    return (not allowed) or (a.symbol in allowed)

def keep_market_cap(a: Asset) -> bool:
    if S.MIN_MARKET_CAP is None:
        return True
    mc = a.market_cap or 0.0
    return mc >= S.MIN_MARKET_CAP


# --- bar-level (post-bars) ---
def has_liquidity(avg20: int) -> bool:
    return avg20 >= S.MIN_AVG_VOL_20D


def meets_rvol(rvol: float) -> bool:
    return rvol >= S.MIN_RVOL


def meets_price(px: float) -> bool:
    if px < S.MIN_PRICE:
        return False
    if S.MAX_PRICE is not None and px > S.MAX_PRICE:
        return False
    return True

def passes_intraday_vol_floor(
    df5: pd.DataFrame,
    min_per_bar: int = 1000,
    allow_fraction: float = 0.0,
    rth_only: bool = False,
    rth_open: pd.Timestamp | None = None,
    rth_close: pd.Timestamp | None = None,
    return_details: bool = False,
) -> bool | tuple[bool, dict]:
    """
    True if the fraction of 5m bars with volume < min_per_bar is <= allow_fraction.
    If return_details=True, returns (ok, details_dict) with info about the first failing bar.
    If rth_only=True, filters bars to Regular Trading Hours (09:30–16:00 ET) before checking.
    """
    if df5 is None or df5.empty or "volume" not in df5 or "time" not in df5:
        return (False, {"reason": "no_data"}) if return_details else False

    df = df5.copy()

    # Convert UTC timestamps to Eastern Time (Alpaca bars are UTC)
    if not pd.api.types.is_datetime64_any_dtype(df["time"]):
        df["time"] = pd.to_datetime(df["time"], utc=True)
    elif df["time"].dt.tz is None:
        df["time"] = df["time"].dt.tz_localize("UTC")

    df["time_et"] = df["time"].dt.tz_convert("America/New_York")

    # ✅ Filter to Regular Trading Hours if requested
    if rth_only:
        #print(rth_open, rth_close)
        if rth_open is not None and rth_close is not None:
            rth_mask = (df["time_et"] >= rth_open) & (df["time_et"] < rth_close)
        else:
            rth_mask = (
                (df["time_et"].dt.time >= pd.to_datetime("09:30").time()) &
                (df["time_et"].dt.time < pd.to_datetime("16:00").time())
            )
        df = df.loc[rth_mask]

    total = len(df)
    if total == 0:
        return (False, {"reason": "no_data_after_rth_filter"}) if return_details else False

    low_mask = (df["volume"].astype(float) < float(min_per_bar))
    low_count = int(low_mask.sum())
    low_fraction = low_count / total
    ok = low_fraction <= float(allow_fraction)

    details = {
        "min_per_bar": int(min_per_bar),
        "allow_fraction": float(allow_fraction),
        "total": int(total),
        "low_count": int(low_count),
        "low_fraction": float(low_fraction),
        "reason": "ok" if ok else "low_volume_bars_exceed_allowance",
        "first_low_ts": None,
        "first_low_vol": None,
    }

    if low_count > 0:
        idx = low_mask.to_numpy().argmax()
        details["first_low_ts"] = df["time_et"].iloc[idx]
        details["first_low_vol"] = float(df["volume"].iloc[idx])

    return (ok, details) if return_details else ok
