# watchlist/core.py (new file)
from dataclasses import dataclass, field
from typing import Dict, List, Iterable, Callable
import pandas as pd

from .fetchers import fetch_assets, fetch_daily_bars_batch, fetch_today_5m_bars_batch, is_market_open, fetch_market_hours_today, fetch_market_hours_for
from .filters import keep_tradable, keep_exchange, keep_market_cap, keep_symbol
from . import settings as S

@dataclass
class SymbolContext:
    symbol: str
    market_cap: float | None
    df_daily: pd.DataFrame
    df_5m: pd.DataFrame | None  # may be None if no intraday fetch or no SMA logic


@dataclass
class UniverseSnapshot:
    symbols: List[str]
    contexts: Dict[str, SymbolContext]  # symbol -> data
    evaluated_daily: set[str]
    evaluated_5m: set[str]
    benchmarks: Dict[str, pd.DataFrame] = field(default_factory=dict)
    benchmarks_5m: Dict[str, pd.DataFrame] = field(default_factory=dict)
    market_hours: dict | None = field(default_factory=dict)
    market_hours_cache: dict | None = field(default_factory=dict)

def build_universe_snapshot(limit_symbols: int | None = None,
                            progress: bool = True) -> UniverseSnapshot:
    from .build import _fetch_and_filter_assets, _fetch_daily_with_fallback, _fetch_5m_with_fallback

    # 1) assets (same as before)
    pre = _fetch_and_filter_assets(progress, limit_symbols)
    if not pre:
        if progress:
            print("No assets after pre-bar filters.")
        return UniverseSnapshot([], {}, set(), set())

    sym_to_mcap = {a.symbol: a.market_cap for a in pre}
    symbols: List[str] = [a.symbol for a in pre]

    sma_periods = tuple(getattr(S, "SMA_PERIODS", ()))
    need_intraday = bool(sma_periods) or (
        getattr(S, "MIN_RRS_5M_STRONG", None) is not None
        or getattr(S, "MAX_RRS_5M_WEAK", None) is not None
    )
    SPARSE_FRACTION = getattr(S, "SPARSE_5M_FRACTION", 0.25)
    MIN_EXPECTED = getattr(S, "MIN_5M_EXPECTED_BATCH", 10)

    evaluated_daily: set = set()
    evaluated_5m: set = set()
    contexts: Dict[str, SymbolContext] = {}
    benchmarks: Dict[str, pd.DataFrame] = {}
    benchmarks_5m: Dict[str, pd.DataFrame] = {}

    # Decide whether to allow prev-day fallback for intraday:
    # Market open -> use today's session (no fallback). Market closed -> allow fallback.
    allow_prev_day_intraday = not is_market_open()
    if progress:
        print(f"Intraday 5m fallback to prior session: {allow_prev_day_intraday}")
    market_hours = fetch_market_hours_today()
    hours_cache: dict = {}

    # fetch benchmarks (e.g., SPY) once per run
    bench_syms = [b for b in getattr(S, "BENCHMARK_SYMBOLS", ("SPY",)) if b]
    if bench_syms:
        bench_data = _fetch_daily_with_fallback(
            bench_syms, S.FEED, progress, sparse_fraction=0.0, min_expected=1
        )
        benchmarks = {sym: df for sym, df in bench_data.items() if df is not None and not df.empty}
        if need_intraday:
            # also fetch intraday 5m for benchmarks (for intraday RRS)
            bench_5m_data = _fetch_5m_with_fallback(
                bench_syms, S.FEED, progress, sparse_fraction=0.0, min_expected=1,
                allow_prev_day=allow_prev_day_intraday, market_hours=market_hours, hours_cache=hours_cache
            )
            # adjust per-session market hours if fallback session differs
            if bench_5m_data:
                adj: Dict[str, pd.DataFrame] = {}
                for sym, df in bench_5m_data.items():
                    if df is None or df.empty:
                        continue
                    df = df.copy()
                    df["time_et"] = pd.to_datetime(df["time"], utc=True).dt.tz_convert("America/New_York")
                    session_date = df["time_et"].dt.date.max()
                    hours = market_hours
                    if session_date != market_hours.get("date"):
                        try:
                            hours = fetch_market_hours_for(session_date)
                        except Exception:
                            hours = market_hours
                    start_ts = hours.get("pre_open")
                    end_ts = hours.get("rth_close")
                    if start_ts is not None:
                        df = df[df["time_et"] >= start_ts]
                    if end_ts is not None:
                        df = df[df["time_et"] <= end_ts]
                    adj[sym] = df.drop(columns=["time_et"])
                bench_5m_data = adj
            benchmarks_5m = {sym: df for sym, df in bench_5m_data.items() if df is not None and not df.empty}
        if progress:
            fetched = ", ".join(sorted(benchmarks.keys())) or "none"
            fetched5 = ", ".join(sorted(benchmarks_5m.keys())) or "none"
            print(f"Benchmarks fetched: {len(benchmarks)}/{len(bench_syms)} ({fetched}); 5m: {fetched5}")

    n = len(symbols)
    total_batches = max(1, (n + S.BATCH_SIZE - 1) // S.BATCH_SIZE)

    for i in range(0, n, S.BATCH_SIZE):
        batch = symbols[i: i + S.BATCH_SIZE]

        # daily
        daily_data = _fetch_daily_with_fallback(batch, S.FEED, progress,
                                                SPARSE_FRACTION, MIN_EXPECTED)
        evaluated_daily.update(daily_data.keys())

        # intraday if needed
        intraday_5m: Dict[str, pd.DataFrame] = {}
        if need_intraday:
            intraday_5m = _fetch_5m_with_fallback(list(daily_data.keys()), S.FEED,
                                                  progress, SPARSE_FRACTION, MIN_EXPECTED,
                                                  allow_prev_day=allow_prev_day_intraday,
                                                  market_hours=market_hours,
                                                  hours_cache=hours_cache)
            evaluated_5m.update(intraday_5m.keys())

        for sym, df_daily in daily_data.items():
            if df_daily is None or df_daily.empty:
                continue

            df5 = intraday_5m.get(sym)
            contexts[sym] = SymbolContext(
                symbol=sym,
                market_cap=sym_to_mcap.get(sym),
                df_daily=df_daily,
                df_5m=df5,
            )

        if progress:
            print(
                f"Batch {(i // S.BATCH_SIZE) + 1}/{total_batches}: "
                f"daily={len(daily_data)} intraday5m={(len(intraday_5m) if sma_periods else 0)}"
            )

    return UniverseSnapshot(
        symbols=list(contexts.keys()),
        contexts=contexts,
        evaluated_daily=evaluated_daily,
        evaluated_5m=evaluated_5m,
        benchmarks=benchmarks,
        benchmarks_5m=benchmarks_5m,
        market_hours=market_hours,
        market_hours_cache=hours_cache,
    )
