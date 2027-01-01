#!/usr/bin/env python3
"""🔮 예언자 (Prophet) — 데이터 갱신 스크립트 (시간당·하루 2회 GitHub Actions에서 실행)

하는 일
  1) 29개 산업군(GICS 25 + AI·인공지능 + 거시·크립토·한국)의 시세·기술지표·밸류에이션·애널리스트 전망을 Yahoo Finance(yfinance)에서 새로 계산
  2) 섹터별 세계 뉴스 헤드라인을 Google News RSS에서 새로 수집 (raw_news)
  3) AI(피클)가 작성한 해석 필드(weather.ai, news, outlook)는 기존 data/sectors.json 에서 그대로 보존
  4) smart_money.py — SEC Form 4 내부자 · ETF 자금흐름 근사 · 실적 서프라이즈/애널리스트 목표가 변경
  5) data/sectors.json · data/charts.json(차트 시계열) · data/forecast_history.json 를 갱신하고 public/data/ 로 복사

출력 스키마 요약 (data/sectors.json)
  meta
  sectors[] = {
    id, name, icon, primary, tickers, desc,
    weather: { score, source("ai"|"calc"), label, emoji, tier, summary,
               breakdown:{fundamental,momentum,news_sentiment},
               computed:{...}, ai:{score,summary,breakdown,updated_at} | null },
    past / present / future: 숫자 지표 + note,
    assets[]: 종목별 시세·RSI·150/300선·밸류에이션,
    news[]: AI 해석 뉴스 {title, source, published, url, surface, impact, nuance},
    raw_news[]: RSS 원문 헤드라인 (AI 일일 업그레이드의 입력),
    outlook: { summary, catalysts[], risks[], levels[], horizon },
    ai_updated_at
  }

AI 일일 업그레이드(피클 예약 작업)는 data/sectors.json 의 각 섹터에서
  raw_news 를 읽고 → news(제목·url·surface·impact·nuance), weather.ai,
  outlook 을 갱신한 뒤 이 스크립트를 다시 돌리면 된다(스크립트가 보존·재계산).
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import html
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

import yfinance as yf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crash_radar import CALIB as CRASH_CALIB, SECTOR_RISK_BETA, calibrate_future, fetch_crash_radar  # noqa: E402
from cross_sources import (build_miniapp_cross, fetch_cross_sources, load_miniapp_signals,  # noqa: E402
                           semiconductor_weather_adjust)
from smart_money import KEY_ETF_FLOWS, collect_smart_money  # noqa: E402
from deriv_quant_cross import (QUANT_NOTE, SHADOW_TILT_RULE, collect_deriv_quant_cross,  # noqa: E402
                               compact_derivatives_history, compact_quant_history)
from liquidity_regime import fetch_liquidity_regime  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PUBLIC_DATA = ROOT / "public" / "data"
KST = dt.timezone(dt.timedelta(hours=9))
try:
    from zoneinfo import ZoneInfo
    US_ET = ZoneInfo("America/New_York")   # 미국 동부(EST/EDT 반영) — 마감 시각 판정용
    # 주의: ET 라는 이름은 xml.etree.ElementTree 별칭(import ... as ET)이므로 쓰면 안 된다(RSS 파싱이 깨짐)
except Exception:  # noqa: BLE001
    US_ET = dt.timezone(dt.timedelta(hours=-5))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# ---------------------------------------------------------------------------
# 29개 산업군 = GICS 25개 Industry Group + AI·인공지능(테마) + 거시·글로벌 + 크립토·디지털자산 + 한국 증시
# ---------------------------------------------------------------------------
SECTORS = [
    # ---- GICS 25개 산업군 (Industry Group, 2023 GICS) ----
    dict(id="energy", name="에너지", icon="🛢️",
         desc="엑슨모빌·셰브론·원유 — GICS Energy (원유·가스·정제·장비)",
         primary="XLE", tickers=["XLE", "XOM", "CVX", "OXY"],
         queries=[("en", "oil prices OPEC crude when:3d"),
                  ("en", "Exxon Chevron stock when:3d"),
                  ("ko", "국제유가 when:2d")]),
    dict(id="materials", name="소재", icon="⛏️",
         desc="화학·구리·금·희토류 — GICS Materials (원자재·포장재)",
         primary="XLB", tickers=["XLB", "LIN", "FCX", "NEM"],
         queries=[("en", "copper gold chemicals stocks when:3d"),
                  ("en", "rare earth materials when:3d"),
                  ("ko", "구리 희토류 화학 when:2d")]),
    dict(id="capital-goods", name="자본재·방산", icon="🏗️",
         desc="항공우주·방산·기계·전기장비 — GICS Capital Goods",
         primary="XLI", tickers=["XLI", "ITA", "CAT", "GE", "RTX"],
         queries=[("en", "Caterpillar GE Aerospace defense stocks when:3d"),
                  ("en", "aerospace defense orders when:3d"),
                  ("ko", "방산 항공우주 기계 when:2d")]),
    dict(id="comm-services", name="사업서비스", icon="🧾",
         desc="인적자원·컨설팅·환경·보안 서비스 — GICS Commercial & Professional Services",
         primary="XLI", tickers=["XLI", "ADP", "PAYX", "CTAS", "RSG"],
         queries=[("en", "ADP Paychex Cintas earnings when:3d"),
                  ("en", "business services jobs payroll when:3d")]),
    dict(id="transportation", name="운송·물류", icon="🚚",
         desc="철도·항공·트럭·택배 — GICS Transportation",
         primary="IYT", tickers=["IYT", "UNP", "DAL", "UPS"],
         queries=[("en", "Union Pacific freight stocks when:3d"),
                  ("en", "airlines stocks when:3d")]),
    dict(id="autos", name="자동차·부품", icon="🚗",
         desc="테슬라·GM·포드·부품 — GICS Automobiles & Components",
         primary="CARZ", tickers=["CARZ", "TSLA", "GM", "F", "APTV"],
         queries=[("en", "Tesla GM Ford auto sales when:3d"),
                  ("en", "EV auto parts tariffs when:3d"),
                  ("ko", "테슬라 자동차 when:2d")]),
    dict(id="durables-apparel", name="내구재·의류", icon="👟",
         desc="가정용품·주택건설·의류·럭셔리 — GICS Consumer Durables & Apparel",
         primary="XLY", tickers=["XLY", "NKE", "LULU", "DHI"],
         queries=[("en", "Nike Lululemon stock when:3d"),
                  ("en", "apparel retail earnings when:3d"),
                  ("en", "homebuilder stocks when:3d")]),
    dict(id="consumer-services", name="소비자서비스", icon="🍽️",
         desc="외식·호텔·여행·레저 — GICS Consumer Services",
         primary="PEJ", tickers=["PEJ", "MCD", "SBUX", "BKNG", "WYNN"],
         queries=[("en", "McDonald's Starbucks Booking travel when:3d"),
                  ("en", "restaurants hotels casinos when:3d")]),
    dict(id="disc-retail", name="유통·소매", icon="🛍️",
         desc="아마존·홈디포·TJX — GICS Consumer Discretionary Distribution & Retail",
         primary="XRT", tickers=["XRT", "AMZN", "HD", "TJX"],
         queries=[("en", "Amazon Home Depot retail sales when:3d"),
                  ("en", "US retail sales consumer spending when:3d"),
                  ("ko", "아마존 유통 소비 when:2d")]),
    dict(id="staples-retail", name="필수소매", icon="🛒",
         desc="월마트·코스트코·식료품 유통 — GICS Consumer Staples Distribution & Retail",
         primary="XLP", tickers=["XLP", "WMT", "COST", "KR", "TGT"],
         queries=[("en", "Walmart Costco Kroger Target earnings when:3d"),
                  ("en", "grocery retail food distribution when:3d")]),
    dict(id="food-bev", name="식음료·담배", icon="🥤",
         desc="코카콜라·펩시·담배 — GICS Food, Beverage & Tobacco",
         primary="PBJ", tickers=["PBJ", "KO", "PEP", "PM", "MO"],
         queries=[("en", "Coca-Cola Pepsi Philip Morris Altria when:3d"),
                  ("en", "food beverage tobacco prices when:3d")]),
    dict(id="household", name="가정·개인용품", icon="🧴",
         desc="P&G·콜게이트·킴벌리 — GICS Household & Personal Products",
         primary="XLP", tickers=["XLP", "PG", "CL", "KMB", "EL"],
         queries=[("en", "Procter Gamble Colgate Kimberly-Clark when:3d"),
                  ("en", "household personal products demand when:3d")]),
    dict(id="health-equip", name="의료기기·서비스", icon="🩺",
         desc="의료기기·건강보험·병원·진단 — GICS Health Care Equipment & Services",
         primary="IHI", tickers=["IHI", "ISRG", "ABT", "UNH"],
         queries=[("en", "medical devices stocks when:3d"),
                  ("en", "UnitedHealth insurers when:3d"),
                  ("en", "healthcare FDA when:3d")]),
    dict(id="pharma-biotech", name="제약·바이오", icon="🧬",
         desc="릴리·존슨앤존슨·바이오 — GICS Pharmaceuticals, Biotechnology & Life Sciences",
         primary="XLV", tickers=["XLV", "LLY", "JNJ", "MRK"],
         queries=[("en", "Eli Lilly Johnson Johnson Merck FDA biotech when:3d"),
                  ("en", "drug prices pharma clinical trial when:3d"),
                  ("ko", "제약 바이오 임상 when:2d")]),
    dict(id="banks", name="은행", icon="🏦",
         desc="JPMorgan·뱅크오브아메리카·웰스파고 — GICS Banks",
         primary="KBE", tickers=["KBE", "JPM", "BAC", "WFC"],
         queries=[("en", "JPMorgan Bank of America bank earnings when:3d"),
                  ("en", "US banks yields credit when:3d"),
                  ("ko", "미국 은행주 금리 when:2d")]),
    dict(id="financial-services", name="금융서비스", icon="💳",
         desc="버크셔·비자·마스터카드·골드만 — GICS Financial Services",
         primary="XLF", tickers=["XLF", "BRK-B", "V", "MA", "GS"],
         queries=[("en", "Berkshire Visa Mastercard Goldman Sachs when:3d"),
                  ("en", "capital markets asset managers credit cards when:3d")]),
    dict(id="insurance", name="보험", icon="☂️",
         desc="손해·생명·재보험 — GICS Insurance",
         primary="IAK", tickers=["IAK", "PRU", "AIG", "MET", "PGR"],
         queries=[("en", "Progressive AIG MetLife Prudential insurance when:3d"),
                  ("en", "insurers catastrophe claims when:3d")]),
    dict(id="software", name="소프트웨어", icon="💻",
         desc="마이크로소프트·오라클·팔란티어 — GICS Software & Services",
         primary="IGV", tickers=["IGV", "MSFT", "ORCL", "CRM", "PLTR"],
         queries=[("en", "Microsoft Oracle Salesforce Palantir stock when:3d"),
                  ("en", "cloud software AI spending when:3d"),
                  ("ko", "마이크로소프트 소프트웨어 when:2d")]),
    dict(id="tech-hardware", name="기술하드웨어", icon="📱",
         desc="애플·시스코·아리스타·PC — GICS Technology Hardware & Equipment",
         primary="XLK", tickers=["XLK", "AAPL", "ANET", "CSCO", "DELL"],
         queries=[("en", "Apple Cisco Arista Dell hardware when:3d"),
                  ("en", "smartphone PC networking equipment when:3d"),
                  ("ko", "애플 아이폰 when:2d")]),
    dict(id="semiconductors", name="반도체·장비", icon="🧠",
         desc="엔비디아·브로드컴·TSMC·HBM — GICS Semiconductors & Semiconductor Equipment",
         primary="SMH", tickers=["SMH", "SOXX", "NVDA", "AVGO", "TSM"],
         queries=[("en", "semiconductor AI chips Nvidia Broadcom when:2d"),
                  ("en", "Micron HBM memory when:3d"),
                  ("ko", "반도체 HBM 삼성전자 SK하이닉스 when:2d")]),
    dict(id="telecom", name="통신", icon="📡",
         desc="AT&T·버라이즌·T모바일 — GICS Telecommunication Services",
         primary="IYZ", tickers=["IYZ", "T", "VZ", "TMUS"],
         queries=[("en", "telecom stocks when:3d"),
                  ("en", "5G wireless stocks when:3d")]),
    dict(id="media", name="미디어·엔터", icon="🎬",
         desc="메타·알파벳·디즈니·넷플릭스 — GICS Media & Entertainment",
         primary="XLC", tickers=["XLC", "META", "GOOGL", "DIS", "NFLX"],
         queries=[("en", "Meta Alphabet Disney Netflix when:3d"),
                  ("en", "streaming advertising media stocks when:3d"),
                  ("ko", "메타 알파벳 디즈니 when:2d")]),
    dict(id="utilities", name="유틸리티·전력", icon="⚡",
         desc="전력·원전·재생에너지 — GICS Utilities",
         primary="XLU", tickers=["XLU", "CEG", "VST", "NEE"],
         queries=[("en", "utilities stocks nuclear power Constellation Vistra when:3d"),
                  ("en", "electricity demand data center power when:3d"),
                  ("ko", "전력 원전 유틸리티 when:2d")]),
    dict(id="reits", name="리츠(REITs)", icon="🏢",
         desc="상업·주거·산업용 리츠 — GICS Equity Real Estate Investment Trusts (REITs)",
         primary="XLRE", tickers=["XLRE", "VNQ", "AMT", "PLD"],
         queries=[("en", "REIT stocks American Tower Prologis when:3d"),
                  ("en", "commercial real estate REIT yields when:3d")]),
    dict(id="realestate-mgmt", name="부동산관리·개발", icon="🏘️",
         desc="부동산 서비스·개발 — GICS Real Estate Management & Development",
         primary="IYR", tickers=["IYR", "CBRE", "CSGP", "JLL", "HHH"],
         queries=[("en", "CBRE CoStar JLL real estate services when:3d"),
                  ("en", "real estate development property market when:3d")]),
    # ---- AI·인공지능 테마 (2026-12-24 신설: 28 → 29개) ----
    dict(id="ai", name="AI·인공지능", icon="🤖",
         desc="엔비디아·MS·알파벳·메타·팔란티어 — AI 모델·인프라·소프트웨어 테마",
         primary="IGPT", tickers=["IGPT", "NVDA", "MSFT", "GOOGL", "META", "PLTR"],
         queries=[("en", "artificial intelligence AI stocks Nvidia Microsoft OpenAI when:2d"),
                  ("en", "generative AI data center capex software when:3d"),
                  ("ko", "인공지능 AI 반도체 빅테크 when:2d")]),
    # ---- 기존 핵심 3개 축 ----
    dict(id="macro", name="거시·글로벌", icon="🌍",
         desc="S&P500·금리·유가·변동성·달러 — 전 시장의 날씨를 정하는 상공 기류",
         primary="SPY", tickers=["SPY", "^TNX", "CL=F", "^VIX", "DX-Y.NYB"],
         queries=[("en", "Federal Reserve stocks inflation yields when:2d"),
                  ("ko", "미국 증시 연준 금리 when:2d")]),
    dict(id="crypto", name="크립토·디지털자산", icon="🪙",
         desc="BTC·IBIT·마이크로스트래티지·코인베이스 — 난기류가 일상인 성층권",
         primary="BTC-USD", tickers=["IBIT", "BTC-USD", "MSTR", "COIN"],
         queries=[("en", "bitcoin crypto Strategy MicroStrategy when:2d"),
                  ("ko", "비트코인 크립토 when:2d")]),
    dict(id="korea", name="한국 증시", icon="🇰🇷",
         desc="코스피·코스닥·삼성전자·SK하이닉스 — 반도체 수출과 외국인 수급",
         primary="^KS11", tickers=["^KS11", "^KQ11", "005930.KS", "000660.KS"],
         queries=[("ko", "코스피 코스닥 외국인 when:2d"),
                  ("en", "KOSPI Korean stocks won when:2d")]),
]

# 기존 15개 광역 섹터의 AI 오버레이(뉴스 해석·예상)를 가까운 새 GICS 산업군에 재사용
LEGACY_OVERLAY_MAP = {
    "semiconductors": "semi-ai",
    "software": "tech",
    "media": "comm",
    "disc-retail": "cons-disc",
    "staples-retail": "cons-stap",
    "banks": "finance",
    "pharma-biotech": "healthcare",
    "capital-goods": "industrial",
    "reits": "realestate",
    # energy · materials · utilities · macro · crypto · korea 는 id 동일
}

# 섹터별 '과거·현재·미래' 해석 문구(숫자는 스크립트가 채운다). AI가 갱신할 수 있다.
NOTES = {
    "macro": dict(
        past="금리·유가·달러가 1년 수익률의 방향을 갈랐는지 확인",
        present="10년물 금리와 VIX가 위험선호의 온도를 결정",
        future="연준 금리 경로·CPI·달러 방향이 1~3개월의 핵심 변수"),
}

NEWS_LIMIT = 36

# ---------------------------------------------------------------------------
# 2026-12-23 뉴스 노이즈 필터 — "예언자 앱 최대한 데이터 걸러 불러서 확률을 올려라"
#   ① 72시간 지난 기사 컷오프(발행 시각 파싱 가능한 경우)
#   ② 신뢰도 높은 1차 외신·국내 주요 매체에 가중 점수(뉴스 선별·순위)
#   ③ 보도자료·홍보·단순 의견 칼럼·저신뢰 리테일 광고성 매체/제목 제외
#   ④ 유사 제목 중복 제거(불용어 제외 토큰 Jaccard ≥ 0.62)
#   ⑤ 핵심 기사가 0건이 되지 않도록 최소 3건 안전장치(fallback, raw_news_meta에 기록)
# ---------------------------------------------------------------------------
NEWS_MAX_AGE_HOURS = 72
NEWS_MIN_KEEP = 3
NEWS_DEDUP_JACCARD = 0.62

# 신뢰도 높은 1차 외신·주요 매체 — 가중 점수 +3
NEWS_TRUSTED_SOURCES = [
    "reuters", "bloomberg", "cnbc", "wsj", "the wall street journal", "wall street journal",
    "financial times", "ft.com", "ap news", "associated press", "barron's", "barrons",
    "marketwatch", "yahoo finance", "연합뉴스", "yonhap", "로이터", "블룸버그",
    "한국경제", "매일경제", "조선비즈", "이데일리", "머니투데이", "서울경제",
    "뉴스1", "뉴스핌", "jtbc", "kbs", "mbc", "sbs", "한겨레", "조선일보", "중앙일보",
    "the new york times", "the washington post", "the guardian", "bbc", "the economist", "nikkei",
]
# 저신뢰·광고성·리테일 칼럼 매체 — 제외(부분 일치, 소문자)
NEWS_LOW_TRUST_SOURCES = [
    "seeking alpha", "simply wall st", "motley fool", "kalkine", "24/7 wall st", "marketbeat",
    "zacks", "tradingview", "gurufocus", "tikr", "insider monkey", "quantisnow", "streetinsider",
    "openpr", "pr newswire", "prnewswire", "globenewswire", "globe newswire", "business wire",
    "businesswire", "accesswire", "newsfile", "einpresswire", "ein press", "yespress", "factmr",
    "mlq.ai", "nai500", "cryptorank", "coinpaper", "traders union", "pluang", "press9",
    "limapagi", "journalarta", "tmgm", "beinsure", "ad hoc news", "vietnam.vn",
    "biggo finance", "indexbox", "위키트리", "톱스타뉴스", "investorideas",
]
# 제목이 홍보·보도자료·의견 칼럼·리테일 광고성인 경우 제외
NEWS_LOW_VALUE_RE = re.compile(
    r"\b(opinion|editorial|commentary|op-?ed|column)\b"
    r"|\b(press release|webinar|conference call|to present at|to participate|investor conference)\b"
    r"|\b(should you buy|is .{1,30} a (buy|sell)|better value|better growth|which .{1,25} stock|stocks? to buy|to buy now|top \d+ .{0,20}stocks?)\b"
    r"|\b(here'?s why|why .{1,30}(could|might|will) )\b"
    r"|\b(stock forecast|dividend income|passive income|how to build \$|millionaire|retire early|no-brainer|monster stock|growth stock to|to own forever|beat the market)\b"
    r"|(어때요|모르면 손해|꼭 봐야|급등주|리딩방|카톡방|무료 체험|대박 종목)",
    re.I,
)
_NEWS_STOPWORDS = set(
    "the a an of to in on for and or is are as at by with from will its it be has have that this after over "
    "amid into about not no up down new says said report reports".split()
)


# ---------------------------------------------------------------------------
# 유틸
# ---------------------------------------------------------------------------
def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def safe_round(v, n=2):
    if v is None:
        return None
    try:
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return None
        return round(float(v), n)
    except Exception:
        return None


def rsi14(closes):
    if len(closes) < 20:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        ch = closes[i] - closes[i - 1]
        gains.append(max(ch, 0.0))
        losses.append(max(-ch, 0.0))
    ag = sum(gains[:14]) / 14
    al = sum(losses[:14]) / 14
    for i in range(14, len(gains)):
        ag = (ag * 13 + gains[i]) / 14
        al = (al * 13 + losses[i]) / 14
    if al == 0:
        return 100.0
    rs = ag / al
    return 100 - 100 / (1 + rs)


def sma(vals, n):
    out = []
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def weather_tier(score):
    if score <= 20:
        return dict(tier=1, emoji="⛈️", label="태풍/극단 공포")
    if score <= 40:
        return dict(tier=2, emoji="🌧️", label="흐림/불안")
    if score <= 60:
        return dict(tier=3, emoji="⛅", label="구름조금/중립")
    if score <= 80:
        return dict(tier=4, emoji="☀️", label="맑음/강세")
    return dict(tier=5, emoji="🔥", label="폭염/과열 주의")


def rss_fetch(query, lang):
    if lang == "ko":
        params = dict(hl="ko", gl="KR", ceid="KR:ko")
    else:
        params = dict(hl="en-US", gl="US", ceid="US:en")
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(query) + \
          "&" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    raw = urllib.request.urlopen(req, timeout=30).read()
    root = ET.fromstring(raw)
    out = []
    for it in root.iter("item"):
        title = html.unescape(it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        source = html.unescape(src_el.text) if src_el is not None and src_el.text else ""
        pub = it.findtext("pubDate")
        when = None
        if pub:
            try:
                when = parsedate_to_datetime(pub).astimezone(KST)
            except Exception:
                when = None
        if not title or not link:
            continue
        out.append(dict(
            title=title, link=link, source=source,
            published=when.isoformat(timespec="minutes") if when else None,
            published_utc=when.astimezone(dt.timezone.utc).isoformat(timespec="seconds") if when else None,
            _ts=when.timestamp() if when else 0,
            lang=lang,
        ))
    return out


def _news_source_lower(s) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip().lower())


def _news_source_in(src: str, names: list[str]) -> bool:
    """매체명 일치 — 짧은 영문 약어는 단어 경계, 긴 이름·한글은 부분 일치."""
    if not src:
        return False
    for n in names:
        if re.fullmatch(r"[a-z.]{2,5}", n):
            if re.search(r"(^|[^a-z])" + re.escape(n) + r"([^a-z]|$)", src):
                return True
        elif n in src:
            return True
    return False


def _news_clean_title(title: str, source: str) -> str:
    """Google News 제목 끝의 ' - 매체명' / ' | 매체명' 꼬리표 제거(중복 판정·패턴 검사용)."""
    t = str(title or "").strip()
    if source:
        t = re.sub(r"\s*[-|–—]\s*" + re.escape(source) + r"\s*$", "", t, flags=re.I).strip()
    return t or str(title or "").strip()


def _news_tokens(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9가-힣]+", str(title or "").lower())
            if len(w) > 1 and w not in _NEWS_STOPWORDS}


def _news_jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _news_score(it: dict, now_ts: float) -> tuple[float, str | None]:
    """반환 (가중 점수, 제외 사유 or None). 사유: old | low_trust | clickbait"""
    ts = it.get("_ts") or 0
    if ts and (now_ts - ts) > NEWS_MAX_AGE_HOURS * 3600:
        return -99.0, "old"
    src = _news_source_lower(it.get("source"))
    if _news_source_in(src, NEWS_LOW_TRUST_SOURCES):
        return -99.0, "low_trust"
    title = _news_clean_title(it.get("title") or "", it.get("source") or "")
    if NEWS_LOW_VALUE_RE.search(title):
        return -99.0, "clickbait"
    score = 3.0 if _news_source_in(src, NEWS_TRUSTED_SOURCES) else 0.0
    if ts:
        age_h = (now_ts - ts) / 3600.0
        score += 2.0 if age_h <= 6 else (1.0 if age_h <= 24 else (0.0 if age_h <= 48 else -1.0))
    return score, None


def filter_and_rank_news(items: list[dict], now_ts: float | None = None) -> tuple[list[dict], dict]:
    """RSS 원문 헤드라인을 선별·정렬한다. (선별 목록, 통계) 를 돌려준다.

    통계(raw_news_meta)에는 collected/kept/filtered_out 과 사유별 카운트, fallback 여부를 남긴다.
    """
    now_ts = time.time() if now_ts is None else now_ts
    collected = len(items)
    counts = {"old": 0, "low_trust": 0, "clickbait": 0, "duplicate": 0}
    cands: list[tuple[float, float, dict, str]] = []
    for it in items:
        sc, reason = _news_score(it, now_ts)
        if reason:
            counts[reason] += 1
            continue
        src = _news_source_lower(it.get("source"))
        title = _news_clean_title(it.get("title") or "", it.get("source") or "")
        tier = "trusted" if _news_source_in(src, NEWS_TRUSTED_SOURCES) else "standard"
        it2 = dict(it)
        it2["trust"] = tier
        cands.append((sc, float(it.get("_ts") or 0), it2, title))

    cands.sort(key=lambda x: (-x[0], -x[1]))
    kept: list[tuple[float, float, dict, str]] = []
    kept_tokens: list[set[str]] = []
    for sc, ts, it, title in cands:
        tk = _news_tokens(title)
        if any(_news_jaccard(tk, t2) >= NEWS_DEDUP_JACCARD for t2 in kept_tokens):
            counts["duplicate"] += 1
            continue
        kept.append((sc, ts, it, title))
        kept_tokens.append(tk)
        if len(kept) >= NEWS_LIMIT:
            break

    fallback_used = False
    if len(kept) < NEWS_MIN_KEEP and collected > 0:
        # 과도한 컷 방지 — 최소 3건이 안 되면 원래 시간순 상위에서 부족분만 보충
        have_keys = {(x[2].get("link") or x[2].get("title")) for x in kept}
        for it in items:
            if len(kept) >= NEWS_MIN_KEEP:
                break
            kk = it.get("link") or it.get("title")
            if kk in have_keys:
                continue
            have_keys.add(kk)
            it2 = dict(it)
            it2["trust"] = "standard"
            kept.append((0.0, float(it.get("_ts") or 0), it2, _news_clean_title(it.get("title") or "", it.get("source") or "")))
            fallback_used = True

    # 표시 순서는 기존과 같이 최신순
    out = [x[2] for x in sorted(kept, key=lambda x: -x[1])]
    for it in out:
        it.pop("_ts", None)
    filtered_total = sum(counts.values())
    stats = {
        "collected": collected,
        "kept": len(out),
        "filtered_out": collected - len(out),
        "filtered_old": counts["old"],
        "filtered_low_trust": counts["low_trust"],
        "filtered_clickbait": counts["clickbait"],
        "filtered_duplicate": counts["duplicate"],
        "over_limit": max(0, collected - len(out) - filtered_total),
        "fallback_used": fallback_used,
        "rules": (f"{NEWS_MAX_AGE_HOURS}시간 초과 컷 · 저신뢰/홍보 매체·의견 칼럼·리테일 광고성 제목 제외 · "
                  f"유사 제목(토큰 Jaccard≥{NEWS_DEDUP_JACCARD}) 중복 제거 · 신뢰 매체 가중치 우선 · "
                  f"최소 {NEWS_MIN_KEEP}건 안전장치"),
    }
    return out, stats


def fetch_raw_news(sector):
    items, seen = [], set()
    for lang, q in sector["queries"]:
        batch = None
        for attempt in range(3):
            try:
                batch = rss_fetch(q, lang)
                break
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 2:
                    time.sleep(4 * (attempt + 1))  # Google News 일시 제한 — 백오프 후 재시도
                    continue
                print(f"  ! RSS 실패 {sector['id']} [{q}]: {e}", file=sys.stderr)
                break
            except Exception as e:  # noqa: BLE001
                print(f"  ! RSS 실패 {sector['id']} [{q}]: {e}", file=sys.stderr)
                break
        if not batch:
            time.sleep(0.6)
            continue
        for it in batch:
            key = re.sub(r"[^a-z0-9가-힣]", "", it["title"].lower())[:80]
            if key in seen:
                continue
            seen.add(key)
            items.append(it)
        time.sleep(0.6)
    items.sort(key=lambda x: x["_ts"], reverse=True)
    # 2026-12-23 뉴스 노이즈 필터 적용 (선별·정렬 + 통계)
    return filter_and_rank_news(items, time.time())


# ---------------------------------------------------------------------------
# 시세 수집
# ---------------------------------------------------------------------------
class Market:
    def __init__(self):
        self.hist = {}   # sym -> dict(dates, close, ma150, ma300, ...)
        self.info = {}   # sym -> dict

    def load(self, symbols):
        uniq = list(dict.fromkeys(symbols))
        print(f"[1/3] 시세 {len(uniq)}종목 다운로드 (2년 일봉)...")
        frames = {}
        # yf.download 배치 (실패 시 개별 재시도)
        try:
            df = yf.download(uniq, period="2y", interval="1d", auto_adjust=True,
                             group_by="ticker", threads=True, progress=False)
            frames = df
        except Exception as e:  # noqa: BLE001
            print("  ! 배치 실패:", e)
        for sym in uniq:
            closes, dates, volumes, highs, lows = [], [], [], [], []
            try:
                if frames is None or len(frames) == 0:
                    raise ValueError("empty")
                if isinstance(frames.columns, __import__("pandas").MultiIndex):
                    if sym in frames.columns.get_level_values(0):
                        sub = frames[sym]
                    elif sym in frames.columns.get_level_values(1):
                        sub = frames.xs(sym, axis=1, level=1)
                    else:
                        sub = None
                else:
                    sub = frames if len(uniq) == 1 else None
                if sub is not None and "Close" in sub:
                    s = sub["Close"].dropna()
                    closes = [float(x) for x in s.values]
                    dates = [d.strftime("%Y-%m-%d") for d in s.index]
                    # 거래량·고가·저가 — 돈의 흐름(Chaikin Money Flow) 근사치용
                    if "Volume" in sub:
                        volumes = [float(x) if x == x else 0.0 for x in sub["Volume"].reindex(s.index).fillna(0).values]
                    if "High" in sub:
                        highs = [float(x) if x == x else None for x in sub["High"].reindex(s.index).values]
                    if "Low" in sub:
                        lows = [float(x) if x == x else None for x in sub["Low"].reindex(s.index).values]
            except Exception:  # noqa: BLE001
                closes, dates, volumes, highs, lows = [], [], [], [], []
            if len(closes) < 30:
                try:
                    h = yf.Ticker(sym).history(period="2y", interval="1d", auto_adjust=True)
                    if len(h):
                        hc = h["Close"].dropna()
                        closes = [float(x) for x in hc.values]
                        dates = [d.strftime("%Y-%m-%d") for d in hc.index]
                        volumes = ([float(x) if x == x else 0.0 for x in h["Volume"].reindex(hc.index).fillna(0).values]
                                   if "Volume" in h else [])
                        highs = ([float(x) if x == x else None for x in h["High"].reindex(hc.index).values]
                                 if "High" in h else [])
                        lows = ([float(x) if x == x else None for x in h["Low"].reindex(hc.index).values]
                                if "Low" in h else [])
                except Exception as e:  # noqa: BLE001
                    print(f"  ! {sym} 히스토리 실패: {e}")
            if closes:
                self.hist[sym] = dict(dates=dates, closes=closes, volumes=volumes, highs=highs, lows=lows)
            else:
                print(f"  ! {sym} 히스토리 없음")

        print(f"[1/3] 펀더멘탈 info {len(uniq)}종목...")

        def one(sym):
            try:
                inf = yf.Ticker(sym).info or {}
                keys = ("shortName", "longName", "trailingPE", "forwardPE", "priceToBook",
                        "revenueGrowth", "earningsGrowth", "earningsQuarterlyGrowth",
                        "profitMargins", "targetMeanPrice", "targetHighPrice",
                        "targetLowPrice", "recommendationKey", "recommendationMean",
                        "numberOfAnalystOpinions", "dividendYield", "beta", "marketCap",
                        "trailingEps", "forwardEps", "returnOnEquity", "fiftyTwoWeekHigh",
                        "fiftyTwoWeekLow", "sector", "industry", "currency", "quoteType")
                return sym, {k: inf.get(k) for k in keys}
            except Exception as e:  # noqa: BLE001
                print(f"  ! {sym} info 실패: {e}")
                return sym, {}

        with cf.ThreadPoolExecutor(max_workers=6) as ex:
            for sym, inf in ex.map(one, uniq):
                self.info[sym] = inf

    # ---- 종목 지표 -------------------------------------------------------
    def metrics(self, sym):
        h = self.hist.get(sym)
        inf = self.info.get(sym, {})
        if not h or len(h["closes"]) < 2:
            return None
        c, d = h["closes"], h["dates"]
        last = c[-1]
        prev = c[-2]
        n = len(c)

        def ret(days):
            if n > days:
                return (last / c[-1 - days] - 1) * 100
            return (last / c[0] - 1) * 100 if c[0] else None

        ma150 = sum(c[-150:]) / 150 if n >= 150 else None
        ma300 = sum(c[-300:]) / 300 if n >= 300 else None
        ma50 = sum(c[-50:]) / 50 if n >= 50 else None
        ma200 = sum(c[-200:]) / 200 if n >= 200 else None
        hi = max(c[-252:]) if n >= 252 else max(c)
        lo = min(c[-252:]) if n >= 252 else min(c)
        rsi = rsi14(c)
        cur = inf.get("currentPrice") or inf.get("regularMarketPrice") or last
        tgt = inf.get("targetMeanPrice")
        upside = ((tgt / last - 1) * 100) if tgt and last else None
        name = inf.get("shortName") or inf.get("longName") or sym
        return dict(
            symbol=sym, name=str(name)[:60], price=safe_round(last, 2),
            unit=("%" if sym == "^TNX" else ""),
            date=d[-1], change_1d_pct=safe_round((last / prev - 1) * 100, 2),
            change_5d_pct=safe_round(ret(5), 2), change_1m_pct=safe_round(ret(21), 2),
            change_6m_pct=safe_round(ret(126), 2), change_1y_pct=safe_round(ret(252), 2),
            high_52w=safe_round(hi, 2), low_52w=safe_round(lo, 2),
            drawdown_52w_pct=safe_round((last / hi - 1) * 100, 2),
            rsi14=safe_round(rsi, 1),
            ma50=safe_round(ma50, 2), ma150=safe_round(ma150, 2), ma200=safe_round(ma200, 2),
            ma300=safe_round(ma300, 2),
            dist_ma150_pct=safe_round((last / ma150 - 1) * 100, 2) if ma150 else None,
            dist_ma300_pct=safe_round((last / ma300 - 1) * 100, 2) if ma300 else None,
            vs_ma150=("▲" if ma150 and last >= ma150 else "▼") if ma150 else None,
            vs_ma300=("▲" if ma300 and last >= ma300 else "▼") if ma300 else None,
            trailing_pe=safe_round(inf.get("trailingPE"), 1),
            forward_pe=safe_round(inf.get("forwardPE"), 1),
            price_to_book=safe_round(inf.get("priceToBook"), 2),
            revenue_growth_pct=safe_round((inf.get("revenueGrowth") or 0) * 100, 1) if inf.get("revenueGrowth") is not None else None,
            eps_growth_pct=safe_round((inf.get("earningsGrowth") or 0) * 100, 1) if inf.get("earningsGrowth") is not None else None,
            profit_margin_pct=safe_round((inf.get("profitMargins") or 0) * 100, 1) if inf.get("profitMargins") is not None else None,
            target_mean=safe_round(tgt, 2), target_upside_pct=safe_round(upside, 1),
            target_high=safe_round(inf.get("targetHighPrice"), 2),
            target_low=safe_round(inf.get("targetLowPrice"), 2),
            recommendation=inf.get("recommendationKey"),
            analysts=inf.get("numberOfAnalystOpinions"),
            dividend_yield_pct=safe_round((inf.get("dividendYield") or 0) * 100, 2) if inf.get("dividendYield") else None,
            beta=safe_round(inf.get("beta"), 2),
            market_cap=inf.get("marketCap"),
            quote_type=inf.get("quoteType"),
        )

    # ---- 차트 ------------------------------------------------------------
    def chart(self, sym, sessions=252):
        h = self.hist.get(sym)
        if not h or len(h["closes"]) < 30:
            return None
        c, d = h["closes"], h["dates"]
        m150 = sma(c, 150)
        m300 = sma(c, 300)
        start = max(0, len(c) - sessions)
        # 150/300선이 시작 구간에서 계산되도록 2년치를 받아 뒤 1년만 자른다
        out = dict(dates=[], close=[], ma150=[], ma300=[])
        for i in range(start, len(c)):
            out["dates"].append(d[i])
            out["close"].append(round(c[i], 2))
            out["ma150"].append(round(m150[i], 2) if m150[i] is not None else None)
            out["ma300"].append(round(m300[i], 2) if m300[i] is not None else None)
        return out


def avg(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def median(vals):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    n = len(vals)
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


def plausible_pe(v, lo=5.0, hi=250.0):
    return v is not None and lo <= v <= hi


# ---------------------------------------------------------------------------
# 뉴스 vs 주가 괴리 신호 (2026-12-20)
#   뉴스 심리(AI 해석 뉴스 impact 가중 평균, 0~100)와 대표 ETF·종목의 5거래일·1개월 수익률을 비교한다.
#   · 바닥 매집 의심(accumulation): 뉴스 ≤ 42(악재 우위)인데 주가가 버팀(5일 ≥ −0.5%·1개월 ≥ −2%)
#   · 고점 물량 소화 주의(distribution): 뉴스 ≥ 58(호재 우위)인데 주가가 둔화(5일 ≤ +0.5%·1개월 ≤ +2%)
# ---------------------------------------------------------------------------
NEWS_IMPACT_WEIGHTS = {
    "실질 호재": 2.0, "미묘한 호재": 1.2, "표면 악재 → 선반영/중립": 0.6,
    "중립": 0.0, "표면 호재 → 단기 과열 주의": -0.4,
    "미묘한 악재": -1.2, "실질 악재": -2.0,
}
DIVERGENCE_RULE = (
    "뉴스 심리(0~100, AI 해석 뉴스 impact 가중 평균: 실질 호재 +2 ~ 실질 악재 −2)와 주가 모멘텀(대표 ETF·종목의 5거래일·1개월 수익률)을 비교합니다. "
    "뉴스 42 이하(악재 우위)인데 5일 −0.5% 이상· 1개월 −2% 이상으로 버티면 '바닥 매집 의심', "
    "뉴스 58 이상(호재 우위)인데 5일 +0.5% 이하· 1개월 +2% 이하로 둔화하면 '고점 물량 소화 주의'입니다."
)


def news_sentiment_of(news):
    """AI 해석 뉴스의 impact 가중 평균 → 0~100 (compute_weather 와 같은 가중치). 해석 뉴스가 없으면 None."""
    tot = 0.0
    n = 0
    for item in (news or []):
        if not isinstance(item, dict):
            continue
        w = NEWS_IMPACT_WEIGHTS.get(item.get("impact"))
        if w is None:
            continue
        tot += w
        n += 1
    if not n:
        return None
    return clamp(50 + 50 * (tot / (2.0 * n)), 5, 95)


def compute_divergence(news_score, r5, r20):
    """뉴스 vs 주가 괴리 신호. flag: 'accumulation' | 'distribution' | None."""
    if news_score is None:
        return None
    out = {
        "flag": None, "label": None, "strength": None,
        "newsScore": safe_round(news_score, 1),
        "price5dPct": safe_round(r5, 2) if r5 is not None else None,
        "price20dPct": safe_round(r20, 2) if r20 is not None else None,
        "note": None,
    }
    if r5 is None or r20 is None:
        return out
    if news_score <= 42 and r5 >= -0.5 and r20 >= -2.0:
        strength = clamp((42 - news_score) / 30 * 60 + clamp(r5 + 0.5, 0, 3) / 3 * 20 + clamp(r20 + 2, 0, 5) / 5 * 20, 0, 100)
        out.update(
            flag="accumulation", label="바닥 매집 의심", strength=round(strength, 1),
            note=f"악재 속 주가 버팀 — 뉴스 심리 {news_score:.0f}점인데 주가 5일 {r5:+.1f}%·1개월 {r20:+.1f}% (세력 매집 의심)",
        )
    elif news_score >= 58 and r5 <= 0.5 and r20 <= 2.0:
        strength = clamp((news_score - 58) / 30 * 60 + clamp(0.5 - r5, 0, 3) / 3 * 20 + clamp(2 - r20, 0, 5) / 5 * 20, 0, 100)
        out.update(
            flag="distribution", label="고점 물량 소화 주의", strength=round(strength, 1),
            note=f"호재 속 주가 둔화 — 뉴스 심리 {news_score:.0f}점인데 주가 5일 {r5:+.1f}%·1개월 {r20:+.1f}% (물량 소화·분산 의심)",
        )
    return out


def compute_weather(sector, assets, primary_metrics, prev_news):
    """0~100 시장 온도(0=극단 공포, 100=과열). 계산식은 투명하게 breakdown으로 노출."""
    pm = primary_metrics or {}

    # ---- 모멘텀/수급 (0~100) ------------------------------------------
    m = 0.0
    if pm.get("dist_ma150_pct") is not None:
        m += 15 if pm["dist_ma150_pct"] >= 0 else 0
        m += 10 * clamp(1 + pm["dist_ma150_pct"] / 25, 0, 1) if pm["dist_ma150_pct"] < 0 else 0
    if pm.get("vs_ma300") == "▲":
        m += 10
    if pm.get("ma150") and pm.get("ma300"):
        m += 10 if pm["ma150"] >= pm["ma300"] else 0
    r = pm.get("rsi14")
    if r is not None:
        m += 15 * clamp((r - 30) / 45, 0, 1)
    r1y = pm.get("change_1y_pct")
    if r1y is not None:
        m += 25 * clamp(r1y / 45, 0, 1)
    r6m = pm.get("change_6m_pct")
    if r6m is not None:
        m += 15 * clamp(r6m / 25, 0, 1)
    # RSI 80+ 과열은 역보정(과열 리스크 감점)
    if r is not None and r > 78:
        m -= min(8, (r - 78) * 0.8)
    m = clamp(m, 0, 100)

    # ---- 펀더멘탈 (0~100) ---------------------------------------------
    fparts = []
    ups = [a.get("target_upside_pct") for a in assets if a.get("target_upside_pct") is not None]
    if ups:
        fparts.append(clamp(median(ups) / 30, 0, 1) * 25)
    eg = [a.get("eps_growth_pct") for a in assets if a.get("eps_growth_pct") is not None]
    if eg:
        g = median(eg)
        fparts.append(clamp((g + 20) / 60, 0, 1) * 25)
    rg = [a.get("revenue_growth_pct") for a in assets if a.get("revenue_growth_pct") is not None]
    if rg:
        g = median(rg)
        fparts.append(clamp((g + 10) / 45, 0, 1) * 20)
    pes = [a.get("trailing_pe") for a in assets if plausible_pe(a.get("trailing_pe"))]
    if pes:
        pe = median(pes)
        fparts.append(clamp((45 - pe) / 30, 0, 1) * 15)
    # 선행 PER이 트레일링보다 낮으면 이익 성장 기대(개선)
    imp = [(a["trailing_pe"], a["forward_pe"]) for a in assets
           if plausible_pe(a.get("trailing_pe")) and plausible_pe(a.get("forward_pe"))]
    if imp:
        ratio = median([f / t for t, f in imp])
        fparts.append(clamp((1.0 - ratio) / 0.35 + 0.3, 0, 1) * 15)
    fund = sum(fparts) / sum(
        [25] * bool(ups) + [25] * bool(eg) + [20] * bool(rg) + [15] * bool(pes) + [15] * bool(imp)
    ) * 100 if fparts else 50.0
    fund = clamp(fund, 0, 100)

    # ---- 뉴스 심리 (0~100): AI 해석 뉴스의 impact 가중 평균 ------------
    weights = NEWS_IMPACT_WEIGHTS
    news_score = 50.0
    n = 0
    tot = 0.0
    for item in (prev_news or []):
        imp = item.get("impact")
        if imp in weights:
            tot += weights[imp]
            n += 1
    if n:
        news_score = clamp(50 + 50 * (tot / (2.0 * n)), 5, 95)

    # 데이터가 거의 없는 섹터(거시 등)는 모멘텀을 SPY 기준으로, 부족분은 뉴스로 보완
    score = clamp(fund * 0.35 + m * 0.35 + news_score * 0.30, 0, 100)
    return dict(
        score=round(score, 1), fundamental=round(fund, 1), momentum=round(m, 1),
        news_sentiment=round(news_score, 1),
    )


def sector_aggregate(assets, primary_metrics, prev_news):
    w = compute_weather(None, assets, primary_metrics, prev_news)
    return dict(score=w["score"], fundamental=w["fundamental"], momentum=w["momentum"],
                news_sentiment=w["news_sentiment"])


def _compact_mnav(m: dict | None) -> dict | None:
    if not m:
        return None
    return {
        "summary": m.get("summary"), "mvrv_z": m.get("mvrv_z"), "mvrv_date": m.get("mvrv_date"),
        "btc_price": m.get("btc_price"), "realized_price": m.get("realized_price"),
        "key_weekly": m.get("key_weekly"), "mstr_mnav": m.get("mstr_mnav"),
        "mstr_mnav_date": m.get("mstr_mnav_date"), "btc_holdings": m.get("btc_holdings"),
        "adso": m.get("adso"), "fdso": m.get("fdso"),
    }


def _compact_radar(r: dict | None) -> dict | None:
    if not r:
        return None
    return {
        "summary": r.get("summary"), "count": r.get("count"),
        "generated_at_kst": r.get("generated_at_kst"), "lines": r.get("lines"),
        "near_support_total": r.get("near_support_total"), "avg_rsi": r.get("avg_rsi"),
    }


def _compact_miniapp(m: dict | None) -> dict | None:
    """forecast_history 스냅샷용 Pickle 미니앱 4종 신호 요약."""
    if not m:
        return None
    semi = m.get("semiconductor") or {}
    brief = m.get("market_briefing") or {}
    radar = m.get("moving_average_radar") or {}
    news = m.get("news_surge") or {}
    return {
        "updated_at_kst": m.get("updated_at_kst"),
        "semiconductor": {"asof": semi.get("asof"), "signal": semi.get("signal"), "score": semi.get("score")},
        "market_briefing": {"asof": brief.get("asof"), "tone": brief.get("tone"), "tone_score": brief.get("tone_score"),
                            "mood_vs_flow": brief.get("mood_vs_flow")},
        "moving_average_radar": {"data_date": radar.get("data_date"), "count": radar.get("count"),
                                 "counts_tickers": radar.get("counts_tickers")},
        "news_surge": {"asof": news.get("asof"), "recent_surges": news.get("recent_surges")},
        "summary": m.get("summary"),
    }


def _compact_smart_money(sm: dict | None) -> dict | None:
    """forecast_history 스냅샷용 스마트머니 요약(섹터별)."""
    if not sm:
        return None
    ins = sm.get("insider") or {}
    fl = sm.get("flow") or {}
    ea = sm.get("earnings") or {}
    an = sm.get("analyst") or {}
    op = sm.get("options") or {}
    return {
        "options": ({"symbol": op.get("symbol"), "pcr_oi": op.get("pcr_oi"), "pcr_volume": op.get("pcr_volume"),
                     "avg_iv_pct": op.get("avg_iv_pct"), "tone": op.get("tone"), "pcr_label": op.get("pcr_label"),
                     "data_date": op.get("data_date"), "expiration": op.get("expiration"), "thin": op.get("thin")}
                    if op else None),
        "insider": ({"buys": ins.get("buy_count"), "sells": ins.get("sell_count"),
                     "buy_sell_ratio": ins.get("buy_sell_ratio"), "net_shares": ins.get("net_shares"),
                     "verdict": ins.get("verdict")} if ins.get("available") else None),
        "flow": ({"symbol": fl.get("symbol"), "flow_20d_usd_b": fl.get("flow_20d_usd_b"),
                  "flow_ratio_20d_pct": fl.get("flow_ratio_20d_pct"),
                  "volume_ratio_20d": fl.get("volume_ratio_20d"),
                  "price_20d_pct": fl.get("price_20d_pct"), "direction": fl.get("direction")}
                 if fl else None),
        "earnings": ({"avg_surprise_pct": ea.get("avg_surprise_pct"), "beat_count": ea.get("beat_count"),
                      "total": ea.get("total"), "beat_ratio_pct": ea.get("beat_ratio_pct")}
                     if ea.get("available") else None),
        "analyst": ({"actions": an.get("actions"), "up": an.get("up"), "down": an.get("down"),
                     "pt_raises": an.get("pt_raises"), "pt_lowers": an.get("pt_lowers"),
                     "target_change_pct": an.get("target_change_pct"),
                     "window_start": an.get("window_start"), "window_end": an.get("window_end"),
                     "window_fallback": an.get("window_fallback")}
                    if an.get("available") else None),
    }


def us_early_close(d: dt.date) -> bool:
    """NYSE 조기 폐장일(13:00 ET) — 추수감사절 다음 날(블랙 프라이데이) · 7/3 · 12/24.
    파생 레이더 snapshot.mjs usCloseHourET 와 같은 규칙(다음 날이 평일이면 그날은 거래일로 본다)."""
    if d.month == 11:
        # 11월 넷째 목요일(추수감사절) 다음 날
        first_wd = dt.date(d.year, 11, 1).weekday()
        fourth_thu = 1 + ((3 - first_wd + 7) % 7) + 21
        if d.day == fourth_thu + 1:
            return True
    if (d.month == 7 and d.day == 3) or (d.month == 12 and d.day == 24):
        return (d + dt.timedelta(days=1)).weekday() < 5
    return False


def us_session_complete(asof, now_kst: dt.datetime) -> bool | None:
    """data_asof(미국 동부 거래일) 일봉이 마감까지 끝났는지.

    True  = 확정 일봉(마감 뒤 세션) — 마감 시각(정규 16:00 ET, 조기 폐장 13:00 ET) + 5분 뒤부터
    False = 장중 부분봉(진행 중인 세션)
    None  = 판정 불가(날짜 형식 오류 등)
    """
    try:
        d = dt.date.fromisoformat(str(asof)[:10])
    except Exception:  # noqa: BLE001
        return None
    try:
        et = now_kst.astimezone(US_ET)
    except Exception:  # noqa: BLE001
        return None
    if d < et.date():
        return True
    if d > et.date():
        return False
    # 미 국채 공휴일·주말 — 진행 중인 세션이 없다(휴장일)
    try:
        from freshness import is_trading_day
        if not is_trading_day(d):
            return True
    except Exception:  # noqa: BLE001
        pass
    close_h = 13 if us_early_close(d) else 16
    return (et.hour, et.minute) >= (close_h, 5)


def update_forecast_history(doc: dict, now: dt.datetime) -> str:
    """data/forecast_history.json — data_asof 별 일일 기준점 스냅샷 1건을 기록·병합한다.
    기존 스냅샷의 필드(recorded_at·base/bull/bear 등)는 보존하고, 교차 지표(cross)와
    보정 기대수익률(expected_3m_pct 등), 스마트머니(smart_money) 요약을 채워 넣는다."""
    path = DATA / "forecast_history.json"
    hist = []
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                hist = loaded
        except Exception:  # noqa: BLE001
            hist = []
    asof = (doc.get("meta") or {}).get("data_asof")
    crash = doc.get("crash_radar") or {}
    crash_stale = bool(crash.get("stale"))
    crash_risk = None if crash_stale else crash.get("score")
    cx = doc.get("cross_indicators") or {}
    cross = {
        "mnav": _compact_mnav(cx.get("mnav")),
        "stock_radar": _compact_radar(cx.get("stock_radar")),
        "crash_score": crash_risk,
        "miniapp": _compact_miniapp(cx.get("miniapp")),
        "derivatives": compact_derivatives_history(cx.get("derivatives")),
        "quant_investing": compact_quant_history(cx.get("quant_investing")),
    }
    entry = next((e for e in hist if isinstance(e, dict) and e.get("data_asof") == asof), None)
    verb = "병합"
    is_new = entry is None
    if is_new:
        entry = {"recorded_at": now.isoformat(timespec="seconds"), "data_asof": asof,
                 "crash_risk": crash_risk, "sectors": {}}
        hist.append(entry)
        verb = "신규"
    # F4(2027-01-01) — 같은 data_asof 재실행 보호:
    #   · closed True  : 이번 실행이 마감 뒤 확정 일봉 → 먼저 적힌 장중 부분봉 값을 확정값으로 승격
    #   · closed False : 이번 실행이 장중 부분봉 → 이미 저장된 장중가·weather·direction·기대수익률을 덮어쓰지 않는다
    #   · closed None  : 판정 불가 → 보수적으로 기존 스냅샷 값 보존
    #   단 --force-history (또는 PROPHET_FORCE_HISTORY=1)이면 항상 덮어쓴다.
    forced = ("--force-history" in sys.argv) or bool(os.environ.get("PROPHET_FORCE_HISTORY"))
    closed = us_session_complete(asof, now)
    stored_complete = entry.get("session_complete")
    update_core = bool(forced or is_new or closed is True)
    # price·symbol 은 "처음 기록한 짝"을 유지한다(대표 ETF 교체 뒤 다른 심볼 가격과 섞이지 않게).
    # 단, 장중 부분봉으로 먼저 적힌 기록(또는 마감 여부를 모르는 옛 기록)은 마감 뒤 확정값으로 갈아 준다.
    upgrade_price = bool(forced or is_new or (closed is True and stored_complete is not True))
    if is_new:
        entry["session_complete"] = closed
    elif closed is True and stored_complete is not True:
        entry["session_complete"] = True
    if entry.get("crash_risk") is None:
        entry["crash_risk"] = crash_risk
    entry["crash_stale"] = crash_stale
    if crash_stale:
        entry["crash_stale_reason"] = crash.get("stale_reason")
    entry["cross"] = cross
    secs = entry.setdefault("sectors", {})
    current_ids = {s.get("id") for s in (doc.get("sectors") or []) if s.get("id")}
    # 같은 기준일 스냅샷을 29개 산업군 체계로 다시 쓸 때는 예전 15개 광역 id 를 걷어낸다
    for old_id in [k for k in list(secs) if k not in current_ids]:
        secs.pop(old_id, None)
    for s in doc.get("sectors") or []:
        sid = s.get("id")
        cal = (s.get("future") or {}).get("calibrated") or {}
        cur = secs.get(sid) or {}
        new_price = (s.get("present") or {}).get("price")
        # price 를 처음 기록한 그 시점의 대표 심볼(primary)을 함께 고정한다 — price 와 같은 규칙이라
        # 같은 기준일을 다시 써도 짝이 유지된다. 대표 ETF 가 교체된 뒤 승률표가 서로 다른 심볼의 가격을
        # 비교(가짜 수익률)하지 않도록, 두 스냅샷의 symbol 을 비교해 새 ETF 시계열로 리베이스/제외한다.
        if "price" not in cur:
            cur["price"] = new_price
        elif upgrade_price and s.get("primary") and cur.get("symbol") in (None, s.get("primary")):
            cur["price"] = new_price   # 장중 부분봉 → 마감 확정값 승격(같은 대표 심볼일 때만)
        if s.get("primary"):
            cur.setdefault("symbol", s.get("primary"))
        if update_core or "weather_score" not in cur:
            cur["weather_score"] = (s.get("weather") or {}).get("score")
            cur["expected_3m_pct"] = cal.get("expected_3m_pct")
            cur["expected_12m_pct"] = cal.get("expected_12m_pct")
            cur["direction"] = cal.get("direction")
        sm_snap = _compact_smart_money(s.get("smart_money"))
        if sm_snap:
            cur["smart_money"] = sm_snap
        dvh = s.get("derivatives") or {}
        if dvh:
            cur["derivatives"] = {
                "shadow": True, "as_of": dvh.get("as_of"),
                "gex_regime": dvh.get("gex_regime"),
                "call_wall_dist_pct": dvh.get("call_wall_dist_pct"),
                "put_wall_dist_pct": dvh.get("put_wall_dist_pct"),
                "short_level": (dvh.get("short") or {}).get("level"),
                "shadow_tilt_pp": (dvh.get("shadow") or {}).get("tilt_pp"),
                "stale": dvh.get("stale"),
                "stale_reason": dvh.get("stale_reason"),
                "trading_days": dvh.get("trading_days"),
            }
        qh = s.get("quant") or {}
        if qh:
            g0 = (qh.get("gics") or [{}])[0]
            cur["quant"] = {
                "shadow": True, "gics": g0.get("gics_ko"), "avg_base": g0.get("avg_base"),
                "top3": [x.get("ticker") for x in (g0.get("top3") or [])],
                "top5_new": qh.get("top5_new"), "top5_out": qh.get("top5_out"),
            }
        secs[sid] = cur
        div = s.get("divergence") or {}
        if div.get("flag"):
            cur["divergence"] = {
                "flag": div.get("flag"), "label": div.get("label"), "strength": div.get("strength"),
                "newsScore": div.get("newsScore"), "price5dPct": div.get("price5dPct"),
                "price20dPct": div.get("price20dPct"),
            }
    sm_all = doc.get("smart_money") or {}
    ds = doc.get("divergence_summary") or {}
    if ds:
        entry["divergence"] = {
            "accumulation": [x.get("id") for x in ds.get("accumulation") or []],
            "distribution": [x.get("id") for x in ds.get("distribution") or []],
            "counts": ds.get("counts") or {},
        }
    if sm_all.get("etf_flows"):
        entry["etf_flows"] = {
            sym: {k: f.get(k) for k in ("flow_20d_usd_b", "flow_ratio_20d_pct", "volume_ratio_20d", "direction", "as_of")}
            for sym, f in sm_all["etf_flows"].items()
        }
    hist.sort(key=lambda e: str((e or {}).get("data_asof") or ""))
    path.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    return verb


def stage_history_for_action():
    """GitHub Actions 에서는 forecast_history.json 과 derivatives_cache.json(같은 날 Worker 호출 캐시)을
    인덱스에 올려 둔다.
    워크플로의 기존 `git add data/sectors.json data/charts.json public/data/sectors.json public/data/charts.json`
    → commit → push 단계가 이 파일들도 함께 커밋하게 한다(워크플로 파일은 건드리지 않는다 —
    GitHub App 에 workflows 권한이 없어 워크플로 파일은 수정·푸시할 수 없다)."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    paths = ["data/forecast_history.json", "public/data/forecast_history.json"]
    if (ROOT / "data/derivatives_cache.json").exists():
        paths.append("data/derivatives_cache.json")
    try:
        subprocess.run(
            ["git", "add", *paths],
            cwd=str(ROOT), check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception as e:  # noqa: BLE001
        print("  ! forecast_history.json git add 건너뜀:", str(e)[:120])


def main():
    t0 = time.time()
    DATA.mkdir(parents=True, exist_ok=True)
    PUBLIC_DATA.mkdir(parents=True, exist_ok=True)

    prev_path = DATA / "sectors.json"
    prev = {}
    prev_doc = {}
    if prev_path.exists():
        try:
            prev_doc = json.loads(prev_path.read_text(encoding="utf-8"))
            prev = {s["id"]: s for s in prev_doc.get("sectors", [])}
        except Exception as e:  # noqa: BLE001
            print("  ! 기존 sectors.json 읽기 실패(무시):", e)
    # 옵션 수급(MarketData.app) 폴백용 — 키 없음/실패 시 이전 수집값 유지
    prev_options = {}
    for _sid, _s in prev.items():
        _op = (_s.get("smart_money") or {}).get("options")
        if _op:
            prev_options[_sid] = _op
    overlay = {}
    ov_path = DATA / "ai_overlay.json"
    if ov_path.exists():
        try:
            overlay = json.loads(ov_path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print("  ! ai_overlay.json 읽기 실패(무시):", e)

    all_syms = [s for sec in SECTORS for s in sec["tickers"]]
    # 주요 ETF 자금 흐름 근사치 계산용 — 섹터 바스켓에 없는 대표 ETF 도 시세·거래량을 받아 둔다
    all_syms += [s for s in KEY_ETF_FLOWS if s not in all_syms]
    mk = Market()
    mk.load(all_syms)

    print("[1.5/3] 🛡️ 크래시 레이더(market-crash-alert) 불러오는 중...")
    crash_radar = fetch_crash_radar(prev_doc.get("crash_radar"))
    # 2026-12-23 필터링 강화 — 기준일이 미국 거래일 3거래일을 초과한 stale 크래시 레이더는
    # 예언자 점수 보정(기상 감점)·3개월 기대수익률에서 자동 제외한다(데이터에는 stale:true·사유를 남김).
    crash_fresh = crash_radar if (crash_radar and not crash_radar.get("stale")) else None
    if crash_radar:
        print(f"  · 크래시 위험지수 {crash_radar['score']}/100 · {crash_radar.get('band_label')} "
              f"(신용 {crash_radar['groups'].get('credit')} · 시장 {crash_radar['groups'].get('market')}) · "
              f"VIX {crash_radar.get('vix')} · VVIX {crash_radar.get('vvix')} · HYG {crash_radar.get('hyg')} "
              f"· 기준일 {crash_radar.get('latest_observation')} (거래일 {crash_radar.get('obs_age_trading_days')}일 경과)"
              + (" · 이전값(오프라인)" if not crash_radar.get("live") else "")
              + (" · ⚠️ stale — 점수·보정에서 제외: " + str(crash_radar.get("stale_reason") or "") if crash_radar.get("stale") else ""))
    else:
        print("  · 크래시 레이더 없음 — 애널리스트 낙관 편향 보정만 적용")

    print("[1.55/3] 💧 유동성 체제 배지(표시 전용 · 점수식 미반영) 불러오는 중...")
    liquidity_regime = None
    try:
        liquidity_regime = fetch_liquidity_regime(prev_doc.get("liquidity_regime"))
    except Exception as e:  # noqa: BLE001
        print(f"  ! 유동성 체제 배지 실패(무시): {str(e)[:120]}")

    print("[1.6/3] 🔗 교차 지표(mnav · stock-radar) 불러오는 중...")
    cross_src = {"mnav": None, "stock_radar": None, "errors": []}
    try:
        cross_src = fetch_cross_sources()
        mnav_cross, radar_cross = cross_src.get("mnav"), cross_src.get("stock_radar")
        print("  · mnav: " + (mnav_cross["summary"] if mnav_cross else "없음"))
        print("  · stock-radar: " + (radar_cross["summary"] if radar_cross else "없음"))
        if cross_src.get("errors"):
            print("  · 교차 지표 경고: " + ", ".join(cross_src["errors"]))
    except Exception as e:  # noqa: BLE001
        print(f"  · 교차 지표 실패(무시): {str(e)[:120]}")
        mnav_cross, radar_cross = None, None
    mnav_cross = cross_src.get("mnav")
    radar_cross = cross_src.get("stock_radar")

    print("[1.65/3] 🧩 Pickle 미니앱 4종 신호(miniapp_signals.json) 읽는 중...")
    miniapp_cross = None
    try:
        miniapp_doc = load_miniapp_signals()
        miniapp_cross = build_miniapp_cross(miniapp_doc)
        print("  · 미니앱: " + (miniapp_cross["summary"] if miniapp_cross else "없음 — scripts/export_miniapp_bridge.py 가 아직 내보내지 않음"))
    except Exception as e:  # noqa: BLE001
        print(f"  · 미니앱 신호 실패(무시): {str(e)[:120]}")
    semi_adj, semi_sig = semiconductor_weather_adjust(miniapp_cross)

    print("[1.68/3] 🛰️📊 파생 레이더·퀀트투자 비중복 교차 신호(shadow) 수집...")
    dq_cross = {"derivatives": None, "quant_investing": None, "sector_derivatives": {}, "sector_quant": {}, "errors": []}
    try:
        dq_cross = collect_deriv_quant_cross(SECTORS, prev_doc=prev_doc)
        _d, _q = dq_cross.get("derivatives"), dq_cross.get("quant_investing")
        if _d:
            print(f"  · 파생 레이더: {_d.get('symbol_count')}개 심볼 · 기준 {_d.get('as_of_max')} · "
                  f"Worker 호출 {_d.get('worker_calls')}회(캐시 {_d.get('worker_cache_hits')}) · 스냅샷 폴백 {_d.get('snapshot_fallback')}")
        else:
            print("  · 파생 레이더: 없음")
        if _q:
            print(f"  · 퀀트투자(shadow): {_q.get('universe')}종목 · 기준 {_q.get('as_of')} · "
                  f"선행 TOP5 " + ", ".join(str(x.get('ticker')) for x in (_q.get('top5') or [])))
        else:
            print("  · 퀀트투자: 없음")
        if dq_cross.get("errors"):
            print("  · 파생·퀀트 경고: " + " ; ".join(dq_cross["errors"][:4]))
    except Exception as e:  # noqa: BLE001
        print(f"  · 파생·퀀트 교차 실패(무시): {str(e)[:140]}")

    print("[1.7/3] 💰 스마트머니(SEC Form 4 내부자 · ETF 자금흐름 · 실적/애널리스트 · ETF 옵션 PCR/IV) 수집...")
    smart_money_doc = None
    try:
        smart_money_doc = collect_smart_money(mk, SECTORS, prev_options=prev_options)
    except Exception as e:  # noqa: BLE001
        print(f"  ! 스마트머니 수집 실패(무시): {str(e)[:160]}", flush=True)
    smart_sectors = (smart_money_doc or {}).get("sectors") or {}

    print("[2/3] 섹터 지표·날씨 계산...")
    sectors_out = []
    charts_out = {}
    div_rows = {"accumulation": [], "distribution": []}
    news_filter_all: list[dict] = []
    for sec in SECTORS:
        sid = sec["id"]
        old = prev.get(sid, {})
        assets_full = []
        for sym in sec["tickers"]:
            met = mk.metrics(sym)
            if met:
                assets_full.append(met)
        primary = next((a for a in assets_full if a["symbol"] == sec["primary"]), assets_full[0] if assets_full else None)
        # 섹터 집계에는 ETF/지수/선물을 제외한 개별주 또는 구성 종목 전체를 쓴다
        agg_assets = [a for a in assets_full if a["quote_type"] in ("EQUITY", "CRYPTOCURRENCY", None)
                      and a["symbol"] != sec["primary"]] or assets_full

        chart = mk.chart(sec["primary"]) or (mk.chart(assets_full[0]["symbol"]) if assets_full else None)
        if chart:
            charts_out[sid] = chart

        old_news = old.get("news") or []
        comp = sector_aggregate(agg_assets, primary, old_news)

        # --- 과거/현재/미래 ------------------------------------------------
        pm = primary or {}
        past = dict(
            return_1y_pct=pm.get("change_1y_pct"), return_6m_pct=pm.get("change_6m_pct"),
            return_1m_pct=pm.get("change_1m_pct"),
            high_52w=pm.get("high_52w"), low_52w=pm.get("low_52w"),
            drawdown_52w_pct=pm.get("drawdown_52w_pct"),
        )
        present = dict(
            price=pm.get("price"), rsi14=pm.get("rsi14"),
            dist_ma150_pct=pm.get("dist_ma150_pct"), dist_ma300_pct=pm.get("dist_ma300_pct"),
            vs_ma150=pm.get("vs_ma150"), vs_ma300=pm.get("vs_ma300"),
            trailing_pe=pm.get("trailing_pe"),
        )
        fpe = median([a.get("forward_pe") for a in agg_assets if plausible_pe(a.get("forward_pe"))])
        tpe = median([a.get("trailing_pe") for a in agg_assets if plausible_pe(a.get("trailing_pe"))])
        future = dict(
            forward_pe=safe_round(fpe, 1), trailing_pe_avg=safe_round(tpe, 1),
            eps_growth_pct=safe_round(median([a.get("eps_growth_pct") for a in agg_assets if a.get("eps_growth_pct") is not None]), 1),
            revenue_growth_pct=safe_round(median([a.get("revenue_growth_pct") for a in agg_assets if a.get("revenue_growth_pct") is not None]), 1),
            target_upside_pct=safe_round(median([a.get("target_upside_pct") for a in agg_assets if a.get("target_upside_pct") is not None]), 1),
            recommendation=primary.get("recommendation") if primary else None,
        )

        # --- 뉴스: AI 해석 보존 + 원문 갱신 ----------------------------------
        raw_news, raw_news_stats = fetch_raw_news(sec)
        news_filter_all.append(dict(id=sid, **raw_news_stats))
        ov = (overlay.get("sectors") or {}).get(sid) or {}
        if not ov and sid in LEGACY_OVERLAY_MAP:
            # 새 GICS 산업군 id 에 아직 AI 오버레이가 없으면 가까운 기존 광역 섹터 해석을 재사용
            ov = (overlay.get("sectors") or {}).get(LEGACY_OVERLAY_MAP[sid]) or {}
        if ov:
            # data/ai_overlay.json (AI 일일 업그레이드가 편집하는 파일) 이 우선
            news = ov.get("news") or old_news
            outlook = ov.get("outlook") or old.get("outlook") or {}
            notes = ov.get("notes") or old.get("notes") or {}
            ai = ov.get("weather_ai") or (old.get("weather", {}) or {}).get("ai")
            ai_updated = ov.get("updated_at") or overlay.get("updated_at") or old.get("ai_updated_at")
        else:
            news = old_news
            outlook = old.get("outlook") or {}
            notes = old.get("notes") or {}
            ai = (old.get("weather") or {}).get("ai")
            ai_updated = old.get("ai_updated_at")

        if ai and ai.get("score") is not None:
            eff_score = ai["score"]
            source = "ai"
            bd = ai.get("breakdown") or {k: comp[k] for k in ("fundamental", "momentum", "news_sentiment")}
            summary = ai.get("summary") or ""
        else:
            eff_score = comp["score"]
            source = "calc"
            bd = {k: comp[k] for k in ("fundamental", "momentum", "news_sentiment")}
            summary = ""
        tier = weather_tier(eff_score)

        # --- 📈 ETF 옵션 수급(풋/콜 PCR · 평균 IV) — 스마트머니/날씨 해석 요약에 한 줄 반영 ---
        sm_sec = smart_sectors.get(sid) or {}
        opts = sm_sec.get("options")
        opt_note = ""
        if opts and opts.get("pcr_oi") is not None:
            _ob = []
            if opts.get("expiration"):
                _ob.append(f"{str(opts['expiration'])[5:]} 만기")
            _ob.append(f"PCR {opts['pcr_oi']:.2f}({opts.get('pcr_label') or '중립'})")
            if opts.get("avg_iv_pct") is not None:
                _ob.append(f"평균 IV {opts['avg_iv_pct']:.1f}%")
            opt_note = f"📈 옵션 수급({opts.get('symbol')}): " + " · ".join(_ob)
            if opts.get("thin"):
                opt_note += " (표본 적음)"
            if summary:
                if "옵션 수급" not in summary:
                    summary = summary.rstrip() + " " + opt_note
            else:
                summary = opt_note

        # --- 🌪️ BTC DVOL 참고 1줄 — crypto 섹터 전용 표시 보조(점수·기대수익률 미반영) ---
        # 이미 IBIT 옵션 IV를 점수에 쓰므로 DVOL은 이중계상하지 않도록 표기만 한다.
        dvol_note = ""
        if sid == "crypto" and mnav_cross:
            _dv = mnav_cross.get("dvol") or {}
            if _dv.get("close") is not None and _dv.get("pctile_1y") is not None:
                dvol_note = f"BTC DVOL {float(_dv['close']):.1f} · 1년 백분위 {round(float(_dv['pctile_1y'])):.0f}% (참고)"
                opt_note = (opt_note + " · " + dvol_note) if opt_note else dvol_note
                if summary:
                    if "DVOL" not in summary:
                        summary = summary.rstrip() + " · " + dvol_note
                else:
                    summary = dvol_note

        # --- 📰↔📈 뉴스 vs 주가 괴리 신호 — AI 해석 뉴스 심리(현재 오버레이 반영) vs 대표 ETF·종목 5일·1개월 수익률 ---
        news_score = news_sentiment_of(news)
        div = compute_divergence(news_score, pm.get("change_5d_pct"), pm.get("change_1m_pct"))
        if div and div.get("flag"):
            div_rows[div["flag"]].append(dict(id=sid, name=sec["name"], icon=sec["icon"], primary=sec["primary"], **div))

        # --- 🛡️ 크래시 레이더 + 낙관 편향 보정 ------------------------------
        base_score = eff_score
        beta = SECTOR_RISK_BETA.get(sid, 1.0)
        cal, penalty = calibrate_future(future, base_score, pm, crash_fresh, beta)
        if crash_radar and crash_radar.get("stale"):
            cal["crash_excluded_stale"] = True
            cal["crash_stale_reason"] = crash_radar.get("stale_reason")
        future["calibrated"] = cal
        crash_adjust = round(-penalty, 2) if crash_fresh else 0.0
        # 🧩 반도체·장비 섹터에는 미니앱 `🔌 반도체 가격 추적` 현물가 추세 보정(상승 +3p · 하락 -3p · 횡보 0)
        miniapp_adjust = semi_adj if sid == "semiconductors" else 0.0
        eff_score = round(clamp(base_score + crash_adjust + miniapp_adjust, 0, 100), 1)
        tier = weather_tier(eff_score)

        # 🔗 교차 지표 — crypto 섹터에는 mnav(MVRV Z·주봉선·mNAV), macro 섹터에는 stock-radar(보유 28종목+관심 1 이평선) + 미니앱 4종 신호,
        #   semiconductors 섹터에는 미니앱 `🔌 반도체 가격 추적`(DRAM·NAND 현물가 추세)
        cross_block = None
        if sid == "crypto" and mnav_cross:
            cross_block = dict(mnav_cross)
        elif sid == "macro" and radar_cross:
            cross_block = dict(radar_cross)
            if miniapp_cross:
                cross_block["miniapp"] = {k: miniapp_cross.get(k) for k in
                                          ("market_briefing", "moving_average_radar", "news_surge", "semiconductor")}
        elif sid == "semiconductors" and miniapp_cross:
            cross_block = dict(miniapp_cross.get("semiconductor") or {})
            cross_block["source"] = "pickle-miniapps"
            cross_block["url"] = miniapp_cross.get("url")
            cross_block["updated_at_kst"] = miniapp_cross.get("updated_at_kst")
            cross_block["fetched_at"] = miniapp_cross.get("fetched_at")
            cross_block["weather_adjust"] = miniapp_adjust

        sector_doc = dict(
            id=sid, name=sec["name"], icon=sec["icon"], desc=sec["desc"],
            primary=sec["primary"], tickers=sec["tickers"],
            weather=dict(
                score=eff_score, base_score=safe_round(base_score, 1),
                crash_adjust=crash_adjust,
                miniapp_adjust=miniapp_adjust if sid == "semiconductors" else 0.0,
                miniapp_signal=(semi_sig if sid == "semiconductors" else None),
                options_tone=(opts or {}).get("tone"),
                options_note=opt_note or None,
                source=source, tier=tier["tier"], emoji=tier["emoji"],
                label=tier["emoji"] + " " + tier["label"],
                summary=summary,
                breakdown=bd,
                computed=comp,
                ai=ai,
            ),
            past=past, present=present, future=future,
            notes=notes,
            assets=[p for p in assets_full],
            news=news,
            raw_news=raw_news,
            raw_news_meta=raw_news_stats,
            outlook=outlook,
            ai_updated_at=ai_updated,
            smart_money=sm_sec or None,
            divergence=div,
        )
        if cross_block is not None:
            sector_doc["cross"] = cross_block
            sector_doc["cross_summary"] = cross_block.get("summary")
        # 🛰️ 파생 레이더 직교 신호(옵션 벽·GEX·공매도 5단계) · 📊 퀀트투자 참고 — 모두 shadow(점수 미반영)
        dv_sec = (dq_cross.get("sector_derivatives") or {}).get(sid)
        if dv_sec:
            sector_doc["derivatives"] = dv_sec
        q_sec = (dq_cross.get("sector_quant") or {}).get(sid)
        if q_sec:
            sector_doc["quant"] = q_sec
        sectors_out.append(sector_doc)
        print(f"  · {sec['icon']} {sec['name']:<10} 온도 {eff_score:>5} (기본 {base_score} · 크래시 {crash_adjust:+.1f}p"
              + (f" · 미니앱 {miniapp_adjust:+.1f}p" if sid == "semiconductors" else "") + f") ({source}) | "
              f"3개월 기대 {cal['expected_3m_pct']:+.2f}% {cal['direction']} | 뉴스 원문 {len(raw_news)} (수집 {raw_news_stats['collected']}→필터 후 {raw_news_stats['kept']}) · 해석 {len(news)} | {sec['primary']} {pm.get('price')}"
              + (f" | 괴리: {div['label']}({div['strength']})" if div and div.get("flag") else ""))

    now = dt.datetime.now(KST)
    news_filter_summary = {
        "sectors": len(news_filter_all),
        "collected": sum(x["collected"] for x in news_filter_all),
        "kept": sum(x["kept"] for x in news_filter_all),
        "filtered_out": sum(x["filtered_out"] for x in news_filter_all),
        "filtered_old": sum(x["filtered_old"] for x in news_filter_all),
        "filtered_low_trust": sum(x["filtered_low_trust"] for x in news_filter_all),
        "filtered_clickbait": sum(x["filtered_clickbait"] for x in news_filter_all),
        "filtered_duplicate": sum(x["filtered_duplicate"] for x in news_filter_all),
        "over_limit": sum(x["over_limit"] for x in news_filter_all),
        "fallback_sectors": [x["id"] for x in news_filter_all if x.get("fallback_used")],
        "rules": next((x.get("rules") for x in news_filter_all if x.get("rules")), None),
    }
    doc = dict(
        meta=dict(
            app="🔮 예언자", version="1.0",
            updated_at=now.isoformat(timespec="seconds"),
            updated_at_kst=now.strftime("%Y-%m-%d %H:%M KST"),
            data_asof=next((a.get("date") for a in sectors_out if a["id"] == "macro" for a in a["assets"] if a["symbol"] == "SPY"), None),
            sources=["Yahoo Finance (yfinance) — 시세·기술지표·밸류에이션·애널리스트 전망",
                     "Google News RSS — 세계 뉴스 헤드라인(72시간·저신뢰/홍보·중복 제거 필터, 신뢰 매체 가중)",
                     "market-crash-alert — 미국 증시 폭락 조기경보 위험지수(0~100)·VIX·VVIX·HYG·금리차",
                     "mnav — BTC MVRV Z-Score·주봉선(150/300/480/500/524주)·MSTR mNAV (crypto 섹터 cross)",
                     "Deribit DVOL — BTC 옵션 내재변동성 지수(mnav ma.json 경유 · crypto 섹터 표기 참고 1줄, 점수 미반영)",
                     "stock-radar — 보유 28종목+관심 1(총 29종목) 150일/300일/150주/300주선 위치·지지 테스트 비율 (macro 섹터 cross)",
                     "Pickle 미니앱 4종 — 🔌 반도체 현물가 추세(semiconductors 온도 보정·cross) · 📡 이평선 레이더 · 🗂️ 종목 뉴스 급증 · 📈 증시 브리핑 심리 (macro cross · miniapp_signals.json)",
                     "SEC EDGAR Form 4 — 최근 30일 임원 내부자 시장 매수(P)/매도(S) 건수",
                     "Yahoo Finance — ETF·대표종목 거래대금·가격방향 기반 20일 자금 흐름 근사치(Chaikin Money Flow)",
                     "yfinance — 최근 분기 EPS 서프라이즈(earnings_history), 애널리스트 목표가·등급 변경(upgrades_downgrades/analyst_price_targets)",
                     "MarketData.app — 29개 산업군 대표 ETF(중복 공유 26개) 옵션 체인: 만기목록→0DTE 제외 20~45일 대표 월물 1개 만기 → 풋/콜 미결제약정 비율(PCR)·거래량 비율·평균 내재변동성(IV, 현물 ±5% OI 가중)",
                     "derivatives-radar — 직교 신호(shadow·점수 미반영): 옵션 벽(콜/풋 벽) 거리·추정 GEX(감마 노출)·공매도 5단계 신호등 (Worker API 하루 1회 캐시 + 공개 스냅샷 폴백. MarketData.app PCR·IV와 겹치는 값 제외)",
                     "quant-investing — 참고 신호(shadow·점수 미반영): GICS 대분류 평균·상위 종목·「한박자 선행」 TOP 5/10·순위 변동 (예언자와 겹치는 기술 지표 점수 가산 없음)"],
            disclaimer="시세는 무료 Yahoo Finance 기준으로 15~20분 지연될 수 있습니다. 미래 전망·뉴스 해석은 참고용이며 투자 권유가 아닙니다.",
            calibration=dict(
                note="3개월(60거래일) 미래 곡선은 월가 목표가 여력의 낙관 편향을 포화 상한(±14%/년)·신뢰도 보정으로 줄이고, "
                     "섹터 기상 톤·6개월 추세·150일선 역풍·크래시 레이더 거시 리스크 드래그를 반영합니다. "
                     "크래시 위험지수가 높아질수록 전 섹터의 3개월 기대와 기상 온도가 비례해 낮아집니다.",
                params=CRASH_CALIB,
                risk_beta=SECTOR_RISK_BETA,
            ),
            sector_count=len(sectors_out),
            news_filter=news_filter_summary,
        ),
        crash_radar=crash_radar,
        liquidity_regime=liquidity_regime,
        cross_indicators=dict(
            updated_at=now.isoformat(timespec="seconds"),
            mnav=mnav_cross, stock_radar=radar_cross, miniapp=miniapp_cross,
            derivatives=dq_cross.get("derivatives"),
            quant_investing=dq_cross.get("quant_investing"),
            errors=list(cross_src.get("errors") or []) + list(dq_cross.get("errors") or []),
            note="다른 앱 공개 JSON 교차 지표 — crypto 섹터(cross)에 mnav(+BTC DVOL 표기 참고), macro 섹터(cross)에 stock-radar+미니앱 4종, semiconductors 섹터(cross·온도 보정)에 🔌 반도체 가격 추적 미니앱. "
                 "파생 레이더(옵션 벽·GEX·공매도 5단계)와 퀀트투자(섹터 순위·선행 TOP)는 섹터별 derivatives·quant 블록과 여기 저장되는 shadow 신호로, "
                 "예언자 점수·기대수익률에는 반영하지 않습니다. forecast_history.json 일일 스냅샷에도 함께 기록됩니다.",
        ),
        shadow_signals=dict(
            note="기록·검증 전용(shadow) — 예언자 weather.score·breakdown·future.calibrated(3·12개월 기대)는 이 신호들로 바뀌지 않습니다. "
                 "forecast_history.json 스냅샷에 누적해 향후 승률·상관으로 검증합니다.",
            derivatives=dict(
                source="derivatives-radar", applied_to_score=False,
                orthogonal_signals=["option_wall_distance", "gex", "short_interest_5level"],
                excluded_overlap=["pcr", "iv", "max_pain", "scenario_probability"],
                rule=SHADOW_TILT_RULE,
                as_of_max=(dq_cross.get("derivatives") or {}).get("as_of_max"),
                worker_calls=(dq_cross.get("derivatives") or {}).get("worker_calls"),
            ),
            quant_investing=dict(
                source="quant-investing", applied_to_score=False,
                rule=QUANT_NOTE,
                generated_at=(dq_cross.get("quant_investing") or {}).get("generated_at"),
                top5=[x.get("ticker") for x in ((dq_cross.get("quant_investing") or {}).get("top5") or [])],
                top5_new=(dq_cross.get("quant_investing") or {}).get("top5_new") or [],
                top5_out=(dq_cross.get("quant_investing") or {}).get("top5_out") or [],
                leader_changed=(dq_cross.get("quant_investing") or {}).get("leader_changed"),
            ),
        ),
        smart_money=dict(
            updated_at=(smart_money_doc or {}).get("updated_at"),
            window_days=(smart_money_doc or {}).get("window_days"),
            etf_flows=(smart_money_doc or {}).get("etf_flows") or {},
            options=(smart_money_doc or {}).get("options") or {},
            insider_filter=(smart_money_doc or {}).get("insider_filter") or {},
            errors=(smart_money_doc or {}).get("errors") or [],
            note="스마트머니 — SEC EDGAR Form 4(재량 시장 매수 P·매도 S, 최근 30일 — Rule 10b5-1 자동계획·$25k 미만 제외) · "
                 "섹터 대표 ETF·종목 20일 누적 달러 자금 흐름(고가·저가·종가·거래량 기반 Chaikin Money Flow) · "
                 "yfinance 실적 서프라이즈·애널리스트 목표가/등급 변경 · "
                 "MarketData.app 옵션 체인(섹터 대표 ETF 만기목록→대표 월물 20~45일 1개, 풋/콜 PCR·평균 IV, 총 OI 2,000 미만 thin·중립). "
                 "29개 산업군 각각의 smart_money 필드와 forecast_history.json 스냅샷에 저장됩니다.",
        ),
        divergence_summary=dict(
            updated_at=now.isoformat(timespec="seconds"),
            rule=DIVERGENCE_RULE,
            accumulation=div_rows["accumulation"],
            distribution=div_rows["distribution"],
            counts={k: len(v) for k, v in div_rows.items()},
            note="뉴스 vs 주가 괴리 신호 — 바닥 매집 의심(악재 속 주가 버팀) / 고점 물량 소화 주의(호재 속 주가 둔화). "
                 "각 섹터의 divergence 필드와 forecast_history.json 스냅샷에도 기록됩니다.",
        ),
        sectors=sectors_out,
    )
    prev_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    # 🗂️ 일일 기준점 스냅샷 (data_asof 별 1건, 기존 항목은 보존하며 교차 지표를 병합)
    try:
        hist_written = update_forecast_history(doc, now)
        print(f"  · forecast_history.json {hist_written} (기준일 {doc['meta'].get('data_asof')})")
    except Exception as e:  # noqa: BLE001
        print(f"  ! forecast_history.json 갱신 실패(무시): {e}")
    (DATA / "charts.json").write_text(json.dumps(dict(updated_at=now.isoformat(timespec="seconds"), charts=charts_out),
                                                  ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    # Pages 정적 배포용 사본
    (PUBLIC_DATA / "sectors.json").write_text(prev_path.read_text(encoding="utf-8"), encoding="utf-8")
    (PUBLIC_DATA / "charts.json").write_text((DATA / "charts.json").read_text(encoding="utf-8"), encoding="utf-8")
    (PUBLIC_DATA / "forecast_history.json").write_text((DATA / "forecast_history.json").read_text(encoding="utf-8"), encoding="utf-8")
    stage_history_for_action()
    print(f"[3/3] 저장 완료: data/sectors.json ({prev_path.stat().st_size/1024:.0f} KB), "
          f"data/charts.json ({(DATA/'charts.json').stat().st_size/1024:.0f} KB), "
          f"data/forecast_history.json ({(DATA/'forecast_history.json').stat().st_size/1024:.1f} KB) — {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
