import argparse
import hashlib
import html
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

if sys.platform == "win32":
    # cp949 콘솔에서 한글·U+2014 출력이 UnicodeEncodeError 로 죽어 빌드 실패로 둔갑한다.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from briefing_store import apply_briefing_fragments, repository_publish_lock
from sec_client import ET_TZ, require_us_market_closed
from us_market_calendar import last_completed_session, session_close as us_session_close


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "market_snapshot.json"
OUT_JS = ROOT / "data" / "market_snapshot.js"
DETAILS_DIR = ROOT / "data" / "details"
TODAY_CONTENT_FILE = ROOT / "data" / "today_content.json"
MAX_REAL_HISTORY = 1400
# '묵은 캐시' 재수집(KR update_korea_data.HISTORY_STALE_REFRESH_PER_RUN 과 같은 설계, 2026-10-21).
# preferHistory 가 아닌 종목(상위 1,400·활성 소형주 밖)은 build_one 이 직전 detail 을 yahoo-cache 로 무기한
# 이월만 했다 — 2026-10-21 실측 US details 4,799개 중 1,024개의 마지막 봉이 7일 넘게 멈춰 있었고(261개가
# 09-18), 그중 1,010개는 같은 날 spark 시세 기준일이 10-20 인 '거래 중' 종목이었다. 이월 종목 1,547개를
# 하루 한 번 실행으로 순환하려면 실행당 500개 ≈ 3일 주기(감시 기준 7일 안). 오래된 순 — 0 이면 끈다.
HISTORY_STALE_REFRESH_PER_RUN = int(os.environ.get("US_HISTORY_STALE_REFRESH", "500") or 0)
STALE_CACHE_DAYS = 5
MAX_FUNDAMENTALS = 3500
ACTIVE_SMALL_CAP_MIN_CAP_B = 0.3
ACTIVE_SMALL_CAP_MIN_VOLUME = 1_000_000
# Any reasonably liquid name gets real Yahoo history regardless of market cap, so
# beaten-down small caps (e.g. FLNT, STTK) show their real chart instead of a synthetic one.
ACTIVE_LIQUID_MIN_VOLUME = 1_500_000
ACTIVE_MOVER_MIN_CHANGE_PCT = 20
ACTIVE_MOVER_MIN_VOLUME = 500_000

THEMATIC_REAL_SYMBOLS = {
    "RGTI", "IONQ", "QBTS", "QUBT", "ARQQ", "LAES", "RKLB", "ASTS", "SOUN", "BBAI",
    "PLTR", "APP", "HOOD", "IREN", "CORZ", "CLSK", "RIOT", "MARA",
}

# Pre-IPO / synthetic snapshot placeholders that must not enter the public universe.
TICKER_BLOCKLIST = {"SPCX"}

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json, text/plain, */*",
}

NASDAQ_HEADERS = {
    **HTTP_HEADERS,
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/market-activity/stocks/screener",
}

SEC_HEADERS = {
    **HTTP_HEADERS,
    "User-Agent": "Mir US Stocks mir-us-stocks@users.noreply.github.com",
}

_TICKER_CIK_CACHE = None

ETFS = {
    "SPY": ("SPDR S&P 500 ETF", "EXCHANGE TRADED FUNDS", "Broad Market ETF", "all_misc", 650),
    "QQQ": ("Invesco QQQ Trust", "EXCHANGE TRADED FUNDS", "Technology ETF", "all_misc", 380),
    "IWM": ("iShares Russell 2000 ETF", "EXCHANGE TRADED FUNDS", "Small Cap ETF", "all_misc", 70),
    "IBIT": ("iShares Bitcoin Trust ETF", "EXCHANGE TRADED FUNDS", "Crypto ETF", "all_misc", 90),
    "GLD": ("SPDR Gold Shares", "EXCHANGE TRADED FUNDS", "Commodity ETF", "all_misc", 110),
    "VIXY": ("ProShares VIX Short-Term Futures ETF", "EXCHANGE TRADED FUNDS", "Volatility ETF", "all_misc", 1),
    "SOXX": ("iShares Semiconductor ETF", "EXCHANGE TRADED FUNDS", "Semiconductor ETF", "all_misc", 20),
    "XLK": ("Technology Select Sector SPDR", "EXCHANGE TRADED FUNDS", "Sector ETF", "all_misc", 85),
    "XLE": ("Energy Select Sector SPDR", "EXCHANGE TRADED FUNDS", "Sector ETF", "all_misc", 35),
    "XLF": ("Financial Select Sector SPDR", "EXCHANGE TRADED FUNDS", "Sector ETF", "all_misc", 45),
    "XLV": ("Health Care Select Sector SPDR", "EXCHANGE TRADED FUNDS", "Sector ETF", "all_misc", 40),
    "XLU": ("Utilities Select Sector SPDR", "EXCHANGE TRADED FUNDS", "Sector ETF", "all_misc", 20),
}

ETF_RS_BENCHMARKS = ["SPY", "QQQ", "TQQQ", "DIA", "IWM"]

ETF_THEME_DEFS = [
    {
        "group": "Major Indexes",
        "category": "US Large Cap",
        "representative": "SPY",
        "peers": ["SPY", "VOO", "IVV", "VTI", "DIA", "RSP"],
        "keywords": ["s&p 500", "large cap", "total stock market", "dow jones", "equal weight"],
    },
    {
        "group": "Major Indexes",
        "category": "Nasdaq / Growth",
        "representative": "QQQ",
        "peers": ["QQQ", "QQQM", "ONEQ", "VUG", "SCHG", "IWF"],
        "keywords": ["nasdaq", "growth", "large-cap growth"],
    },
    {
        "group": "Major Indexes",
        "category": "Small Cap",
        "representative": "IWM",
        "peers": ["IWM", "IJR", "VB", "SCHA", "IWO", "IWN"],
        "keywords": ["russell 2000", "small cap", "small-cap"],
    },
    {
        "group": "Technology",
        "category": "Technology Broad",
        "representative": "XLK",
        "peers": ["XLK", "VGT", "IYW", "FTEC", "IXN"],
        "keywords": ["technology", "information technology"],
    },
    {
        "group": "Technology",
        "category": "Semiconductors",
        "representative": "SOXX",
        "peers": ["SOXX", "SMH", "XSD", "PSI", "SOXQ", "FTXL"],
        "keywords": ["semiconductor", "semiconductors", "chip"],
    },
    {
        "group": "Technology",
        "category": "Software / Cloud",
        "representative": "IGV",
        "peers": ["IGV", "SKYY", "CLOU", "WCLD"],
        "keywords": ["software", "cloud computing", "cloud"],
    },
    {
        "group": "Technology",
        "category": "Cybersecurity",
        "representative": "CIBR",
        "peers": ["CIBR", "HACK", "BUG", "IHAK"],
        "keywords": ["cybersecurity", "cyber security", "cyber"],
    },
    {
        "group": "Technology",
        "category": "AI / Robotics",
        "representative": "BOTZ",
        "peers": ["BOTZ", "ROBO", "IRBO", "AIQ", "THNQ"],
        "keywords": ["artificial intelligence", "robotics", "automation"],
    },
    {
        "group": "Communication",
        "category": "Communication Services",
        "representative": "XLC",
        "peers": ["XLC", "VOX", "IYZ", "FCOM"],
        "keywords": ["communication services", "telecommunication"],
    },
    {
        "group": "Communication",
        "category": "Internet",
        "representative": "FDN",
        "peers": ["FDN", "PNQI", "XWEB"],
        "keywords": ["internet", "web"],
    },
    {
        "group": "Consumer",
        "category": "Consumer Discretionary",
        "representative": "XLY",
        "peers": ["XLY", "VCR", "IYC", "FDIS"],
        "keywords": ["consumer discretionary", "consumer cyclical"],
    },
    {
        "group": "Consumer",
        "category": "Retail / Ecommerce",
        "representative": "XRT",
        "peers": ["XRT", "IBUY", "ONLN", "RTH"],
        "keywords": ["retail", "online retail", "e-commerce", "ecommerce"],
    },
    {
        "group": "Consumer",
        "category": "Consumer Staples",
        "representative": "XLP",
        "peers": ["XLP", "VDC", "IYK", "FSTA"],
        "keywords": ["consumer staples", "consumer defensive"],
    },
    {
        "group": "Financial",
        "category": "Financials Broad",
        "representative": "XLF",
        "peers": ["XLF", "VFH", "IYF", "FNCL"],
        "keywords": ["financial", "financials"],
        "exclude_keywords": ["bitcoin", "blockchain", "crypto", "miner"],
    },
    {
        "group": "Financial",
        "category": "Banks",
        "representative": "KBE",
        "peers": ["KBE", "KRE", "IAT", "KBWB"],
        "keywords": ["bank", "banks", "regional banking"],
    },
    {
        "group": "Crypto",
        "category": "Bitcoin Spot ETF",
        "representative": "IBIT",
        "peers": ["IBIT", "FBTC", "GBTC", "ARKB", "BITB", "HODL", "BTCW", "EZBC"],
        "keywords": ["bitcoin trust", "spot bitcoin", "bitcoin etf", "bitcoin fund"],
        "exclude_keywords": ["miner", "mining", "blockchain", "strategy"],
    },
    {
        "group": "Crypto",
        "category": "Bitcoin Miners / Blockchain Equity",
        "representative": "WGMI",
        "peers": ["WGMI", "BKCH", "BLOK", "DAPP", "BITQ", "RIGZ"],
        "keywords": ["bitcoin miners", "bitcoin mining", "blockchain", "digital transformation", "crypto industry"],
        "exclude_keywords": ["spot bitcoin"],
    },
    {
        "group": "Healthcare",
        "category": "Healthcare Broad",
        "representative": "XLV",
        "peers": ["XLV", "VHT", "IYH", "FHLC"],
        "keywords": ["health care", "healthcare"],
    },
    {
        "group": "Healthcare",
        "category": "Biotech",
        "representative": "XBI",
        "peers": ["XBI", "IBB", "ARKG", "FBT"],
        "keywords": ["biotech", "biotechnology", "genomic"],
    },
    {
        "group": "Healthcare",
        "category": "Medical Devices",
        "representative": "IHI",
        "peers": ["IHI", "XHE", "IHF"],
        "keywords": ["medical devices", "medical equipment", "healthcare providers"],
    },
    {
        "group": "Industrials",
        "category": "Industrials Broad",
        "representative": "XLI",
        "peers": ["XLI", "VIS", "IYJ", "FIDU"],
        "keywords": ["industrial", "industrials"],
    },
    {
        "group": "Industrials",
        "category": "Aerospace / Defense",
        "representative": "ITA",
        "peers": ["ITA", "XAR", "PPA", "DFEN"],
        "keywords": ["aerospace", "defense"],
        "exclude_keywords": ["bull", "leveraged"],
    },
    {
        "group": "Industrials",
        "category": "Transportation",
        "representative": "IYT",
        "peers": ["IYT", "XTN", "JETS"],
        "keywords": ["transportation", "airline", "airlines"],
    },
    {
        "group": "Industrials",
        "category": "Infrastructure",
        "representative": "PAVE",
        "peers": ["PAVE", "IFRA", "GRID"],
        "keywords": ["infrastructure", "smart grid"],
    },
    {
        "group": "Energy",
        "category": "Energy Broad",
        "representative": "XLE",
        "peers": ["XLE", "VDE", "IYE", "FENY"],
        "keywords": ["energy", "oil gas"],
    },
    {
        "group": "Energy",
        "category": "Oil & Gas Exploration",
        "representative": "XOP",
        "peers": ["XOP", "IEO", "PXE"],
        "keywords": ["exploration", "production", "oil & gas"],
    },
    {
        "group": "Energy",
        "category": "Clean Energy / Solar",
        "representative": "TAN",
        "peers": ["TAN", "ICLN", "QCLN", "PBW", "FAN"],
        "keywords": ["solar", "clean energy", "renewable", "wind energy"],
    },
    {
        "group": "Materials",
        "category": "Materials Broad",
        "representative": "XLB",
        "peers": ["XLB", "VAW", "IYM", "FMAT"],
        "keywords": ["materials", "basic materials"],
    },
    {
        "group": "Materials",
        "category": "Gold / Metals Miners",
        "representative": "GDX",
        "peers": ["GDX", "GDXJ", "SIL", "COPX", "PICK"],
        "keywords": ["gold miners", "silver miners", "copper miners", "metals miners"],
    },
    {
        "group": "Real Estate",
        "category": "Real Estate / REITs",
        "representative": "XLRE",
        "peers": ["XLRE", "VNQ", "IYR", "SCHH"],
        "keywords": ["real estate", "reit"],
    },
    {
        "group": "Real Estate",
        "category": "Homebuilders",
        "representative": "XHB",
        "peers": ["XHB", "ITB", "NAIL"],
        "keywords": ["homebuilder", "homebuilders", "home construction"],
        "exclude_keywords": ["bull"],
    },
    {
        "group": "Defensive",
        "category": "Utilities",
        "representative": "XLU",
        "peers": ["XLU", "VPU", "IDU", "FUTY"],
        "keywords": ["utilities"],
    },
    {
        "group": "Defensive",
        "category": "Gold / Treasury",
        "representative": "GLD",
        "peers": ["GLD", "IAU", "TLT", "IEF", "SHY"],
        "keywords": ["gold", "treasury bond", "treasury"],
    },
    {
        "group": "Volatility",
        "category": "Volatility",
        "representative": "VIXY",
        "peers": ["VIXY", "VXX", "UVXY"],
        "keywords": ["vix", "volatility"],
        "exclude_keywords": ["inverse"],
    },
]

ETF_THEME_DEFS.extend([
    {
        "group": "Technology",
        "category": "Cloud Infrastructure",
        "representative": "SKYY",
        "peers": ["SKYY", "CLOU", "WCLD"],
        "keywords": ["cloud infrastructure", "cloud computing"],
    },
    {
        "group": "Technology",
        "category": "Fintech",
        "representative": "FINX",
        "peers": ["FINX", "ARKF", "IPAY"],
        "keywords": ["fintech", "financial technology", "mobile payments", "digital payments"],
        "exclude_keywords": ["blockchain", "bitcoin"],
    },
    {
        "group": "Technology",
        "category": "Payments",
        "representative": "IPAY",
        "peers": ["IPAY", "TPAY"],
        "keywords": ["payments", "mobile payments"],
        "exclude_keywords": ["blockchain", "bitcoin"],
    },
    {
        "group": "Technology",
        "category": "Data Centers",
        "representative": "SRVR",
        "peers": ["SRVR", "VPN"],
        "keywords": ["data center", "data centers", "digital infrastructure"],
    },
    {
        "group": "Technology",
        "category": "Quantum Computing",
        "representative": "QTUM",
        "peers": ["QTUM", "QTUM"],
        "keywords": ["quantum"],
    },
    {
        "group": "Technology",
        "category": "Space Economy",
        "representative": "ARKX",
        "peers": ["ARKX", "UFO", "ROKT"],
        "keywords": ["space", "aerospace technology"],
    },
    {
        "group": "Communication",
        "category": "Media / Entertainment",
        "representative": "PBS",
        "peers": ["PBS", "IEME"],
        "keywords": ["media", "entertainment"],
    },
    {
        "group": "Communication",
        "category": "Video Games / Esports",
        "representative": "HERO",
        "peers": ["HERO", "ESPO", "NERD"],
        "keywords": ["video game", "gaming", "esports", "e-sports"],
    },
    {
        "group": "Communication",
        "category": "Social Media",
        "representative": "SOCL",
        "peers": ["SOCL"],
        "keywords": ["social media"],
    },
    {
        "group": "Consumer",
        "category": "Restaurants",
        "representative": "EATZ",
        # BITE 는 2023 년 상장폐지 — 야후가 404 를 돌려줘 매 실행 errors[] 에 쌓였다.
        "peers": ["EATZ"],
        "keywords": ["restaurant", "restaurants", "food service"],
    },
    {
        "group": "Consumer",
        "category": "Travel / Leisure",
        "representative": "PEJ",
        "peers": ["PEJ", "AWAY", "CRUZ"],
        "keywords": ["leisure", "travel", "hotel", "cruise"],
    },
    {
        "group": "Consumer",
        "category": "Airlines",
        "representative": "JETS",
        "peers": ["JETS"],
        "keywords": ["airline", "airlines"],
    },
    {
        "group": "Consumer",
        "category": "Luxury / Apparel",
        "representative": "LUXE",
        "peers": ["LUXE", "IBUY"],
        "keywords": ["luxury", "apparel", "fashion"],
    },
    {
        "group": "Consumer",
        "category": "Autos / EV",
        "representative": "DRIV",
        "peers": ["DRIV", "IDRV", "CARZ", "KARS"],
        "keywords": ["electric vehicle", "autonomous", "automobile", "future mobility"],
    },
    {
        "group": "Consumer",
        "category": "Cannabis",
        "representative": "MSOS",
        "peers": ["MSOS", "MJ", "YOLO", "CNBS"],
        "keywords": ["cannabis", "marijuana"],
    },
    {
        "group": "Financial",
        "category": "Regional Banks",
        "representative": "KRE",
        "peers": ["KRE", "IAT", "DPST"],
        "keywords": ["regional bank", "regional banking"],
        "exclude_keywords": ["bull", "leveraged"],
    },
    {
        "group": "Financial",
        "category": "Broker Dealers / Capital Markets",
        "representative": "IAI",
        "peers": ["IAI", "KCE"],
        "keywords": ["broker-dealers", "capital markets", "investment services"],
    },
    {
        "group": "Financial",
        "category": "Insurance",
        "representative": "KIE",
        "peers": ["KIE", "IAK", "KBWP"],
        "keywords": ["insurance"],
    },
    {
        "group": "Financial",
        "category": "Mortgage / Housing Finance",
        "representative": "REM",
        "peers": ["REM", "MORT"],
        "keywords": ["mortgage", "mortgage reit"],
    },
    {
        "group": "Crypto",
        "category": "Ethereum Spot ETF",
        "representative": "ETHA",
        "peers": ["ETHA", "FETH", "ETHE", "ETHW", "CETH", "ETHV"],
        "keywords": ["ethereum trust", "spot ethereum", "ethereum etf", "ether etf"],
        "exclude_keywords": ["strategy", "yield"],
    },
    {
        "group": "Crypto",
        "category": "Digital Assets Multi-Coin",
        "representative": "BITW",
        "peers": ["BITW", "GDLC"],
        "keywords": ["crypto index", "digital asset", "crypto 10", "large cap crypto"],
        "exclude_keywords": ["miner", "mining"],
    },
    {
        "group": "Healthcare",
        "category": "Pharmaceuticals",
        "representative": "IHE",
        "peers": ["IHE", "PPH", "XPH"],
        "keywords": ["pharmaceutical", "pharmaceuticals", "pharma"],
    },
    {
        "group": "Healthcare",
        "category": "Healthcare Providers",
        "representative": "IHF",
        "peers": ["IHF", "XHS"],
        "keywords": ["healthcare providers", "health care providers"],
    },
    {
        "group": "Healthcare",
        "category": "Healthcare Services",
        "representative": "XHS",
        "peers": ["XHS", "IHF"],
        "keywords": ["healthcare services", "health care services"],
    },
    {
        "group": "Healthcare",
        "category": "Genomics",
        "representative": "ARKG",
        "peers": ["ARKG", "GNOM", "IDNA"],
        "keywords": ["genomics", "genomic", "dna"],
    },
    {
        "group": "Healthcare",
        "category": "Medical Equipment",
        "representative": "XHE",
        "peers": ["XHE", "IHI"],
        "keywords": ["medical equipment", "medical devices"],
    },
    {
        "group": "Industrials",
        "category": "Construction / Engineering",
        "representative": "PKB",
        "peers": ["PKB", "PAVE", "IFRA"],
        "keywords": ["building construction", "construction", "engineering"],
    },
    {
        "group": "Industrials",
        "category": "Machinery",
        "representative": "XLI",
        "peers": ["AIRR", "XLI"],
        "keywords": ["machinery", "industrial machinery"],
    },
    {
        "group": "Industrials",
        "category": "Metals & Mining",
        "representative": "XME",
        "peers": ["XME", "PICK"],
        "keywords": ["metals and mining", "metals & mining"],
    },
    {
        "group": "Industrials",
        "category": "Railroads",
        "representative": "IYT",
        "peers": ["IYT", "XTN"],
        "keywords": ["railroad", "railroads"],
    },
    {
        "group": "Energy",
        "category": "Oil Services",
        "representative": "OIH",
        "peers": ["OIH", "IEZ", "XES"],
        "keywords": ["oil services", "oil equipment", "oilfield", "energy services"],
    },
    {
        "group": "Energy",
        "category": "MLPs / Pipelines",
        "representative": "AMLP",
        "peers": ["AMLP", "MLPA", "ENFR"],
        "keywords": ["mlp", "pipeline", "midstream"],
    },
    {
        "group": "Energy",
        "category": "Uranium / Nuclear",
        "representative": "URA",
        "peers": ["URA", "URNM", "NLR", "NUKZ"],
        "keywords": ["uranium", "nuclear"],
    },
    {
        "group": "Energy",
        "category": "Natural Gas",
        "representative": "FCG",
        "peers": ["FCG", "UNG"],
        "keywords": ["natural gas"],
    },
    {
        "group": "Energy",
        "category": "Wind Energy",
        "representative": "FAN",
        "peers": ["FAN", "ICLN"],
        "keywords": ["wind energy", "wind power"],
    },
    {
        "group": "Energy",
        "category": "Battery / Lithium",
        "representative": "LIT",
        "peers": ["LIT", "BATT", "DRIV"],
        "keywords": ["lithium", "battery", "batteries"],
    },
    {
        "group": "Materials",
        "category": "Copper Miners",
        "representative": "COPX",
        "peers": ["COPX", "CPER"],
        "keywords": ["copper"],
    },
    {
        "group": "Materials",
        "category": "Steel",
        "representative": "SLX",
        "peers": ["SLX"],
        "keywords": ["steel"],
    },
    {
        "group": "Materials",
        "category": "Rare Earth / Strategic Metals",
        "representative": "REMX",
        "peers": ["REMX", "CRIT"],
        "keywords": ["rare earth", "strategic metals", "critical materials"],
    },
    {
        "group": "Materials",
        "category": "Agriculture / Agribusiness",
        "representative": "MOO",
        "peers": ["MOO", "VEGI", "DBA"],
        "keywords": ["agribusiness", "agriculture", "farm"],
    },
    {
        "group": "Materials",
        "category": "Timber / Forestry",
        "representative": "WOOD",
        "peers": ["WOOD", "CUT"],
        "keywords": ["timber", "forestry", "wood"],
    },
    {
        "group": "Real Estate",
        "category": "Residential REITs",
        "representative": "REZ",
        "peers": ["REZ", "HOMZ"],
        "keywords": ["residential real estate", "residential reit"],
    },
    {
        "group": "Real Estate",
        "category": "Mortgage REITs",
        "representative": "REM",
        "peers": ["REM", "MORT"],
        "keywords": ["mortgage reit"],
    },
    {
        "group": "Real Estate",
        "category": "Office / Commercial Real Estate",
        "representative": "IYR",
        "peers": ["IYR", "VNQ"],
        "keywords": ["office real estate", "commercial real estate"],
    },
    {
        "group": "Defensive",
        "category": "Water",
        "representative": "PHO",
        "peers": ["PHO", "FIW", "CGW"],
        "keywords": ["water"],
    },
    {
        "group": "Defensive",
        "category": "Aerospace Utilities / Infrastructure",
        "representative": "GRID",
        "peers": ["GRID", "PAVE"],
        "keywords": ["grid", "electric infrastructure"],
    },
    {
        "group": "Commodities",
        "category": "Gold",
        "representative": "GLD",
        "peers": ["GLD", "IAU", "SGOL"],
        "keywords": ["gold shares", "physical gold"],
    },
    {
        "group": "Commodities",
        "category": "Silver",
        "representative": "SLV",
        "peers": ["SLV", "SIVR"],
        "keywords": ["silver"],
    },
    {
        "group": "Commodities",
        "category": "Oil Commodity",
        "representative": "USO",
        "peers": ["USO", "BNO", "DBO"],
        "keywords": ["crude oil", "oil fund"],
    },
    {
        "group": "Commodities",
        "category": "Natural Gas Commodity",
        "representative": "UNG",
        "peers": ["UNG", "BOIL"],
        "keywords": ["natural gas fund", "natural gas"],
        "exclude_keywords": ["bull", "leveraged"],
    },
    {
        "group": "Commodities",
        "category": "Broad Commodities",
        "representative": "DBC",
        "peers": ["DBC", "PDBC", "GSG"],
        "keywords": ["commodity", "commodities"],
    },
    {
        "group": "Bonds",
        "category": "Short-Term Treasury",
        "representative": "SHY",
        "peers": ["SHY", "VGSH", "SCHO", "BIL"],
        "keywords": ["short treasury", "1-3 year treasury", "treasury bill"],
    },
    {
        "group": "Bonds",
        "category": "Intermediate Treasury",
        "representative": "IEF",
        "peers": ["IEF", "VGIT", "SCHR"],
        "keywords": ["7-10 year treasury", "intermediate treasury"],
    },
    {
        "group": "Bonds",
        "category": "Long-Term Treasury",
        "representative": "TLT",
        "peers": ["TLT", "VGLT", "SPTL"],
        "keywords": ["20+ year treasury", "long-term treasury", "long treasury"],
    },
    {
        "group": "Bonds",
        "category": "Investment Grade Bonds",
        "representative": "LQD",
        "peers": ["LQD", "VCIT", "IGIB"],
        "keywords": ["investment grade", "corporate bond"],
    },
    {
        "group": "Bonds",
        "category": "High Yield Bonds",
        "representative": "HYG",
        "peers": ["HYG", "JNK", "USHY"],
        "keywords": ["high yield", "junk bond"],
    },
    {
        "group": "Bonds",
        "category": "Municipal Bonds",
        "representative": "MUB",
        "peers": ["MUB", "VTEB", "TFI"],
        "keywords": ["municipal bond", "muni"],
    },
    {
        "group": "International",
        "category": "Developed Markets",
        "representative": "EFA",
        "peers": ["EFA", "VEA", "IEFA"],
        "keywords": ["developed markets", "msci eafe"],
    },
    {
        "group": "International",
        "category": "Emerging Markets",
        "representative": "EEM",
        "peers": ["EEM", "VWO", "IEMG"],
        "keywords": ["emerging markets"],
    },
    {
        "group": "International",
        "category": "China",
        "representative": "FXI",
        "peers": ["FXI", "MCHI", "KWEB", "ASHR"],
        "keywords": ["china", "chinese"],
    },
    {
        "group": "International",
        "category": "Japan",
        "representative": "EWJ",
        "peers": ["EWJ", "DXJ", "FLJP"],
        "keywords": ["japan"],
    },
    {
        "group": "International",
        "category": "Europe",
        "representative": "VGK",
        "peers": ["VGK", "EZU", "FEZ"],
        "keywords": ["europe"],
    },
    {
        "group": "International",
        "category": "India",
        "representative": "INDA",
        "peers": ["INDA", "EPI", "FLIN"],
        "keywords": ["india"],
    },
    {
        "group": "International",
        "category": "Latin America",
        "representative": "ILF",
        "peers": ["ILF", "EWZ", "FLBR"],
        "keywords": ["latin america", "brazil"],
    },
    {
        "group": "Factors",
        "category": "Dividend / Quality Income",
        "representative": "SCHD",
        "peers": ["SCHD", "VIG", "DGRO", "NOBL"],
        "keywords": ["dividend", "quality income"],
    },
    {
        "group": "Factors",
        "category": "Quality Factor",
        "representative": "QUAL",
        "peers": ["QUAL", "SPHQ", "DGRW"],
        "keywords": ["quality factor", "quality"],
    },
    {
        "group": "Factors",
        "category": "Value Factor",
        "representative": "VLUE",
        "peers": ["VLUE", "VTV", "IWD"],
        "keywords": ["value factor", "value"],
    },
    {
        "group": "Factors",
        "category": "Momentum Factor",
        "representative": "MTUM",
        "peers": ["MTUM", "PDP", "SPMO"],
        "keywords": ["momentum"],
    },
    {
        "group": "Factors",
        "category": "Low Volatility Factor",
        "representative": "USMV",
        "peers": ["USMV", "SPLV", "XMLV"],
        "keywords": ["low volatility", "minimum volatility"],
    },
])

# Single-country and aggregate-bond ETFs for the 마켓 데이터 tab.
ETF_THEME_DEFS.extend([
    {"group": "International", "category": "Korea", "representative": "EWY", "peers": ["EWY"], "keywords": ["korea"]},
    {"group": "International", "category": "Taiwan", "representative": "EWT", "peers": ["EWT"], "keywords": ["taiwan"]},
    {"group": "International", "category": "Germany", "representative": "EWG", "peers": ["EWG"], "keywords": ["germany"]},
    {"group": "International", "category": "United Kingdom", "representative": "EWU", "peers": ["EWU"], "keywords": ["united kingdom"]},
    {"group": "International", "category": "Canada", "representative": "EWC", "peers": ["EWC"], "keywords": ["canada"]},
    {"group": "International", "category": "Australia", "representative": "EWA", "peers": ["EWA"], "keywords": ["australia"]},
    {"group": "Bonds", "category": "Aggregate Bonds", "representative": "AGG", "peers": ["AGG", "BND"], "keywords": ["aggregate bond", "total bond market"]},
    {"group": "Bonds", "category": "TIPS / Inflation", "representative": "TIP", "peers": ["TIP", "SCHP", "VTIP"], "keywords": ["inflation protected", "tips"]},
])

ETF_EXCLUDE_KEYWORDS = [
    "2x", "3x", "ultra", "bear", "inverse", "short", "daily target", "daily bull",
    "daily bear", "buffer", "defined outcome", "covered call", "buywrite",
    "option income", "single stock",
]

ETF_CAP_HINTS = {
    "SPY": 650, "VOO": 590, "IVV": 580, "VTI": 450, "QQQ": 380, "QQQM": 45,
    "DIA": 35, "IWM": 70, "TQQQ": 25, "SQQQ": 8, "SOXL": 12, "SOXS": 4, "NVDL": 6,
    "TSLL": 5, "UVXY": 2, "BITX": 3, "JEPI": 45, "QYLD": 8, "RSP": 60, "VUG": 150, "SCHG": 40, "IWF": 110,
    "XLK": 85, "VGT": 95, "IYW": 20, "FTEC": 15, "SOXX": 20, "SMH": 30,
    "XSD": 2, "PSI": 1.5, "SOXQ": 1.2, "IGV": 8, "SKYY": 3, "CLOU": 0.5,
    "CIBR": 7, "HACK": 1.6, "BOTZ": 3, "ROBO": 1.2, "XLC": 20, "FDN": 5,
    "XLY": 25, "XRT": 0.6, "XLP": 18, "XLF": 45, "KBE": 1.8, "KRE": 3,
    "IBIT": 90, "FBTC": 25, "GBTC": 18, "ARKB": 5, "BITB": 4, "HODL": 1,
    "WGMI": 0.3, "BKCH": 0.2, "BLOK": 0.8, "DAPP": 0.1, "BITQ": 0.1,
    "XLV": 40, "XBI": 6, "IBB": 6, "IHI": 5, "XLI": 20, "ITA": 6, "PAVE": 8,
    "XLE": 35, "XOP": 3, "TAN": 1.5, "XLB": 6, "GDX": 12, "XLRE": 8,
    "XHB": 2, "XLU": 20, "GLD": 110, "TLT": 60, "VIXY": 1,
}

EXTRA_GROWTH = {
    "PLTR": ("Palantir", "TECHNOLOGY", "Software - Infrastructure", "gte10b", 300),
    "APP": ("AppLovin", "TECHNOLOGY", "Software - Application", "gte10b", 160),
    "HOOD": ("Robinhood", "FINANCIAL", "Capital Markets", "gte10b", 80),
    "RKLB": ("Rocket Lab", "INDUSTRIALS", "Aerospace & Defense", "1to10b", 50),
    "IONQ": ("IonQ", "TECHNOLOGY", "Computer Hardware", "1to10b", 15),
}

MARKET_CAP_B = {
    "AAPL": 4300, "MSFT": 2900, "NVDA": 5000, "GOOGL": 2200,
    "AMZN": 2500, "META": 1400, "AVGO": 1800, "TSLA": 1300, "LLY": 1050,
    "WMT": 830, "JPM": 850, "V": 700, "ORCL": 700, "MA": 520, "NFLX": 500,
    "XOM": 470, "COST": 450, "JNJ": 430, "HD": 390, "ABBV": 390, "BAC": 370,
    "PG": 370, "AMD": 350, "GE": 330, "KO": 300, "PLTR": 300, "UNH": 300,
    "CVX": 280, "GS": 260, "CAT": 260, "CSCO": 250, "CRM": 250, "MRK": 230,
    "LIN": 220, "MCD": 220, "PEP": 210, "RTX": 200, "DIS": 200, "QCOM": 190,
    "T": 180, "VZ": 180, "NEE": 160, "MU": 160, "APP": 160, "ADBE": 150,
    "BA": 140, "INTC": 110, "COP": 110, "LMT": 110, "PLD": 110, "NKE": 100,
    "DUK": 100, "SHW": 90, "AMT": 90, "HOOD": 80, "RKLB": 50, "IONQ": 15,
}

SECTOR_MAP = {
    "Basic Materials": "BASIC MATERIALS",
    "Communication Services": "COMMUNICATION SERVICES",
    "Consumer Cyclical": "CONSUMER CYCLICAL",
    "Consumer Defensive": "CONSUMER DEFENSIVE",
    "Consumer Discretionary": "CONSUMER CYCLICAL",
    "Consumer Staples": "CONSUMER DEFENSIVE",
    "Energy": "ENERGY",
    "Finance": "FINANCIAL",
    "Financial Services": "FINANCIAL",
    "Financials": "FINANCIAL",
    "Health Care": "HEALTHCARE",
    "Healthcare": "HEALTHCARE",
    "Industrials": "INDUSTRIALS",
    "Information Technology": "TECHNOLOGY",
    "Miscellaneous": "MISC",
    "Real Estate": "REAL ESTATE",
    "Technology": "TECHNOLOGY",
    "Telecommunications": "COMMUNICATION SERVICES",
    "Utilities": "UTILITIES",
}

# api.nasdaq.com 이 응답하지 않을 때 쓰는 전체 명단(2026-12-21 정기 변경 반영, GOOG 는 GOOGL 로 합침).
# 2026-12-17~ 응답이 끊겨 예전 29종목짜리로 떨어지면서 'Nasdaq 100' 필터가 29종목만 보여 줬다.
# 구성종목은 매년 12월과 수시로 바뀐다 — API 가 계속 죽어 있으면 이 명단을 손으로 갱신한다.
NASDAQ_100_FALLBACK = {
    "AAPL", "ABNB", "ADBE", "ADI", "ADP", "ADSK", "AEP", "ALAB", "AMAT", "AMD", "AMGN", "AMZN",
    "ANT", "APP", "ARM", "ASML", "AVGO", "AXON", "BKNG", "BKR", "CCEP", "CDNS", "CEG", "CMCSA",
    "COST", "CPRT", "CRWD", "CSCO", "CSX", "CTAS", "DASH", "DDOG", "EXC", "FANG", "FAST", "FER",
    "FTNT", "GEHC", "GILD", "GM", "GOOGL", "HLT", "HON", "HONA", "IDXX", "INTC", "INTU", "ISRG",
    "KDP", "KLAC", "KMB", "LIN", "LITE", "LRCX", "MAR", "MDLN", "MDLZ", "MELI", "META", "MNST",
    "MPWR", "MRNA", "MRVL", "MSFT", "MSTR", "MU", "NBIS", "NFLX", "NVDA", "NXPI", "ORLY", "PANW",
    "PAYX", "PCAR", "PDD", "PEP", "PLTR", "PYPL", "QCOM", "REGN", "RKLB", "ROP", "ROST", "SBUX",
    "SHOP", "SNDK", "SNPS", "STX", "TER", "TMUS", "TRI", "TSLA", "TTWO", "TXN", "VRTX", "WDAY",
    "WDC", "WMT", "XEL",
}

DUPLICATE_SHARE_CLASSES = {
    "GOOG": "GOOGL",
}


def pct(now, then):
    if not then:
        return 0.0
    return round(((now / then) - 1) * 100, 1)


def clamp(value, low=0, high=100):
    return max(low, min(high, int(round(value))))


def wilder_rsi(closes, period=14):
    # analysis.js 의 rsiSeries/rsiValue(Wilder 평활) 를 그대로 포팅해 마지막 인덱스의
    # RSI(14) 를 돌려준다. period 개 초과(≥15) 종가가 있어야 값을 내고, 그 미만이면
    # None(프론트에서 "—"). 상승분·하락분이 모두 0 인 완전 횡보는 100 이 아니라 중립 50
    # 으로 본다(rsiValue 규칙, avgLoss==0 && avgGain==0 → 50).
    if not closes or len(closes) <= period:
        return None

    def rsi_value(avg_gain, avg_loss):
        if not avg_loss:
            return 100.0 if avg_gain else 50.0
        rs = avg_gain / avg_loss
        return 100.0 - (100.0 / (1.0 + rs))

    gain = 0.0
    loss = 0.0
    for i in range(1, period + 1):
        change = closes[i] - closes[i - 1]
        gain += max(0.0, change)
        loss += max(0.0, -change)
    gain /= period
    loss /= period
    value = rsi_value(gain, loss)
    for i in range(period + 1, len(closes)):
        change = closes[i] - closes[i - 1]
        gain = (gain * (period - 1) + max(0.0, change)) / period
        loss = (loss * (period - 1) + max(0.0, -change)) / period
        value = rsi_value(gain, loss)
    return round(value, 2)


def real_rsi14(rows, price, history_source, bar_cap=1260):
    # 실측 이력(yahoo/yahoo-cache)에서만 진짜 RSI(14) 를 낸다. 합성 랜덤워크 가격의
    # RSI 는 무의미하므로 None. 종가는 detail 의 chartSeries 와 동일하게 마지막 bar_cap
    # 개를 2자리로 반올림하고 마지막 종가를 실시간 시세(price)로 덮어, make_stock 과 시드
    # 후처리(committed chartSeries 를 읽는 경로)가 완전히 같은 입력을 쓰게 한다.
    if history_source not in {"yahoo", "yahoo-cache"}:
        return None
    rsi_closes = [round(row["close"], 2) for row in rows[-bar_cap:]]
    if not rsi_closes:
        return None
    rsi_closes[-1] = round(price, 2)
    return wilder_rsi(rsi_closes, 14)


def stable_unit(text):
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF


def request_text(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers=headers or HTTP_HEADERS)
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", errors="replace")


def request_json(url, headers=None, timeout=30):
    return json.loads(request_text(url, headers=headers, timeout=timeout))


def yahoo_symbol(symbol):
    s = str(symbol)
    if s.upper().endswith(".KS") or s.upper().endswith(".KQ"):
        return s
    return s.replace(".", "-")


def strip_tags(value):
    value = re.sub(r"<[^>]+>", "", value)
    return html.unescape(value).strip()


def clean_symbol(symbol):
    return str(symbol or "").strip().upper().replace("/", ".")


def parse_money(value):
    text = str(value or "").replace("$", "").replace(",", "").strip()
    if text in {"", "N/A", "NA"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_pct(value):
    text = str(value or "").replace("%", "").replace(",", "").strip()
    if text in {"", "N/A", "NA"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_number(value):
    text = str(value or "").replace(",", "").strip()
    if text in {"", "N/A", "NA"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_nasdaq_financial(value):
    text = str(value or "").replace("$", "").replace(",", "").replace("%", "").strip()
    if text in {"", "N/A", "NA", "--"}:
        return None
    sign = -1 if text.startswith("-") else 1
    text = text.lstrip("-")
    try:
        return sign * float(text)
    except ValueError:
        return None


def parse_percent_value(value):
    parsed = parse_nasdaq_financial(value)
    return round(parsed, 2) if parsed is not None else None


def table_value(table, name):
    for row in table.get("rows", []):
        if row.get("value1") == name:
            return row.get("value2")
    return None


def financial_to_b(value):
    parsed = parse_nasdaq_financial(value)
    if parsed is None:
        return None
    # Nasdaq annual financial statements are displayed in thousands.
    return round(parsed / 1_000_000, 3)


def split_52w(value):
    nums = re.findall(r"\$?([0-9]+(?:\.[0-9]+)?)", str(value or ""))
    if len(nums) >= 2:
        return float(nums[0]), float(nums[1])
    return None, None


def map_sector(sector):
    return SECTOR_MAP.get(str(sector or "").strip(), "MISC")


def fallback_sp500_constituents():
    return [
        ("AAPL", "Apple", "Information Technology", "Technology Hardware"),
        ("MSFT", "Microsoft", "Information Technology", "Systems Software"),
        ("NVDA", "Nvidia", "Information Technology", "Semiconductors"),
        ("AMZN", "Amazon", "Consumer Discretionary", "Broadline Retail"),
        ("GOOGL", "Alphabet", "Communication Services", "Interactive Media"),
        ("META", "Meta Platforms", "Communication Services", "Interactive Media"),
        ("AVGO", "Broadcom", "Information Technology", "Semiconductors"),
        ("TSLA", "Tesla", "Consumer Discretionary", "Automobile Manufacturers"),
        ("JPM", "JPMorgan Chase", "Financials", "Diversified Banks"),
        ("LLY", "Eli Lilly", "Health Care", "Pharmaceuticals"),
    ]


def fetch_sp500_constituents():
    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    try:
        text = request_text(url, timeout=30)
    except Exception:
        return fallback_sp500_constituents()

    table_match = re.search(r'<table[^>]+id="constituents"[^>]*>(.*?)</table>', text, re.S | re.I)
    if not table_match:
        return fallback_sp500_constituents()

    rows = []
    for row_html in re.findall(r"<tr[^>]*>(.*?)</tr>", table_match.group(1), re.S | re.I):
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_html, re.S | re.I)
        if len(cells) < 4:
            continue
        values = [strip_tags(cell) for cell in cells]
        if values[0] == "Symbol":
            continue
        rows.append((clean_symbol(values[0]), values[1], values[2], values[3]))

    return rows or fallback_sp500_constituents()


# NDX 는 100개 '기업' 지수라 복수 클래스(GOOGL/GOOG 등) 때문에 심볼은 103개 안팎이 된다.
# 이보다 한참 적게 잡히면 소스가 바뀐 것으로 보고 폴백하되, 조용히 넘어가지 않는다.
NASDAQ_100_MIN_EXPECTED = 90


def fetch_nasdaq100_symbols():
    """Nasdaq 공식 지수 구성종목 API.

    예전엔 en.wikipedia.org/wiki/Nasdaq-100 의 표를 긁었는데, 위키가 그 문서에서
    구성종목 표를 통째로 없애면서(2026-07 확인: 문서에 'AAPL' 이 0회 등장) 스크레이퍼가
    항상 빈 집합을 만들고 29개짜리 NASDAQ_100_FALLBACK 으로 조용히 떨어졌다. 그래서
    히트맵 'Nasdaq 100' 필터가 29종목만 보여주고 있었고, 아무도 오류를 못 봤다.
    """
    try:
        payload = request_json(
            "https://api.nasdaq.com/api/quote/list-type/nasdaq100",
            headers=NASDAQ_HEADERS,
            timeout=30,
        )
        rows = (((payload or {}).get("data") or {}).get("data") or {}).get("rows") or []
        symbols = {clean_symbol(r.get("symbol")) for r in rows}
        symbols.discard(None)
        symbols.discard("")
    except Exception as exc:
        print(f"[ndx100] 구성종목 조회 실패 → 폴백 {len(NASDAQ_100_FALLBACK)}종목 사용: {exc}")
        return set(NASDAQ_100_FALLBACK)

    if len(symbols) < NASDAQ_100_MIN_EXPECTED:
        print(
            f"[ndx100] 구성종목이 {len(symbols)}개뿐 (기대 {NASDAQ_100_MIN_EXPECTED}+). "
            f"소스 형식이 바뀐 것 같다 → 폴백 {len(NASDAQ_100_FALLBACK)}종목 사용."
        )
        return set(NASDAQ_100_FALLBACK)

    return symbols


EXCHANGE_MAP = {"N": "idx_nyse", "A": "idx_amex", "P": "idx_nysearca", "Z": "idx_bats"}


def iter_exchange_listed_rows():
    """Yield common stocks/ADRs from official Nasdaq Trader symbol directories."""
    specs = [
        ("idx_nasdaq", "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"),
        ("other", "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"),
    ]
    for kind, url in specs:
        try:
            text = request_text(url, timeout=30)
        except Exception:
            continue
        lines = [line for line in text.splitlines() if "|" in line and not line.startswith("File Creation")]
        if not lines:
            continue
        headers = lines[0].split("|")
        for line in lines[1:]:
            values = dict(zip(headers, line.split("|")))
            symbol = clean_symbol(values.get("Symbol") or values.get("ACT Symbol"))
            if not symbol or values.get("Test Issue") == "Y" or values.get("ETF") == "Y":
                continue
            company = str(values.get("Security Name") or symbol).strip()
            groups = {"idx_nasdaq"} if kind == "idx_nasdaq" else {EXCHANGE_MAP.get(values.get("Exchange", ""), "idx_other")}
            yield {
                "symbol": symbol,
                "company": company.replace(" Common Stock", "").strip(),
                "groups": groups,
            }


def fetch_exchange_groups():
    groups = {}
    for row in iter_exchange_listed_rows():
        groups.setdefault(row["symbol"], set()).update(row["groups"])
    return groups


def is_common_equity(symbol, name):
    symbol = clean_symbol(symbol)
    if not symbol:
        return False
    if "$" in symbol or "+" in symbol:
        return False
    if symbol.endswith((".W", ".R", ".U", ".WS", ".RT", ".UN")):
        return False

    text = f"{symbol} {name}".lower()
    if "american depositary" in text or re.search(r"\badrs?\b", text):
        return "preferred" not in text and "preference" not in text

    blocked = [
        " warrant", " warrants", " unit", " units", " right", " rights",
        " preferred", " preference", " depositary shares", " notes due",
        " senior note", " subordinated", " debenture", " bond", " etn",
        " closed end fund", " closed-end fund", " trust preferred",
    ]
    if any(term in text for term in blocked):
        return False
    if symbol.endswith("W") and len(symbol) >= 5 and "warrant" in text:
        return False
    return True


def fetch_nasdaq_screener():
    url = "https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=25&download=true"
    try:
        payload = request_json(url, headers=NASDAQ_HEADERS, timeout=45)
    except Exception:
        return []

    rows = []
    for item in payload.get("data", {}).get("rows", []):
        symbol = clean_symbol(item.get("symbol"))
        if symbol in DUPLICATE_SHARE_CLASSES:
            continue
        company = str(item.get("name") or symbol).strip()
        price = parse_money(item.get("lastsale"))
        change = parse_pct(item.get("pctchange"))
        volume = parse_number(item.get("volume"))
        market_cap = parse_number(item.get("marketCap"))
        if not symbol or not price or price <= 0 or not market_cap or market_cap <= 0:
            continue
        if not is_common_equity(symbol, company):
            continue
        sector = map_sector(item.get("sector"))
        industry = str(item.get("industry") or "Other").strip() or "Other"
        rows.append({
            "symbol": symbol,
            "company": company.replace(" Common Stock", "").strip(),
            "sector": sector,
            "industry": industry,
            "marketCapB": round(market_cap / 1_000_000_000, 3),
            "quotePrice": price,
            "quoteChangePct": change,
            "quoteVolume": volume or 0,
            "groups": {"all_us"},
        })
    return rows


def fetch_nasdaq_etf_screener():
    url = "https://api.nasdaq.com/api/screener/etf?tableonly=true&limit=25&download=true"
    headers = {
        **HTTP_HEADERS,
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/market-activity/etf/screener",
    }
    try:
        payload = request_json(url, headers=headers, timeout=45)
    except Exception:
        return []

    rows = []
    # 나스닥은 장애 때 200 + {"data": {"data": {"rows": null}}} 를 준다(2026-11-23~).
    # 키는 있는데 값이 null 이라 .get 기본값이 안 먹으므로 `or` 로 막고, 빈 목록이면
    # build_etf_catalog 가 fallback_etf_rows 로 넘어간다.
    data = (payload or {}).get("data") or {}
    items = data.get("rows") or (data.get("data") or {}).get("rows") or []
    for item in items:
        symbol = clean_symbol(item.get("symbol"))
        name = str(item.get("companyName") or item.get("name") or symbol).strip()
        price = parse_money(item.get("lastSalePrice") or item.get("lastsale"))
        change = parse_pct(item.get("percentageChange") or item.get("pctchange"))
        one_year = parse_pct(item.get("oneYearPercentage") or item.get("oneyearpercentage"))
        if not symbol or not name or not price or price <= 0:
            continue
        rows.append({
            "symbol": symbol,
            "company": name,
            "quotePrice": price,
            "quoteChangePct": change,
            "oneYearPct": one_year,
        })
    return rows


def etf_text(symbol, name):
    return f"{symbol} {name}".lower()


def clean_etf_name(name):
    return re.sub(r"\s+", " ", str(name or "").replace("ETF", "ETF")).strip()


def excluded_etf(symbol, name, theme=None):
    text = etf_text(symbol, name)
    excludes = list(ETF_EXCLUDE_KEYWORDS)
    if theme:
        excludes.extend(theme.get("exclude_keywords", []))
    return any(keyword in text for keyword in excludes)


def matches_etf_theme(row, theme):
    symbol = row["symbol"]
    name = row["company"]
    if symbol in theme.get("peers", []):
        return True
    if excluded_etf(symbol, name, theme):
        return False
    text = etf_text(symbol, name)
    return any(keyword in text for keyword in theme.get("keywords", []))


def fallback_etf_rows():
    rows = {}
    for symbol, (company, sector, industry, bucket, cap) in ETFS.items():
        rows[symbol] = {"symbol": symbol, "company": company, "quotePrice": None, "quoteChangePct": None, "oneYearPct": None}
    for symbol in ETF_RS_BENCHMARKS:
        rows.setdefault(symbol, {"symbol": symbol, "company": symbol, "quotePrice": None, "quoteChangePct": None, "oneYearPct": None})
    for theme in ETF_THEME_DEFS:
        for symbol in [theme["representative"], *theme.get("peers", [])]:
            rows.setdefault(symbol, {
                "symbol": symbol,
                "company": symbol,
                "quotePrice": None,
                "quoteChangePct": None,
                "oneYearPct": None,
            })
    return list(rows.values())


def build_etf_catalog():
    screener_rows = fetch_nasdaq_etf_screener()
    if not screener_rows:
        screener_rows = fallback_etf_rows()
    row_by_symbol = {row["symbol"]: row for row in screener_rows}
    selected = {}
    category_map = []

    for symbol in ETF_RS_BENCHMARKS:
        row = row_by_symbol.get(symbol) or {
            "symbol": symbol,
            "company": symbol,
            "quotePrice": None,
            "quoteChangePct": None,
            "oneYearPct": None,
        }
        selected[symbol] = row

    for theme in ETF_THEME_DEFS:
        peers = []
        for symbol in [theme["representative"], *theme.get("peers", [])]:
            row = row_by_symbol.get(symbol) or {
                "symbol": symbol,
                "company": symbol,
                "quotePrice": None,
                "quoteChangePct": None,
                "oneYearPct": None,
            }
            if not excluded_etf(row["symbol"], row["company"], theme):
                peers.append(row["symbol"])
                selected[row["symbol"]] = row

        discovered = [
            row for row in screener_rows
            if row["symbol"] not in peers and matches_etf_theme(row, theme)
        ]
        discovered.sort(key=lambda row: (
            row.get("oneYearPct") is not None,
            row.get("oneYearPct") or -999,
            ETF_CAP_HINTS.get(row["symbol"], 0),
        ), reverse=True)
        for row in discovered[:4]:
            peers.append(row["symbol"])
            selected[row["symbol"]] = row

        category_map.append({
            "group": theme["group"],
            "category": theme["category"],
            "representative": theme["representative"],
            "peers": list(dict.fromkeys(peers))[:12],
        })

    metas = {}
    symbol_to_category = {}
    for theme in category_map:
        for symbol in theme["peers"]:
            symbol_to_category.setdefault(symbol, theme["category"])

    for symbol, row in selected.items():
        category = symbol_to_category.get(symbol, "ETF")
        metas[symbol] = {
            "symbol": symbol,
            "company": clean_etf_name(row.get("company") or symbol),
            "sector": "EXCHANGE TRADED FUNDS",
            "industry": category,
            "marketCapB": ETF_CAP_HINTS.get(symbol, 0.2),
            "quotePrice": row.get("quotePrice"),
            "quoteChangePct": row.get("quoteChangePct"),
            "quoteVolume": 0,
            "groups": {"all_misc", "all_with_etf"},
            "etfCategory": category,
            "preferHistory": True,
        }
    return metas, category_map, len(screener_rows)


def parse_yahoo_dividends(result, first_date=None):
    """야후 chart 응답의 events.dividends({ts: {amount, date}})를
    [["YYYY-MM-DD", amount], ...] (ex-date 오름차순)으로 정규화한다.

    수익률 통계를 '배당 포함 총수익' 기준으로 만들기 위한 원천 데이터.
    first_date 를 주면 그 이전(트리밍된 이력 밖) 배당은 버린다.
    """
    raw = ((result.get("events") or {}).get("dividends")) or {}
    dividends = []
    for key, item in raw.items():
        if not isinstance(item, dict):
            continue
        try:
            ts = int(item.get("date") or key)
            amount = float(item.get("amount") or 0)
        except (TypeError, ValueError):
            continue
        if amount <= 0:
            continue
        date = datetime.fromtimestamp(ts, tz=ZoneInfo("UTC")).date().isoformat()
        if first_date and date < first_date:
            continue
        dividends.append([date, round(amount, 6)])
    dividends.sort()
    return dividends


# ── 액면분할 이력(events=split) ──────────────────────────────────────────────
# 상세 빌더가 이미 부르는 chart 호출에 split 이벤트만 함께 받는다(새 호출 없음).
# 전체 수집("5y")은 URL 을 10y 로 받아 최근 10년 분할을 한 번에 얻고(일봉은 여전히 1,260봉만 남긴다),
# 증분(1y)은 직전 detail 의 splits 와 합친다. 스레드마다 다른 키라 dict 대입/pop 은 안전하다.
SPLIT_LOOKBACK_YEARS = 10
_FRESH_SPLITS = {}   # fetch 키(US 심볼 / KR 야후 심볼) → 이번 실행에서 받은 분할 목록
_CACHED_SPLITS = {}  # 캐시 키(티커) → 직전 detail 의 splits (키가 있던 경우만)


def yahoo_history_range_param(range_):
    """전체 수집(5y)은 분할 이력을 위해 10y 로 받는다. 일봉은 호출부가 1,260봉으로 자른다."""
    return "10y" if range_ == "5y" else range_


def split_cutoff_date(today=None):
    today = today or datetime.now(ZoneInfo("Asia/Seoul")).date()
    try:
        return today.replace(year=today.year - SPLIT_LOOKBACK_YEARS).isoformat()
    except ValueError:  # 2월 29일
        return (today - timedelta(days=365 * SPLIT_LOOKBACK_YEARS)).isoformat()


def parse_yahoo_splits(result, since=None):
    """events.splits({ts: {date, numerator, denominator}}) → [["YYYY-MM-DD", 분자, 분모], ...] 오름차순.
    4:1 분할이면 [날짜, 4, 1], 1:10 병합이면 [날짜, 1, 10]."""
    raw = ((result.get("events") or {}).get("splits")) or {}
    out = []
    for key, item in raw.items():
        if not isinstance(item, dict):
            continue
        try:
            ts = int(item.get("date") or key)
            num = float(item.get("numerator") or 0)
            den = float(item.get("denominator") or 0)
        except (TypeError, ValueError):
            continue
        if num <= 0 or den <= 0 or num == den:
            continue
        day = datetime.fromtimestamp(ts, tz=ZoneInfo("UTC")).date().isoformat()
        if since and day < since:
            continue
        out.append([day, round(num, 4), round(den, 4)])
    out.sort()
    return out


def _cached_splits(detail):
    """detail 의 splits 를 검증해 돌려준다. 키가 없으면 None(= 아직 모름, 빈 목록과 구분)."""
    if not isinstance(detail, dict) or "splits" not in detail:
        return None
    out = []
    for entry in detail.get("splits") or []:
        try:
            day, num, den = str(entry[0]), float(entry[1]), float(entry[2])
        except (TypeError, ValueError, IndexError):
            continue
        if day and num > 0 and den > 0:
            out.append([day, num, den])
    out.sort()
    return out


def remember_cached_splits(key, detail):
    splits = _cached_splits(detail)
    if splits is not None:
        _CACHED_SPLITS[str(key)] = splits


def take_splits(fetch_key, cache_key, full_fetch, today=None):
    """이번 실행의 분할 목록. None = 모름(키를 내보내지 않는다).

    전체 수집(10y)이면 받은 목록이 곧 전부다. 증분이면 직전 detail 목록과 합친다 —
    직전 detail 에 splits 키가 없으면(기능 도입 직후) 받은 1년치에 분할이 있을 때만 싣는다."""
    fresh = _FRESH_SPLITS.pop(str(fetch_key), None)
    cached = _CACHED_SPLITS.pop(str(cache_key), None)
    if fresh is not None and full_fetch:
        merged = fresh
    elif cached is not None:
        by_date = {e[0]: e for e in cached}
        for e in fresh or []:
            by_date[e[0]] = e
        merged = [by_date[d] for d in sorted(by_date)]
    elif fresh:
        merged = fresh
    else:
        return None
    cutoff = split_cutoff_date(today)
    return [e for e in merged if e[0] >= cutoff]


def fetch_yahoo_history(symbol, range_="5y"):
    """일봉 + 배당 이벤트. 반환: (rows, dividends).

    range_ 는 야후 chart API 의 range 파라미터("5y" 전체 / "1y" 증분).
    dividends 는 [["YYYY-MM-DD", amount], ...] — 비어 있을 수 있다.
    """
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(yahoo_symbol(symbol))}"
        f"?range={yahoo_history_range_param(range_)}&interval=1d&events=div,split"
    )
    # 32스레드가 동시에 때리므로 스로틀(429)에 한 번은 걸릴 수 있다.
    # 짧은 지터 백오프 2회로 일시 스로틀을 흡수한다 — 그래도 실패하면
    # build_one 이 직전 실측 이력(yahoo-cache)으로 폴백한다.
    last_error = None
    for attempt in range(3):
        try:
            payload = request_json(url, timeout=12)
            break
        except Exception as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1) + stable_unit(f"{symbol}:{attempt}") * 1.5)
    else:
        raise RuntimeError(f"history fetch failed after 3 attempts: {last_error}")
    result = payload["chart"]["result"][0]
    # 가격 기준일 판정용: 일봉이 마지막 거래일 봉을 빠뜨려도(아래 PRICE SESSION 절)
    # meta.regularMarketTime/Price 는 날짜가 붙은 시세라 기준일을 날짜로 정할 수 있다.
    remember_yahoo_quote(symbol, result.get("meta"))
    quote = result["indicators"]["quote"][0]
    opens = quote.get("open", [])
    highs = quote.get("high", [])
    lows = quote.get("low", [])
    # 야후가 quote 객체에서 close/volume 배열을 통째로 빼먹는 응답을 준다
    # (라이브 오류 "MIDZ: 'close'"). KeyError 로 죽지 말고 빈 히스토리로 본다.
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []
    timestamps = result.get("timestamp", [])
    rows = []
    for timestamp, open_value, high, low, close, volume in zip(timestamps, opens, highs, lows, closes, volumes):
        if close is not None:
            close = float(close)
            rows.append({
                "date": datetime.fromtimestamp(timestamp, tz=ZoneInfo("UTC")).date().isoformat(),
                "open": float(open_value if open_value is not None else close),
                "high": float(high if high is not None else close),
                "low": float(low if low is not None else close),
                "close": close,
                "volume": float(volume or 0),
            })
    if len(rows) < 30:
        raise RuntimeError(f"Not enough rows for {symbol}")
    rows = rows[-1260:]
    dividends = parse_yahoo_dividends(result, first_date=rows[0]["date"])
    _FRESH_SPLITS[str(symbol)] = parse_yahoo_splits(result, since=split_cutoff_date())
    return rows, dividends


def synthetic_history(symbol, price_hint=None, change_hint=None, volume_hint=None):
    seed = stable_unit(symbol)
    target = price_hint or (20 + seed * 480)
    rows = []
    price = target * (0.65 + stable_unit(symbol + "start") * 0.55)
    start_date = datetime.now(ZoneInfo("Asia/Seoul")).date() - timedelta(days=380)
    for i in range(260):
        previous = price
        drift = (stable_unit(symbol + str(i)) - 0.48) * 0.035
        price = max(0.25, price * (1 + drift))
        volume = volume_hint or 1_000_000 * (0.5 + stable_unit(symbol + "v" + str(i)) * 2.5)
        high = max(previous, price) * (1 + stable_unit(symbol + "h" + str(i)) * 0.014)
        low = min(previous, price) * (1 - stable_unit(symbol + "l" + str(i)) * 0.014)
        rows.append({
            "date": (start_date + timedelta(days=i)).isoformat(),
            "open": previous,
            "high": high,
            "low": low,
            "close": price,
            "volume": volume,
        })

    scale = target / rows[-1]["close"]
    rows = [
        {
            "open": row["open"] * scale,
            "high": row["high"] * scale,
            "low": row["low"] * scale,
            "close": row["close"] * scale,
            "volume": row["volume"],
            "date": row.get("date"),
        }
        for row in rows
    ]
    if change_hint is not None:
        previous = target / (1 + change_hint / 100) if change_hint > -99 else target
        rows[-2]["close"] = previous
        rows[-1]["open"] = previous
    rows[-1]["close"] = target
    rows[-1]["high"] = max(rows[-1]["high"], target)
    rows[-1]["low"] = min(rows[-1]["low"], target)
    rows[-1]["volume"] = volume_hint or rows[-1]["volume"]
    return rows


def fetch_news(symbol, limit=8):
    """Fetch recent headlines for a ticker from Yahoo Finance search.

    Returns a list of {title, publisher, link, publishedAt}. Network/parse
    failures yield an empty list so the build never breaks on news.
    """
    url = (
        "https://query1.finance.yahoo.com/v1/finance/search?"
        f"q={urllib.parse.quote(symbol)}&newsCount={limit}&quotesCount=0&enableFuzzyQuery=false"
    )
    try:
        payload = request_json(url, timeout=10)
    except Exception:
        return []
    items = []
    for entry in (payload.get("news") or [])[:limit]:
        title = str(entry.get("title") or "").strip()
        link = str(entry.get("link") or "").strip()
        if not title or not link:
            continue
        published_at = ""
        published = entry.get("providerPublishTime")
        if published:
            try:
                # 미국 뉴스 발행일은 현지(ET) 날짜로 적는다 — KST 로 변환하면
                # 미 동부 오전 기사가 하루 뒤 날짜로 찍힌다.
                published_at = datetime.fromtimestamp(
                    int(published), tz=ET_TZ
                ).strftime("%Y-%m-%d")
            except Exception:
                published_at = ""
        items.append({
            "title": title,
            "publisher": str(entry.get("publisher") or "").strip(),
            "link": link,
            "publishedAt": published_at,
        })
    return items


def fetch_nasdaq_fundamentals(symbol, price_hint=None, market_cap_b=None):
    referer = f"https://www.nasdaq.com/market-activity/stocks/{symbol.lower()}"
    headers = {**NASDAQ_HEADERS, "Referer": referer}
    out = {}

    try:
        summary = request_json(
            f"https://api.nasdaq.com/api/quote/{urllib.parse.quote(symbol)}/summary?assetclass=stocks",
            headers=headers,
            timeout=12,
        ).get("data", {}).get("summaryData", {})
        market_cap = parse_number(summary.get("MarketCap", {}).get("value"))
        if market_cap:
            out["marketCapB"] = round(market_cap / 1_000_000_000, 3)
        out["targetPrice"] = parse_money(summary.get("OneYrTarget", {}).get("value"))
        out["avgVolume"] = parse_number(summary.get("AverageVolume", {}).get("value"))
        out["volume"] = parse_number(summary.get("ShareVolume", {}).get("value"))
        out["prevClose"] = parse_money(summary.get("PreviousClose", {}).get("value"))
        high_52, low_52 = split_52w(summary.get("FiftTwoWeekHighLow", {}).get("value"))
        out["week52High"] = high_52
        out["week52Low"] = low_52
        out["exchange"] = summary.get("Exchange", {}).get("value")
    except Exception:
        pass

    try:
        financials = request_json(
            f"https://api.nasdaq.com/api/company/{urllib.parse.quote(symbol)}/financials?frequency=1",
            headers=headers,
            timeout=16,
        ).get("data", {})
        income = financials.get("incomeStatementTable", {})
        balance = financials.get("balanceSheetTable", {})
        ratios = financials.get("financialRatiosTable", {})
        out["salesB"] = financial_to_b(table_value(income, "Total Revenue"))
        out["grossProfitB"] = financial_to_b(table_value(income, "Gross Profit"))
        out["operIncomeB"] = financial_to_b(table_value(income, "Operating Income"))
        out["incomeB"] = financial_to_b(table_value(income, "Net Income"))
        out["cashB"] = financial_to_b(table_value(balance, "Cash and Cash Equivalents"))
        out["assetsB"] = financial_to_b(table_value(balance, "Total Assets"))
        out["liabilitiesB"] = financial_to_b(table_value(balance, "Total Liabilities"))
        out["equityB"] = financial_to_b(table_value(balance, "Total Equity"))
        short_debt = financial_to_b(table_value(balance, "Short-Term Debt / Current Portion of Long-Term Debt")) or 0
        long_debt = financial_to_b(table_value(balance, "Long-Term Debt")) or 0
        out["debtB"] = round(short_debt + long_debt, 3)
        out["currentRatio"] = parse_percent_value(table_value(ratios, "Current Ratio"))
        out["quickRatio"] = parse_percent_value(table_value(ratios, "Quick Ratio"))
        out["grossMargin"] = parse_percent_value(table_value(ratios, "Gross Margin"))
        out["operMargin"] = parse_percent_value(table_value(ratios, "Operating Margin"))
        out["profitMargin"] = parse_percent_value(table_value(ratios, "Profit Margin"))
        out["roe"] = parse_percent_value(table_value(ratios, "After Tax ROE"))
    except Exception:
        pass

    try:
        eps_data = request_json(
            f"https://api.nasdaq.com/api/quote/{urllib.parse.quote(symbol)}/eps?assetclass=stocks",
            headers=headers,
            timeout=12,
        ).get("data", {}).get("earningsPerShare", [])
        # 나스닥 eps 표는 빈 분기를 0.0 으로, 결측을 -999.0 으로 준다(2026-09-26 실측: BEPC
        # 2025-09 분기 earnings -999.0 → epsTtm -999). 두 값을 빼고, 4개 분기가 다 있을 때만
        # TTM 으로 합한다 — 1~3개 분기 합은 TTM 이 아니다(MAIR: 한 분기 83088 → epsTtm 83088).
        def _eps_ok(v):
            try:
                f = float(v)
            except (TypeError, ValueError):
                return False
            return math.isfinite(f) and f != 0 and f != -999.0
        previous = [row for row in eps_data if row.get("type") == "PreviousQuarter" and _eps_ok(row.get("earnings"))]
        upcoming = [row for row in eps_data if row.get("type") == "UpcomingQuarter" and _eps_ok(row.get("consensus"))]
        if len(previous) >= 4:
            out["epsTtm"] = round(sum(float(row.get("earnings") or 0) for row in previous[-4:]), 2)
        if upcoming:
            out["epsNextQ"] = float(upcoming[0].get("consensus") or 0)
        if len(upcoming) >= 4:  # 다음 4개 분기 합만 '다음 1년' 추정치다
            out["epsNextY"] = round(sum(float(row.get("consensus") or 0) for row in upcoming[:4]), 2)
    except Exception:
        pass

    price = price_hint or out.get("prevClose")
    market_cap = out.get("marketCapB") or market_cap_b
    if price and market_cap:
        out["sharesB"] = round(market_cap / price, 3)
    if price and out.get("epsTtm") and out["epsTtm"] > 0:
        out["pe"] = round(price / out["epsTtm"], 2) if out["epsTtm"] else None
    elif market_cap and out.get("incomeB") and out["incomeB"] > 0:
        out["pe"] = round(market_cap / out["incomeB"], 2)
    if price and out.get("epsNextY") and out["epsNextY"] > 0:
        out["forwardPE"] = round(price / out["epsNextY"], 2) if out["epsNextY"] else None
    if market_cap and out.get("salesB") and out["salesB"] > 0:
        out["ps"] = round(market_cap / out["salesB"], 2)
    if market_cap and out.get("equityB") and out["equityB"] > 0:
        out["pb"] = round(market_cap / out["equityB"], 2)
    if out.get("debtB") is not None and out.get("equityB"):
        out["debtEq"] = round(out["debtB"] / out["equityB"], 2) if out["equityB"] else None
    if out:
        out["source"] = "nasdaq"

    return {key: value for key, value in out.items() if value not in (None, "")}


def load_ticker_cik_map():
    global _TICKER_CIK_CACHE
    if _TICKER_CIK_CACHE is not None:
        return _TICKER_CIK_CACHE
    try:
        payload = request_json(
            "https://www.sec.gov/files/company_tickers.json",
            headers=SEC_HEADERS,
            timeout=20,
        )
    except Exception:
        _TICKER_CIK_CACHE = {}
        return _TICKER_CIK_CACHE
    _TICKER_CIK_CACHE = {
        str(item.get("ticker") or "").upper(): str(item.get("cik_str") or "").zfill(10)
        for item in payload.values()
        if item.get("ticker")
    }
    return _TICKER_CIK_CACHE


def _is_annual_gaap_period(row):
    """XBRL 사실(fact) 한 줄이 '1년치'인지. 잔액 항목(start 없음)은 항상 True.

    10-K 안에는 4분기 단독 매출 같은 **분기 기간** 사실도 함께 실린다. 폼이
    10-K 라는 이유만으로 집어 오면 분기 매출이 연매출로 둔갑해 salesB·PSR 이
    4배 왜곡된다(2026-09-15 감사). 기간 길이가 330~400일일 때만 연간으로 본다.
    """
    start, end = row.get("start"), row.get("end")
    if not start or not end:
        return True  # 자산·자본 등 시점 잔액 — 기간 길이 개념이 없다
    try:
        days = (date.fromisoformat(str(end)) - date.fromisoformat(str(start))).days
    except ValueError:
        return False
    return 330 <= days <= 400


def latest_sec_gaap_value(usgaap, tags):
    for tag in tags:
        block = usgaap.get(tag)
        if not block:
            continue
        for unit_key in ("USD", "shares", "pure"):
            rows = (block.get("units") or {}).get(unit_key) or []
            if not rows:
                continue
            annual = [row for row in rows
                      if row.get("form") == "10-K" and _is_annual_gaap_period(row)]
            pool = annual or [row for row in rows if _is_annual_gaap_period(row)]
            pool.sort(key=lambda row: row.get("end", ""), reverse=True)
            if pool and pool[0].get("val") is not None:
                return float(pool[0]["val"])
    return None


def fetch_sec_fundamentals(symbol, price_hint=None, market_cap_b=None):
    cik = load_ticker_cik_map().get(str(symbol or "").upper())
    if not cik:
        return {}
    try:
        payload = request_json(
            f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json",
            headers=SEC_HEADERS,
            timeout=24,
        )
    except Exception:
        return {}
    usgaap = payload.get("facts", {}).get("us-gaap", {})
    revenue = latest_sec_gaap_value(
        usgaap,
        [
            "Revenues",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "InterestIncomeExpenseNet",
            "TotalRevenuesAndOtherIncome",
        ],
    )
    net_income = latest_sec_gaap_value(usgaap, ["NetIncomeLoss", "ProfitLoss"])
    equity = latest_sec_gaap_value(usgaap, ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"])
    assets = latest_sec_gaap_value(usgaap, ["Assets"])
    cash = latest_sec_gaap_value(usgaap, ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsAndShortTermInvestments"])
    debt = latest_sec_gaap_value(usgaap, ["LongTermDebt", "LongTermDebtNoncurrent"])
    eps = latest_sec_gaap_value(usgaap, ["EarningsPerShareBasic", "EarningsPerShareDiluted"])

    out = {}
    if revenue:
        out["salesB"] = round(revenue / 1_000_000_000, 3)
    if net_income:
        out["incomeB"] = round(net_income / 1_000_000_000, 3)
    if cash:
        out["cashB"] = round(cash / 1_000_000_000, 3)
    if assets:
        out["assetsB"] = round(assets / 1_000_000_000, 3)
    if equity:
        out["equityB"] = round(equity / 1_000_000_000, 3)
    if debt and equity:
        out["debtB"] = round(debt / 1_000_000_000, 3)
        out["debtEq"] = round((debt / 1_000_000_000) / max(out["equityB"], 0.001), 2)
    if net_income and revenue:
        out["profitMargin"] = round((net_income / revenue) * 100, 2)
    if net_income and equity:
        out["roe"] = round((net_income / equity) * 100, 2)

    price = price_hint
    market_cap = market_cap_b
    if eps and price:
        out["epsTtm"] = round(eps, 2)
        if eps > 0:
            out["pe"] = round(price / eps, 2)
    if market_cap and out.get("incomeB") and out["incomeB"] > 0:
        out["pe"] = out.get("pe") or round(market_cap / out["incomeB"], 2)
    if market_cap and out.get("salesB") and out["salesB"] > 0:
        out["ps"] = round(market_cap / out["salesB"], 2)
    if market_cap and out.get("equityB") and out["equityB"] > 0:
        out["pb"] = round(market_cap / out["equityB"], 2)
    if price and market_cap:
        out["sharesB"] = round(market_cap / price, 3)
    out["source"] = "sec"
    return {key: value for key, value in out.items() if value not in (None, "")}


def fetch_yahoo_fundamentals(symbol, price_hint=None, market_cap_b=None):
    try:
        import yfinance as yf
    except ImportError:
        return {}
    try:
        info = yf.Ticker(yahoo_symbol(symbol)).info or {}
    except Exception:
        return {}
    if not info:
        return {}

    def pct_val(raw):
        # yfinance info 의 returnOnEquity·*Margins 는 항상 비율(0.25 = 25%)이다. 예전엔
        # |x| <= 1.5 일 때만 ×100 해서 150% 넘는 ROE·마진(-500% 등)이 1.5% 로 줄었다
        # (2026-09-26 확인: AAPL returnOnEquity 1.4875 → 148.75%).
        if raw is None:
            return None
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(val):
            return None
        return round(val * 100, 2)

    out = {}
    mcap = info.get("marketCap")
    if mcap:
        out["marketCapB"] = round(float(mcap) / 1_000_000_000, 3)
    for src, dst in (
        ("targetMeanPrice", "targetPrice"),
        ("averageVolume", "avgVolume"),
        ("volume", "volume"),
        ("previousClose", "prevClose"),
        ("fiftyTwoWeekHigh", "week52High"),
        ("fiftyTwoWeekLow", "week52Low"),
        ("exchange", "exchange"),
        ("trailingEps", "epsTtm"),
        ("forwardEps", "epsNextY"),
    ):
        val = info.get(src)
        if val not in (None, ""):
            out[dst] = round(float(val), 4) if isinstance(val, (int, float)) else val
    for src, dst in (
        ("totalRevenue", "salesB"),
        ("grossProfits", "grossProfitB"),
        ("operatingIncome", "operIncomeB"),
        ("netIncomeToCommon", "incomeB"),
        ("totalCash", "cashB"),
        ("totalAssets", "assetsB"),
        ("totalDebt", "debtB"),
        ("totalStockholderEquity", "equityB"),
    ):
        val = info.get(src)
        if val:
            out[dst] = round(float(val) / 1_000_000_000, 3)
    for src, dst in (
        ("profitMargins", "profitMargin"),
        ("grossMargins", "grossMargin"),
        ("operatingMargins", "operMargin"),
        ("returnOnEquity", "roe"),
    ):
        val = pct_val(info.get(src))
        if val is not None:
            out[dst] = val
    cr = info.get("currentRatio")
    qr = info.get("quickRatio")
    # 야후가 NaN 을 주는 종목이 있다. float('nan') 을 그대로 json.dump 하면 브라우저가
    # 못 읽는 `NaN` 토큰이 들어가 상세 파일 전체가 파싱 실패한다(2026-09-26: 1,576개).
    cr = _finite_or_none(cr)
    qr = _finite_or_none(qr)
    # 야후는 배수(1.003)로 주지만 나스닥 비율표·DART·화면(fmtRatio 가 ÷100)은 %(100.3) 기준이다.
    # 섞이면 히트맵 구간표(80~300%)에서 야후분이 전부 '최하' 로 칠해진다 — %로 맞춘다.
    if cr is not None:
        out["currentRatio"] = round(cr * 100, 2)
    if qr is not None:
        out["quickRatio"] = round(qr * 100, 2)

    price = price_hint or out.get("prevClose") or info.get("regularMarketPrice")
    market_cap = out.get("marketCapB") or market_cap_b
    pe = info.get("trailingPE")
    fpe = info.get("forwardPE")
    # EPS 가 0 이면 야후가 trailingPE "Infinity" 를 준다 → float("inf") 가 json 에 Infinity 로
    # 써져 파일이 JSON 으로 안 읽힌다(CAES). 유한값만 받는다.
    try:
        if pe and math.isfinite(float(pe)):
            out["pe"] = round(float(pe), 2)
        if fpe and math.isfinite(float(fpe)):
            out["forwardPE"] = round(float(fpe), 2)
    except (TypeError, ValueError):
        pass
    # 시장지도 색상 기준용 추가 지표 (PEG / 배당수익률 / EV·EBITDA / P·FCF)
    peg = info.get("trailingPegRatio") or info.get("pegRatio")
    if peg:
        try:
            out["peg"] = round(float(peg), 2)
        except (TypeError, ValueError):
            pass
    # 배당수익률: 예전엔 dividendYield 가 0~1 이면 ×100 했는데, 지금 yfinance 의 dividendYield 는
    # 이미 % 다(2026-09-26 실측: HIFS 0.85 = 0.85%, AAPL 0.32, BCAT 21.62). 그래서 수익률 1% 미만
    # 종목이 전부 100배(HIFS 85%, MOG.B 31%)가 됐다. 단위가 분명한 '연 배당금 ÷ 현재가' 를 먼저
    # 쓰고, 없으면 dividendYield(%) 를 그대로 쓴다.
    div_rate = info.get("dividendRate")
    px_for_dy = price_hint or info.get("regularMarketPrice") or info.get("previousClose")
    dy = info.get("dividendYield")
    try:
        if div_rate not in (None, "") and px_for_dy and float(px_for_dy) > 0 and float(div_rate) >= 0:
            out["divYield"] = round(float(div_rate) / float(px_for_dy) * 100, 2)
        elif dy not in (None, "") and math.isfinite(float(dy)) and float(dy) >= 0:
            out["divYield"] = round(float(dy), 2)
    except (TypeError, ValueError):
        pass
    ev_ebitda = info.get("enterpriseToEbitda")
    if ev_ebitda:
        try:
            out["evEbitda"] = round(float(ev_ebitda), 2)
        except (TypeError, ValueError):
            pass
    fcf = info.get("freeCashflow")
    if fcf and market_cap:
        try:
            fcf = float(fcf)
            if fcf > 0:
                out["pfcf"] = round(float(market_cap) * 1_000_000_000 / fcf, 2)
        except (TypeError, ValueError):
            pass
    if price and market_cap:
        out["sharesB"] = round(float(market_cap) / float(price), 3)
    if market_cap and out.get("salesB"):
        out["ps"] = round(float(market_cap) / float(out["salesB"]), 2)
    if market_cap and out.get("equityB"):
        out["pb"] = round(float(market_cap) / float(out["equityB"]), 2)
    if out.get("debtB") and out.get("equityB"):
        out["debtEq"] = round(float(out["debtB"]) / max(float(out["equityB"]), 0.001), 2)
    out["source"] = "yahoo"
    return {key: value for key, value in out.items() if value not in (None, "")}


def fetch_earnings_history(symbol, limit=12):
    """Yahoo earnings_dates → 발표일 기준 분기 실적 히스토리."""
    try:
        import yfinance as yf
    except ImportError:
        return []
    try:
        frame = yf.Ticker(yahoo_symbol(symbol)).earnings_dates
    except ImportError as exc:
        # lxml 이 빠지면 모든 종목이 조용히 빈 결과였다(2026-10 주간 실적 이력 updated=0). 그대로 올려 실패로 보이게 한다.
        raise RuntimeError(f"yfinance earnings_dates 의존성 없음: {exc}") from exc
    except Exception:
        return []
    if frame is None or getattr(frame, "empty", True):
        return []

    rows = []
    for idx, row in frame.iterrows():
        reported = row.get("Reported EPS")
        try:
            import pandas as pd

            if pd.isna(reported):
                continue
        except Exception:
            if reported in (None, ""):
                continue
        date = str(idx)
        if hasattr(idx, "strftime"):
            try:
                date = idx.tz_localize(None).strftime("%Y-%m-%d") if getattr(idx, "tzinfo", None) else idx.strftime("%Y-%m-%d")
            except Exception:
                date = str(idx)[:10]
        else:
            date = date[:10]
        estimate = row.get("EPS Estimate")
        surprise = row.get("Surprise(%)")
        try:
            import pandas as pd

            est_val = None if pd.isna(estimate) else round(float(estimate), 4)
            sur_val = None if pd.isna(surprise) else round(float(surprise), 2)
        except Exception:
            est_val = round(float(estimate), 4) if estimate not in (None, "") else None
            sur_val = round(float(surprise), 2) if surprise not in (None, "") else None
        rows.append({
            "date": date,
            "epsActual": round(float(reported), 4),
            "epsEstimate": est_val,
            "surprisePct": sur_val,
        })
        if len(rows) >= limit:
            break
    rows.sort(key=lambda item: item.get("date") or "")
    if len(rows) > limit:
        rows = rows[-limit:]
    return rows


def merge_fundamentals(primary, secondary):
    merged = dict(secondary or {})
    merged.update(primary or {})
    if primary and secondary:
        merged["source"] = "nasdaq+sec"
    elif primary:
        merged["source"] = (primary or {}).get("source") or "nasdaq"
    elif secondary:
        merged["source"] = (secondary or {}).get("source") or "sec"
    return {key: value for key, value in merged.items() if value not in (None, "")}


def fetch_all_fundamentals(symbol, price_hint=None, market_cap_b=None, min_fields_for_yahoo=10):
    nasdaq = fetch_nasdaq_fundamentals(symbol, price_hint=price_hint, market_cap_b=market_cap_b)
    sec = fetch_sec_fundamentals(symbol, price_hint=price_hint, market_cap_b=market_cap_b)
    merged = merge_fundamentals(nasdaq, sec)
    yahoo = {}
    if len(merged) < min_fields_for_yahoo:
        yahoo = fetch_yahoo_fundamentals(symbol, price_hint=price_hint, market_cap_b=market_cap_b)
        merged = merge_fundamentals(merged, yahoo)
    sources = []
    for part in (nasdaq, sec, yahoo):
        src = (part or {}).get("source")
        if src and src not in sources:
            sources.append(src)
    if sources:
        merged["source"] = "+".join(sources)
    return merged


def fetch_fundamentals_backfill(symbol, price_hint=None, market_cap_b=None, min_fields=10):
    """백필용: Yahoo 우선(Nasdaq/SEC 403 회피), 부족 시 API 병합."""
    yahoo = fetch_yahoo_fundamentals(symbol, price_hint=price_hint, market_cap_b=market_cap_b)
    if len(yahoo) >= min_fields:
        return yahoo
    nasdaq = fetch_nasdaq_fundamentals(symbol, price_hint=price_hint, market_cap_b=market_cap_b)
    sec = fetch_sec_fundamentals(symbol, price_hint=price_hint, market_cap_b=market_cap_b)
    merged = merge_fundamentals(yahoo, merge_fundamentals(nasdaq, sec))
    sources = []
    for part in (yahoo, nasdaq, sec):
        src = (part or {}).get("source")
        if src and src not in sources:
            sources.append(src)
    if sources:
        merged["source"] = "+".join(sources)
    return merged


CHART_UNAVAILABLE_NOT_TARGETED = (
    "실측 일봉 수집 대상(시총 상위·ETF·최근 공시·백필 쿼터) 밖이라 아직 야후 일봉을 "
    "받은 적이 없다. 소스가 없는 게 아니라 우리가 아직 안 받은 것이다."
)
CHART_UNAVAILABLE_FETCH_FAILED = (
    "이번 실행에서 야후 일봉 수집에 실패했고 재사용할 직전 실측 이력도 없다. "
    "합성 시계열은 차트로 발행하지 않는다."
)


def history_unavailable_reason(meta):
    """chartSeries 를 비워 발행할 때 그 사유를 한 줄로 남긴다.

    UI 가 빈 분석 화면을 그리는 대신 이유를 말할 수 있게 하고, 감시(freshness gate)가
    '차트 없는 종목 비율' 을 셀 수 있게 한다.
    """
    if meta.get("preferHistory"):
        return CHART_UNAVAILABLE_FETCH_FAILED
    return CHART_UNAVAILABLE_NOT_TARGETED


def make_stock(meta, rows):
    closes = [row["close"] for row in rows]
    volumes = [row["volume"] for row in rows]
    price = float(meta.get("quotePrice") or closes[-1])
    # 기준일(priceDate) 봉을 야후 일봉이 빠뜨린 경우(resolve_session_price 의 barMissing):
    # 가격을 마지막 봉 '다음 날' 값으로 이어 붙여 기간 수익률·closeSeries 가 하루 어긋나지
    # 않게 한다. chartSeries 에는 봉을 만들지 않는다(시가를 모른다) — 예전처럼 전날 봉의
    # 종가를 덮어쓰면 09-22 봉에 09-23 종가가 붙는다(2026-09-24 실측).
    price_date = meta.get("priceDate")
    # 소형주(yahoo-spark)는 rows 가 합성이거나 오래된 캐시라 '빠진 봉' 개념이 없다 —
    # 가격만 날짜 확인된 값이고 rows 는 예전 방식 그대로 쓴다.
    bar_missing = bool(
        price_date and meta.get("priceSource") != "yahoo-spark"
        and rows and str(rows[-1].get("date") or "") < price_date
    )
    if bar_missing:
        closes = closes + [price]
        volumes = volumes + [float(meta.get("quoteVolume") or volumes[-1])]
    prev = closes[-2]
    change_pct = meta.get("quoteChangePct")
    if change_pct is None:
        change_pct = pct(price, prev)
    volume_avg = sum(volumes[-21:-1]) / max(1, len(volumes[-21:-1]))
    # 52주 = 최근 252 거래일 + 현재가. 2026-09-04 이전엔 rows 전체(최대 1,260봉 ≈ 5년)의
    # 고저를 "52주" 라고 불렀다 — 표본 132 종목 중 131 개가 5년 고점과 일치했고 252봉
    # 고점과 일치한 건 63 개뿐이었다. 5년 범위는 별도 필드(*5y*)로 남긴다.
    closes_52w = closes[-WEEKS_52_BARS:]
    high_52w = max(max(closes_52w), price)
    low_52w = min(min(closes_52w), price)
    high_all = max(max(closes), price)
    low_all = min(min(closes), price)
    fundamentals = meta.get("fundamentals") or {}
    history_source = meta.get("historySource", "synthetic")
    rsi14 = real_rsi14(rows, price, history_source)
    # 52주 레인지 안의 위치(0=52주 저가, 100=52주 고가). 이름은 stochK 이지만 14일
    # 스토캐스틱이 아니다(프론트 라벨 "52주 레인지 위치").
    stoch = clamp((price - low_52w) / max(0.01, high_52w - low_52w) * 100)
    range_pos_5y = clamp((price - low_all) / max(0.01, high_all - low_all) * 100)
    market_cap_b = fundamentals.get("marketCapB") or meta.get("marketCapB") or synthetic_cap(meta["symbol"], meta["sector"])
    quote_volume = meta.get("quoteVolume")
    volume_ratio = (quote_volume / volume_avg) if quote_volume and volume_avg else (volumes[-1] / volume_avg if volume_avg else 1.0)
    ytd_base = ytd_base_close(rows, closes)

    stock = {
        "ticker": meta["symbol"],
        "company": meta["company"],
        "industry": meta["industry"],
        "sector": meta["sector"],
        "bucket": cap_bucket(market_cap_b, meta.get("groups", set())),
        "groups": sorted(meta.get("groups", set())),
        "price": round(price, 2),
        "changePct": round(change_pct, 1),
        "weekChangePct": pct(price, lookback(closes, 6)),
        "monthChangePct": pct(price, lookback(closes, 22)),
        "threeMonthChangePct": pct(price, lookback(closes, 64)),
        "ytdChangePct": pct(price, ytd_base),
        "marketCapB": round(market_cap_b, 3),
        "volumeRatio": round(max(0.1, volume_ratio), 1),
        # 진짜 Wilder RSI(14). 실측 이력(yahoo/yahoo-cache)+종가 ≥15 개일 때만 채우고,
        # 합성 랜덤워크 종목은 None(프론트 "—"). 예전엔 모멘텀 근사치를 RSI 로 위장했다.
        "rsi14": rsi14,
        "stochK": stoch,
        "newHighDistancePct": round((1 - price / high_52w) * 100, 1),
        "newHighRecency4w": 1 if price >= high_52w * 0.99 else (2 if price >= high_52w * 0.96 else "None"),
        # 전체 이력(최대 5년) 기준 — 예전 stochK/newHighDistancePct 가 실제로 재던 값.
        "rangePos5yPct": range_pos_5y,
        "newHighDistance5yPct": round((1 - price / high_all) * 100, 1),
        "closeSeries": [round(value, 2) for value in closes[-40:-1]] + [round(price, 2)],
        "historySource": history_source,
    }
    # 거래량(주)·거래대금(통화 단위). KR 은 네이버가 준 대금(백만원 → 원)을 그대로 쓰고,
    # US 는 소스에 대금이 없어 가격 × 거래량으로 근사한다(화면에 '근사' 표기).
    session_volume = session_volume_for(meta, rows, price_date, history_source)
    if session_volume is not None:
        stock["volume"] = session_volume
    amount = session_amount_for(meta, price, session_volume)
    if amount is not None:
        stock["amount"] = amount
    # 가격 기준 거래일(뉴욕 날짜). 야후 날짜로 확인된 종목만 — 스크리너 값은 날짜가 없다.
    if price_date:
        stock["priceDate"] = price_date
        if bar_missing:
            stock["sessionBarMissing"] = True
    # 실측 EPS(TTM) 를 라이트 스냅샷에 노출한다(테이블이 읽는 곳). 유한한 실수일 때만.
    # epsNextY 는 있으면 성장 참고용으로 함께 노출한다.
    eps_ttm = fundamentals.get("epsTtm")
    if isinstance(eps_ttm, (int, float)) and not isinstance(eps_ttm, bool) and math.isfinite(eps_ttm):
        stock["epsTtm"] = round(float(eps_ttm), 2)
    eps_next = fundamentals.get("epsNextY")
    if isinstance(eps_next, (int, float)) and not isinstance(eps_next, bool) and math.isfinite(eps_next):
        stock["epsNextY"] = round(float(eps_next), 2)
    if meta.get("etfCategory"):
        stock["etfCategory"] = meta["etfCategory"]
    # chartSeries 는 **실측 이력일 때만** 발행한다. 예전엔 preferHistory 로 갈랐는데
    # 그 조건은 두 방향으로 다 틀렸다(2026-09-03 수정):
    #  (1) preferHistory 에서 하루라도 빠지면, 캐시로 되살린 실측 rows 가 있어도
    #      chartSeries 를 안 써서 다음 실행의 load_cached_history 가 빈손이 되고
    #      historySource 가 yahoo-cache → snapshot 으로 영구 강등됐다. KR 국내
    #      3,774 종목 중 1,322 개(35%)가 이렇게 차트를 잃었다.
    #  (2) 반대로 preferHistory 인데 fetch 도 캐시도 실패한 종목은 합성 랜덤워크
    #      OHLC 를 차트로 발행하고 있었다(KR 기준 390 종목). "지어낸 수치를
    #      발행하지 않는다" 에 정면으로 어긋난다 — rsi14 와 같은 기준으로 맞춘다.
    if history_source in REAL_HISTORY_SOURCES:
        history_rows = rows[-1260:]
        # 마지막 봉 종가를 현재가로 바꾸는 건 그 봉이 **기준일(priceDate) 봉일 때만**이다.
        # 소형주(yahoo-spark)는 bar_missing 을 끄므로, 예전엔 몇 주 묵은 캐시 마지막 봉(예: 09-18)의
        # 종가에 오늘 가격이 실행마다 덮였다 — 2026-10-21 실측 US details 7,247개 중 624개(8.6%)의
        # 마지막 봉 종가가 그 봉의 고가·저가 밖이었다(AEIS 09-18 고 262.95·저 256.76·종 239.65,
        # AMTD 10-15 고 0.62·종 24.78 → 섹터 평균 등락률 +6.4% 왜곡).
        last_date = str(history_rows[-1].get("date") or "") if history_rows else ""
        # KR 은 기준일 거래량이 0 이면(개장 전 실행 등) priceDate 를 넘기지 않는다 — 그래도 시세 기준일(quoteDate)이
        # 마지막 봉보다 뒤면 그 봉은 기준일 봉이 아니므로 덮지 않는다(묵은 yahoo-cache 봉 종가 오염 방지).
        guard_date = price_date or meta.get("quoteDate")
        overwrite_last = not bar_missing and (not guard_date or not last_date or last_date >= guard_date)
        stock["chartSeries"] = [
            [
                round(row["open"], 2),
                round(row["high"], 2),
                round(row["low"], 2),
                round(price if index == len(history_rows) - 1 and overwrite_last else row["close"], 2),
                int(row["volume"]),
                row.get("date"),  # YYYY-MM-DD for the chart x-axis (None if unavailable)
            ]
            for index, row in enumerate(history_rows)
        ]
        # 배당 이벤트(ex-date, 주당 금액). 실측 이력 fetch/캐시에서만 채워지며,
        # 통계 빌더·analysis.js 가 '배당 포함 총수익' 전방 수익률에 쓴다.
        if meta.get("dividends"):
            stock["dividends"] = meta["dividends"]
        # 액면분할(최근 10년, [날짜, 분자, 분모]). None 이면 아직 모름 — 키를 싣지 않는다.
        if meta.get("splits") is not None:
            stock["splits"] = meta["splits"]
    else:
        # 없는 데이터는 기능을 끈다 — 빈 배열 + 사유를 명시해 UI 가 "데이터 부족" 대신
        # 이유를 말할 수 있게 하고, 정직성 게이트가 셀 수 있게 한다.
        stock["chartSeries"] = []
        stock["chartUnavailableReason"] = history_unavailable_reason(meta)
    if fundamentals:
        stock["fundamentals"] = fundamentals
    if meta.get("news"):
        stock["news"] = meta["news"]
    return stock


# 52주 = 252 거래일(make_stock 의 high_52w/low_52w/stochK/newHighDistancePct 창).
WEEKS_52_BARS = 252


def _positive_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def session_volume_for(meta, rows, price_date, history_source):
    """가격 기준 세션의 거래량(주). 시세 소스 값이 우선이고, 없으면 실측 일봉의 마지막 봉 —
    단 그 봉이 기준일 봉일 때만(날짜를 모르면 마지막 봉). 합성 이력의 거래량은 쓰지 않는다."""
    quote = _positive_number(meta.get("quoteVolume"))
    if quote is not None:
        return int(round(quote))
    if history_source not in REAL_HISTORY_SOURCES or not rows:
        return None
    last = rows[-1]
    if price_date and str(last.get("date") or "") != str(price_date):
        return None
    bar = _positive_number(last.get("volume"))
    return int(round(bar)) if bar is not None else None


def session_amount_for(meta, price, volume):
    """거래대금(원 또는 달러, 정수). meta 에 quoteAmount 키가 있으면(KR, 백만원 단위) 그 값만 쓴다 —
    없다고 가격 × 거래량으로 지어내지 않는다. 그 키가 없는 시장(US)은 가격 × 거래량 근사."""
    if "quoteAmount" in meta:
        millions = _positive_number(meta.get("quoteAmount"))
        return int(round(millions * 1_000_000)) if millions is not None else None
    px = _positive_number(price)
    if px is None or not volume:
        return None
    return int(round(px * volume))


def lookback(values, periods):
    if not values:
        return 0
    if len(values) > periods:
        return values[-periods]
    return values[0]


def ytd_base_close(rows, closes):
    # 미국 종목의 연초 기준은 **뉴욕 시각의 해**다. KST 로 보면 매년 1월 1일
    # 오전 9시간 동안(그리고 12월 31일 밤) 한 해가 어긋난다.
    current_year = str(datetime.now(ET_TZ).year)
    for row in rows:
        if str(row.get("date", "")).startswith(current_year):
            return row["close"]
    return lookback(closes, 252)


def cap_bucket(market_cap_b, groups):
    if "all_misc" in groups:
        return "all_misc"
    if market_cap_b >= 10:
        return "gte10b"
    if market_cap_b >= 1:
        return "1to10b"
    return "lt1b"


def synthetic_cap(symbol, sector):
    sector_base = {
        "TECHNOLOGY": 95, "COMMUNICATION SERVICES": 80, "FINANCIAL": 55,
        "HEALTHCARE": 70, "ENERGY": 50, "CONSUMER CYCLICAL": 45,
        "CONSUMER DEFENSIVE": 45, "UTILITIES": 30, "REAL ESTATE": 25,
        "INDUSTRIALS": 45, "BASIC MATERIALS": 35,
    }.get(sector, 20)
    return max(0.1, sector_base * (0.05 + stable_unit(symbol + "cap") * 2.8))


def load_leveraged_etf_catalog_items():
    script = ROOT / "scripts" / "build_leveraged_etf_catalog.py"
    if not script.exists():
        return []
    spec = importlib.util.spec_from_file_location("build_leveraged_etf_catalog", script)
    if spec is None or spec.loader is None:
        return []
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    screener_rows = fetch_nasdaq_etf_screener()
    return mod.catalog_items(screener_rows=screener_rows)


def build_leveraged_etf_metas():
    """Include curated leveraged/inverse/option ETFs in the daily snapshot universe."""
    metas = {}
    for item in load_leveraged_etf_catalog_items():
        symbol = item["ticker"]
        group = item.get("group") or "레버리지·옵션 ETF"
        metas[symbol] = {
            "symbol": symbol,
            "company": item.get("name") or symbol,
            "sector": "EXCHANGE TRADED FUNDS",
            "industry": f"Leveraged/Option ETF — {group}",
            "marketCapB": ETF_CAP_HINTS.get(symbol, 0.15),
            "groups": {"all_misc", "all_with_etf", "lev_etf"},
            "etfCategory": group,
            "levEtfType": item.get("type", "leveraged"),
            "preferHistory": True,
        }
    return metas


def merge_meta(existing, incoming):
    if not existing:
        return incoming
    existing["groups"].update(incoming.get("groups", set()))
    for key in ["company", "sector", "industry", "quotePrice", "quoteChangePct", "quoteVolume", "marketCapB", "etfCategory"]:
        value = incoming.get(key)
        if value not in (None, "", "Other") and (not existing.get(key) or key in {"quotePrice", "quoteChangePct", "quoteVolume"}):
            existing[key] = value
    if incoming.get("marketCapB") and incoming["marketCapB"] > existing.get("marketCapB", 0):
        existing["marketCapB"] = incoming["marketCapB"]
    return existing


def build_universe():
    universe = {}
    exchange_groups = fetch_exchange_groups()
    etf_metas, etf_category_map, etf_universe_count = build_etf_catalog()

    for meta in fetch_nasdaq_screener():
        meta["groups"].update(exchange_groups.get(meta["symbol"], set()))
        universe[meta["symbol"]] = merge_meta(universe.get(meta["symbol"]), meta)

    for symbol, company, gics_sector, sub_industry in fetch_sp500_constituents():
        if symbol in DUPLICATE_SHARE_CLASSES:
            continue
        meta = {
            "symbol": symbol,
            "company": company,
            "sector": map_sector(gics_sector),
            "industry": sub_industry or "Other",
            "marketCapB": MARKET_CAP_B.get(symbol),
            "groups": {"all_us", "idx_sp500", *exchange_groups.get(symbol, set())},
        }
        universe[symbol] = merge_meta(universe.get(symbol), meta)
        # S&P 500 은 위키 GICS 섹터·세부업종이 나스닥 스크리너(SIC 기반)보다 우선한다.
        # 나스닥은 담배(MO·PM)를 'Health Care / Medicinal Chemicals and Botanical Products' 로
        # 분류해 화면에 '헬스케어·의약품' 으로 나왔다(GICS 는 Consumer Staples / Tobacco).
        # 섹터가 서로 다를 때만 바꾼다(세부업종도 함께 — 나스닥 업종명이 틀린 섹터에 딸려 있으므로).
        # 같으면 나스닥 업종명을 둬서 유사종목(같은 업종) 비교가 S&P 500 안팎으로 섞이지 않게 한다.
        if meta["sector"] != "MISC" and universe[symbol].get("sector") != meta["sector"]:
            universe[symbol]["sector"] = meta["sector"]
            if sub_industry:
                universe[symbol]["industry"] = sub_industry

    for symbol in fetch_nasdaq100_symbols():
        if symbol in DUPLICATE_SHARE_CLASSES:
            continue
        meta = {
            "symbol": symbol,
            "company": symbol,
            "sector": "MISC",
            "industry": "Other",
            "marketCapB": MARKET_CAP_B.get(symbol),
            "groups": {"all_us", "idx_ndx100", *exchange_groups.get(symbol, set())},
        }
        universe[symbol] = merge_meta(universe.get(symbol), meta)

    # 튜플의 bucket 은 쓰지 않는다. 시총 버킷은 cap_bucket(marketCapB) 이 계산하는 값이
    # 정답이고, groups 에 손으로 박아두면 종목이 자라도 안 바뀐다 — 실제로 RKLB(44B)·
    # IONQ(14B) 가 10B 를 넘은 뒤에도 groups 엔 "1to10b" 가 남아 bucket 필드와 어긋났다.
    for symbol, (company, sector, industry, _bucket, cap) in EXTRA_GROWTH.items():
        meta = {
            "symbol": symbol,
            "company": company,
            "sector": sector,
            "industry": industry,
            "marketCapB": cap,
            "groups": {"all_us", *exchange_groups.get(symbol, set())},
        }
        universe[symbol] = merge_meta(universe.get(symbol), meta)

    for symbol, meta in etf_metas.items():
        universe[symbol] = merge_meta(universe.get(symbol), meta)

    lev_etf_count = 0
    for symbol, meta in build_leveraged_etf_metas().items():
        universe[symbol] = merge_meta(universe.get(symbol), meta)
        lev_etf_count += 1

    exchange_backfill_count = 0
    for row in iter_exchange_listed_rows():
        symbol = row["symbol"]
        if symbol in DUPLICATE_SHARE_CLASSES or not is_common_equity(symbol, row["company"]):
            continue
        if symbol in universe:
            universe[symbol]["groups"].update(row["groups"])
            continue
        listed_groups = set(row["groups"])
        universe[symbol] = merge_meta(universe.get(symbol), {
            "symbol": symbol,
            "company": row["company"],
            "sector": "MISC",
            "industry": "Other",
            "marketCapB": MARKET_CAP_B.get(symbol),
            "groups": {"all_us", *listed_groups},
            "preferHistory": bool(listed_groups & {"idx_nyse", "idx_nasdaq", "idx_amex"}),
        })
        exchange_backfill_count += 1

    metas = list(universe.values())
    metas.sort(key=lambda item: history_priority(item), reverse=True)
    real_symbols = {meta["symbol"] for meta in metas[:MAX_REAL_HISTORY]}
    for meta in metas:
        if meta["symbol"] in real_symbols or "all_misc" in meta["groups"] or is_active_small_cap(meta):
            meta["preferHistory"] = True
        else:
            meta["preferHistory"] = False
    fundamental_symbols = {meta["symbol"] for meta in metas[:MAX_FUNDAMENTALS]}
    for meta in metas:
        groups = set(meta.get("groups") or [])
        meta["preferFundamentals"] = (
            "all_misc" not in groups
            and meta.get("sector") != "EXCHANGE TRADED FUNDS"
            and (
                "idx_sp500" in groups
                or "idx_ndx100" in groups
                or "idx_nyse" in groups
                or "idx_nasdaq" in groups
                or meta["symbol"] in fundamental_symbols
                or is_active_small_cap(meta)
                or float(meta.get("marketCapB") or 0) >= 0.05
            )
        )
    return metas, etf_category_map, etf_universe_count, lev_etf_count, exchange_backfill_count


def history_priority(meta):
    groups = meta.get("groups", set())
    score = meta.get("marketCapB") or 0
    if "idx_sp500" in groups:
        score += 10_000
    if "idx_ndx100" in groups:
        score += 8_000
    if "all_misc" in groups:
        score += 6_000
    return score


def is_active_small_cap(meta):
    symbol = meta.get("symbol")
    if symbol in THEMATIC_REAL_SYMBOLS:
        return True
    cap = meta.get("marketCapB") or 0
    volume = meta.get("quoteVolume") or 0
    change = abs(meta.get("quoteChangePct") or 0)
    if volume >= ACTIVE_LIQUID_MIN_VOLUME:
        return True
    if change >= ACTIVE_MOVER_MIN_CHANGE_PCT and volume >= ACTIVE_MOVER_MIN_VOLUME:
        return True
    return cap >= ACTIVE_SMALL_CAP_MIN_CAP_B and volume >= ACTIVE_SMALL_CAP_MIN_VOLUME


# ===================== 비정상 당일 등락률 가드(2026-10-21) =====================
# 야후 spark 의 전일 종가에 역분할·ADS 비율 변경이 반영되지 않으면 당일 등락률이 수천 %로 튄다(AMTD +4,875.9%·
# CAPS +2,855.6%·GP +372.0%, 셋 다 거래량비 0.1~0.2). 그 한 종목이 섹터 평균·시장 폭 집계를 오염시켰다.
# |등락률| 이 IMPLAUSIBLE_CHANGE_PCT 를 넘는데 거래량 급증 근거(거래량비 ≥ IMPLAUSIBLE_VOLUME_RATIO)가 없거나,
# 최근 분할 이벤트가 있으면(= 분할 미반영 전일가와 비교한 값일 가능성) changePctSuspect 로 표시한다. 값은 바꾸지
# 않는다(진짜 등락률을 모르므로 지어내지 않는다) — 집계(섹터·시장 폭·요약)만 이 종목을 뺀다.
IMPLAUSIBLE_CHANGE_PCT = 300.0
IMPLAUSIBLE_VOLUME_RATIO = 3.0
IMPLAUSIBLE_SPLIT_LOOKBACK_DAYS = 10


def flag_implausible_change(stock, splits=None):
    """비정상 당일 등락률이면 stock["changePctSuspect"] 에 사유("split"|"noVolume")를 넣고 돌려준다. 정상이면 None."""
    chg = stock.get("changePct")
    if not isinstance(chg, (int, float)) or isinstance(chg, bool) or not math.isfinite(chg):
        return None
    if abs(chg) <= IMPLAUSIBLE_CHANGE_PCT:
        return None
    ref = str(stock.get("priceDate") or datetime.now(ET_TZ).date().isoformat())[:10]
    recent_split = False
    try:
        ref_day = date.fromisoformat(ref)
        for entry in (splits if splits is not None else stock.get("splits")) or []:
            try:
                gap = (ref_day - date.fromisoformat(str(entry[0])[:10])).days
            except (TypeError, ValueError, IndexError):
                continue
            if 0 <= gap <= IMPLAUSIBLE_SPLIT_LOOKBACK_DAYS:
                recent_split = True
                break
    except ValueError:
        pass
    ratio = stock.get("volumeRatio")
    volume_backed = isinstance(ratio, (int, float)) and math.isfinite(ratio) and ratio >= IMPLAUSIBLE_VOLUME_RATIO
    if volume_backed and not recent_split:
        return None
    reason = "split" if recent_split else "noVolume"
    stock["changePctSuspect"] = reason
    return reason


def change_trusted(item):
    """집계에 써도 되는 당일 등락률인가(flag_implausible_change 가 표시하지 않았나)."""
    return not item.get("changePctSuspect")


def build_summary(stocks):
    stock_rows = [item for item in stocks if item["sector"] != "EXCHANGE TRADED FUNDS" and change_trusted(item)]
    sector_scores = {}
    for item in stock_rows:
        sector_scores.setdefault(item["sector"], []).append(item["changePct"])
    ranked = sorted(
        ((sector, sum(values) / len(values)) for sector, values in sector_scores.items()),
        key=lambda item: item[1],
        reverse=True,
    )
    ai_names = {"NVDA", "PLTR", "APP", "HOOD", "RKLB", "IONQ"}
    ai_up = sum(1 for item in stocks if item["ticker"] in ai_names and item["monthChangePct"] > 0)
    return {
        "marketTone": "기술주 우세" if ranked and ranked[0][0] in {"TECHNOLOGY", "COMMUNICATION SERVICES"} else "혼조",
        "strongSector": ranked[0][0] if ranked else "N/A",
        "weakSector": ranked[-1][0] if ranked else "N/A",
        "aiBreadth": f"AI 성장주 {len(ai_names)}개 중 {ai_up}개 단기 상승",
    }


def _detail_safe_name(ticker):
    safe = re.sub(r"[^A-Z0-9._-]", "_", str(ticker).upper())
    if safe.split(".")[0] in {"CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"}:
        safe = f"_{safe}"
    return safe


def _cached_dividends(detail):
    """detail 의 dividends([["YYYY-MM-DD", amount], ...])를 검증해 돌려준다.
    yahoo-cache 폴백 시 배당도 함께 이월되어야 fetch 실패가 배당을 지우지 않는다."""
    out = []
    for entry in detail.get("dividends") or []:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        try:
            date = str(entry[0])
            amount = float(entry[1])
        except (TypeError, ValueError):
            continue
        if date and amount > 0:
            out.append([date, amount])
    out.sort()
    return out


# US 야후 봉은 종가가 늘 [저가, 고가] 안이고 chartSeries 는 셋 다 round(·, 2) 라(단조 함수) 반올림으로도 밖으로
# 나갈 수 없다 — 0.1%(감시 data_health_core 와 같은 기준)만 넘어도 오염이다. 2% 여유를 두면 2026-10-21 실측
# 오염 봉 1,131개 중 255개(ABCB 고 83.50·저 82.03·종 80.68 등, 전부 yahoo-cache)가 살아남았다. KR 은 마지막 봉
# 종가를 KRX 종가로 맞추고(align_last_bar_to_close) 고·저는 다른 원천일 수 있어 2% 그대로 둔다.
US_CORRUPT_BAR_TOL = 0.001
KR_CORRUPT_BAR_TOL = 0.02


def drop_corrupted_last_bar(rows, tol=KR_CORRUPT_BAR_TOL):
    """캐시 rows 의 마지막 봉 종가가 그 봉의 고가·저가 범위를 tol(기본 2%) 넘게 벗어나면 그 봉을 버린다. 버렸으면 True.

    make_stock 이 묵은 캐시 마지막 봉의 종가 칸에 다른 날 가격을 덮던 버그(US 2026-10-21 수정, KR 은 2026-09-30
    이전 코드)로 오염된 캐시가 남아 있다 — 진짜 종가를 알 수 없으므로 봉을 통째로 뺀다(다음 실측 수집이 그 날짜를
    다시 채운다). 지어낸 값으로 메우지 않는다. US·KR load_cached_history 가 같이 쓴다.
    """
    if not rows:
        return False
    last = rows[-1]
    try:
        high, low, close = float(last["high"]), float(last["low"]), float(last["close"])
    except (KeyError, TypeError, ValueError):
        return False
    if high > 0 and low > 0 and not (low * (1 - tol) <= close <= high * (1 + tol)):
        rows.pop()
        return True
    return False


def _cached_last_bar_date(symbol):
    """직전 US detail 의 chartSeries 마지막 '온전한' 봉 날짜(없거나 못 읽으면 None).

    마지막 봉이 오염(종가가 고·저 밖 — drop_corrupted_last_bar 기준)이면 load_cached_history 가 그 봉을 버리므로
    그 앞 봉 날짜를 돌려준다(재수집 순번이 실제로 쓰일 rows 기준이 되게)."""
    try:
        with open(DETAILS_DIR / f"{_detail_safe_name(symbol)}.json", encoding="utf-8") as handle:
            series = json.load(handle).get("chartSeries") or []
        rows = [
            {"high": bar[1], "low": bar[2], "close": bar[3], "date": bar[5]}
            for bar in series[-2:] if isinstance(bar, list) and len(bar) > 5 and bar[5]
        ]
        drop_corrupted_last_bar(rows, US_CORRUPT_BAR_TOL)
        return str(rows[-1]["date"]) if rows else None
    except Exception:
        return None


def stale_cache_refresh_symbols(metas, prev_stocks, quota, today=None, last_bar_fn=None):
    """yahoo-cache 로 이월만 되던 종목 중 마지막 봉이 STALE_CACHE_DAYS 넘게 지난 것을 오래된 순으로 quota 개.

    호출부가 이 종목들을 preferHistory 로 올리면 build_one 이 야후 일봉을 다시 받아(캐시가 7일 넘게 묵었으면
    fetch_history_smart 가 5y 전체) 빠진 날짜·오염 봉을 버린 날짜를 실측으로 채운다. 지어낸 봉은 없다 —
    받지 못하면 직전 캐시 이월(현행)으로 돌아간다. 같은 날짜면 시총 큰 순.
    """
    if quota <= 0:
        return set()
    if today is None:
        today = datetime.now(ET_TZ).date()
    cutoff = (today - timedelta(days=STALE_CACHE_DAYS)).isoformat()
    last_bar = last_bar_fn or _cached_last_bar_date
    listed = {meta["symbol"] for meta in metas if not meta.get("preferHistory")}
    stale = []
    for item in prev_stocks or []:
        ticker = str(item.get("ticker") or "")
        if item.get("historySource") != "yahoo-cache" or ticker not in listed:
            continue
        last = last_bar(ticker)
        if last and last < cutoff:
            stale.append((last, -float(item.get("marketCapB") or 0), ticker))
    stale.sort()
    return {ticker for _last, _cap, ticker in stale[:quota]}


def promote_stale_cache_refresh(universe, prev_stocks, quota=None, **kwargs):
    """stale_cache_refresh_symbols 대상을 preferHistory 로 올리고 그 수를 돌려준다."""
    quota = HISTORY_STALE_REFRESH_PER_RUN if quota is None else quota
    stale = stale_cache_refresh_symbols(universe, prev_stocks, quota, **kwargs)
    for meta in universe:
        if meta["symbol"] in stale:
            meta["preferHistory"] = True
            meta["staleCacheRefresh"] = True
    if stale:
        print(f"[이력] 마지막 봉이 {STALE_CACHE_DAYS}일 넘게 묵은 캐시 {len(stale)}개를 다시 수집(실행당 상한 {quota})")
    return len(stale)


def load_cached_history(symbol):
    """직전 발행된 detail 의 실측 chartSeries 를 rows 로 복원한다(fetch 실패 폴백).

    실측(yahoo/yahoo-cache) 이력만 재사용한다 — 합성 이력을 재사용하면
    가짜 데이터가 캐시를 타고 영속하기 때문. 반환: (rows, dividends) 또는 None.
    """
    try:
        path = DETAILS_DIR / f"{_detail_safe_name(symbol)}.json"
        with open(path, encoding="utf-8") as handle:
            detail = json.load(handle)
        if detail.get("historySource") not in {"yahoo", "yahoo-cache"}:
            return None
        rows = []
        for entry in detail.get("chartSeries") or []:
            if not entry or len(entry) < 6 or entry[5] is None:
                continue
            rows.append({
                "date": entry[5],
                "open": float(entry[0]),
                "high": float(entry[1]),
                "low": float(entry[2]),
                "close": float(entry[3]),
                "volume": float(entry[4] or 0),
            })
        drop_corrupted_last_bar(rows, US_CORRUPT_BAR_TOL)
        if len(rows) < 30:
            return None
        remember_cached_splits(symbol, detail)
        return rows, _cached_dividends(detail)
    except Exception:
        return None


# ===================== 증분 이력 수집(range=1y 병합) =====================
# 매일 ~3,200 preferHistory 종목의 5y 이력을 통째로 다시 받는 대신, 캐시된
# detail 이 신선하면 range=1y 만 받아 캐시 꼬리에 병합한다. KR 파이프라인
# (update_korea_data)도 아래 헬퍼들을 UD.* 로 그대로 재사용한다.

FORCE_FULL_HISTORY = False        # --full-history 플래그(수동 복구용)
HISTORY_BAR_CAP = 1260            # 5y 일봉 상한(기존 rows[-1260:] 과 동일)
INCREMENTAL_RANGE = "1y"
INCREMENTAL_MIN_BARS = 750        # 캐시가 이보다 짧으면 5y 전체 수집
INCREMENTAL_MAX_AGE_DAYS = 7      # 캐시 마지막 봉이 이보다 오래되면 전체 수집
INCREMENTAL_OVERLAP_CHECK = 3     # 겹침 구간에서 비교할 최근 봉 수
INCREMENTAL_OVERLAP_TOL = 0.005   # 종가 상대 오차 허용치(0.5%)
FULL_REFRESH_FRACTION = 1 / 30    # 매일 결정론적으로 전체 재수집할 비율


def should_force_full_refresh(symbol, today):
    """롤링 전체갱신: 매일 약 1/30 종목을 결정론적으로 5y 전체 재수집한다.

    증분 병합의 미세 드리프트(재조정·정정)가 한 달 이상 누적되지 않게 하는
    안전장치. random 금지 — KST 날짜의 일(day-of-month)과 심볼 해시로 고정.
    """
    return stable_unit(f"{symbol}:full:{today.day}") < FULL_REFRESH_FRACTION


def history_cache_usable(rows, today):
    """캐시가 증분 병합 기반으로 쓸 만한가: 충분히 길고(≥750봉) 최신(≤7일)."""
    if not rows or len(rows) < INCREMENTAL_MIN_BARS:
        return False
    try:
        last = datetime.strptime(str(rows[-1].get("date")), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False
    age = (today - last).days
    return 0 <= age <= INCREMENTAL_MAX_AGE_DAYS


def history_overlap_ok(cached_rows, fresh_rows):
    """분할/재조정 가드. 야후 raw OHLC 는 분할 시 과거 전체가 소급 조정되므로
    분할 직후엔 캐시 꼬리와 새 1y 구간의 겹치는 종가가 어긋난다. 겹치는 최근
    3개 날짜의 종가가 하나라도 0.5% 넘게 다르거나, 겹침 날짜가 서로 안 맞으면
    (드문 달력 불일치) 캐시를 버리고 5y 전체를 다시 받아야 한다 → False.

    단, 캐시의 '마지막' 봉은 비교에서 제외한다: 스냅샷이 세션 중(KR 15:42)이나
    확정 전 스텁 상태에서 저장한 미확정 봉일 수 있어 정상인데도 어긋난다
    (실측 2026-07-24: SPY 1.2%·005930 3.2%). 그 봉은 병합에서 어차피 fresh 로
    교체되므로 제외해도 무해하고, 분할은 과거 전체를 조정하므로 그 직전
    3봉만으로 충분히 잡힌다."""
    if not fresh_rows or not cached_rows:
        return False
    fresh_close = {row["date"]: row["close"] for row in fresh_rows}
    first_fresh = fresh_rows[0]["date"]
    overlap = [row for row in cached_rows if row["date"] >= first_fresh]
    recent = overlap[:-1][-INCREMENTAL_OVERLAP_CHECK:]
    if len(recent) < INCREMENTAL_OVERLAP_CHECK:
        return False
    for row in recent:
        fresh = fresh_close.get(row["date"])
        cached = row.get("close")
        if fresh is None or not cached:
            return False
        if abs(fresh - cached) / abs(cached) > INCREMENTAL_OVERLAP_TOL:
            return False
    return True


def merge_history_rows(cached_rows, fresh_rows, cap=HISTORY_BAR_CAP):
    """새 구간 시작일 이전의 캐시 봉 + 새 봉. 날짜 중복 없음·오름차순 보장."""
    first_fresh = fresh_rows[0]["date"]
    merged = [row for row in cached_rows if row["date"] < first_fresh]
    merged.extend(fresh_rows)
    return merged[-cap:]


def merge_dividend_events(cached_divs, fresh_divs):
    """날짜 기준 합집합(같은 날짜는 fresh 우선), 정렬. 캐시는 1년 이전 구간을,
    fresh(1y)는 최근 1년을 커버하므로 합집합이 5y 배당 집합을 보존한다."""
    by_date = {}
    for entry in cached_divs or []:
        try:
            by_date[str(entry[0])] = [str(entry[0]), float(entry[1])]
        except (TypeError, ValueError, IndexError):
            continue
    for entry in fresh_divs or []:
        try:
            by_date[str(entry[0])] = [str(entry[0]), float(entry[1])]
        except (TypeError, ValueError, IndexError):
            continue
    return [by_date[date] for date in sorted(by_date)]


def fetch_history_smart(symbol, fetch_fn, load_cache_fn, force_full=False, today=None):
    """preferHistory 이력 수집 진입점: 캐시가 신선하면 range=1y 증분 + 병합.

    fetch_fn(range_str) -> (rows, dividends), load_cache_fn() -> (rows, dividends)|None.
    반환 (rows, dividends, mode); mode ∈ {"incremental", "full", "full-mismatch"}.
    병합 결과도 오늘 실측이므로 호출부는 historySource 를 "yahoo" 로 둔다
    (정직성 게이트의 실측 집계 의미 유지). fetch 예외는 그대로 전파해
    기존 yahoo-cache/합성 폴백 경로가 오늘과 동일하게 동작한다.
    """
    if today is None:
        today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    if not force_full and not should_force_full_refresh(symbol, today):
        cached = load_cache_fn()
        if cached and history_cache_usable(cached[0], today):
            fresh_rows, fresh_divs = fetch_fn(INCREMENTAL_RANGE)
            if history_overlap_ok(cached[0], fresh_rows):
                rows = merge_history_rows(cached[0], fresh_rows)
                divs = merge_dividend_events(cached[1], fresh_divs)
                # 병합 후 차트 시작일 이전 배당은 잘라낸다(전체 수집과 동일 규칙).
                divs = [d for d in divs if d[0] >= rows[0]["date"]]
                return rows, divs, "incremental"
            # 겹침 종가 불일치 → 분할/재조정 의심, 캐시 폐기 후 전체 재수집.
            rows, divs = fetch_fn("5y")
            return rows, divs, "full-mismatch"
    rows, divs = fetch_fn("5y")
    return rows, divs, "full"


_history_stats = {"incremental": 0, "full": 0, "mismatch": 0}
_history_stats_lock = threading.Lock()


def _note_history_mode(mode):
    with _history_stats_lock:
        if mode == "incremental":
            _history_stats["incremental"] += 1
        else:
            _history_stats["full"] += 1
            if mode == "full-mismatch":
                _history_stats["mismatch"] += 1


def history_fetch_summary(stats, lock):
    with lock:
        snap = dict(stats)
    return (f"[이력수집] 증분 {snap['incremental']} · 전체 {snap['full']} · "
            f"오버랩 불일치 {snap['mismatch']}")


# ── PRICE SESSION: 가격 기준 거래일(priceDate) ────────────────────────────────
# 2026-09-25 사고: 09:54 KST 스냅샷의 미국 종목 가격·등락률이 전부 09-23 종가였다
# (NVDA 225.51 −1.5%, 실제 09-24 224.58 −0.41%). 원인 두 가지가 겹쳤다.
#  (1) 가격은 Nasdaq 스크리너(api/screener/stocks)의 lastsale/pctchange 를 날짜 확인
#      없이 썼다. 스크리너는 날짜 필드가 없는 일괄 파일이라, 갱신이 늦은 날(09-25 00:32Z)
#      전 거래일 값을 그대로 줬다. ETF 스크리너는 거의 매일 한 거래일 늦다(SPY 09-17~24 실측).
#  (2) GitHub 크론 지연으로 본체가 00:00 UTC(20:00 ET) 이후에 돌면 야후 일봉에 마지막
#      거래일 봉이 빠져 있었다(09-17·22·23·24·25 다섯 번 모두, 그 전엔 한 번도 없음).
#      그 위에 스크리너 가격을 '마지막 봉의 종가'로 덮어써 09-22 봉에 09-23 종가가 붙었다.
# 이제 실측 이력 종목은 야후의 **날짜가 붙은** 값(일봉 날짜 / meta.regularMarketTime)으로
# 기준일을 정하고 그 날의 종가·전 거래일 종가로 가격·등락률을 만든다. 이력이 없는
# 소형주는 야후 spark 배치의 날짜 붙은 종가를 쓰고(2026-09-26~, 아래 SPARK 절), 스크리너
# 값은 spark 로도 날짜를 못 얻은 종목의 폴백으로만 남는다(priceDate 없음 = 날짜 미확인).
_YAHOO_QUOTES = {}
_YAHOO_QUOTES_LOCK = threading.Lock()


def _finite_or_none(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def yahoo_quote_from_meta(meta):
    """야후 chart meta → {"time", "price", "volume"} (정규장 마지막 체결 시각·가격). 없으면 None."""
    if not isinstance(meta, dict):
        return None
    price = _finite_or_none(meta.get("regularMarketPrice"))
    stamp = _finite_or_none(meta.get("regularMarketTime"))
    if not price or price <= 0 or not stamp:
        return None
    return {
        "time": int(stamp),
        "price": price,
        "volume": _finite_or_none(meta.get("regularMarketVolume")),
    }


def remember_yahoo_quote(symbol, meta):
    quote = yahoo_quote_from_meta(meta)
    if quote:
        with _YAHOO_QUOTES_LOCK:
            _YAHOO_QUOTES[symbol] = quote


def take_yahoo_quote(symbol):
    with _YAHOO_QUOTES_LOCK:
        return _YAHOO_QUOTES.pop(symbol, None)


def _row_day(row):
    try:
        return datetime.strptime(str(row.get("date")), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def resolve_session_price(rows, quote=None, now=None):
    """가격 기준 거래일과 그 날의 종가·전 거래일 종가를 **날짜로** 정한다.

    - 아직 정규장이 안 끝난 날짜의 봉(수동 실행 시 장중 부분 봉)은 버린다.
    - 야후 시세(meta)의 날짜가 마지막 봉보다 뒤이고 그 날 장이 끝났으면, 일봉이 그 날
      봉을 빠뜨린 것이다 → 가격은 시세 가격, 전일 종가는 마지막 봉 종가(barMissing).
      봉을 지어내 붙이지는 않는다(시가를 모른다).
    - 그 밖에는 마지막 완료 봉의 종가가 가격, 그 앞 봉 종가가 전일 종가.
    반환 dict(rows, priceDate, price, prevClose, volume, barMissing) 또는 None(판정 불가).
    """
    if not rows:
        return None
    now_et = (now or datetime.now(ET_TZ)).astimezone(ET_TZ)
    complete = [row for row in rows if _row_day(row) and now_et >= us_session_close(_row_day(row))]
    if not complete:
        return None
    last_day = _row_day(complete[-1])
    quote_day = None
    if quote and quote.get("time"):
        quote_day = datetime.fromtimestamp(quote["time"], ET_TZ).date()
    if quote_day and quote_day > last_day and now_et >= us_session_close(quote_day):
        return {
            "rows": complete,
            "priceDate": quote_day.isoformat(),
            "price": float(quote["price"]),
            "prevClose": float(complete[-1]["close"]),
            "volume": quote.get("volume"),
            "barMissing": True,
        }
    if len(complete) < 2:
        return None
    last = complete[-1]
    return {
        "rows": complete,
        "priceDate": last_day.isoformat(),
        "price": float(last["close"]),
        "prevClose": float(complete[-2]["close"]),
        "volume": last.get("volume"),
        "barMissing": False,
    }


def apply_session_price(meta, session):
    """resolve_session_price 결과를 meta 의 시세 필드에 반영하고 잘린 rows 를 돌려준다."""
    if meta.get("quotePrice") is not None:
        meta["screenerPrice"] = meta.get("quotePrice")
    meta["quotePrice"] = session["price"]
    prev = session["prevClose"]
    meta["quoteChangePct"] = ((session["price"] / prev) - 1) * 100 if prev else None
    if session.get("volume"):
        meta["quoteVolume"] = session["volume"]
    meta["priceDate"] = session["priceDate"]
    meta["priceSource"] = "yahoo"
    meta["sessionBarMissing"] = bool(session["barMissing"])
    return session["rows"]


# 스크리너 신선도 표본: 유동성 큰 대형주(야후 일봉이 확실한 종목).
SCREENER_PROBE_SYMBOLS = (
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "JPM", "LLY",
    "XOM", "WMT", "V", "COST", "NFLX", "ORCL", "BAC", "KO", "PG", "HD",
)
# 전일 대비 움직임이 이보다 작으면 '어느 날 값인지' 가를 수 없어 표본에서 뺀다.
SCREENER_PROBE_MIN_MOVE = 0.002
# 두 종가가 같은 값인지(센트 반올림 오차 허용).
SCREENER_PROBE_MATCH_REL = 0.0003
SCREENER_STALE_RETRIES = int(os.environ.get("SCREENER_STALE_RETRIES", "3"))
SCREENER_STALE_WAIT_SEC = int(os.environ.get("SCREENER_STALE_WAIT_SEC", "600"))


def fetch_yahoo_probe(symbol):
    """표본용 가벼운 조회: 최근 1개월 일봉 + meta 시세. (rows, quote)."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(yahoo_symbol(symbol))}?range=1mo&interval=1d"
    payload = request_json(url, timeout=12)
    result = payload["chart"]["result"][0]
    closes = (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    rows = [
        {"date": datetime.fromtimestamp(ts, tz=ZoneInfo("UTC")).date().isoformat(), "close": float(close)}
        for ts, close in zip(result.get("timestamp") or [], closes)
        if close is not None
    ]
    return rows, yahoo_quote_from_meta(result.get("meta"))


def classify_screener_quotes(screener_prices, sessions):
    """스크리너 가격이 기준일 종가(fresh)인지 전 거래일 종가(stale)인지 표본으로 센다.

    가격이 '비슷한지'로 세션을 추정하지 않는다: 야후가 **날짜를 붙여 준** 두 종가
    (기준일·전 거래일)와 센트 단위로 같은지만 보고, 두 종가가 너무 가까운 종목은 뺀다.
    """
    fresh = stale = other = 0
    session_dates = set()
    for symbol, session in sessions.items():
        price = screener_prices.get(symbol)
        if not session or not price:
            continue
        latest, prev = session["price"], session["prevClose"]
        if not prev or abs(latest - prev) / prev < SCREENER_PROBE_MIN_MOVE:
            continue
        session_dates.add(session["priceDate"])
        if abs(price - latest) / latest <= SCREENER_PROBE_MATCH_REL:
            fresh += 1
        elif abs(price - prev) / prev <= SCREENER_PROBE_MATCH_REL:
            stale += 1
        else:
            other += 1
    if stale > fresh and stale >= 3:
        status = "stale"
    elif fresh >= 3 and fresh >= stale:
        status = "fresh"
    else:
        status = "unknown"
    return {
        "status": status,
        "fresh": fresh,
        "stale": stale,
        "other": other,
        "sessionDate": max(session_dates) if session_dates else None,
    }


def ensure_fresh_screener(universe, *, fetch_screener=None, fetch_probe=None,
                          retries=None, wait_sec=None, sleep=time.sleep, now=None):
    """스크리너가 전 거래일 값이면 기다렸다 다시 받아 universe 의 시세를 갈아 끼운다.

    이력 종목은 build_one 에서 야후 날짜 기준 가격으로 다시 맞추고, 이력 없는 소형주도
    apply_dated_small_cap_quotes 가 야후 spark 의 날짜 붙은 종가로 먼저 맞춘다. 그래서
    여기 결과가 좌우하는 건 spark 에서도 날짜를 못 얻은 종목뿐이다. 소형주 대부분이 날짜
    확인되면 build_snapshot 이 retries=0 으로 불러 재조회 대기(최대 30분)를 건너뛴다.
    status=stale 은 게이트에서 경고로만 쓰이고, 실패 판정은 날짜 미확인·불일치 비율이 한다.
    """
    fetch_screener = fetch_screener or fetch_nasdaq_screener
    fetch_probe = fetch_probe or fetch_yahoo_probe
    retries = SCREENER_STALE_RETRIES if retries is None else retries
    wait_sec = SCREENER_STALE_WAIT_SEC if wait_sec is None else wait_sec
    by_symbol = {meta["symbol"]: meta for meta in universe}
    sessions = {}
    for symbol in SCREENER_PROBE_SYMBOLS:
        if symbol not in by_symbol:
            continue
        try:
            rows, quote = fetch_probe(symbol)
        except Exception as exc:
            print(f"[가격기준일] 표본 {symbol} 야후 조회 실패: {exc}")
            continue
        sessions[symbol] = resolve_session_price(rows, quote, now=now)

    def current_prices():
        return {s: by_symbol[s].get("quotePrice") for s in sessions if s in by_symbol}

    result = classify_screener_quotes(current_prices(), sessions)
    attempt = 0
    while result["status"] == "stale" and attempt < retries:
        attempt += 1
        print(
            f"[가격기준일] Nasdaq 스크리너가 전 거래일 값(표본 fresh {result['fresh']} · "
            f"stale {result['stale']}, 기준일 {result['sessionDate']}) — "
            f"{wait_sec}초 뒤 재조회 {attempt}/{retries}"
        )
        sleep(wait_sec)
        rows = fetch_screener()
        fresh_quotes = {row["symbol"]: row for row in rows}
        probe = classify_screener_quotes(
            {s: (fresh_quotes.get(s) or {}).get("quotePrice") for s in sessions}, sessions,
        )
        if probe["status"] == "stale" or not rows:
            result = probe if rows else result
            continue
        replaced = 0
        for symbol, row in fresh_quotes.items():
            meta = by_symbol.get(symbol)
            if meta is None:
                continue
            if meta.get("priceSource") == "yahoo-spark":
                # 이미 날짜 확인된 종가(apply_dated_small_cap_quotes)는 날짜 없는 값으로 덮지 않는다.
                # 거래량만 갱신한다(spark 에는 거래량이 없다).
                if row.get("quoteVolume") is not None:
                    meta["quoteVolume"] = row["quoteVolume"]
                continue
            for key in ("quotePrice", "quoteChangePct", "quoteVolume"):
                if row.get(key) is not None:
                    meta[key] = row[key]
            replaced += 1
        print(f"[가격기준일] 재조회 스크리너로 {replaced}종목 시세 교체 ({probe['status']})")
        result = probe
    result["retries"] = attempt
    result["sampled"] = len([s for s in sessions.values() if s])
    print(
        f"[가격기준일] 스크리너 {result['status']} (fresh {result['fresh']} · stale {result['stale']} · "
        f"기타 {result['other']}, 기준일 {result['sessionDate']}, 재시도 {attempt})"
    )
    return result


# ── 소형주 날짜 확인 시세: 야후 spark 배치 ────────────────────────────────────
# 2026-09-26 사고(run 36202139416): Nasdaq 스크리너가 01:00Z 무렵 10분 간격 3회 재조회에도
# 전 거래일 값(표본 stale 17 · fresh 0)이라, 스크리너 가격만 쓰던 실측 이력 없는 종목
# ~3,900개가 하루 밀렸다. 스크리너 갱신 시각은 날마다 들쭉날쭉하다(09-22 00:38Z·09-24 00:11Z
# 에는 제때). 그래서 이 종목들도 **날짜가 붙은** 종가로 가격·등락률을 만든다.
# 후보 실측(2026-09-26, 스크리너가 여전히 09-24 값이던 시각, 국내 IP):
#  - 야후 v8 spark(range=5d, interval=1d): crumb 불필요, 요청당 최대 20심볼(21 이상 400),
#    일봉 timestamp+close. 3,938심볼 = 197요청, 4 스레드 20초, 429 없음, 3,924 반환·
#    3,912가 09-25 봉. → 채택. 대형주(#209)와 같은 야후 일봉 날짜 기준이라 일관된다.
#  - 야후 v7 quote: crumb 없이 401. 제외.
#  - Nasdaq api/quote/watchlist: lastTradeTimestamp·previousClosePrice 가 있으나 실질 20심볼
#    상한(200심볼은 404)이고 스크리너와 같은 회사 API. 예비 후보로만 기록.
#  - yfinance download: 내부적으로 심볼별 chart 호출 + pandas 메모리. 제외.
# 실패한 종목은 스크리너 값을 그대로 쓰되 priceDate 를 달지 않는다(날짜 미확인) —
# 신선도 게이트가 그 비율을 센다.
SPARK_BATCH = 20
SPARK_WORKERS = int(os.environ.get("SPARK_WORKERS", "4"))
SPARK_RETRIES = 3
# 소형주 대상 중 이 비율 이상이 '마지막 완료 거래일' 로 날짜 확인되면
# 스크리너 재조회 대기(최대 30분)를 건너뛴다. 아무 날짜나 있으면 통과시키면
# 전 거래일 봉만 받은 날에도 대기를 건너뛴다(2026-09-29 run 36505151016).
SPARK_COVERAGE_SKIP_SCREENER_WAIT = 0.95
# 대상이 이보다 적으면(단위 테스트·부분 실행) chart 보강을 하지 않는다.
SMALL_CAP_BACKFILL_MIN_TARGETS = 30
CHART_BACKFILL_WORKERS = int(os.environ.get("CHART_BACKFILL_WORKERS", "8"))


def fetch_yahoo_spark(symbols, *, fetch_json=None, sleep=time.sleep):
    """야후 spark 한 배치(≤20심볼) → {원래 심볼: [{"date", "close"}, ...]}.

    날짜는 봉 timestamp(정규장 시작 09:30 ET)의 뉴욕 날짜. close 가 None 인 봉은 뺀다.
    429·일시 오류는 잠깐 쉬고 재시도, 끝내 실패하면 빈 dict(그 심볼들은 날짜 미확인).
    """
    fetch_json = fetch_json or (lambda url: request_json(url, timeout=30))
    ysym = {yahoo_symbol(s): s for s in symbols}
    url = "https://query1.finance.yahoo.com/v8/finance/spark?" + urllib.parse.urlencode(
        {"symbols": ",".join(ysym), "range": "5d", "interval": "1d"}
    )
    payload = None
    for attempt in range(SPARK_RETRIES):
        try:
            payload = fetch_json(url)
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt + 1 < SPARK_RETRIES:
                sleep(2 * (attempt + 1))
                continue
            return {}
        except Exception:
            if attempt + 1 < SPARK_RETRIES:
                sleep(1)
                continue
            return {}
    out = {}
    for key, item in (payload or {}).items():
        symbol = ysym.get(key)
        if not symbol or not isinstance(item, dict):
            continue
        rows = []
        for ts, close in zip(item.get("timestamp") or [], item.get("close") or []):
            close = _finite_or_none(close)
            if ts is None or not close or close <= 0:
                continue
            rows.append({"date": datetime.fromtimestamp(ts, ET_TZ).date().isoformat(), "close": close})
        if rows:
            out[symbol] = rows
    return out


def _write_small_cap_session(meta, session):
    """날짜가 확인된 소형주 시세를 meta 에 반영한다.

    priceSource 는 yahoo-spark 로 유지한다. 이 종목의 rows 는 합성이거나 오래된
    캐시라, yahoo 로 두면 make_stock 이 '빠진 봉'으로 보고 합성 시계열을 하루 민다.
    screenerPrice 는 처음 한 번만 남긴다(보강이 원래 스크리너 값을 덮지 않게).
    """
    if "screenerPrice" not in meta and meta.get("quotePrice") is not None:
        meta["screenerPrice"] = meta.get("quotePrice")
    prev = session["prevClose"]
    meta["quotePrice"] = session["price"]
    meta["quoteChangePct"] = ((session["price"] / prev) - 1) * 100 if prev else None
    if session.get("volume"):
        meta["quoteVolume"] = session["volume"]
    meta["priceDate"] = session["priceDate"]
    meta["priceSource"] = "yahoo-spark"


def _fetch_chart_session(meta, *, fetch_probe, sleep, now):
    """종목 chart(일봉 + meta 시세) → (meta, session|None, error|None).

    한 종목 실패가 스냅샷 전체를 멈추지 않게 예외는 삼킨다.
    """
    last = None
    got = None
    try:
        for attempt in range(SPARK_RETRIES):
            try:
                got = fetch_probe(meta["symbol"])
                break
            except Exception as exc:
                last = exc
                if attempt + 1 < SPARK_RETRIES:
                    sleep(1.0 * (attempt + 1))
        if not got:
            return meta, None, last
        rows, quote = got
        session = resolve_session_price(rows or [], quote, now=now)
        current = meta.get("priceDate") or ""
        if not session or session["priceDate"] <= current:
            return meta, None, None
        return meta, session, None
    except Exception as exc:
        return meta, None, exc


def backfill_small_caps_behind_session(targets, *, fetch_probe=None, workers=None,
                                      sleep=time.sleep, now=None, min_targets=None):
    """spark 마지막 봉이 완료 거래일보다 뒤처진 종목을 chart meta 시세로 맞춘다.

    2026-09-29 run 36505151016: 크론이 00:51 UTC 까지 밀렸고, spark(약 01:22Z)의
    5일 일봉이 소형주 3,562/4,001 에서 금요일(09-25)에 멈췄다. 428개만 월요일
    봉이 있었다. 같은 잡의 대형주 chart 는 일봉이 없어도 meta.regularMarketTime
    으로 09-28 종가를 채웠다(sessionBarMissing 233). spark 응답에는 그 시각이 없다.
    기준일이 아닌 종목 비율이 5% 를 넘을 때만(평시 거래정지 ~1% 는 그대로 둔다)
    종목별 chart 를 받아 대형주와 같은 resolve_session_price 로 덮어쓴다.
    """
    empty = {"attempted": 0, "updated": 0, "failed": 0, "expected": None}
    expected = last_completed_session(now)
    if expected is None or not targets:
        return empty
    expected_iso = expected.isoformat()
    empty["expected"] = expected_iso
    floor = SMALL_CAP_BACKFILL_MIN_TARGETS if min_targets is None else min_targets
    lagging = [meta for meta in targets if meta.get("priceDate") != expected_iso]
    # 5% 이하(게이트와 같은 경계)이거나 대상이 너무 적으면 네트워크를 치지 않는다.
    if len(targets) < floor or len(lagging) * 20 <= len(targets):
        return empty
    fetch_probe = fetch_probe or fetch_yahoo_probe
    workers = CHART_BACKFILL_WORKERS if workers is None else workers
    updated = failed = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        fetched = executor.map(
            lambda meta: _fetch_chart_session(meta, fetch_probe=fetch_probe, sleep=sleep, now=now),
            lagging,
        )
        for meta, session, err in fetched:
            if err:
                failed += 1
            if not session:
                continue
            _write_small_cap_session(meta, session)
            updated += 1
    print(
        f"[가격기준일] 소형주 chart 보강: 대상 {len(lagging)} · 기준일 {expected_iso} 로 갱신 {updated} · "
        f"조회 실패 {failed}"
    )
    return {"attempted": len(lagging), "updated": updated, "failed": failed, "expected": expected_iso}


def _summarize_small_cap_dates(targets, *, requests, started, backfill, now):
    dates = {}
    for meta in targets:
        day = meta.get("priceDate")
        if day:
            dates[day] = dates.get(day, 0) + 1
    dated = sum(dates.values())
    expected = last_completed_session(now)
    expected_iso = expected.isoformat() if expected else None
    result = {
        "source": "yahoo-spark",
        "targets": len(targets),
        "dated": dated,
        "undated": len(targets) - dated,
        "priceDateCounts": dict(sorted(dates.items(), key=lambda kv: (-kv[1], kv[0]))[:4]),
        "requests": requests,
        "seconds": round(time.time() - started, 1),
        # 마지막 완료 거래일과 같은 날짜만. 달력을 모르면 None(호출자가 dated 비율로 폴백).
        "onSession": dates.get(expected_iso, 0) if expected_iso else None,
        "expectedSession": expected_iso,
        "chartBackfill": backfill,
    }
    print(
        f"[가격기준일] 소형주 야후 spark: 대상 {result['targets']} · 날짜 확인 {dated} · "
        f"미확인 {result['undated']} · 분포 {result['priceDateCounts']} · "
        f"{result['requests']}요청 {result['seconds']}초"
    )
    return result


def apply_dated_small_cap_quotes(universe, *, fetch_batch=None, fetch_quote=None,
                                workers=None, now=None, min_targets=None):
    """실측 이력 대상이 아닌 종목(소형주 등)의 가격·등락률을 야후 spark 의 날짜 붙은
    종가/전 거래일 종가로 바꾼다. 대형주의 resolve_session_price 를 그대로 써서
    미완료(장중) 봉은 버린다. spark 봉이 완료 거래일보다 밀리면 chart meta 로 보강한다.
    반환: priceCheck["smallCap"] 집계.
    """
    fetch_batch = fetch_batch or fetch_yahoo_spark
    workers = SPARK_WORKERS if workers is None else workers
    targets = [meta for meta in universe if not meta.get("preferHistory")]
    symbols = [meta["symbol"] for meta in targets]
    batches = [symbols[i:i + SPARK_BATCH] for i in range(0, len(symbols), SPARK_BATCH)]
    started = time.time()
    got = {}
    if batches:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
            for part in executor.map(fetch_batch, batches):
                got.update(part or {})
    for meta in targets:
        session = resolve_session_price(got.get(meta["symbol"]) or [], None, now=now)
        if session:
            _write_small_cap_session(meta, session)
    backfill = backfill_small_caps_behind_session(
        targets, fetch_probe=fetch_quote, now=now, min_targets=min_targets,
    )
    return _summarize_small_cap_dates(
        targets, requests=len(batches), started=started, backfill=backfill, now=now,
    )


def summarize_price_dates(stocks):
    """스냅샷 수준 priceDate(날짜 확인 종목의 최빈 기준일)와 집계.

    total/undated 는 신선도 게이트가 '날짜 미확인·기준일 불일치 비율' 을 계산하는 데 쓴다.
    priceDateCounts 는 상위 4개 날짜만 — 기준일이 그 안에 없으면 게이트는 전부 불일치로 본다.
    """
    counts = {}
    bar_missing = 0
    total = 0
    for item in stocks:
        total += 1
        day = item.get("priceDate")
        if day:
            counts[day] = counts.get(day, 0) + 1
        if item.get("sessionBarMissing"):
            bar_missing += 1
    dated = sum(counts.values())
    if not counts:
        return None, {"yahooDated": 0, "sessionBarMissing": bar_missing, "priceDateCounts": {},
                      "total": total, "undated": total}
    price_date = max(counts, key=lambda day: (counts[day], day))
    top = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4])
    return price_date, {
        "yahooDated": dated,
        "sessionBarMissing": bar_missing,
        "priceDateCounts": top,
        "total": total,
        "undated": total - dated,
    }


REAL_HISTORY_SOURCES = frozenset({"yahoo", "yahoo-cache"})
HISTORY_HONESTY_FLOOR = 0.9


def _history_ticker_key(item):
    return str(item.get("ticker") or item.get("symbol") or "")


def history_from_cache_or_synthetic(symbol, meta, load_cache_fn):
    """실측 캐시가 있으면 재사용하고, 없을 때만 합성 미니차트를 쓴다."""
    cached = load_cache_fn(symbol)
    if cached:
        rows, cached_divs = cached
        meta["historySource"] = "yahoo-cache"
        if cached_divs:
            meta["dividends"] = cached_divs
        return rows
    rows = synthetic_history(
        symbol,
        meta.get("quotePrice"),
        meta.get("quoteChangePct"),
        meta.get("quoteVolume"),
    )
    meta["historySource"] = "snapshot"
    return rows


def history_honesty_counts(stocks, prefer_tickers, prev_stocks):
    """오늘 preferHistory 티커 범위에서만 실측 이력을 집계한다.

    직전 스냅샷 전체 실측 수와 비교하면, 이력 대상이 줄어든 날(KR 공시 7일 창이
    공시 집중 구간을 벗어나 preferHistory 가 3434→2226 으로 준 2026-08-24~26)
    야후가 정상이어도 게이트가 영원히 잠긴다. 같은 티커끼리만 비교해야 한다.
    """
    prefer = {str(ticker) for ticker in prefer_tickers if ticker}
    def real_in_scope(items):
        return sum(
            1 for item in items or []
            if _history_ticker_key(item) in prefer
            and item.get("historySource") in REAL_HISTORY_SOURCES
        )
    return {
        "prefer_total": len(prefer),
        "fresh_real": real_in_scope(stocks),
        "prev_in_scope": real_in_scope(prev_stocks),
        "prev_real_all": sum(
            1 for item in prev_stocks or []
            if item.get("historySource") in REAL_HISTORY_SOURCES
        ),
        "cached_count": sum(1 for item in stocks if item.get("historySource") == "yahoo-cache"),
        # 합성 잔존 = 실측이 아닌데도 **내용이 있는** chartSeries 를 발행한 종목.
        # 빈 배열(chartSeries: [] + chartUnavailableReason)은 "없다고 밝힌 것"이므로
        # 지어낸 수치가 아니다 — 여기에 세면 안 된다.
        "fabricated": sum(
            1 for item in stocks
            if item.get("chartSeries") and item.get("historySource") not in REAL_HISTORY_SOURCES
        ),
        # 차트가 없는 종목 수(사유를 밝힌 쪽). 신선도 감시가 비율로 본다.
        "no_chart": sum(1 for item in stocks if not item.get("chartSeries")),
        "total": len(stocks),
    }


def enforce_history_honesty_gate(stocks, prefer_tickers, prev_stocks):
    """같은 티커 집합에서 실측이 직전 대비 10% 이상 급감하면 발행을 중단한다."""
    counts = history_honesty_counts(stocks, prefer_tickers, prev_stocks)
    print(
        f"[이력] preferHistory {counts['prefer_total']} · "
        f"실측 {counts['fresh_real']}"
        f"(직전 동일대상 {counts['prev_in_scope']}, 전체 {counts['prev_real_all']}) · "
        f"실측 재사용 {counts['cached_count']} · 합성 잔존 {counts['fabricated']} · "
        f"차트 없음 {counts['no_chart']}/{counts['total']}"
    )
    prev_in_scope = counts["prev_in_scope"]
    fresh_real = counts["fresh_real"]
    if prev_in_scope >= 100 and fresh_real < prev_in_scope * HISTORY_HONESTY_FLOOR:
        raise SystemExit(
            f"[중단] 실측 이력 {fresh_real} < 직전 동일대상 {prev_in_scope}의 90% — "
            "야후 대규모 스로틀 의심. 직전 스냅샷을 유지하기 위해 발행하지 않는다."
        )
    return counts


def build_one(meta):
    symbol = meta["symbol"]
    mode = None
    try:
        if meta.get("preferHistory"):
            rows, dividends, mode = fetch_history_smart(
                symbol,
                lambda range_: fetch_yahoo_history(symbol, range_=range_),
                lambda: load_cached_history(symbol),
                force_full=FORCE_FULL_HISTORY,
            )
            _note_history_mode(mode)
            meta["historySource"] = "yahoo"
            if dividends:
                meta["dividends"] = dividends
            # 가격·등락률을 날짜가 붙은 야후 값으로 맞춘다(PRICE SESSION 절).
            session = resolve_session_price(rows, take_yahoo_quote(symbol))
            if session:
                rows = apply_session_price(meta, session)
        else:
            # 공시 창·유동성 필터에서 내려간 종목도 직전 실측이 있으면 합성으로 덮지 않는다.
            rows = history_from_cache_or_synthetic(symbol, meta, load_cached_history)
        error = None
    except Exception as exc:
        # 실패했다고 합성 랜덤워크를 실측처럼 발행하면 안 된다("데이터 정직성").
        # 직전 발행분의 실측 이력이 있으면 그걸 재사용하고(yahoo-cache),
        # 그것마저 없을 때만 합성으로 남긴다 — 합성 비율은 build_snapshot 이
        # 임계 초과 시 발행을 중단시킨다.
        rows = history_from_cache_or_synthetic(symbol, meta, load_cached_history)
        if meta.get("historySource") == "yahoo-cache":
            error = f"{symbol}: {exc} (직전 실측 이력 재사용)"
        else:
            error = f"{symbol}: {exc}"
    splits = take_splits(symbol, symbol, mode in {"full", "full-mismatch"})
    if splits is not None:
        meta["splits"] = splits
    if meta.get("preferFundamentals"):
        try:
            price_hint = meta.get("quotePrice") or (rows[-1]["close"] if rows else None)
            cap_hint = meta.get("marketCapB")
            meta["fundamentals"] = fetch_all_fundamentals(symbol, price_hint=price_hint, market_cap_b=cap_hint)
        except Exception as exc:
            meta["fundamentals"] = {}
            error = f"{error}; fundamentals {symbol}: {exc}" if error else f"fundamentals {symbol}: {exc}"
    # earningsHistory는 주간 증분 갱신(earnings_history_store.py)으로만 업데이트합니다.
    # News is attached to every ticker that gets a detail file (real history or fundamentals),
    # so the stock-analysis page can show headlines when it lazily loads that detail file.
    if meta.get("preferHistory") or meta.get("preferFundamentals"):
        news = fetch_news(symbol)
        if news:
            meta["news"] = news
    return make_stock(meta, rows), error


def health(ticker, name, change, note):
    return {"ticker": ticker, "name": name, "changePct": change, "note": note}


def stock_text(item):
    return f"{item.get('ticker', '')} {item.get('company', '')} {item.get('sector', '')} {item.get('industry', '')}".lower()


def has_any(text, terms):
    return any(term in text for term in terms)


def stock_matches_etf_category(item, category, group):
    if item.get("sector") == "EXCHANGE TRADED FUNDS":
        return False
    text = stock_text(item)
    sector = item.get("sector")
    groups = set(item.get("groups", []))
    ticker = item.get("ticker")

    ticker_rules = {
        "Semiconductors": {"NVDA", "AVGO", "AMD", "QCOM", "MU", "INTC", "TXN", "ADI", "MRVL", "ARM", "ASML", "TSM", "ON", "MPWR", "LSCC", "MCHP", "AMAT", "LRCX", "KLAC"},
        "Cybersecurity": {"PANW", "CRWD", "FTNT", "ZS", "OKTA", "NET", "S", "CYBR", "TENB", "CHKP"},
        "AI / Robotics": {"NVDA", "PLTR", "APP", "PATH", "TER", "ROK", "ISRG", "ROBO", "SYM", "SOUN", "BBAI"},
        "Bitcoin Miners / Blockchain Equity": {"MARA", "RIOT", "CLSK", "IREN", "CORZ", "WULF", "CIFR", "HUT", "BITF", "BTDR", "HOOD", "COIN", "MSTR"},
        "Fintech": {"HOOD", "COIN", "SOFI", "PYPL", "SQ", "AFRM", "UPST", "NU", "TOST"},
        "Payments": {"V", "MA", "PYPL", "SQ", "FIS", "FI", "GPN", "ADYEY"},
        "Video Games / Esports": {"TTWO", "EA", "RBLX", "U", "NTES"},
        "Autos / EV": {"TSLA", "RIVN", "LCID", "NIO", "XPEV", "LI", "GM", "F", "ALB"},
        "Cannabis": {"TLRY", "CGC", "ACB", "CRON"},
        "Regional Banks": {"KRE", "FITB", "HBAN", "RF", "CFG", "KEY", "TFC", "ZION", "CMA", "WAL"},
        "Banks": {"JPM", "BAC", "WFC", "C", "GS", "MS", "PNC", "USB", "TFC", "SCHW"},
        "Insurance": {"BRK.B", "PGR", "CB", "TRV", "AIG", "MET", "PRU", "ALL", "AFL"},
        "Pharmaceuticals": {"LLY", "JNJ", "MRK", "PFE", "ABBV", "BMY", "AMGN", "GILD", "VRTX", "REGN"},
        "Biotech": {"AMGN", "GILD", "VRTX", "REGN", "BIIB", "MRNA", "ILMN", "ALNY", "TECH"},
        "Genomics": {"ILMN", "TXG", "CRSP", "EDIT", "NTLA", "BEAM", "DNA"},
        "Medical Devices": {"ISRG", "SYK", "BSX", "MDT", "ABT", "DXCM", "EW", "ZBH"},
        "Aerospace / Defense": {"RTX", "LMT", "NOC", "GD", "BA", "TDG", "LHX", "HWM", "RKLB", "ASTS"},
        "Airlines": {"DAL", "UAL", "AAL", "LUV", "ALK", "JBLU"},
        "Homebuilders": {"DHI", "LEN", "PHM", "NVR", "TOL", "KBH", "MTH"},
        "Oil Services": {"SLB", "HAL", "BKR", "NOV", "OII", "FTI"},
        "Uranium / Nuclear": {"CCJ", "CEG", "UEC", "SMR", "LEU", "BWXT", "NXE"},
        "Battery / Lithium": {"ALB", "LAC", "PLL", "QS", "ENVX", "FREY"},
        "Copper Miners": {"FCX", "SCCO", "TECK", "HBM"},
        "Steel": {"NUE", "STLD", "X", "CLF", "RS", "CMC"},
        "Water": {"AWK", "WTRG", "XYL", "AWR", "PNR"},
        "Restaurants": {"MCD", "SBUX", "CMG", "YUM", "DRI", "DPZ", "CAVA", "WING"},
        "Travel / Leisure": {"BKNG", "ABNB", "MAR", "HLT", "CCL", "RCL", "NCLH", "EXPE"},
    }
    if ticker in ticker_rules.get(category, set()):
        return True

    text_rules = {
        "Semiconductors": ["semiconductor", "semiconductors", "chip equipment"],
        "Technology Broad": ["software", "semiconductor", "computer", "technology", "electronic"],
        "Software / Cloud": ["software", "cloud", "application", "infrastructure"],
        "Cloud Infrastructure": ["cloud", "data center", "infrastructure"],
        "Data Centers": ["data center", "reit", "digital infrastructure"],
        "Quantum Computing": ["quantum"],
        "Space Economy": ["space", "aerospace", "satellite"],
        "Communication Services": ["communication", "telecom", "media", "internet"],
        "Internet": ["internet", "interactive media", "online"],
        "Media / Entertainment": ["media", "entertainment", "streaming"],
        "Social Media": ["social", "interactive media"],
        "Consumer Discretionary": ["retail", "auto", "restaurant", "hotel", "leisure", "apparel"],
        "Retail / Ecommerce": ["retail", "e-commerce", "internet retail", "specialty retail"],
        "Consumer Staples": ["staples", "food", "beverage", "household", "grocery"],
        "Financials Broad": ["bank", "insurance", "capital markets", "financial", "brokerage"],
        "Broker Dealers / Capital Markets": ["capital markets", "broker", "asset management", "exchange"],
        "Healthcare Broad": ["health", "pharma", "biotech", "medical"],
        "Healthcare Providers": ["healthcare provider", "managed care", "hospital"],
        "Healthcare Services": ["healthcare services", "diagnostics", "laboratory"],
        "Medical Equipment": ["medical equipment", "medical devices"],
        "Industrials Broad": ["industrial", "machinery", "aerospace", "transportation", "construction"],
        "Construction / Engineering": ["construction", "engineering", "building"],
        "Machinery": ["machinery", "equipment"],
        "Transportation": ["transportation", "trucking", "rail", "airline", "logistics"],
        "Railroads": ["rail"],
        "Infrastructure": ["infrastructure", "construction", "engineering"],
        "Energy Broad": ["oil", "gas", "energy", "exploration", "production"],
        "Oil & Gas Exploration": ["exploration", "production", "oil", "gas"],
        "MLPs / Pipelines": ["pipeline", "midstream"],
        "Natural Gas": ["natural gas", "gas utilities"],
        "Clean Energy / Solar": ["solar", "renewable", "clean energy"],
        "Wind Energy": ["wind", "renewable"],
        "Materials Broad": ["materials", "chemical", "mining", "metals", "steel", "paper"],
        "Metals & Mining": ["mining", "metals"],
        "Gold / Metals Miners": ["gold", "silver", "mining", "miner"],
        "Rare Earth / Strategic Metals": ["rare earth", "critical", "lithium", "materials"],
        "Agriculture / Agribusiness": ["agriculture", "farm", "fertilizer", "food"],
        "Timber / Forestry": ["timber", "paper", "forest", "wood"],
        "Real Estate / REITs": ["reit", "real estate"],
        "Residential REITs": ["residential", "reit"],
        "Office / Commercial Real Estate": ["office", "commercial", "reit", "real estate"],
        "Utilities": ["utilities", "utility", "electric", "water"],
    }
    if has_any(text, text_rules.get(category, [])):
        return True
    if category in ticker_rules or category in text_rules:
        return False

    sector_rules = {
        "Technology": "TECHNOLOGY",
        "Communication": "COMMUNICATION SERVICES",
        "Consumer": "CONSUMER CYCLICAL",
        "Financial": "FINANCIAL",
        "Healthcare": "HEALTHCARE",
        "Industrials": "INDUSTRIALS",
        "Energy": "ENERGY",
        "Materials": "BASIC MATERIALS",
        "Real Estate": "REAL ESTATE",
        "Defensive": "UTILITIES",
    }
    if group == "Consumer" and sector in {"CONSUMER CYCLICAL", "CONSUMER DEFENSIVE"}:
        return True
    if group == "Defensive" and sector in {"UTILITIES", "CONSUMER DEFENSIVE"}:
        return True
    if category == "US Large Cap":
        return "idx_sp500" in groups
    if category == "Nasdaq / Growth":
        return "idx_ndx100" in groups
    if category == "Small Cap":
        return item.get("bucket") in {"1to10b", "lt1b"}
    return sector == sector_rules.get(group)


def build_category_stock_leaders(stocks, rep, category, group):
    period_keys = ["monthChangePct", "threeMonthChangePct", "ytdChangePct", "changePct"]
    rows = []
    for item in stocks:
        if not stock_matches_etf_category(item, category, group):
            continue
        relative = {key: round(item.get(key, 0) - rep.get(key, 0), 1) for key in period_keys}
        if not any(value > 0 for value in relative.values()):
            continue
        rows.append({
            "ticker": item["ticker"],
            "name": item["company"],
            "sector": item["sector"],
            "industry": item["industry"],
            "price": item.get("price", 0),
            "volumeRatio": item.get("volumeRatio", 0),
            "changePct": item.get("changePct", 0),
            "monthChangePct": item.get("monthChangePct", 0),
            "threeMonthChangePct": item.get("threeMonthChangePct", 0),
            "ytdChangePct": item.get("ytdChangePct", 0),
            "relativeToEtf": relative,
        })
    rows.sort(key=lambda item: (
        item["relativeToEtf"]["monthChangePct"],
        item["threeMonthChangePct"],
        item["monthChangePct"],
    ), reverse=True)
    return rows[:30]


def build_etf_relative_strength(stocks, lookup, etf_category_map, etf_universe_count):
    period_keys = ["monthChangePct", "threeMonthChangePct", "ytdChangePct", "changePct"]
    benchmarks = {ticker: lookup.get(ticker, {}) for ticker in ETF_RS_BENCHMARKS if ticker in lookup}
    rows = []
    for category in etf_category_map:
        rep = lookup.get(category["representative"])
        if not rep:
            continue
        peers = []
        for ticker in category["peers"]:
            item = lookup.get(ticker)
            if not item:
                continue
            peers.append({
                "ticker": ticker,
                "name": item["company"],
                "monthChangePct": item.get("monthChangePct", 0),
                "threeMonthChangePct": item.get("threeMonthChangePct", 0),
                "ytdChangePct": item.get("ytdChangePct", 0),
                "changePct": item.get("changePct", 0),
            })
        if not peers:
            continue
        relative = {}
        for benchmark, benchmark_item in benchmarks.items():
            relative[benchmark] = {
                key: round(rep.get(key, 0) - benchmark_item.get(key, 0), 1)
                for key in period_keys
            }
        rs_score = clamp(
            50
            + relative.get("SPY", {}).get("monthChangePct", 0) * 2.2
            + relative.get("SPY", {}).get("threeMonthChangePct", 0) * 1.1
            + relative.get("QQQ", {}).get("monthChangePct", 0) * 1.4
        )
        rows.append({
            "group": category["group"],
            "category": category["category"],
            "representative": rep["ticker"],
            "name": rep["company"],
            "price": rep.get("price", 0),
            "changePct": rep.get("changePct", 0),
            "monthChangePct": rep.get("monthChangePct", 0),
            "threeMonthChangePct": rep.get("threeMonthChangePct", 0),
            "ytdChangePct": rep.get("ytdChangePct", 0),
            "rsScore": rs_score,
            "relative": relative,
            "peers": sorted(peers, key=lambda item: item.get("monthChangePct", 0), reverse=True)[:10],
            "stockLeaders": build_category_stock_leaders(stocks, rep, category["category"], category["group"]),
        })
    rows.sort(key=lambda item: item["relative"].get("SPY", {}).get("monthChangePct", 0), reverse=True)
    return {
        "rows": rows,
        "universeCount": etf_universe_count,
        "benchmarks": list(benchmarks.keys()),
        "method": "Nasdaq ETF screener rows are grouped by representative sector/theme exposure. ETF relative strength is representative ETF return minus the selected benchmark return. Clicking a group shows related US stocks whose return is stronger than the representative ETF for at least one period. Leveraged, inverse, covered-call and single-stock products are excluded from representative groups; TQQQ is included only as a benchmark.",
    }


def build_snapshot():
    universe, etf_category_map, etf_universe_count, lev_etf_count, exchange_backfill_count = build_universe()
    small_cap_check = apply_dated_small_cap_quotes(universe)
    prev = load_existing_snapshot() or {}
    # spark 로 날짜 붙은 시세를 먼저 받은 뒤에 올린다 — 재수집이 실패해 캐시로 돌아가도 가격은 기준일 값이다.
    small_cap_check["staleCacheRefresh"] = promote_stale_cache_refresh(universe, prev.get("stocks") or [])
    # '아무 날짜'가 아니라 마지막 완료 거래일 기준. 전 거래일 봉만 잔뜩 있어도
    # 95% 로 세지 않는다(그러면 스크리너 재조회까지 건너뛰고 게이트가 죽는다).
    on_session = small_cap_check.get("onSession")
    targets_n = small_cap_check["targets"]
    if targets_n and on_session is not None:
        coverage = on_session / targets_n
    elif targets_n:
        coverage = small_cap_check["dated"] / targets_n
    else:
        coverage = 1.0
    # 소형주 대부분이 기준일 종가면 스크리너가 늦어도 기다릴 이유가 없다(잡 시간 최대 30분 절약).
    screener_check = ensure_fresh_screener(
        universe, retries=0 if coverage >= SPARK_COVERAGE_SKIP_SCREENER_WAIT else None,
    )
    stocks = []
    errors = []
    with ThreadPoolExecutor(max_workers=32) as executor:
        futures = [executor.submit(build_one, meta) for meta in universe]
        for future in as_completed(futures):
            stock, error = future.result()
            if stock and stock.get("ticker") not in TICKER_BLOCKLIST:
                stocks.append(stock)
            if error:
                errors.append(error)

    suspect = [item["ticker"] for item in stocks if flag_implausible_change(item)]
    if suspect:
        print(f"[등락률 가드] |등락률|>{IMPLAUSIBLE_CHANGE_PCT:.0f}% 근거 없음 {len(suspect)}종목 → 집계 제외: {', '.join(suspect[:10])}")

    # 데이터 정직성 게이트: 오늘 preferHistory 티커의 실측 이력이 직전 같은
    # 티커 집합보다 10% 이상 급감하면 발행 중단. 스냅샷 전체 실측 수와 비교하면
    # 이력 대상이 줄어든 날을 야후 스로틀로 오인해 발행이 영원히 잠긴다
    # (KR 2026-08-24~26). 절대 임계(합성 5%)는 평상시 실패분(~380 초소형)에
    # 오탐했다(2026-07-23).
    prefer_tickers = {meta["symbol"] for meta in universe if meta.get("preferHistory")}
    honesty = enforce_history_honesty_gate(stocks, prefer_tickers, prev.get("stocks") or [])
    print(history_fetch_summary(_history_stats, _history_stats_lock))
    cached_count = honesty["cached_count"]
    fabricated = honesty["fabricated"]
    price_date, price_check = summarize_price_dates(stocks)
    price_check["screener"] = screener_check
    price_check["smallCap"] = small_cap_check
    print(
        f"[가격기준일] priceDate {price_date} · 날짜 확인 {price_check['yahooDated']}/{price_check['total']}종목 · "
        f"기준일 봉 누락 {price_check['sessionBarMissing']} · 분포 {price_check['priceDateCounts']}"
    )

    stocks.sort(key=lambda item: item["marketCapB"], reverse=True)
    lookup = {item["ticker"]: item for item in stocks}

    def change(ticker, key="monthChangePct"):
        return lookup.get(ticker, {}).get(key, 0)

    # 시총 버킷(gte10b/1to10b/lt1b)은 groups 가 아니라 별도 'bucket' 필드에 들어간다.
    # groups 만 세면 버킷을 groups 에도 넣는 EXTRA_GROWTH 5종목만 잡혀서, 실제 1,264 개인
    # gte10b 가 3 으로 기록됐다. 런타임 matchBucket 은 bucket 필드를 보므로 필터 UI 는
    # 멀쩡했고, 그래서 이 집계만 조용히 틀린 채로 남아 있었다.
    group_counts = {}
    for item in stocks:
        keys = set(item.get("groups") or [])
        if item.get("bucket"):
            keys.add(item["bucket"])  # EXTRA_GROWTH 는 양쪽에 다 있으니 set 으로 중복 제거
        for group in keys:
            group_counts[group] = group_counts.get(group, 0) + 1

    return {
        "updatedAtKst": datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M KST"),
        # 실제 크론과 맞춘다(daily-market-snapshot.yml: 21:05 UTC = 06:05 KST).
        "policy": "Daily snapshot. Update once at 06:05 KST (21:05 UTC, after the US close).",
        # 가격 기준 거래일(뉴욕 날짜). updatedAtKst 는 '언제 만들었나', 이건 '어느 날 종가인가'.
        # check_data_freshness --group us 가 NYSE 달력의 마지막 완료 거래일과 대조한다.
        "priceDate": price_date,
        "priceCheck": price_check,
        "summary": build_summary(stocks),
        "stocks": stocks,
        "health": {
            "major": [
                health("SPY", "S&P 500", change("SPY"), "시장 대표 지수"),
                health("QQQ", "Nasdaq 100", change("QQQ"), "기술주 흐름"),
                health("IWM", "Russell 2000", change("IWM"), "소형주 흐름"),
                health("IBIT", "Bitcoin ETF", change("IBIT"), "위험자산 선호"),
                health("GLD", "Gold", change("GLD"), "방어자산"),
                health("VIXY", "Volatility", change("VIXY"), "변동성"),
            ],
            "etf": [
                health("XLK", "Technology", change("XLK"), "Microsoft / Apple"),
                health("SOXX", "Semiconductors", change("SOXX"), "Nvidia / Broadcom"),
                health("XLE", "Energy", change("XLE"), "Exxon Mobil"),
                health("XLF", "Financials", change("XLF"), "JPMorgan"),
                health("XLV", "Health Care", change("XLV"), "Eli Lilly"),
                health("XLU", "Utilities", change("XLU"), "Defensive"),
            ],
            "ai": [
                health(ticker, lookup[ticker]["company"], lookup[ticker]["monthChangePct"], "AI / Growth")
                for ticker in ["NVDA", "PLTR", "APP", "HOOD", "RKLB", "IONQ"]
                if ticker in lookup
            ],
            "etfRelative": build_etf_relative_strength(stocks, lookup, etf_category_map, etf_universe_count),
        },
        "errors": errors[:80],
        "historyFallback": {"cached": cached_count, "fabricated": fabricated},
        "universeCount": len(universe),
        "leveragedEtfCount": lev_etf_count,
        "exchangeBackfillCount": exchange_backfill_count,
        "groupCounts": group_counts,
        "historyPolicy": {
            "realHistoryMax": MAX_REAL_HISTORY,
            "note": "Core symbols use Yahoo 5Y daily OHLCV history; the rest use Nasdaq snapshot quote with generated mini-chart.",
        },
    }


def write_json(payload):
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="market_snapshot_", suffix=".json", dir=str(OUT.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp_name, OUT)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def write_js(payload):
    OUT_JS.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="market_snapshot_", suffix=".js", dir=str(OUT_JS.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("window.MARKET_SNAPSHOT = ")
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write(";\n")
        os.replace(temp_name, OUT_JS)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def attach_us_financials_history(payload):
    """다년 재무(build_us_financials_history.py, SEC)를 각 종목 detail 에 financialsHistory
    로 붙인다. 주간 갱신 파일을 읽어 붙이기만 하며 split 전에 호출해야 details 에 들어간다."""
    path = ROOT / "data" / "us_financials_history.json"
    if not path.exists():
        print("[US재무] us_financials_history.json 없음 — 붙이지 않고 진행.")
        return
    try:
        book = json.loads(path.read_text(encoding="utf-8")).get("financials") or {}
    except Exception as exc:
        print(f"[US재무] 읽기 실패({exc}) — 건너뜀.")
        return
    n = 0
    for stock in payload.get("stocks", []):
        rows = book.get(str(stock.get("ticker") or "").upper())
        if rows:
            stock["financialsHistory"] = rows
            n += 1
    print(f"[US재무] {n}종목에 financialsHistory 부착.")


DETAIL_KEYS = [
    "chartSeries", "dividends", "fundamentals", "news", "earningsHistory", "financialsHistory", "splits",
]
# 값이 비어도 그대로 옮겨야 하는 메타 키(사유 표기). 이것만으로는 detail 파일을 만들지 않는다.
DETAIL_META_KEYS = ["chartUnavailableReason"]


def split_snapshot_details(payload):
    details = {}
    light_stocks = []
    for stock in payload.get("stocks", []):
        detail = {}
        for key in DETAIL_KEYS:
            if key in stock:
                detail[key] = stock[key]
        # chartSeries 가 빈 배열뿐이면 detail 파일을 새로 만들지 않는다(배포 용량).
        if any(detail.get(key) for key in DETAIL_KEYS):
            for key in DETAIL_META_KEYS:
                if key in stock:
                    detail[key] = stock[key]
            detail.update({
                "ticker": stock["ticker"],
                "company": stock["company"],
                "historySource": stock.get("historySource"),
            })
            details[stock["ticker"]] = detail
        light_stocks.append({
            key: value
            for key, value in stock.items()
            # 상세로 분리하는 무거운 키 + 혹시 남은 임시 _* 키(안전망)
            if key not in set(DETAIL_KEYS) | set(DETAIL_META_KEYS)
            and not key.startswith("_")
        })
    light_payload = dict(payload)
    light_payload["stocks"] = light_stocks
    light_payload["detailPolicy"] = {
        "mode": "split",
        "directory": "data/details",
        "count": len(details),
        "format": "json",
        "note": "The main snapshot excludes 5Y OHLCV chartSeries and fundamentals. The browser loads data/details/{TICKER}.json only when a ticker detail view is opened.",
    }
    return light_payload, details


def _load_existing_earnings_histories():
    preserved = {}
    if not DETAILS_DIR.exists():
        return preserved
    for path in DETAILS_DIR.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        history = payload.get("earningsHistory")
        if not history:
            continue
        ticker = str(payload.get("ticker") or path.stem).upper()
        preserved[ticker] = history
    return preserved


def _json_finite(value):
    """NaN/Infinity 를 None 으로 바꾼 사본. 표준 JSON 에는 NaN 이 없어 브라우저 JSON.parse 가 실패한다."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _json_finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_finite(v) for v in value]
    return value


def write_details(details):
    """details/ 전체를 **새 디렉터리에 다 쓴 뒤 통째로 교체**한다.

    예전에는 기존 파일을 먼저 전부 unlink 하고 하나씩 다시 썼다. 중간에 죽으면
    반쯤 빈 디렉터리가 남고, 바로 다음 단계의 `git add data/` 가 그 상태를
    커밋해 종목 상세가 대량으로 사라졌다(2026-09-15 감사). 이제 쓰기가 끝나야
    교체되므로 어느 시점에 죽어도 디렉터리는 항상 완결 상태다.
    """
    DETAILS_DIR.mkdir(parents=True, exist_ok=True)
    preserved_earnings = _load_existing_earnings_histories()
    staging = DETAILS_DIR.parent / f".{DETAILS_DIR.name}.new"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        for ticker, detail in details.items():
            if "earningsHistory" not in detail:
                saved = preserved_earnings.get(str(ticker).upper())
                if saved:
                    detail["earningsHistory"] = saved
            safe = _detail_safe_name(ticker)
            with open(staging / f"{safe}.json", "w", encoding="utf-8") as handle:
                json.dump(_json_finite(detail), handle, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        # 교체: 기존 → .old 로 옮기고 새 디렉터리를 제자리에, 그다음 .old 삭제.
        # os.replace 는 비어 있지 않은 디렉터리에 쓸 수 없어 두 단계로 나눈다.
        retired = DETAILS_DIR.parent / f".{DETAILS_DIR.name}.old"
        if retired.exists():
            shutil.rmtree(retired, ignore_errors=True)
        if DETAILS_DIR.exists():
            os.replace(DETAILS_DIR, retired)
        os.replace(staging, DETAILS_DIR)
        shutil.rmtree(retired, ignore_errors=True)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def load_existing_snapshot():
    try:
        with open(OUT, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return {}


def load_today_content():
    """Read data/today_content.json (written by scripts/build_today_content.py) and
    return today's card-news versions as {"us": {...}, "kr": {...}} (each optional).
    A stale date (not today KST) is ignored so yesterday's deck never lingers."""
    try:
        with open(TODAY_CONTENT_FILE, encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return None
    except Exception as exc:
        print(f"[content] Failed to read {TODAY_CONTENT_FILE.name}: {exc}")
        return None

    if not isinstance(raw, dict):
        return None
    date = str(raw.get("date") or "").strip()
    if date:
        today = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d")
        if date != today:
            print(f"[content] today_content.json date {date} != today {today}; skipping.")
            return None
    card_news = {}
    for variant in ("us", "kr"):
        deck = light_card_deck(raw.get(variant))
        if deck:
            card_news[variant] = deck
    return card_news or None


CARDNEWS_JSON = ROOT / "data" / "cardnews.json"
CARDNEWS_JS = ROOT / "data" / "cardnews.js"


def light_card_deck(deck, root=None):
    """스냅샷 cardNews·경량 파일에 싣는 덱 {title, images[, thumbs]} — 덱이 아니면 None.

    thumbs(720px WebP 축소본, build_today_content.make_card_thumb)는 images 와 개수가 같을 때만
    싣는다. 예전엔 여기서 thumbs 를 버려 KR 홈이 원본 PNG 5장(~7MB)을 받았다(2026-10-21 성능).
    root 를 주면 thumbs 가 없는 덱도 `<원본>.thumb.webp` 파일이 전부 실제로 있을 때만 붙인다
    (만들어진 적 없는 축소본을 가리키지 않게).
    """
    if not (isinstance(deck, dict) and isinstance(deck.get("images"), list) and deck["images"]):
        return None
    images = deck["images"]
    out = {"title": deck.get("title") or "", "images": images}
    thumbs = deck.get("thumbs")
    if isinstance(thumbs, list) and len(thumbs) == len(images) and all(isinstance(t, str) and t for t in thumbs):
        out["thumbs"] = thumbs
    elif root is not None:
        derived = [re.sub(r"\.[A-Za-z0-9]+$", ".thumb.webp", str(p)) for p in images]
        if all(d != str(p) and (Path(root) / d).is_file() for d, p in zip(derived, images)):
            out["thumbs"] = derived
    return out


def write_cardnews_file(market_key, deck):
    """카드뉴스 경량 파일(data/cardnews.json + .js)을 merge-write 한다.

    KR 모드 홈이 카드뉴스 하나를 채우려고 US market_snapshot.json(~11MB) 전체를
    받아오던 것을 없애기 위한 소형 파일. 스키마(프론트 계약):
      {updatedAtKst, us: {title, images: [...], thumbs?: [...]}|null, kr: {...}|null}
    각 스냅샷 빌더는 자기 시장 키만 갱신하고 상대 시장 키는 기존 파일 값을
    보존한다. deck 이 없으면(오늘 덱 미발행) 기존 값을 유지한다 — 빈 날이
    지난 덱 참조를 지우지 않게. 유지하는 자기 시장 덱에 thumbs 가 없으면 실제 축소본
    파일이 있을 때만 채운다(light_card_deck).
    """
    from briefing_store import atomic_write_text

    existing = {}
    try:
        loaded = json.loads(CARDNEWS_JSON.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            existing = loaded
    except Exception:
        existing = {}
    payload = {
        "updatedAtKst": datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M KST"),
        "us": existing.get("us"),
        "kr": existing.get("kr"),
    }
    fresh = light_card_deck(deck, ROOT)
    if fresh:
        payload[market_key] = fresh
    elif isinstance(payload.get(market_key), dict):
        payload[market_key] = light_card_deck(payload[market_key], ROOT) or payload[market_key]
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    atomic_write_text(CARDNEWS_JSON, body + "\n")
    atomic_write_text(CARDNEWS_JS, f"window.MIR_CARDNEWS = {body};\n")
    print(f"[cardnews] {market_key} 갱신 → {CARDNEWS_JSON.name} "
          f"(us={'O' if payload.get('us') else 'X'}, kr={'O' if payload.get('kr') else 'X'})")


def git_push_updates(updated_at_kst):
    """Commit and push snapshot + detail files so GitHub Pages reflects the new data."""
    git_dir = ROOT / ".git"
    if not git_dir.exists():
        print("[Git] .git not found; skipping push.")
        return

    try:
        remote = subprocess.run(
            ["git", "remote"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        if not remote.stdout.strip():
            print("[Git] No remote configured; skipping push.")
            return

        print("[Git] Staging data/ for commit...")
        subprocess.run(["git", "add", "data/"], cwd=ROOT, check=True)

        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        if not status.stdout.strip():
            print("[Git] No changes to commit.")
            return

        commit_msg = f"Auto-update market snapshot: {updated_at_kst}"
        subprocess.run(["git", "commit", "-m", commit_msg], cwd=ROOT, check=True)
        branch = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip() or "main"
    except subprocess.CalledProcessError as exc:
        print(f"[Git] Commit failed: {exc}")
        raise SystemExit(1)

    # concurrency 그룹이 워크플로우별로 분리되어(2026-07-23) 다른 데이터
    # 워크플로우와 push 가 병렬로 경합할 수 있다. sec_client.git_publish 와
    # 같은 전략: 이 스크립트는 매 실행마다 스냅샷을 통째로 재생성하므로
    # 충돌 시 방금 만든 우리 버전을 채택한다(-X theirs 는 rebase 에서
    # replay 중인 로컬 커밋을 가리킨다). 끝내 실패하면 비-0 종료 —
    # 초록 CI 뒤에서 하루치 스냅샷이 조용히 미발행되는 것을 막는다.
    # data/ 밖의 커밋 안 된 추적 파일 변경이 pull --rebase 를 막지 않게(sec_client.git_publish 와 같은 처리).
    from sec_client import stash_unrelated_changes
    restore = stash_unrelated_changes(lambda args, **kw: subprocess.run(["git", *args], cwd=ROOT, **kw))
    try:
        _push_snapshot_with_retries(branch)
    finally:
        restore()


def _push_snapshot_with_retries(branch):
    for attempt in range(1, 4):
        try:
            subprocess.run(["git", "fetch", "origin", branch], cwd=ROOT, check=True)
            subprocess.run(
                ["git", "pull", "--rebase", "-X", "theirs", "origin", branch],
                cwd=ROOT, check=True,
            )
            # 체크아웃 뒤에 발행된 오늘 카드뉴스를 -X theirs 가 옛 덱으로 덮었으면 되돌린다
            # (2026-10-01 10:21 발행분이 10:30 스냅샷 push 에 09-29 덱으로 덮였다 — cardnews_reconcile).
            from cardnews_reconcile import reapply_and_commit
            reapply_and_commit(lambda args, **kw: subprocess.run(["git", *args], cwd=ROOT, **kw), ROOT)
            subprocess.run(["git", "push", "origin", branch], cwd=ROOT, check=True)
            print("[Git] Pushed market data to remote.")
            return
        except subprocess.CalledProcessError as exc:
            subprocess.run(
                ["git", "rebase", "--abort"],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            print(f"[Git] Push attempt {attempt} failed: {exc}")
            if attempt < 3:
                time.sleep(10)
    raise SystemExit(1)


# Sections produced by a separate generator (not by this script). Carry them over from
# the previous snapshot so running this script does not blank out those parts of the site.
PRESERVED_KEYS = ("sector_charts", "ai_briefing", "social_sentiment")


def main():
    parser = argparse.ArgumentParser(description="Build Mir_US_Stocks market snapshot data.")
    parser.add_argument(
        "--push",
        action="store_true",
        default=False,
        help="Commit and push data/ to the git remote after updating.",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="Skip git push even when --push is set (for wrapper scripts).",
    )
    parser.add_argument(
        "--full-history",
        action="store_true",
        help="증분 병합을 끄고 모든 preferHistory 종목을 range=5y 전체로 재수집한다(수동 복구용).",
    )
    parser.add_argument(
        "--ignore-market-close-guard",
        action="store_true",
        help="뉴욕 장 마감(16:05 ET) 전이라도 실행한다(수동 디버깅 전용).",
    )
    args = parser.parse_args()

    # 이 스냅샷은 '미국 장 마감' 데이터다. 크론이 서머타임과 어긋나 장중에 돌면
    # 종가가 아닌 값이 종가로 발행된다 — 진입부에서 ET 로 직접 막는다.
    if not args.ignore_market_close_guard:
        require_us_market_closed("미국 시장 스냅샷")

    global FORCE_FULL_HISTORY
    FORCE_FULL_HISTORY = args.full_history

    # Network-heavy collection runs without the publish lock. Only the final
    # read/merge/write/commit phase is serialized with the briefing jobs.
    snapshot = build_snapshot()
    attach_us_financials_history(snapshot)  # 다년 재무(SEC) → 종목 detail (주간 갱신 파일 읽기)
    light_snapshot, details = split_snapshot_details(snapshot)
    write_details(details)

    with repository_publish_lock(ROOT):
        existing = load_existing_snapshot()
        preserved = []
        for key in PRESERVED_KEYS:
            if key not in light_snapshot and key in existing:
                light_snapshot[key] = existing[key]
                preserved.append(key)
        if "briefing_meta" in existing:
            light_snapshot["briefing_meta"] = existing["briefing_meta"]

        # Reapply independently stored briefing fragments. This protects fresh
        # briefings even if this build started from an older in-memory snapshot.
        restored_briefings = apply_briefing_fragments(light_snapshot, ROOT)

        # Homepage card-news gallery: inject today's manifest if present,
        # otherwise carry over the previous snapshot value.
        card_news = load_today_content()
        if card_news is not None:
            light_snapshot["cardNews"] = card_news
            print(f"[content] Injected cardNews versions: {', '.join(card_news.keys())}")
        elif "cardNews" in existing:
            light_snapshot["cardNews"] = existing["cardNews"]

        # 카드뉴스 경량 파일(data/cardnews.*) — US 키만 갱신, KR 키는 보존.
        try:
            write_cardnews_file("us", (light_snapshot.get("cardNews") or {}).get("us"))
        except Exception as exc:
            print(f"[cardnews] 경량 파일 갱신 실패(스냅샷은 계속): {exc}")

        write_json(light_snapshot)
        write_js(light_snapshot)

        # 시장지도 색상 기준용 펀더멘털 요약(data/map_fundamentals.*)을 디스크의
        # 최신 detail 파일 기준으로 재생성한다. (write_details 직후이므로 동기화 보장)
        # 히트맵 색상·valueScore 의 유일한 입력이다. 조용히 삼키면 화면의
        # 시장지도가 통째로 회색이 되는데 워크플로우는 초록으로 끝났다.
        # 스냅샷 자체는 이미 성공했으므로 커밋은 그대로 진행하고, 실패 사실만
        # 남겨 마지막에 exit 1 로 워크플로우를 빨갛게 만든다.
        map_fundamentals_error = None
        try:
            import build_map_fundamentals
            rc = build_map_fundamentals.main()
            if rc:
                map_fundamentals_error = f"build_map_fundamentals.main() 반환 코드 {rc}"
        except Exception as exc:
            map_fundamentals_error = f"{type(exc).__name__}: {exc}"
        if map_fundamentals_error:
            print(f"[map_fundamentals] 재생성 실패 — {map_fundamentals_error}")

        try:
            subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "build_pattern_stats.py"), "--market", "us"],
                check=False,
            )
        except Exception as exc:
            print(f"[pattern_stats] rebuild skipped: {exc}")

        if preserved:
            print(f"Preserved external sections from previous snapshot: {', '.join(preserved)}")
        if restored_briefings:
            print(f"Restored briefing fragments: {', '.join(restored_briefings)}")

        groups = snapshot.get("groupCounts", {})
        updated_at = light_snapshot.get("updatedAtKst", "")
        print(f"Updated {OUT} with {len(snapshot['stocks'])} symbols")
        print(f"Updated {OUT_JS}")
        print(f"Updated {DETAILS_DIR} with {len(details)} detail files")
        print(f"S&P 500: {groups.get('idx_sp500', 0)} / Nasdaq 100: {groups.get('idx_ndx100', 0)} / Nasdaq listed: {groups.get('idx_nasdaq', 0)}")
        if snapshot.get("leveragedEtfCount"):
            print(f"Leveraged/option ETF catalog: {snapshot['leveragedEtfCount']} symbols in universe")
        if snapshot.get("exchangeBackfillCount"):
            print(f"Exchange directory backfill: {snapshot['exchangeBackfillCount']} additional symbols")

        if args.push and not args.no_push:
            git_push_updates(updated_at)

    if map_fundamentals_error:
        raise SystemExit(
            f"[중단] map_fundamentals 재생성 실패({map_fundamentals_error}) — "
            "스냅샷은 발행했지만 히트맵 색상·valueScore 입력이 갱신되지 않았다."
        )


if __name__ == "__main__":
    main()
