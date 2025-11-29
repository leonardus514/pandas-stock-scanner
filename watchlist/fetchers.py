from datetime import datetime, timedelta, timezone
from typing import Dict, List
import pandas as pd
import requests
from .models import Asset
from . import settings as S
from config import ALPACA_DATA, HEADERS
try:
    from config import ALPACA_TRADE
except Exception:
    # fallback to paper trading API if not provided
    ALPACA_TRADE = "https://paper-api.alpaca.markets/v2"

# Reuse TCP connections + light retries
session = requests.Session()
adapter = requests.adapters.HTTPAdapter(pool_connections=50, pool_maxsize=50, max_retries=3)
session.mount("https://", adapter)
session.mount("http://", adapter)

def fetch_clock() -> dict | None:
    """Return Alpaca market clock payload or None on error."""
    url = f"{ALPACA_TRADE}/clock"
    try:
        r = session.get(url, headers=HEADERS, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None

def is_market_open() -> bool:
    """True if Alpaca reports the market is open (RTH)."""
    clock = fetch_clock()
    if not clock:
        return False
    return bool(clock.get("is_open", False))

def fetch_market_hours_for(day: datetime.date) -> dict:
    """
    Return market hours (ET) for a given date.
    Keys:
      - rth_open, rth_close
      - pre_open (default 04:00 ET), post_close (default rth_close)
      - date (ET date == day)
    Uses Alpaca calendar for RTH times; falls back to 09:30-16:00 ET if missing.
    """
    tz = "America/New_York"
    pre_open = pd.Timestamp(f"{day} 04:00").tz_localize(tz)
    rth_open = pd.Timestamp(f"{day} 09:30").tz_localize(tz)
    rth_close = pd.Timestamp(f"{day} 16:00").tz_localize(tz)
    url = f"{ALPACA_TRADE}/calendar"
    try:
        r = session.get(url, headers=HEADERS, params={"start": day.isoformat(), "end": day.isoformat()}, timeout=10)
        r.raise_for_status()
        data = r.json() or []
        if isinstance(data, list) and data:
            rec = data[0]
            o = rec.get("open")
            c = rec.get("close")
            if o:
                rth_open = pd.Timestamp(f"{day} {o}").tz_localize(tz)
            if c:
                rth_close = pd.Timestamp(f"{day} {c}").tz_localize(tz)
    except Exception:
        pass
    post_close = rth_close
    return {
        "date": day,
        "pre_open": pre_open,
        "rth_open": rth_open,
        "rth_close": rth_close,
        "post_close": post_close,
    }

def fetch_market_hours_today() -> dict:
    """Convenience wrapper for today's date."""
    today_et = pd.Timestamp.utcnow().tz_convert("America/New_York").date()
    return fetch_market_hours_for(today_et)

def fetch_calendar_today() -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    """
    Return (open_et, close_et) for today's session from Alpaca calendar.
    Falls back to (09:30, 16:00) ET if unavailable.
    """
    today = datetime.now(timezone.utc).date()
    url = f"{ALPACA_TRADE}/calendar"
    try:
        r = session.get(
            url,
            headers=HEADERS,
            params={"start": today.isoformat(), "end": today.isoformat()},
            timeout=10,
        )
        r.raise_for_status()
        data = r.json() or []
        if isinstance(data, list) and data:
            rec = data[0]
            open_str = rec.get("open")
            close_str = rec.get("close")
            tz = "America/New_York"
            open_ts = pd.Timestamp(f"{today} {open_str}").tz_localize(tz) if open_str else None
            close_ts = pd.Timestamp(f"{today} {close_str}").tz_localize(tz) if close_str else None
            return open_ts, close_ts
    except Exception:
        pass
    # fallback default RTH window
    tz = "America/New_York"
    open_ts = pd.Timestamp(f"{today} 09:30").tz_localize(tz)
    close_ts = pd.Timestamp(f"{today} 16:00").tz_localize(tz)
    return open_ts, close_ts


def fetch_assets() -> List[Asset]:
    """Fetch all active, tradable US equities (no heavy filtering here)."""
    url = f"{ALPACA_TRADE}/assets"
    r = requests.get(
        url,
        headers=HEADERS,
        params={"status": "active", "asset_class": "us_equity"},
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list):
        return []

    assets: List[Asset] = []
    for a in data:
        if not isinstance(a, dict):
            continue
        assets.append(
            Asset(
                symbol=a.get("symbol", ""),
                exchange=(a.get("exchange") or "").upper() or None,
                tradable=bool(a.get("tradable", True)),
                market_cap=a.get("market_cap"),  # may be None
            )
        )
    return assets


def fetch_daily_bars_batch(symbols: List[str], feed: str) -> Dict[str, pd.DataFrame]:
    """Daily bars for many symbols in one call (1D timeframe) with pagination."""
    if not symbols:
        return {}

    url = f"{ALPACA_DATA}/stocks/bars"
    end = datetime.now(timezone.utc) - timedelta(minutes=20)  # avoid live/partial
    start = end - timedelta(days=S.LOOKBACK_DAYS)

    base_params = {
        "symbols": ",".join(symbols),
        "timeframe": S.TIMEFRAME,
        "start": start.isoformat().replace("+00:00", "Z"),
        "end": end.isoformat().replace("+00:00", "Z"),
        "limit": 1000,
        "feed": feed,
        "adjustment": "split",
    }

    out: Dict[str, pd.DataFrame] = {}
    token = None

    while True:
        params = dict(base_params)
        if token:
            params["page_token"] = token

        # debug: show feed and key request params
        #print(f"[DEBUG] daily fetch feed={feed} symbols={symbols[:5]}{'...' if len(symbols)>5 else ''} params={ {k: params[k] for k in ['timeframe','start','end','feed','limit']} }")

        r = session.get(url, headers=HEADERS, params=params, timeout=60)
        if r.status_code == 403 and feed == "sip":
            return fetch_daily_bars_batch(symbols, "iex")
        r.raise_for_status()

        payload = r.json() or {}
        bars = payload.get("bars", {}) or {}

        for sym, rows in bars.items():
            if not rows:
                continue
            df = pd.DataFrame(rows).rename(columns={
                "t": "time", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume",
            })
            if df.empty:
                continue
            df["time"] = pd.to_datetime(df["time"], utc=True)
            df = df[["time", "open", "high", "low", "close", "volume"]]
            # merge page into symbol frame
            out[sym] = (
                pd.concat([out[sym], df]).drop_duplicates(subset="time").sort_values("time")
                if sym in out else df
            )

        token = payload.get("next_page_token")
        if not token:
            break

    return out



def _session_bounds_utc(day_utc: datetime) -> tuple[datetime, datetime]:
    """
    Return [start,end) bounds in UTC that fully cover the calendar day.
    We use midnight-to-midnight in UTC; Alpaca will return bars for that day.
    """
    start = day_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    end   = start + timedelta(days=1)
    return start, end


def _fetch_5m_for_day(symbols: List[str], feed: str, day_utc: datetime) -> Dict[str, pd.DataFrame]:
    if not symbols:
        return {}

    url = f"{ALPACA_DATA}/stocks/bars"
    start, end = _session_bounds_utc(day_utc)

    base_params = {
        "symbols": ",".join(symbols),
        "timeframe": "5Min",
        "start": start.isoformat().replace("+00:00", "Z"),
        "end": end.isoformat().replace("+00:00", "Z"),
        "limit": 1000,
        "feed": feed,
        "adjustment": "split",
    }

    out: Dict[str, pd.DataFrame] = {}
    token = None

    while True:
        params = dict(base_params)
        if token:
            params["page_token"] = token

        # debug: show feed and key request params
        #print(f"[DEBUG] 5m fetch feed={feed} symbols={symbols[:5]}{'...' if len(symbols)>5 else ''} params={ {k: params[k] for k in ['timeframe','start','end','feed','limit']} }")

        r = session.get(url, headers=HEADERS, params=params, timeout=60)
        if r.status_code == 403 and feed == "sip":
            return _fetch_5m_for_day(symbols, "iex", day_utc)
        r.raise_for_status()

        payload = r.json() or {}
        bars = payload.get("bars", {}) or {}

        for sym, rows in bars.items():
            if not rows:
                continue
            df = pd.DataFrame(rows).rename(columns={
                "t": "time", "o": "open", "h": "high", "l": "low", "c": "close", "v": "volume",
            })
            if df.empty:
                continue
            df["time"] = pd.to_datetime(df["time"], utc=True)
            df = df[["time", "open", "high", "low", "close", "volume"]]
            out[sym] = (
                pd.concat([out[sym], df]).drop_duplicates(subset="time").sort_values("time")
                if sym in out else df
            )

        token = payload.get("next_page_token")
        if not token:
            break

    return out



def fetch_today_5m_bars_batch(symbols: List[str], feed: str, allow_fallback: bool = True, start_from_prev_day: bool = False) -> Dict[str, pd.DataFrame]:
    """
    Fetch 5-minute bars for the most recent available regular session:
      - Try today first (unless start_from_prev_day=True)
      - If empty (weekend/holiday), step backward up to FALLBACK_5M_BACKDAYS
    If allow_fallback is False, only attempt today and return whatever is found (even empty).
    If start_from_prev_day is True, skip "today" and start from yesterday.
    """
    if not symbols:
        return {}

    now_utc = datetime.now(timezone.utc)

    # Try target day, then step back day-by-day
    backdays = int(getattr(S, "FALLBACK_5M_BACKDAYS", 5))
    min_expected = int(getattr(S, "MIN_5M_EXPECTED", 5))

    start_offset = 1 if start_from_prev_day else 0

    for d in range(start_offset, max(1, backdays) + 1):
        if d > 0 and not allow_fallback:
            break
        day = now_utc - timedelta(days=d)
        data = _fetch_5m_for_day(symbols, feed, day)
        if not allow_fallback:
            return data
        # consider it a valid session if we got data for at least `min_expected` symbols
        if len(data) >= min_expected:
            return data
        # As a softer check, if we got any data at all, accept it
        if len(data) > 0 and d > 0:
            return data

    # nothing found in the window
    return {}
