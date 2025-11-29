from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Asset:
    symbol: str
    exchange: Optional[str]
    tradable: bool
    market_cap: Optional[float]  # may be None if API omits it
