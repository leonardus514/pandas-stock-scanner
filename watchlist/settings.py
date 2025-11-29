# knobs & constants used across modules
from typing import Optional, Set

# Data feed: "iex" (free) or "sip" (paid). If SIP 403s, we auto-fallback to IEX.
FEED: str = "sip"

# Limit to specific exchanges (e.g., {"NYSE", "NASDAQ"}); empty set = all
#EXCHANGES: Set[str] = {"NYSE", "NASDAQ", "ARCA"}
EXCHANGES: Set[str] = set()

# Batch size for multi-symbol bar fetch
BATCH_SIZE: int = 150
# Thresholds for detecting sparse 5m batch responses (controls per-symbol retries)
SPARSE_5M_FRACTION: float = 0.25  # require at least this fraction of symbols to return 5m bars
MIN_5M_EXPECTED_BATCH: int = 10   # or at least this many symbols

# Filters you’ll actually tweak
MIN_AVG_VOL_20D: int = 10_000        # IEX-only volumes; start low, tune as you go
MIN_RVOL: float = 1.0                 # today’s vol vs 20-day avg (exclude today in the avg)
MIN_PRICE: float = 5.0                # latest close >= this
MAX_PRICE: Optional[float] = None     # e.g., 100.0 (None disables)
RETURN_ROWS: int = 30                 # number of rows to return
TIMEFRAME: str = "1D"

# Benchmarks for relative-strength comparisons
BENCHMARK_SYMBOLS: tuple[str, ...] = ("SPY",)

# Real Relative Strength defaults
RRS_LENGTH: int = 12
MIN_RRS_STRONG: float | None = 0.0   # keep if rrs >= this (set None to disable strong side)
MAX_RRS_WEAK: float | None = -0.2    # keep if rrs <= this (set None to disable weak side)
# Average RS/RW (daily) over a rolling window; set thresholds to None to disable
RRS_AVG_WINDOW_DAYS: int = 30
MIN_RRS_STRONG_AVG: float | None = None  # require avg RS >= this
MAX_RRS_WEAK_AVG: float | None = None    # require avg RS <= this

# Intraday (5m) Real Relative Strength defaults
RRS_5M_LENGTH: int = 12
MIN_RRS_5M_STRONG: float | None = 0.0   # keep if intraday rrs >= this (set None to disable strong side)
MAX_RRS_5M_WEAK: float | None = -0.2    # keep if intraday rrs <= this (set None to disable weak side)

# New: market cap minimum (set to 1_000 for $1k, but typically you’ll want $1B)
MIN_MARKET_CAP: Optional[float] = 1_000_000_000.0

# --- SMA break scanning ---
# Periods to check; empty tuple disables SMA filter
SMA_PERIODS: tuple[int, ...] = (50, 100, 200)

# Which break to include:
#   "above"  -> only bullish breaks (close crossed from below to above SMA)
#   "below"  -> only bearish breaks (close crossed from above to below SMA)
#   "either" -> any cross (bullish or bearish)
SMA_DIRECTION: str = "either"

# You need enough history for SMA200 + yesterday for cross detection.
# If you're below ~220 trading days of daily bars, bump this higher.
LOOKBACK_DAYS: int = 400  # was 90; raise to cover 200-SMA reliably

# --- Heikin-Ashi (HA) flat-run filter ---
# If False, we IGNORE the HA 5-bar flat-run requirement (only SMA cross is used).
REQUIRE_HA_RUN: bool = False   # set True to require HA confirmation

# Length and tolerance for "flat" runs (used only when REQUIRE_HA_RUN is True)
HA_FLAT_N: int = 5
HA_EPS: float = 1e-6
REQUIRE_HA_BEFORE_PIERCE: bool = False  # Require that the HA flat run (bottom for bull / top for bear) completes BEFORE a wick-pierce is allowed to qualify

# --- SMA wick-pierce confirmation (after cross) ---
REQUIRE_SMA_PIERCE: bool = False   # set True to require this check
PIERCE_LOOKAHEAD: int = 12         # bars to search after the cross
PIERCE_EPS: float = 1e-4           # tolerance for body vs SMA separation
PIERCE_DELAY: int = 0 
PIERCE_TRAVEL_PCT: float = 0.0     # Must travel this fraction away from SMA after the cross before pierce check

# How many days backward to try for a valid 5m session when today is closed
FALLBACK_5M_BACKDAYS: int = 5
# Consider the fetch “good” if we got 5m bars for at least this many symbols
MIN_5M_EXPECTED: int = 5

# Only check wick retests for the first cross side per SMA that day
PIERCE_LOCK_FIRST_CROSS: bool = True

# --- Intraday per-bar volume floor (5-minute bars) ---
MIN_5M_BAR_VOLUME: int = 1000      # exclude if any 5m bar has volume < this (0 disables)
ALLOW_LOW_VOL_FRACTION: float = 0.0  # allow up to this fraction of bars below the floor (0.0 = none)

# --- SMA “chop” filter on daily bars (exclude today) ---
SMA_CHOP_LOOKBACK_DAYS: int = 20   # how many completed days to inspect
MAX_SMA_CHOPS: int | None = None   # e.g., 2 -> drop if >2 crosses on ANY requested SMA

# How many consecutive bars after the cross must be
# fully away from the SMA (no touch by wick or body)
# before a wick pierce is allowed. 0 = disabled.
PIERCE_MIN_SEPARATION_BARS: int = 0

# Restrict scanning to a specific list of symbols (e.g. from TradingView)
# Empty set = all tradable equities
SYMBOL_UNIVERSE: set[str] = {
    "IVZ", "DECK", "BAH", "SNDX", "ALK", "COUR", "MXL", "SLM", "IBM", "CWK",
    "HAS", "GTX", "J", "WMB", "BJ", "WH", "INTC", "THC", "INTR", "OPEN", "ARLO",
    "LUMN", "FLG", "VAL", "OLLI", "MBLY", "GNTX", "FLYW", "NXT", "DIDIY", "MOH",
    "COHR", "BBAI", "LX", "ALB", "RHI", "EBC", "RLAY", "LITE", "SMPL", "ADTN",
    "ADMA", "ONON", "KURA", "FHB", "RVTY", "NEM", "TDOC", "AAL", "ABTC", "KGS",
    "CRCL", "SPOT", "VFC", "RDDT", "CTRI", "BLMN", "NRIX", "PAGS", "LUV", "F",
    "RMBS", "WAY", "EXPI", "ALHC", "AMTM", "AXL", "TTD", "COIN", "SOC", "CSTM",
    "REZI", "DKNG", "EVH", "YOU", "FTRE", "VTYX", "SNOW", "GH", "FBIN", "AMPL",
    "HAYW", "DAN", "LNW", "YMM", "BKR", "FND", "CZR", "SNDK", "COMP", "HXL",
    "STLD", "PBF", "MAT", "SON", "CENX", "WRBY", "PTLO", "RF", "ARVN", "SEDG",
    "WWW", "RJF", "NOV", "FLEX", "VSCO", "TXT", "FTI", "HP", "EVLV", "AA",
    "FSLR", "TNGX", "VRNS", "NVT", "TERN", "GRAB", "GLW", "JBL", "PK", "CFLT",
    "CRWD", "FSLY", "IONS", "CCL", "BRBR", "NUE", "HWM", "AMKR", "MU", "SPRY",
    "GSM", "LEG", "MODG", "PCOR", "VST", "TXG", "NXPI", "NCLH", "APH", "ADI",
    "INCY", "SGRY", "HLX", "CHWY", "ATI", "KBR", "PATH", "POET", "WT", "FRO",
    "CDNS", "TSLA", "Z", "RGEN", "HOUS", "STGW", "GAP", "PTON", "TOL", "RYN",
    "MCHP", "UNIT", "MKSI", "PRCT", "UPWK", "W", "LCID", "RUN", "ZS", "FLUT",
    "VLO", "ONDS", "GFS", "MCW", "LRCX", "TSCO", "RNG", "MTDR", "SMTC", "ALGM",
    "SLG", "SIRI", "OMF", "BILL", "GILT", "LC", "PEGA", "GMED", "PWR", "ICLR",
    "DK", "RCAT", "FINV", "PENG", "RNA", "LEGN", "DAL", "CWAN", "CWH", "MDB",
    "AMD", "OLN", "BRZE", "OVV", "DASH", "SDGR", "OUT", "BRKR", "FUTU", "ST",
    "OUST", "SHOP", "TDUP", "GPK", "VERI", "GO", "TECH", "WRD", "TTMI", "DOW",
    "GM", "SARO", "IMNM", "EQT", "UPST", "ABCL", "QBTS", "CEG", "RBRK", "HUT",
    "OGN", "BZ", "RIVN", "ESRT", "FRSH", "BMRN", "AUPH", "NTRA", "SGML", "VSTS",
    "IRDM", "BMBL", "SNAP", "ORIC", "SHLS", "KNX", "ENTG", "QS", "JHG", "ROKU",
    "CHYM", "GE", "NMRK", "IOT", "ARRY", "UNFI", "WVE", "M", "RVMD", "EQH",
    "ARWR", "OWL", "CART", "FLNC", "LYB", "ROIV", "EXE", "SWKS", "BKD", "RKT",
    "CMG", "MGNI", "MPW", "PSN", "VKTX", "RELY", "AES", "DV", "GTM", "JAMF",
    "SHOO", "HLF", "GS", "GEV", "NE", "FORM", "ATAT", "AFRM", "GKOS", "QDEL",
    "RRC", "KLAR", "XNCR", "QRVO", "UBER", "CNC", "HOMB", "ARX", "CRDO", "STX",
    "CIFR", "VSH", "REGN", "PONY", "NBIS", "BBY", "TIGR", "DG", "TER", "FLS",
    "LKNCY", "NOW", "OMC", "VRDN", "AVPT", "CROX", "HUN", "WIX", "TWST", "HOOD",
    "BBBY", "TRIP", "ENPH", "PTEN", "JBS", "ON", "CVNA", "GTES", "NVCR", "LYFT",
    "UDMY", "GPRE", "LAES", "UUUU", "KLAC", "SRPT", "PINS", "FWRG", "FBP",
    "SLDB", "CDW", "AESI", "GENI", "VIPS", "SLB", "ACI", "DYN", "ALKS", "AAON",
    "ENVX", "BX", "LION", "IART", "SMMT", "ELAN", "CMA", "XP", "URBN", "AAOI",
    "UWMC", "ACMR", "ASB", "IPG", "VIR", "ETN", "PCG", "EBAY", "MMM", "AROC",
    "FULT", "DXC", "PBI", "DAR", "UAL", "VLY", "CHTR", "QTWO", "PII", "LINE",
    "SGHC", "CDNA", "FLY", "TXN", "VNOM", "NTAP", "AXTA", "LBTYA", "APP", "SOFI",
    "BANC", "VRRM", "LEN", "APA", "FIVN", "MRP", "PLTR", "EMN", "ACHC", "FDX",
    "SHC", "QFIN", "AVTR", "COMM", "WBD", "WBS", "SMCI", "U", "QCOM", "NVDA",
    "PD", "NOG", "RUM", "QUBT", "COGT", "GME", "MRNA", "EYE", "GLBE", "PDD",
    "SG", "ESI", "IP", "AEO", "ETSY", "LMND", "CRBG", "FMC", "CRWV", "KMX",
    "AVGO", "IONQ", "NTRS", "CIEN", "CORZ", "VSAT", "RCL", "LZ", "SFM", "KODK",
    "FIGS", "OMI", "CNM", "XPRO", "ARE", "SSYS", "ASO", "ASAN", "LUNR", "IREN",
    "EOSE", "PR", "PENN", "STNE", "SBET", "RARE", "GPN", "QXO", "PUMP", "OS",
    "CPRX", "DXCM", "ARES", "EXPE", "DINO", "EQX", "PSTG", "DNOW", "CAVA", "TWLO",
    "AMAT", "DHI", "GDYN", "MYGN", "WDC", "BBIO", "VECO", "WHR", "GNRC", "TTI",
    "STT", "NN", "REAL", "BBWI", "XPO", "KD", "TPR", "SMR", "NOMD", "FNMA", "TNDM",
    "DHT", "CCJ", "MRVL", "PCAR", "GOGO", "LVS", "GEO", "DELL", "GDDY", "AQST",
    "SRAD", "SSRM", "TPG", "BE", "SBH", "GLNG", "WYNN", "OKTA", "OSCR", "TVTX",
    "WFC", "SW", "TTEK", "TGTX", "SAIL", "EL", "FUN", "KRMN", "KVYO", "BKU", "FOLD",
    "OCUL", "ARQT", "GT", "SM", "PNR", "AUR", "CNX", "DKS", "KDK", "XIFR", "TALO",
    "ATEC", "FCX", "RBLX", "RGTI", "TMHC", "BAM", "TOST", "CTRA", "NRG", "KSS",
    "JOBY", "ARDX", "TEM", "MRX", "HL", "S", "CRMD", "EYPT", "FIVE", "SEE", "NG",
    "CWEN", "CDE", "HIMX", "RDW", "AI", "CAT", "XERS", "LFST", "CERT", "IBKR",
    "ESTC", "DOCS", "MTSI", "RIOT", "ALAB", "DT", "NAGE", "HTZ", "DDOG", "OKLO",
    "CNK", "CRGY", "CG", "PAYO", "C", "COLD", "EH", "CCCS", "MGY", "TRVI", "PGY",
    "AUB", "MNKD", "XYZ", "ACAD", "OLMA", "APLD", "BAX", "MSTR", "CADE", "CRC",
    "OXLC", "LNC", "VSTM", "ELF", "CARG", "WTTR", "DRVN", "WSC", "RR", "ALKT",
    "APO", "CBSH", "LBRT", "FANG", "COF", "ABR", "AS", "VYX", "ADPT", "VRT",
    "TRGP", "ACHR", "FITB", "SONO", "PYPL", "IQV", "MUR", "BMNR", "CARR", "VNET",
    "BULL", "BSY", "WULF", "HALO", "DJT", "GLXY", "SEM", "CYTK", "BROS", "FMCC",
    "SOUN", "WEN", "NEOG", "SFNC", "TDC", "BLSH", "LSCC", "NET", "TEAM", "BIDU",
    "VERX", "MIR", "ALGN", "DVN", "FIGR", "VVV", "SPT", "JD", "IR", "MGM", "NIO",
    "DLO", "DNLI", "MARA", "HPQ", "AAP", "RYAN", "KTOS", "MBC", "JMIA", "EXEL",
    "IT", "APPS", "BABA", "ASPN", "LULU", "PEB", "CLSK", "NKE", "KKR", "AR",
    "MVST", "VEEV", "HAL", "ALNY", "PL", "PRCH", "COLB", "SYF", "ARHS", "NIQ",
    "ECC", "INSM", "NTNX", "AVXL", "NVAX", "BILI", "PHM", "CMC", "HASI", "CRNX",
    "SLDP", "ALLY", "APLS", "RSI", "BLDR", "ZIM", "AMPX", "VNO", "IDYA", "PCVX",
    "RXO", "SCCO", "OI", "CELH", "DQ", "BTSG", "CRM", "MOS", "TREX", "CRSP",
    "BEAM", "NEXT", "FIP", "TECK", "NTLA", "CE", "ORCL", "XRAY", "ONB", "CFG",
    "TRU", "CLBT", "WEAV", "WSM", "TIC", "CC", "NB", "BTDR", "CF", "FLR", "PSKY",
    "WERN", "SNDR", "AU", "YETI", "ASTS", "RKLB", "INDV", "ASPI", "BIRK", "KBH",
    "SN", "FOUR", "ARM", "ABAT", "CPRI", "ODFL", "AVDL", "ZETA", "LTH", "BHVN",
    "CRK", "ADM", "DAWN", "QURE", "UAMY", "OZK", "ATAI", "RZLT", "OC", "VIK",
    "SATS", "NU", "GBCI", "EMR", "SNPS", "MLYS", "PSNL", "ANGX", "SNV", "JBHT",
    "HBAN", "PTCT", "ILMN", "FNB", "FIG", "JHX", "HUM", "UEC", "AMRX", "SWK",
    "KC", "ANET", "CMPS", "HYMC", "BWXT", "RLJ", "LQDA", "HIMS", "KEY", "CNH",
    "NCNO", "KVUE", "WDAY", "SFL", "BCRX", "NEO", "COO", "LEVI", "ECVT", "SYRE",
    "ACVA", "SLDE", "PRM", "VOYG", "ORBS", "AIV", "SERV", "GTLB", "TAL", "EXTR",
    "RGLD", "FHN", "ZION", "NAMS", "PRME", "MP", "IE", "BTU", "RXRX", "CGNX",
    "DOCN", "KMPR", "IMVT", "USAR", "CIVI", "AMLX", "DLTR", "INDI", "CLF", "TMC",
    "PCT", "EFX", "SE", "ZVRA", "AIOT", "SANA", "MNMD", "BHF", "HPE", "MLTX",
    "MLCO", "LNTH", "NVTS", "DOCU", "SRRK", "DEI", "VG", "CORT", "JEF", "CDZI",
    "BG", "WAL", "DBRG", "CODI", "PNFP", "PGNY", "PTGX", "RCUS", "PSLV", "EDU",
    "POWI", "REPL", "OMER", "NFLX", "UNH", "ABVX", "ADBE", "AEM", "AG", "AGI",
    "AJG", "ALM", "APG", "ARMN", "AVAH", "AWK", "B", "BBAR", "BEKE", "BEPC",
    "BF.B", "BHC", "BIIB", "BL", "BRO", "BUR", "BVN", "BWA", "CBRE", "CCI",
    "CGAU", "CI", "CLS", "CMBT", "CMCSA", "CNR", "CRVS", "CSGP", "CTRE", "CUBE",
    "CUK", "CX", "DHR", "DLR", "DOC", "DRS", "EBS", "EGO", "ELV", "EOLS", "ERO",
    "EW", "EXAS", "AAPL", "WMT", "META", "JNJ"
}
