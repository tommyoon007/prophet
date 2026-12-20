#!/usr/bin/env python3
"""🔮 예언자 (Prophet) — 데이터 갱신 스크립트 (시간당·하루 2회 GitHub Actions에서 실행)

하는 일
  1) 15개 글로벌 섹터의 시세·기술지표·밸류에이션·애널리스트 전망을 Yahoo Finance(yfinance)에서 새로 계산
  2) 섹터별 세계 뉴스 헤드라인을 Google News RSS에서 새로 수집 (raw_news)
  3) AI(피클)가 작성한 해석 필드(weather.ai, news, outlook)는 기존 data/sectors.json 에서 그대로 보존
  4) data/sectors.json 과 data/charts.json(차트 시계열)을 갱신하고 public/data/ 로 복사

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
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

import yfinance as yf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crash_radar import CALIB as CRASH_CALIB, SECTOR_RISK_BETA, calibrate_future, fetch_crash_radar  # noqa: E402
from cross_sources import fetch_cross_sources  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PUBLIC_DATA = ROOT / "public" / "data"
KST = dt.timezone(dt.timedelta(hours=9))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# ---------------------------------------------------------------------------
# 15개 글로벌 섹터 (GICS 11개 + 거시 + 반도체·AI + 크립토 + 한국)
# ---------------------------------------------------------------------------
SECTORS = [
    dict(id="macro", name="거시·글로벌", icon="🌍",
         desc="S&P500·금리·유가·변동성·달러 — 전 시장의 날씨를 정하는 상공 기류",
         primary="SPY", tickers=["SPY", "^TNX", "CL=F", "^VIX", "DX-Y.NYB"],
         queries=[("en", "Federal Reserve stocks inflation yields when:2d"),
                  ("ko", "미국 증시 연준 금리 when:2d")]),
    dict(id="semi-ai", name="반도체·AI", icon="🧠",
         desc="AI 가속기·HBM·파운드리 — 사이클의 진폭이 가장 큰 뇌우 지대",
         primary="SMH", tickers=["SMH", "NVDA", "AVGO", "TSM"],
         queries=[("en", "semiconductor AI chips Nvidia when:2d"),
                  ("ko", "반도체 HBM 삼성전자 SK하이닉스 when:2d"),
                  ("en", "Micron HBM memory when:3d")]),
    dict(id="tech", name="IT·소프트웨어", icon="💻",
         desc="빅테크 플랫폼·클라우드·소프트웨어",
         primary="XLK", tickers=["XLK", "MSFT", "AAPL", "PLTR"],
         queries=[("en", "Apple Microsoft Palantir tech stocks when:2d"),
                  ("ko", "애플 마이크로소프트 빅테크 when:2d"),
                  ("en", "Microsoft stock when:3d"),
                  ("en", "Palantir stock when:3d")]),
    dict(id="comm", name="미디어·통신", icon="📡",
         desc="메타·알파벳·월트디즈니 — 광고와 스트리밍의 하늘",
         primary="XLC", tickers=["XLC", "META", "GOOGL", "DIS"],
         queries=[("en", "Meta stock when:3d"),
                  ("en", "Alphabet Google stock when:3d"),
                  ("en", "Disney stock when:3d"),
                  ("en", "media stocks streaming when:3d"),
                  ("ko", "메타 알파벳 디즈니 when:2d")]),
    dict(id="cons-disc", name="경기소비재", icon="🛍️",
         desc="아마존·테슬라·임의소비재 — 소비심리에 민감한 자외선 지수",
         primary="XLY", tickers=["XLY", "AMZN", "TSLA"],
         queries=[("en", "Tesla stock when:3d"),
                  ("en", "Amazon stock when:3d"),
                  ("en", "US retail sales consumer spending when:3d"),
                  ("ko", "테슬라 아마존 when:2d")]),
    dict(id="cons-stap", name="필수소비재", icon="🛒",
         desc="월마트·코스트코·P&G — 경기와 무관하게 밥상에 오르는 방어주",
         primary="XLP", tickers=["XLP", "WMT", "COST", "PG"],
         queries=[("en", "Walmart stock when:3d"),
                  ("en", "Costco earnings when:3d"),
                  ("en", "Procter Gamble stock when:3d"),
                  ("en", "consumer staples stock when:3d")]),
    dict(id="finance", name="금융·은행", icon="🏦",
         desc="JPMorgan·버크셔 — 금리와 신용 사이클의 바로미터",
         primary="XLF", tickers=["XLF", "JPM", "BRK-B"],
         queries=[("en", "JPMorgan bank stocks yields when:3d"),
                  ("en", "Berkshire Hathaway when:3d"),
                  ("ko", "미국 은행주 금리 when:2d")]),
    dict(id="healthcare", name="헬스케어·바이오", icon="🧬",
         desc="릴리·유나이티드헬스 — FDA와 임상 데이터의 변덕스러운 날씨",
         primary="XLV", tickers=["XLV", "LLY", "UNH"],
         queries=[("en", "healthcare biotech pharma FDA stocks when:2d"),
                  ("en", "Eli Lilly UnitedHealth stock when:3d"),
                  ("ko", "헬스케어 바이오 제약 when:2d")]),
    dict(id="industrial", name="산업재·방산", icon="🏗️",
         desc="캐터필러·GE·방산 — 제조업 경기와 지정학의 풍향계",
         primary="XLI", tickers=["XLI", "ITA", "CAT", "GE"],
         queries=[("en", "Caterpillar stock when:3d"),
                  ("en", "GE Aerospace when:3d"),
                  ("en", "defense stocks when:3d"),
                  ("ko", "방산 산업재 when:2d")]),
    dict(id="energy", name="에너지·원유", icon="🛢️",
         desc="엑슨모빌·옥시덴탈·원유 — 유가와 OPEC의 기압골",
         primary="XLE", tickers=["XLE", "XOM", "OXY", "CL=F"],
         queries=[("en", "oil prices when:3d"),
                  ("en", "OPEC crude oil when:3d"),
                  ("en", "Exxon Chevron stock when:3d"),
                  ("ko", "국제유가 when:2d")]),
    dict(id="materials", name="소재·핵심광물", icon="⛏️",
         desc="구리·희토류·화학 — 실물 경기와 자원안보의 지층",
         primary="XLB", tickers=["XLB", "REMX", "MP", "FCX"],
         queries=[("en", "copper prices when:3d"),
                  ("en", "rare earth when:3d"),
                  ("en", "MP Materials when:3d"),
                  ("ko", "희토류 구리 when:2d")]),
    dict(id="utilities", name="유틸리티·전력", icon="⚡",
         desc="전력·원전·재생에너지 — AI 데이터센터 전력수요의 번개",
         primary="XLU", tickers=["XLU", "CEG", "VST", "NEE"],
         queries=[("en", "utilities stocks when:3d"),
                  ("en", "nuclear power stocks when:3d"),
                  ("en", "Constellation Vistra power when:3d"),
                  ("ko", "전력 원전 유틸리티 when:2d")]),
    dict(id="realestate", name="부동산·리츠", icon="🏢",
         desc="리츠·모기지 — 장기금리에 가장 민감한 습도계",
         primary="XLRE", tickers=["XLRE", "VNQ", "MORT"],
         queries=[("en", "REIT stocks when:3d"),
                  ("en", "mortgage rates when:3d"),
                  ("en", "real estate stocks when:3d"),
                  ("ko", "미국 리츠 모기지 금리 when:2d")]),
    dict(id="crypto", name="비트코인·크립토", icon="🪙",
         desc="BTC·마이크로스트래티지·코인베이스 — 난기류가 일상인 성층권",
         primary="BTC-USD", tickers=["IBIT", "BTC-USD", "MSTR", "COIN"],
         queries=[("en", "bitcoin crypto Strategy MicroStrategy when:2d"),
                  ("ko", "비트코인 크립토 when:2d")]),
    dict(id="korea", name="한국 증시", icon="🇰🇷",
         desc="코스피·코스닥·삼성전자·SK하이닉스 — 반도체 수출과 외국인 수급",
         primary="^KS11", tickers=["^KS11", "^KQ11", "005930.KS", "000660.KS"],
         queries=[("ko", "코스피 코스닥 외국인 when:2d"),
                  ("en", "KOSPI Korean stocks won when:2d")]),
]

# 섹터별 '과거·현재·미래' 해석 문구(숫자는 스크립트가 채운다). AI가 갱신할 수 있다.
NOTES = {
    "macro": dict(
        past="금리·유가·달러가 1년 수익률의 방향을 갈랐는지 확인",
        present="10년물 금리와 VIX가 위험선호의 온도를 결정",
        future="연준 금리 경로·CPI·달러 방향이 1~3개월의 핵심 변수"),
}

NEWS_LIMIT = 36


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


def fetch_raw_news(sector):
    items, seen = [], set()
    for lang, q in sector["queries"]:
        try:
            batch = rss_fetch(q, lang)
        except Exception as e:  # noqa: BLE001
            print(f"  ! RSS 실패 {sector['id']} [{q}]: {e}", file=sys.stderr)
            continue
        for it in batch:
            key = re.sub(r"[^a-z0-9가-힣]", "", it["title"].lower())[:80]
            if key in seen:
                continue
            seen.add(key)
            items.append(it)
        time.sleep(0.3)
    items.sort(key=lambda x: x["_ts"], reverse=True)
    out = []
    for it in items[:NEWS_LIMIT]:
        out.append({k: it[k] for k in ("title", "link", "source", "published", "published_utc", "lang")})
    return out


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
            closes, dates = [], []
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
            except Exception:  # noqa: BLE001
                closes, dates = [], []
            if len(closes) < 30:
                try:
                    h = yf.Ticker(sym).history(period="2y", interval="1d", auto_adjust=True)
                    if len(h):
                        closes = [float(x) for x in h["Close"].dropna().values]
                        dates = [d.strftime("%Y-%m-%d") for d in h.index]
                except Exception as e:  # noqa: BLE001
                    print(f"  ! {sym} 히스토리 실패: {e}")
            if closes:
                self.hist[sym] = dict(dates=dates, closes=closes)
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
    weights = {
        "실질 호재": 2.0, "미묘한 호재": 1.2, "표면 악재 → 선반영/중립": 0.6,
        "중립": 0.0, "표면 호재 → 단기 과열 주의": -0.4,
        "미묘한 악재": -1.2, "실질 악재": -2.0,
    }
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


def update_forecast_history(doc: dict, now: dt.datetime) -> str:
    """data/forecast_history.json — data_asof 별 일일 기준점 스냅샷 1건을 기록·병합한다.
    기존 스냅샷의 필드(recorded_at·base/bull/bear 등)는 보존하고, 교차 지표(cross)와
    보정 기대수익률(expected_3m_pct 등)을 채워 넣는다."""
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
    cx = doc.get("cross_indicators") or {}
    cross = {
        "mnav": _compact_mnav(cx.get("mnav")),
        "stock_radar": _compact_radar(cx.get("stock_radar")),
        "crash_score": crash.get("score"),
    }
    entry = next((e for e in hist if isinstance(e, dict) and e.get("data_asof") == asof), None)
    verb = "병합"
    if entry is None:
        entry = {"recorded_at": now.isoformat(timespec="seconds"), "data_asof": asof,
                 "crash_risk": crash.get("score"), "sectors": {}}
        hist.append(entry)
        verb = "신규"
    if entry.get("crash_risk") is None:
        entry["crash_risk"] = crash.get("score")
    entry["cross"] = cross
    secs = entry.setdefault("sectors", {})
    for s in doc.get("sectors") or []:
        sid = s.get("id")
        cal = (s.get("future") or {}).get("calibrated") or {}
        cur = secs.get(sid) or {}
        cur.setdefault("price", (s.get("present") or {}).get("price"))
        cur["weather_score"] = (s.get("weather") or {}).get("score")
        cur["expected_3m_pct"] = cal.get("expected_3m_pct")
        cur["expected_12m_pct"] = cal.get("expected_12m_pct")
        cur["direction"] = cal.get("direction")
        secs[sid] = cur
    hist.sort(key=lambda e: str((e or {}).get("data_asof") or ""))
    path.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    return verb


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
    overlay = {}
    ov_path = DATA / "ai_overlay.json"
    if ov_path.exists():
        try:
            overlay = json.loads(ov_path.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print("  ! ai_overlay.json 읽기 실패(무시):", e)

    all_syms = [s for sec in SECTORS for s in sec["tickers"]]
    mk = Market()
    mk.load(all_syms)

    print("[1.5/3] 🛡️ 크래시 레이더(market-crash-alert) 불러오는 중...")
    crash_radar = fetch_crash_radar(prev_doc.get("crash_radar"))
    if crash_radar:
        print(f"  · 크래시 위험지수 {crash_radar['score']}/100 · {crash_radar.get('band_label')} "
              f"(신용 {crash_radar['groups'].get('credit')} · 시장 {crash_radar['groups'].get('market')}) · "
              f"VIX {crash_radar.get('vix')} · VVIX {crash_radar.get('vvix')} · HYG {crash_radar.get('hyg')} "
              f"· 기준일 {crash_radar.get('latest_observation')}" + (" · 이전값(오프라인)" if not crash_radar.get("live") else ""))
    else:
        print("  · 크래시 레이더 없음 — 애널리스트 낙관 편향 보정만 적용")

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

    print("[2/3] 섹터 지표·날씨 계산...")
    sectors_out = []
    charts_out = {}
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

        # --- 뉴스: AI 해석 보존 + 원문 갱신 --------------------------------
        raw_news = fetch_raw_news(sec)
        ov = (overlay.get("sectors") or {}).get(sid) or {}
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

        # --- 🛡️ 크래시 레이더 + 낙관 편향 보정 ------------------------------
        base_score = eff_score
        beta = SECTOR_RISK_BETA.get(sid, 1.0)
        cal, penalty = calibrate_future(future, base_score, pm, crash_radar, beta)
        future["calibrated"] = cal
        crash_adjust = round(-penalty, 2) if crash_radar else 0.0
        eff_score = round(clamp(base_score + crash_adjust, 0, 100), 1)
        tier = weather_tier(eff_score)

        # 🔗 교차 지표 — crypto 섹터에는 mnav(MVRV Z·주봉선·mNAV), macro 섹터에는 stock-radar(보유 29종목 이평선)
        cross_block = None
        if sid == "crypto" and mnav_cross:
            cross_block = dict(mnav_cross)
        elif sid == "macro" and radar_cross:
            cross_block = dict(radar_cross)

        sector_doc = dict(
            id=sid, name=sec["name"], icon=sec["icon"], desc=sec["desc"],
            primary=sec["primary"], tickers=sec["tickers"],
            weather=dict(
                score=eff_score, base_score=safe_round(base_score, 1),
                crash_adjust=crash_adjust,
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
            outlook=outlook,
            ai_updated_at=ai_updated,
        )
        if cross_block is not None:
            sector_doc["cross"] = cross_block
            sector_doc["cross_summary"] = cross_block.get("summary")
        sectors_out.append(sector_doc)
        print(f"  · {sec['icon']} {sec['name']:<10} 온도 {eff_score:>5} (기본 {base_score} · 크래시 {crash_adjust:+.1f}p) ({source}) | "
              f"3개월 기대 {cal['expected_3m_pct']:+.2f}% {cal['direction']} | 뉴스 원문 {len(raw_news)} · 해석 {len(news)} | {sec['primary']} {pm.get('price')}")

    now = dt.datetime.now(KST)
    doc = dict(
        meta=dict(
            app="🔮 예언자", version="1.0",
            updated_at=now.isoformat(timespec="seconds"),
            updated_at_kst=now.strftime("%Y-%m-%d %H:%M KST"),
            data_asof=next((a.get("date") for a in sectors_out if a["id"] == "macro" for a in a["assets"] if a["symbol"] == "SPY"), None),
            sources=["Yahoo Finance (yfinance) — 시세·기술지표·밸류에이션·애널리스트 전망",
                     "Google News RSS — 세계 뉴스 헤드라인",
                     "market-crash-alert — 미국 증시 폭락 조기경보 위험지수(0~100)·VIX·VVIX·HYG·금리차",
                     "mnav — BTC MVRV Z-Score·주봉선(150/300/480/500/524주)·MSTR mNAV (crypto 섹터 cross)",
                     "stock-radar — 보유 29종목 150일/300일/150주/300주선 위치·지지 테스트 비율 (macro 섹터 cross)"],
            disclaimer="시세는 무료 Yahoo Finance 기준으로 15~20분 지연될 수 있습니다. 미래 전망·뉴스 해석은 참고용이며 투자 권유가 아닙니다.",
            calibration=dict(
                note="3개월(60거래일) 미래 곡선은 월가 목표가 여력의 낙관 편향을 포화 상한(±14%/년)·신뢰도 보정으로 줄이고, "
                     "섹터 기상 톤·6개월 추세·150일선 역풍·크래시 레이더 거시 리스크 드래그를 반영합니다. "
                     "크래시 위험지수가 높아질수록 전 섹터의 3개월 기대와 기상 온도가 비례해 낮아집니다.",
                params=CRASH_CALIB,
                risk_beta=SECTOR_RISK_BETA,
            ),
            sector_count=len(sectors_out),
        ),
        crash_radar=crash_radar,
        cross_indicators=dict(
            updated_at=now.isoformat(timespec="seconds"),
            mnav=mnav_cross, stock_radar=radar_cross,
            errors=cross_src.get("errors") or [],
            note="다른 앱 공개 JSON 교차 지표 — crypto 섹터(cross)에 mnav, macro 섹터(cross)에 stock-radar. forecast_history.json 일일 스냅샷에도 함께 기록됩니다.",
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
    print(f"[3/3] 저장 완료: data/sectors.json ({prev_path.stat().st_size/1024:.0f} KB), "
          f"data/charts.json ({(DATA/'charts.json').stat().st_size/1024:.0f} KB), "
          f"data/forecast_history.json ({(DATA/'forecast_history.json').stat().st_size/1024:.1f} KB) — {time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
