#!/usr/bin/env python3
"""🛰️📊 예언자 × 파생 레이더(derivatives-radar) · 퀀트투자(quant-investing) — 비중복 교차 신호 (shadow)

원칙 (2026-12-23, 사용자 "정확도 올리는 게 중요하니 안 겹치게 조절 잘 해라 / 확률에 노이즈 안 끼게")
  · 예언자의 기존 점수(weather.score·breakdown)와 3개월/12개월 기대수익률(future.calibrated)은
    이 모듈 때문에 바뀌지 않는다. 모든 신규 신호는 shadow(기록·표시·향후 검증 전용)다.
  · 파생 레이더에서 가져오는 것은 기존 MarketData.app 옵션 수급(PCR·IV)과 겹치지 않는
    직교(orthogonal) 신호뿐이다:
        - 옵션 벽(콜 벽·풋 벽)과 현재가 거리(%)
        - 추정 GEX(감마 노출: netM·ratio·regime·flip·flipDistPct)
        - 공매도 5단계 신호등(유동주식 대비 %·숏커버 일수 → 1~5단계, derivatives-radar 화면과 같은 기준)
    PCR·IV·Max Pain·예측 확률은 가져오지 않는다(예언자 스마트머니의 MarketData.app PCR·IV와 중복).
  · 퀀트투자는 이평선·RSI·MACD 등 기술 지표가 예언자와 겹치므로 점수에 넣지 않는다.
    퀀트 앱의 GICS 대분류별 평균 점수·상위 종목·「한박자 선행」 TOP 5/10 과 그 순위 변동만
    참고(shadow)로 기록한다.

데이터 소스 (호출 예산)
  · derivatives-radar Worker API `/api/us?symbol=SYM` · `/api/kr?symbol=SYM` (실시간 계산 결과)
      → 섹터 대표 ETF 22개 + 보유 28종목+관심 1(총 29종목) + 섹터 대표 종목 3개(TSLA·MCD·COIN) + 한국 3개(005930·000660·KOSDAQ)
      → 하루 최대 57개 · `data/derivatives_cache.json` 의 같은 KST 날짜 캐시로 하루 1회만 호출한다
        (07:30·13:00·18:30 실행이 같은 날 캐시를 공유 → 실제 Worker 호출은 하루 1회).
  · derivatives-radar 공개 스냅샷 `https://derivatives-radar.pages.dev/data/predictions.json`
      → Worker 호출 실패 종목의 폴백(같은 형식으로 정규화, as_of 를 그대로 표시). 비공개 GitHub 레포의
        public 사본이라 배포가 늦을 수 있어 1순위로 쓰지 않는다.
  · quant-investing 공개 JSON `https://tommyoon007.github.io/quant-investing/data/quant_data.json`
      → 실패 시 raw.githubusercontent.com → 로컬 형제 레포(data/quant_data.json) 순으로 폴백.
  · stock-radar `radar.json` → 보유 28종목+관심 1(총 29종목) 목록(보유종목 공매도 잔고 조회 대상).

실패·지연 시 안전 폴백
  · 어떤 소스가 실패해도 예외를 던지지 않는다. 해당 블록은 None/생략되고 예언자 본체 수집은 계속된다.
  · 각 심볼 레코드에 기준일(as_of)·데이터 시각(data_at)·출처(source)를 남긴다.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import math
import time
import urllib.parse
import urllib.request
from pathlib import Path

from options_flow import SECTOR_OPTION_TICKERS
from freshness import MAX_TRADING_DAYS, staleness

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
KST = dt.timezone(dt.timedelta(hours=9))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

DR_SNAPSHOT_URL = "https://derivatives-radar.pages.dev/data/predictions.json"
DR_WORKER_URL = "https://derivatives-radar-api.tommyoon007.workers.dev/api/us?symbol={sym}"
DR_WORKER_KR_URL = "https://derivatives-radar-api.tommyoon007.workers.dev/api/kr?symbol={sym}"
DR_APP_URL = "https://derivatives-radar.pages.dev/"
QUANT_URL = "https://tommyoon007.github.io/quant-investing/data/quant_data.json"
QUANT_RAW_URL = "https://raw.githubusercontent.com/tommyoon007/quant-investing/main/data/quant_data.json"
STOCK_RADAR_URL = "https://tommyoon007.github.io/stock-radar/data/radar.json"

CACHE_FILE = DATA / "derivatives_cache.json"
WORKER_MAX_CALLS = 64       # 하루 1회(같은 KST 날짜 캐시) 상한 — ETF 22 + 보유 28+관심 1(29) + 대표 3 + 한국 3 = 57
SHORT_TTL_DAYS = 10         # FINRA 공매도 잔고는 월 2회 공시 → 10일 캐시(같은 응답에서 재사용)
FRESH_MAX_TRADING_DAYS = MAX_TRADING_DAYS  # 기준일이 미국 거래일 3거래일을 넘으면 stale — shadow 가상 보정(tilt_pp) 계산·표시에서 제외
NEAR_WALL_PCT = 1.0         # 콜 벽 아래 1% 이내 = 저항 근접 / 풋 벽 위 1% 이내 = 지지 근접
TILT_CAP = 1.0              # shadow 가상 보정 상한 ±1.0p (실제 점수에는 미적용)

# derivatives-radar 화면(public/index.html shortGrade)과 같은 5단계 기준
SHORT_LEVELS = [
    {"level": 1, "emoji": "🟢", "label": "낮음", "color": "#3ddc97"},
    {"level": 2, "emoji": "🟡", "label": "보통", "color": "#f2c94c"},
    {"level": 3, "emoji": "🟠", "label": "주의", "color": "#f2994a"},
    {"level": 4, "emoji": "🔴", "label": "높음", "color": "#ff6b6b"},
    {"level": 5, "emoji": "🟣", "label": "스퀴즈 경보", "color": "#bb6bd9"},
]

# 예언자 ticker → derivatives-radar 한국 심볼
KR_ALIASES = {"005930.KS": "005930", "000660.KS": "000660", "^KQ11": "KOSDAQ", "^KS11": "KS200"}
KR_SYMBOLS = {"005930", "000660", "KOSDAQ"}

# 대표 ETF Worker 가 응답 오류(1101 등)로 실패하는 섹터는 구성 종목 중 미국 개별주로 대체 시도 (7단계)

# 공매도 잔고가 공시되지 않는 ETF(지수·섹터 ETF) — shortInterest 조회 대상에서 제외
ETF_HINTS = set()
for _syms in SECTOR_OPTION_TICKERS.values():
    ETF_HINTS.update(_syms)
ETF_HINTS.update({"SMH", "SOXX", "ROBO", "DIA"})

# 퀀트투자 GICS 대분류(한국어) → 예언자 GICS 산업군(25개 + AI 테마) 매핑
GICS_KO_TO_SECTORS = {
    "에너지": ["energy"],
    "소재": ["materials"],
    "산업재": ["capital-goods", "comm-services", "transportation"],
    "경기소비재": ["autos", "durables-apparel", "consumer-services", "disc-retail"],
    "필수소비재": ["staples-retail", "food-bev", "household"],
    "헬스케어": ["health-equip", "pharma-biotech"],
    "금융": ["banks", "financial-services", "insurance"],
    "정보기술": ["software", "tech-hardware", "semiconductors", "ai"],
    "커뮤니케이션": ["telecom", "media"],
    "유틸리티": ["utilities"],
    "부동산": ["reits", "realestate-mgmt"],
}

SHADOW_TILT_RULE = (
    "가상 shadow 보정(미적용): 대표 ETF의 추정 GEX 양수(+0.5p)·음수(−0.5p) + "
    "현재가가 콜 벽 아래 1% 이내(저항, −0.5p) / 풋 벽 위 1% 이내(지지, +0.5p), 합산 ±1.0p 상한. "
    "기준일(as_of)이 미국 거래일 기준 3거래일을 넘으면(주말·NYSE 공휴일 제외) 계산하지 않고 stale 로 표시한다. "
    "예언자 weather.score·future.calibrated 에는 반영하지 않고 forecast_history.json 스냅샷에만 쌓아 나중에 승률로 검증한다."
)
QUANT_NOTE = (
    "퀀트투자 참고(shadow·점수 미반영): 이평선·RSI·MACD 등 기술 지표가 예언자와 겹쳐 점수에 더하지 않는다. "
    "GICS 대분류 평균(기본 가중 퀄리티 40·모멘텀 35·어닝 25), 상위 종목, 「한박자 선행」 TOP 5/10 과 순위 변동만 기록한다."
)


# ---------------------------------------------------------------------------
# 공통 유틸
# ---------------------------------------------------------------------------
def _get_json(url: str, timeout: int = 30):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "application/json",
        "Accept-Encoding": "identity", "Cache-Control": "no-cache",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _local_json(*parts: str):
    p = ROOT.parent.joinpath(*parts)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
    return None


def _num(v):
    try:
        if v is None:
            return None
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _r(v, n=2):
    f = _num(v)
    return round(f, n) if f is not None else None


def _dist_pct(level, spot):
    lv, sp = _num(level), _num(spot)
    if lv is None or sp is None or sp <= 0 or lv <= 0:
        return None
    return round((lv / sp - 1.0) * 100.0, 2)


def _parse_date(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except Exception:  # noqa: BLE001
        return None


def _kst_date_from_iso(iso: str | None):
    """UTC ISO 시각 → KST 날짜(YYYY-MM-DD)."""
    if not iso:
        return None
    try:
        t = str(iso).replace("Z", "+00:00")
        d = dt.datetime.fromisoformat(t)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(KST).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return None


def _fmt_px(v):
    f = _num(v)
    if f is None:
        return "—"
    if abs(f) >= 1000:
        return f"{f:,.0f}" if abs(f - round(f)) < 1e-6 else f"{f:,.2f}".rstrip("0").rstrip(".")
    return f"{f:,.2f}".rstrip("0").rstrip(".")


def _fmt_money(m):
    f = _num(m)
    if f is None:
        return "—"
    a = abs(f)
    sign = "+" if f > 0 else ("−" if f < 0 else "")
    if a >= 1000:
        return f"{sign}${a / 1000:.1f}B"
    return f"{sign}${a:.1f}M"


def _is_plain_us_symbol(t: str) -> bool:
    if not t or t.startswith("^") or "=" in t or "." in t:
        return False
    if t.endswith("-USD"):
        return False
    return True


# ---------------------------------------------------------------------------
# 공매도 5단계 신호등 (derivatives-radar shortGrade 와 동일 기준)
#   유동주식 대비 % : <2 =1 · <5 =2 · <10 =3 · <20 =4 · >=20 =5
#   숏커버 일수     : >=7 =5 · >=5 =4 · >=3 =3 · 그 외 =1
#   최종 단계 = 두 값 중 더 높은 단계
# ---------------------------------------------------------------------------
def grade_short(si: dict | None) -> dict | None:
    if not isinstance(si, dict):
        return None
    pct = _num(si.get("percentOfFloat"))
    dtc = _num(si.get("daysToCover"))
    if pct is None and dtc is None:
        return None
    lp = None
    if pct is not None:
        lp = 1 if pct < 2 else 2 if pct < 5 else 3 if pct < 10 else 4 if pct < 20 else 5
    ld = None
    if dtc is not None:
        ld = 5 if dtc >= 7 else 4 if dtc >= 5 else 3 if dtc >= 3 else 1
    level = max(x for x in (lp, ld) if x is not None)
    g = SHORT_LEVELS[level - 1]
    return {
        "percent_of_float": round(pct, 2) if pct is not None else None,
        "days_to_cover": round(dtc, 2) if dtc is not None else None,
        "shares_short": si.get("sharesShort"),
        "shares_short_prior": si.get("sharesShortPriorMonth"),
        "change_pct": _r(si.get("changePct"), 2),
        "as_of": si.get("asOf"),
        "level": level, "emoji": g["emoji"], "label": g["label"], "color": g["color"],
        "pct_level": lp, "dtc_level": ld,
        "source": si.get("source"),
    }


# ---------------------------------------------------------------------------
# 파생 레이더 레코드 정규화 (Worker 응답 / 스냅샷 공통 형식)
# ---------------------------------------------------------------------------
def _norm_worker(sym: str, d: dict, market: str, kind_hint: str = "stock") -> dict:
    q = d.get("quote") if isinstance(d.get("quote"), dict) else {}
    gex = d.get("gex") if isinstance(d.get("gex"), dict) else {}
    opts = d.get("options") if isinstance(d.get("options"), dict) else {}
    if market == "kr":
        cw = _num(opts.get("callWall"))
        pw = _num(opts.get("putWall"))
        if cw is None and opts.get("callWalls"):
            cw = _num((opts.get("callWalls") or [{}])[0].get("strike"))
        if pw is None and opts.get("putWalls"):
            pw = _num((opts.get("putWalls") or [{}])[0].get("strike"))
        as_of = opts.get("date") or _kst_date_from_iso(d.get("updatedAt"))
        data_at = opts.get("label") or as_of
        kind = kind_hint if kind_hint != "stock" else (d.get("kind") or "stock")
    else:
        primary = opts.get("primary") if isinstance(opts.get("primary"), dict) else {}
        cw = _num((primary.get("callWalls") or [{}])[0].get("strike")) if primary.get("callWalls") else None
        pw = _num((primary.get("putWalls") or [{}])[0].get("strike")) if primary.get("putWalls") else None
        osec = d.get("optionsSource") if isinstance(d.get("optionsSource"), dict) else {}
        as_of = _kst_date_from_iso(d.get("updatedAt"))
        data_at = osec.get("dataAt") or d.get("updatedAt")
        kind = kind_hint
    spot = _num(q.get("price"))
    return {
        "symbol": sym, "market": market, "kind": kind, "source": "worker",
        "as_of": as_of, "data_at": data_at,
        "spot": _r(spot, 4),
        "call_wall": _r(cw, 4), "put_wall": _r(pw, 4),
        "call_wall_dist_pct": _dist_pct(cw, spot), "put_wall_dist_pct": _dist_pct(pw, spot),
        "gex_net_m": _r(gex.get("netM"), 3), "gex_ratio": _r(gex.get("ratio"), 3),
        "gex_regime": gex.get("regime") if gex else None,
        "gex_flip": _r(gex.get("flip"), 4), "gex_flip_dist_pct": _r(gex.get("flipDistPct"), 2),
        "short": grade_short(d.get("shortInterest")),
    }


def _norm_snapshot(r: dict) -> dict:
    spot = _num(r.get("spot"))
    cw = _num(r.get("callWall"))
    pw = _num(r.get("putWall"))
    gex = r.get("gex") if isinstance(r.get("gex"), dict) else {}
    return {
        "symbol": r.get("symbol"), "market": r.get("market") or "us",
        "kind": r.get("kind") or "stock", "source": "snapshot",
        "as_of": r.get("asOf"), "data_at": r.get("snapshotAt"),
        "spot": _r(spot, 4),
        "call_wall": _r(cw, 4), "put_wall": _r(pw, 4),
        "call_wall_dist_pct": _dist_pct(cw, spot), "put_wall_dist_pct": _dist_pct(pw, spot),
        "gex_net_m": _r(gex.get("netM"), 3), "gex_ratio": _r(gex.get("ratio"), 3),
        "gex_regime": gex.get("regime"),
        "gex_flip": _r(gex.get("flip"), 4), "gex_flip_dist_pct": _r(gex.get("flipDistPct"), 2),
        "short": None,
    }


def _snapshot_latest(pred_doc) -> dict:
    """predictions.json → 심볼별 가장 최근 asOf 레코드 (us 우선, 없으면 kr)."""
    if not isinstance(pred_doc, dict):
        return {}
    recs = pred_doc.get("predictions") or []
    by = {}
    for r in recs:
        if not isinstance(r, dict) or not r.get("symbol"):
            continue
        key = (r.get("market") or "us", r.get("symbol"))
        cur = by.get(key)
        if cur is None or (str(r.get("asOf") or ""), str(r.get("snapshotAt") or "")) > (
                str(cur.get("asOf") or ""), str(cur.get("snapshotAt") or "")):
            by[key] = r
    out = {}
    for (_mkt, sym), r in by.items():
        prev = out.get(sym)
        key_r = (str(r.get("asOf") or ""), str(r.get("snapshotAt") or ""))
        if prev is None or key_r > (str(prev.get("asOf") or ""), str(prev.get("snapshotAt") or "")):
            out[sym] = r
    return out


# ---------------------------------------------------------------------------
# 캐시 (data/derivatives_cache.json, GitHub 에 커밋되어 실행 간 공유)
#   worker: {sym: {"fetched_at": iso, "kst_date": "YYYY-MM-DD", "rec": {...}}}
#   short : {sym: {"fetched_at": iso, "data": {...}}}  ← 공매도 잔고는 10일 캐시
# ---------------------------------------------------------------------------
def _load_cache() -> dict:
    if CACHE_FILE.exists():
        try:
            c = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(c, dict):
                c.setdefault("worker", {})
                c.setdefault("short", {})
                return c
        except Exception:  # noqa: BLE001
            pass
    return {"version": 1, "worker": {}, "short": {}}


def _save_cache(cache: dict, now: dt.datetime) -> None:
    cache["version"] = 1
    cache["updated_at"] = now.isoformat(timespec="seconds")
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        print(f"  · derivatives_cache 저장 실패(무시): {str(e)[:100]}")


def _cache_fresh_date(entry: dict, today: str) -> bool:
    return isinstance(entry, dict) and entry.get("kst_date") == today


def _short_fresh(entry: dict, now: dt.datetime) -> bool:
    if not isinstance(entry, dict):
        return False
    try:
        t = dt.datetime.fromisoformat(str(entry.get("fetched_at")))
        if t.tzinfo is None:
            t = t.replace(tzinfo=KST)
        return (now - t).total_seconds() < SHORT_TTL_DAYS * 86400
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# 섹터 → 파생 레이더 심볼 매핑
# ---------------------------------------------------------------------------
def _sector_symbol_roles(sec: dict, holdings: set, snapshot_syms: set) -> list[tuple[str, str]]:
    """[(symbol, role)] — 대표 ETF + 보유/대표 구성종목 (중복 제거, 순서 유지)."""
    sid = sec["id"]
    out, seen = [], set()

    def add(sym, role):
        if sym and sym not in seen:
            seen.add(sym)
            out.append((sym, role))

    for etf in SECTOR_OPTION_TICKERS.get(sid, [])[:1]:
        add(etf, "대표 ETF")
    for t in sec.get("tickers") or []:
        alias = KR_ALIASES.get(t)
        if alias:
            if alias in KR_SYMBOLS:
                add(alias, "구성 종목")
            continue
        if not _is_plain_us_symbol(t):
            continue
        if t in holdings:
            add(t, "보유종목")
        elif t in snapshot_syms:
            add(t, "대표 종목")
    return out


# ---------------------------------------------------------------------------
# 파생 레이더 수집
# ---------------------------------------------------------------------------
def _worker_one(sym: str, market: str, kind: str):
    url = (DR_WORKER_URL if market == "us" else DR_WORKER_KR_URL).format(sym=urllib.parse.quote(sym))
    last_err = None
    for attempt in range(3):  # Worker 500(1101/1102 CPU·일시 오류)는 잠깐 쉬고 재시도
        try:
            d = _get_json(url, timeout=40)
            if isinstance(d, dict) and d.get("ok"):
                return sym, _norm_worker(sym, d, market, kind), None
            last_err = "worker not ok"
        except Exception as e:  # noqa: BLE001
            last_err = str(e)[:100]
        if attempt < 2:
            time.sleep(0.5 + 0.9 * attempt)
    return sym, None, last_err or "worker failed"


def _shadow_tilt(primary: dict | None, today: dt.date) -> dict:
    """미래 검증용 가상 보정(±1.0p 상한). 실제 예언자 점수에는 반영하지 않는다.

    기준일(as_of)이 미국 거래일 3거래일을 초과하면 stale → tilt_pp 를 계산하지 않는다.
    """
    if not primary:
        return {"applied": False, "fresh": False, "stale": True, "tilt_pp": None, "parts": [],
                "stale_reason": "대표 ETF 레코드 없음"}
    st = staleness(primary.get("as_of"), today, FRESH_MAX_TRADING_DAYS)
    if st["stale"]:
        return {"applied": False, "fresh": False, "stale": True, "tilt_pp": None, "parts": [],
                "as_of": primary.get("as_of"), "trading_days": st.get("trading_days"),
                "stale_reason": st["reason"]}
    tilt, parts = 0.0, []
    regime = primary.get("gex_regime")
    if regime == "positive":
        tilt += 0.5
        parts.append("GEX 양수 +0.5p")
    elif regime == "negative":
        tilt -= 0.5
        parts.append("GEX 음수 −0.5p")
    cw, pw = primary.get("call_wall_dist_pct"), primary.get("put_wall_dist_pct")
    if cw is not None and 0 < cw <= NEAR_WALL_PCT:
        tilt -= 0.5
        parts.append(f"콜 벽 {cw:+.1f}% 저항 −0.5p")
    if pw is not None and -NEAR_WALL_PCT <= pw < 0:
        tilt += 0.5
        parts.append(f"풋 벽 {pw:+.1f}% 지지 +0.5p")
    tilt = max(-TILT_CAP, min(TILT_CAP, tilt))
    return {"applied": False, "fresh": True, "stale": False, "tilt_pp": round(tilt, 2), "parts": parts,
            "as_of": primary.get("as_of"), "trading_days": st.get("trading_days")}


def _sector_summary(primary: dict | None, syms: list[dict], short: dict | None) -> str:
    bits = []
    if primary:
        b = []
        if primary.get("call_wall") is not None:
            b.append(f"콜 벽 {_fmt_px(primary['call_wall'])} ({primary['call_wall_dist_pct']:+.1f}%)")
        if primary.get("put_wall") is not None:
            b.append(f"풋 벽 {_fmt_px(primary['put_wall'])} ({primary['put_wall_dist_pct']:+.1f}%)")
        if primary.get("gex_regime"):
            reg_ko = {"positive": "양수", "negative": "음수", "neutral": "중립"}.get(primary["gex_regime"], primary["gex_regime"])
            b.append(f"GEX {_fmt_money(primary.get('gex_net_m'))} {reg_ko}")
        if primary.get("gex_flip_dist_pct") is not None:
            b.append(f"플립 {primary['gex_flip_dist_pct']:+.1f}%")
        if b:
            bits.append(f"{primary['symbol']}: " + " · ".join(b))
    others = [x for x in syms if not primary or x.get("symbol") != primary.get("symbol")]
    if others:
        ob = []
        for x in others[:4]:
            parts = []
            if x.get("call_wall_dist_pct") is not None:
                parts.append(f"콜 {x['call_wall_dist_pct']:+.1f}%")
            if x.get("put_wall_dist_pct") is not None:
                parts.append(f"풋 {x['put_wall_dist_pct']:+.1f}%")
            if x.get("gex_regime"):
                parts.append(f"GEX {x['gex_regime']}")
            if parts:
                ob.append(f"{x['symbol']} " + "/".join(parts))
        if ob:
            bits.append(" · ".join(ob))
    if short:
        bits.append(f"🩳 공매도 최고 {short['symbol']} {short['level']}/5 {short['label']}")
    return " | ".join(bits)


def _collect_derivatives(sectors: list[dict], now: dt.datetime, errors: list[str]):
    today_kst = now.strftime("%Y-%m-%d")
    today_date = now.date()
    cache = _load_cache()

    # 1) 공개 스냅샷(폴백용) — 6MB, 실패해도 계속
    snap_doc = None
    try:
        snap_doc = _get_json(DR_SNAPSHOT_URL, timeout=60)
    except Exception as e:  # noqa: BLE001
        errors.append(f"derivatives-radar 스냅샷 조회 실패({str(e)[:60]}) — 로컬 사본 시도")
        snap_doc = _local_json("derivatives-radar", "data", "predictions.json")
    snap_latest = _snapshot_latest(snap_doc)
    snap_syms = set(snap_latest.keys())
    snap_updated = (snap_doc or {}).get("updatedAt") if isinstance(snap_doc, dict) else None

    # 2) 보유종목 (stock-radar) — 실패 시 스냅샷 US 개별주로 대체
    radar = None
    try:
        radar = _get_json(STOCK_RADAR_URL, timeout=20)
    except Exception:  # noqa: BLE001
        radar = _local_json("stock-radar", "data", "radar.json")
    hold_list = []
    if isinstance(radar, dict) and isinstance(radar.get("tickers"), dict):
        hold_list = list(radar["tickers"].keys())
    holdings = set(hold_list) or {s for s in snap_syms if (snap_latest.get(s) or {}).get("market") == "us"
                                  and (snap_latest.get(s) or {}).get("kind") == "stock"}
    holding_order = hold_list or sorted(holdings)

    # 3) 섹터별 역할 매핑 + Worker 호출 대상 목록
    roles: dict[str, list[tuple[str, str]]] = {}
    need: dict[str, tuple[str, str]] = {}  # sym → (market, kind_hint)
    for sec in sectors:
        rs = _sector_symbol_roles(sec, holdings, snap_syms)
        roles[sec["id"]] = rs
        for sym, role in rs:
            mkt = "kr" if sym in KR_SYMBOLS else "us"
            kind = "etf" if sym in ETF_HINTS else ("index" if sym == "KOSDAQ" else "stock")
            need.setdefault(sym, (mkt, kind))
    for h in holding_order:
        mkt = "kr" if h in KR_SYMBOLS else "us"
        kind = "etf" if h in ETF_HINTS else "stock"
        if h in snap_syms or h in need:
            need.setdefault(h, (mkt, kind))

    records: dict[str, dict] = {}
    cache_hits = 0
    calls = 0

    # 4) 같은 KST 날짜 캐시 재사용
    to_fetch = []
    for sym, (mkt, kind) in need.items():
        entry = cache["worker"].get(sym)
        if _cache_fresh_date(entry, today_kst) and isinstance(entry.get("rec"), dict):
            rec = dict(entry["rec"])
            # 공매도 잔고는 별도 short 캐시(10일)를 우선 적용
            se = cache["short"].get(sym)
            if se and isinstance(se.get("data"), dict):
                rec["short"] = se["data"]
            records[sym] = rec
            cache_hits += 1
            continue
        to_fetch.append((sym, mkt, kind))

    # 5) Worker 호출 (실패 종목은 스냅샷으로 폴백). 최대 WORKER_MAX_CALLS 회.
    fetch_list = to_fetch[:WORKER_MAX_CALLS]
    skipped = to_fetch[WORKER_MAX_CALLS:]
    if fetch_list:
        try:
            with cf.ThreadPoolExecutor(max_workers=4) as ex:
                futs = [ex.submit(_worker_one, sym, mkt, kind) for sym, mkt, kind in fetch_list]
                for f in cf.as_completed(futs):
                    sym, rec, err = f.result()
                    calls += 1
                    if rec is not None:
                        records[sym] = rec
                        cache["worker"][sym] = {
                            "fetched_at": now.isoformat(timespec="seconds"),
                            "kst_date": today_kst,
                            "rec": rec,
                        }
                        if rec.get("short"):
                            cache["short"][sym] = {
                                "fetched_at": now.isoformat(timespec="seconds"),
                                "data": rec["short"],
                            }
                    else:
                        errors.append(f"worker {sym}: {err}")
                        # 실패는 캐시하지 않는다 — 다음 실행(같은 날이라도)에서 다시 시도
        except Exception as e:  # noqa: BLE001
            errors.append(f"worker 일괄 조회 실패: {str(e)[:100]}")

    # 6) 캐시 미스 + 워커 실패/생략 → 공개 스냅샷 폴백 (as_of 그대로 표시)
    fallback_n = 0
    for sym, (mkt, kind) in need.items():
        if sym in records:
            continue
        stale = cache["worker"].get(sym)
        if isinstance(stale, dict) and isinstance(stale.get("rec"), dict) and sym in skipped:
            records[sym] = dict(stale["rec"])  # 예산 초과 시 이전 캐시라도 유지
            continue
        r = snap_latest.get(sym)
        if r is not None:
            rec = _norm_snapshot(r)
            se = cache["short"].get(sym)
            if se and isinstance(se.get("data"), dict):
                rec["short"] = se["data"]
            records[sym] = rec
            fallback_n += 1

    # 7) 대표 ETF 가 실패한 섹터는 구성 종목 중 미국 개별주로 한 번 더 시도
    #    (예: 은행 KBE→JPM, 보험 IAK→PGR, 통신 IYZ→VZ, 리츠 XLRE→AMT)
    fb_plan = []
    for sec in sectors:
        sid = sec["id"]
        if any(s in records for s, _ in (roles.get(sid) or [])):
            continue
        cands = [t for t in (sec.get("tickers") or []) if _is_plain_us_symbol(t) and t not in need]
        if cands:
            fb_plan.append((sid, cands[:2]))
    for sid, cands in fb_plan:
        for alt in cands:
            entry = cache["worker"].get(alt)
            if _cache_fresh_date(entry, today_kst) and isinstance(entry.get("rec"), dict):
                records[alt] = dict(entry["rec"])
                cache_hits += 1
                roles.setdefault(sid, []).append((alt, "대표 종목(ETF 대체)"))
                break
            if calls >= WORKER_MAX_CALLS:
                break
            _sym, rec, err = _worker_one(alt, "us", "stock")
            calls += 1
            if rec is not None:
                records[alt] = rec
                cache["worker"][alt] = {"fetched_at": now.isoformat(timespec="seconds"),
                                         "kst_date": today_kst, "rec": rec}
                if rec.get("short"):
                    cache["short"][alt] = {"fetched_at": now.isoformat(timespec="seconds"), "data": rec["short"]}
                roles.setdefault(sid, []).append((alt, "대표 종목(ETF 대체)"))
                break
            if err:
                errors.append(f"worker 대체 {alt}: {err}")

    # 8) 공매도 잔고 백필 — 공개 스냅샷 폴백 레코드(source=snapshot)에만 short 가 없으므로
    #    그런 미국 개별주만 Worker 로 보강한다(Worker 응답에는 shortInterest 가 함께 온다).
    si_targets = []
    for sym, rec in records.items():
        if rec.get("source") != "snapshot" or rec.get("market") != "us":
            continue
        if rec.get("kind") != "stock" or rec.get("short"):
            continue
        se = cache["short"].get(sym)
        if se and isinstance(se.get("data"), dict) and _short_fresh(se, now):
            rec["short"] = se["data"]
            continue
        if calls < WORKER_MAX_CALLS and sym not in {x[0] for x in fetch_list}:
            si_targets.append(sym)
    if si_targets:
        try:
            with cf.ThreadPoolExecutor(max_workers=4) as ex:
                futs = [ex.submit(_worker_one, sym, "us", "stock") for sym in si_targets[:WORKER_MAX_CALLS - calls]]
                for f in cf.as_completed(futs):
                    sym, rec, err = f.result()
                    calls += 1
                    if rec and rec.get("short"):
                        records[sym]["short"] = rec["short"]
                        cache["short"][sym] = {"fetched_at": now.isoformat(timespec="seconds"), "data": rec["short"]}
                    elif err:
                        errors.append(f"worker short {sym}: {err}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"worker short 조회 실패: {str(e)[:100]}")

    _save_cache(cache, now)

    if not records:
        return None, {}, errors, {"worker_calls": calls, "worker_cache_hits": cache_hits}

    # 9) 섹터 블록 구성
    sector_blocks: dict[str, dict] = {}
    top_sectors: dict[str, dict] = {}
    for sec in sectors:
        sid = sec["id"]
        rs = roles.get(sid) or []
        syms = [records[s] for s, _ in rs if s in records]
        if not syms:
            continue
        primary = None
        for s, role in rs:
            if role == "대표 ETF" and s in records:
                primary = records[s]
                break
        if primary is None:
            primary = syms[0]
        # 목록 순서: 대체 대표 종목이 맨 뒤이면 맨 앞으로 옮겨 표 맨 앞에 보이게 한다
        if primary.get("symbol") != syms[0].get("symbol"):
            syms = [primary] + [x for x in syms if x.get("symbol") != primary.get("symbol")]
        # 공매도 최고 단계
        short_rec = None
        for x in syms:
            si = x.get("short")
            if si and (short_rec is None or si["level"] > short_rec["level"]):
                short_rec = {**si, "symbol": x["symbol"]}
        as_dates = [x.get("as_of") for x in syms if x.get("as_of")]
        as_of_max = max(as_dates) if as_dates else None
        shadow = _shadow_tilt(primary, today_date)
        shadow["rule"] = SHADOW_TILT_RULE
        prim_as_of = primary.get("as_of") or as_of_max
        prim_st = staleness(prim_as_of, today_date, FRESH_MAX_TRADING_DAYS)
        # 심볼별로도 stale_flag — 오래된 스냅샷 폴백 레코드가 신선한 신호처럼 보이지 않게 표시
        syms_marked = []
        for x in syms:
            sx = dict(x)
            xst = staleness(x.get("as_of"), today_date, FRESH_MAX_TRADING_DAYS)
            sx["stale"] = xst["stale"]
            if xst["stale"]:
                sx["stale_reason"] = xst["reason"]
            syms_marked.append(sx)
        block = {
            "source": "derivatives-radar",
            "url": DR_APP_URL,
            "fetched_at": now.isoformat(timespec="seconds"),
            "as_of": prim_as_of,
            "as_of_max": as_of_max,
            "primary_symbol": primary.get("symbol"),
            "primary_source": primary.get("source"),
            "stale": prim_st["stale"],
            "stale_reason": prim_st["reason"] if prim_st["stale"] else None,
            "trading_days": prim_st.get("trading_days"),
            "symbols": syms_marked,
            "gex_regime": primary.get("gex_regime"),
            "gex_net_m": primary.get("gex_net_m"),
            "gex_flip_dist_pct": primary.get("gex_flip_dist_pct"),
            "call_wall": primary.get("call_wall"),
            "put_wall": primary.get("put_wall"),
            "call_wall_dist_pct": primary.get("call_wall_dist_pct"),
            "put_wall_dist_pct": primary.get("put_wall_dist_pct"),
            "short": short_rec,
            "summary": _sector_summary(primary, syms, short_rec),
            "shadow": shadow,
            "note": ("직교 신호만: 옵션 벽 거리·추정 GEX·공매도 5단계. 스마트머니의 MarketData.app PCR·IV와 "
                     "겹치는 PCR·IV·Max Pain·예측확률은 가져오지 않았고, 점수에는 반영하지 않는다(shadow)."),
        }
        sector_blocks[sid] = block
        top_sectors[sid] = {
            "primary_symbol": primary.get("symbol"),
            "as_of": prim_as_of,
            "as_of_max": as_of_max,
            "primary_source": primary.get("source"),
            "stale": prim_st["stale"],
            "stale_reason": prim_st["reason"] if prim_st["stale"] else None,
            "trading_days": prim_st.get("trading_days"),
            "gex_regime": primary.get("gex_regime"),
            "call_wall_dist_pct": primary.get("call_wall_dist_pct"),
            "put_wall_dist_pct": primary.get("put_wall_dist_pct"),
            "short_level": (short_rec or {}).get("level"),
            "short_symbol": (short_rec or {}).get("symbol"),
            "shadow_tilt_pp": shadow.get("tilt_pp"),
            "summary": block["summary"],
        }

    # 10) 보유종목 블록 (stock-radar 보유 28+관심 1, 총 29종목)
    holdings_out = []
    for h in holding_order:
        r = records.get(h)
        if not r:
            continue
        holdings_out.append({
            "symbol": h, "as_of": r.get("as_of"), "spot": r.get("spot"),
            "call_wall_dist_pct": r.get("call_wall_dist_pct"), "put_wall_dist_pct": r.get("put_wall_dist_pct"),
            "gex_regime": r.get("gex_regime"), "gex_net_m": r.get("gex_net_m"),
            "short_level": (r.get("short") or {}).get("level"),
            "short_label": (r.get("short") or {}).get("label"),
            "short_as_of": (r.get("short") or {}).get("as_of"),
        })

    # 11) 최상위 메타 블록
    as_dates_all = [x.get("as_of") for x in records.values() if x.get("as_of")]
    stale_sector_ids = [sid for sid, v in top_sectors.items() if v.get("stale")]
    top = {
        "source": "derivatives-radar",
        "url": DR_APP_URL,
        "worker_api": DR_WORKER_URL.replace("?symbol={sym}", "?symbol=..."),
        "snapshot_url": DR_SNAPSHOT_URL,
        "snapshot_updated_at": snap_updated,
        "fetched_at": now.isoformat(timespec="seconds"),
        "as_of_max": max(as_dates_all) if as_dates_all else None,
        "symbol_count": len(records),
        "worker_calls": calls,
        "worker_cache_hits": cache_hits,
        "snapshot_fallback": fallback_n,
        "stale_policy": (f"기준일(as_of)이 미국 거래일 {FRESH_MAX_TRADING_DAYS}거래일을 초과하면(주말·NYSE 공휴일 제외) "
                         "stale: true 로 표시하고 shadow.tilt_pp 를 계산하지 않는다(점수 미반영)"),
        "stale_sector_count": len(stale_sector_ids),
        "stale_sectors": stale_sector_ids,
        "pcr_iv_excluded": True,
        "orthogonal_signals": ["option_wall_distance", "gex", "short_interest_5level"],
        "excluded_overlap": ["pcr", "iv", "max_pain", "scenario_probability"],
        "holdings": holdings_out,
        "sectors": top_sectors,
        "errors": errors[:20],
        "note": ("파생 레이더 직교 신호 — 기존 MarketData.app 옵션 수급(PCR·IV)과 겹치지 않는 "
                 "옵션 벽 거리(콜/풋 벽)·추정 GEX(감마 노출)·공매도 5단계 신호등만 기록한다. "
                 "점수·확률에는 반영하지 않는 shadow 데이터다."),
    }
    return top, sector_blocks, errors, {"worker_calls": calls, "worker_cache_hits": cache_hits}


# ---------------------------------------------------------------------------
# 퀀트투자 (shadow) 수집
# ---------------------------------------------------------------------------
def _is_num(v):
    return isinstance(v, (int, float)) and math.isfinite(v)


def _lead_setup(s: dict) -> bool:
    """퀀트투자 「한박자 선행」 조건 (scheduled-action check.sh 와 같은 기준)."""
    t = s.get("technical") or {}
    e = s.get("earnings") or {}
    eps = e.get("epsSurprise")
    rsi = t.get("rsi14")
    d300 = t.get("ma300Dev")
    if not _is_num(eps) or eps <= 0:
        return False
    if not _is_num(rsi) or rsi < 40 or rsi > 65:
        return False
    if not _is_num(d300) or d300 > 20 or d300 < -12:
        return False
    if not (t.get("above300") is True or t.get("goldenAlign") is True):
        return False
    ret12 = t.get("ret12m")
    if _is_num(ret12) and ret12 >= 100:
        return False
    return True


def _lead_score(s: dict) -> float:
    sc = s.get("scores") or {}
    vals = [(sc.get("quality"), 25), (sc.get("momentum"), 35), (sc.get("earnings"), 40)]
    num = sum(v * w for v, w in vals if _is_num(v))
    den = sum(w for v, w in vals if _is_num(v))
    return round(num / den, 2) if den > 0 else -1.0


def _stock_compact(s: dict) -> dict:
    sc = s.get("scores") or {}
    t = s.get("technical") or {}
    return {
        "ticker": s.get("ticker"),
        "name": s.get("name"),
        "sector": s.get("sectorKo") or s.get("sector"),
        "base": _r(sc.get("base"), 1),
        "quality": _r(sc.get("quality"), 1),
        "momentum": _r(sc.get("momentum"), 1),
        "earnings": _r(sc.get("earnings"), 1),
        "price": _r(t.get("price"), 2),
    }


def _avg(vals):
    vals = [float(v) for v in vals if _is_num(v)]
    return round(sum(vals) / len(vals), 1) if vals else None


def _collect_quant(sectors: list[dict], prev_quant: dict | None, now: dt.datetime, errors: list[str]):
    doc = None
    try:
        doc = _get_json(QUANT_URL, timeout=60)
    except Exception as e:  # noqa: BLE001
        errors.append(f"quant-investing 조회 실패({str(e)[:60]}) — raw 폴백")
        try:
            doc = _get_json(QUANT_RAW_URL, timeout=60)
        except Exception as e2:  # noqa: BLE001
            errors.append(f"quant-investing raw 조회 실패({str(e2)[:60]}) — 로컬 사본 시도")
            doc = _local_json("quant-investing", "data", "quant_data.json")
    if not isinstance(doc, dict) or not isinstance(doc.get("stocks"), list):
        return None, {}, errors

    meta = doc.get("meta") or {}
    stocks = [s for s in doc["stocks"] if isinstance(s, dict) and s.get("ticker")]
    if not stocks:
        return None, {}, errors

    # GICS 대분류 평균
    by_ko = {}
    for s in stocks:
        by_ko.setdefault(s.get("sectorKo") or "", []).append(s)
    sector_avgs = {}
    for ko, arr in by_ko.items():
        if not ko:
            continue
        sector_avgs[ko] = {
            "count": len(arr),
            "avg_base": _avg([(x.get("scores") or {}).get("base") for x in arr]),
            "avg_quality": _avg([(x.get("scores") or {}).get("quality") for x in arr]),
            "avg_momentum": _avg([(x.get("scores") or {}).get("momentum") for x in arr]),
            "avg_earnings": _avg([(x.get("scores") or {}).get("earnings") for x in arr]),
            "top3": [_stock_compact(x) for x in sorted(
                arr, key=lambda x: (x.get("scores") or {}).get("base") or -1, reverse=True)[:3]],
        }

    # 「한박자 선행」 TOP 5/10
    lead = [s for s in stocks if _lead_setup(s)]
    lead.sort(key=_lead_score, reverse=True)
    top5 = [{**_stock_compact(s), "lead_score": _lead_score(s)} for s in lead[:5]]
    top10 = [{**_stock_compact(s), "lead_score": _lead_score(s)} for s in lead[:10]]
    top5_t = [x["ticker"] for x in top5]
    prev_top5 = [x.get("ticker") for x in ((prev_quant or {}).get("top5") or []) if isinstance(x, dict)]
    prev_leader = prev_top5[0] if prev_top5 else None
    top5_new = [t for t in top5_t if prev_top5 and t not in prev_top5]
    top5_out = [t for t in prev_top5 if t not in top5_t] if prev_top5 else []
    leader_changed = bool(prev_leader and top5_t and prev_leader != top5_t[0])

    # 종목 인덱스 + 예언자 섹터 매핑
    tick_index = {s["ticker"]: s for s in stocks}
    sector_blocks: dict[str, dict] = {}
    for sec in sectors:
        sid = sec["id"]
        kos = [ko for ko, sids in GICS_KO_TO_SECTORS.items() if sid in sids]
        matched = []
        for t in sec.get("tickers") or []:
            t2 = t.split(".")[0] if t.endswith(".KS") else t
            s = tick_index.get(t2) or tick_index.get(t)
            if s:
                matched.append(_stock_compact(s))
        gics_parts = []
        for ko in kos:
            av = sector_avgs.get(ko)
            if not av:
                continue
            gics_parts.append({
                "gics_ko": ko, "count": av["count"],
                "avg_base": av["avg_base"], "avg_quality": av["avg_quality"],
                "avg_momentum": av["avg_momentum"], "avg_earnings": av["avg_earnings"],
                "top3": av["top3"],
            })
        if not gics_parts and not matched:
            continue
        g0 = gics_parts[0] if gics_parts else None
        bits = []
        if g0:
            bits.append(f"{g0['gics_ko']} 평균 {g0['avg_base']} ({g0['count']}종목)")
            bits.append("상위 " + " · ".join(f"{x['ticker']} {x['base']}" for x in g0["top3"] if x.get("base") is not None))
        if matched:
            bits.append("구성종목 " + " · ".join(
                f"{x['ticker']} {x['base']}" for x in matched[:4] if x.get("base") is not None))
        block = {
            "source": "quant-investing", "url": QUANT_URL,
            "generated_at": meta.get("generated_at"), "as_of": meta.get("as_of"),
            "fetched_at": now.isoformat(timespec="seconds"),
            "gics": gics_parts,
            "matched": matched,
            "leaders": meta.get("leaders"),
            "summary": " | ".join(bits),
            "shadow": True,
            "note": QUANT_NOTE,
        }
        # 이 섹터 구성종목 중 「한박자 선행」 TOP 5 진입/이탈 여부
        mv = [x["ticker"] for x in matched if x["ticker"] in top5_new]
        mo = [x["ticker"] for x in matched if x["ticker"] in top5_out]
        if mv:
            block["top5_new"] = mv
        if mo:
            block["top5_out"] = mo
        sector_blocks[sid] = block

    top = {
        "source": "quant-investing", "url": QUANT_URL,
        "generated_at": meta.get("generated_at"), "as_of": meta.get("as_of"),
        "fetched_at": now.isoformat(timespec="seconds"),
        "universe": meta.get("count"),
        "weights_default": meta.get("weightsDefault"),
        "stale": staleness(meta.get("as_of"), now.date(), FRESH_MAX_TRADING_DAYS)["stale"],
        "stale_reason": staleness(meta.get("as_of"), now.date(), FRESH_MAX_TRADING_DAYS)["reason"],
        "leaders": meta.get("leaders"),
        "top5": top5,
        "top10": [{k: x[k] for k in ("ticker", "name", "sector", "base", "lead_score")} for x in top10],
        "top5_new": top5_new,
        "top5_out": top5_out,
        "leader_changed": leader_changed,
        "sector_avgs": sector_avgs,
        "errors": [e for e in errors if "quant" in e][:10],
        "shadow": True,
        "applied_to_score": False,
        "note": QUANT_NOTE,
    }
    return top, sector_blocks, errors


# ---------------------------------------------------------------------------
# 공개 진입점
# ---------------------------------------------------------------------------
def collect_deriv_quant_cross(sectors: list[dict], prev_doc: dict | None = None,
                              now: dt.datetime | None = None) -> dict:
    """파생 레이더·퀀트투자 비중복 교차 신호를 모아 돌려준다. 실패해도 예외를 던지지 않는다."""
    now = now or dt.datetime.now(KST)
    errors: list[str] = []
    out = {
        "ok": True, "errors": errors,
        "derivatives": None, "quant_investing": None,
        "sector_derivatives": {}, "sector_quant": {},
        "worker_calls": 0, "worker_cache_hits": 0,
    }

    # --- 파생 레이더 ---
    try:
        d_top, d_blocks, _derr, stats = _collect_derivatives(sectors, now, errors)
        out["derivatives"] = d_top
        out["sector_derivatives"] = d_blocks
        out["worker_calls"] = stats.get("worker_calls", 0)
        out["worker_cache_hits"] = stats.get("worker_cache_hits", 0)
    except Exception as e:  # noqa: BLE001
        errors.append(f"파생 레이더 교차 실패(무시): {str(e)[:140]}")

    # --- 퀀트투자 (shadow) ---
    try:
        prev_quant = ((prev_doc or {}).get("cross_indicators") or {}).get("quant_investing") or None
        q_top, q_blocks, _ = _collect_quant(sectors, prev_quant, now, errors)
        out["quant_investing"] = q_top
        out["sector_quant"] = q_blocks
    except Exception as e:  # noqa: BLE001
        errors.append(f"퀀트투자 교차 실패(무시): {str(e)[:140]}")

    out["ok"] = bool(out["derivatives"] or out["quant_investing"])
    return out


# ---------------------------------------------------------------------------
# forecast_history.json 스냅샷용 압축 헬퍼
# ---------------------------------------------------------------------------
def compact_derivatives_history(top: dict | None) -> dict | None:
    if not isinstance(top, dict):
        return None
    return {
        "source": top.get("source"), "as_of_max": top.get("as_of_max"),
        "fetched_at": top.get("fetched_at"), "symbol_count": top.get("symbol_count"),
        "worker_calls": top.get("worker_calls"), "pcr_iv_excluded": True,
        "stale_sector_count": top.get("stale_sector_count"),
        "stale_sectors": top.get("stale_sectors"),
        "stale_policy": top.get("stale_policy"),
        "orthogonal_signals": top.get("orthogonal_signals"),
        "sectors": {
            sid: {
                "gex_regime": v.get("gex_regime"),
                "call_wall_dist_pct": v.get("call_wall_dist_pct"),
                "put_wall_dist_pct": v.get("put_wall_dist_pct"),
                "short_level": v.get("short_level"),
                "shadow_tilt_pp": v.get("shadow_tilt_pp"),
                "stale": v.get("stale"),
                "stale_reason": v.get("stale_reason"),
                "trading_days": v.get("trading_days"),
            }
            for sid, v in (top.get("sectors") or {}).items()
        },
        "holdings_short": [
            {"symbol": h.get("symbol"), "level": h.get("short_level"), "as_of": h.get("short_as_of")}
            for h in (top.get("holdings") or []) if h.get("short_level") is not None
        ],
        "shadow": True, "applied_to_score": False,
    }


def compact_quant_history(top: dict | None) -> dict | None:
    if not isinstance(top, dict):
        return None
    return {
        "source": top.get("source"), "generated_at": top.get("generated_at"), "as_of": top.get("as_of"),
        "fetched_at": top.get("fetched_at"), "universe": top.get("universe"),
        "leaders": top.get("leaders"),
        "top5": [{"ticker": x.get("ticker"), "base": x.get("base"), "lead_score": x.get("lead_score")}
                 for x in (top.get("top5") or [])],
        "top5_new": top.get("top5_new"), "top5_out": top.get("top5_out"),
        "leader_changed": top.get("leader_changed"),
        "shadow": True, "applied_to_score": False,
    }
