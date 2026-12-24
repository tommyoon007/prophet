#!/usr/bin/env python3
"""🔮 예언자 — 섹터 대표 ETF 옵션 체인 수급(PCR·IV) 수집 (MarketData.app)

29개 산업군마다 대표 ETF(중복 섹터는 같은 ETF 공유)의 옵션 체인을 MarketData.app 에서
하루 1회만 가져와 실제 풋/콜 비율(PCR)과 평균 내재변동성(IV)을 계산한다.

  · 호출 방식(티커당 2크레딧): 만기 목록(/v1/options/expirations/{SYM}/, 1크레딧)
    → 0DTE(당일 만기)를 제외한 20~40일 안팎의 가장 가까운 월물/대표 만기 1개 선택
    → 그 expiration 만 지정해 체인(/v1/options/chain/{SYM}/?expiration=YYYY-MM-DD/, 1크레딧).
    (date·expiration 없이 체인을 부르면 만기가 0DTE 로 잡히거나 크레딧이 과하게 나갈 수 있어 쓰지 않는다.)
  · 하루 크레딧 예산: 유니크 ETF 26개 × 2회 = 최대 52크레딧/일
    (MarketData.app Free Forever 하루 100크레딧에서도 계속 무료로 돌도록)
  · 1일 캐시: scripts/.cache/marketdata_options_YYYY-MM-DD.json (KST 날짜)
    같은 날 다시 실행하면 API를 호출하지 않고 캐시(원본 체인)에서 다시 계산한다.
  · 만기 목록 호출이 실패(402/빈 응답)하면 최근 거래일 date 로 안전하게 폴백한다.
  · MARKETDATA_API_KEY 가 없거나 모든 요청이 실패하면 예외 없이
    이전 sectors.json 의 수집값(prev_options)으로 폴백한다.

보안
  API 키는 환경변수 MARKETDATA_API_KEY (os.environ.get) 에서만 읽고
  헤더에만 사용한다. 출력·저장·인코딩하지 않는다.

계산 규칙 (투명성)
  · PCR(미결제약약정) = 풋 OI 합계 ÷ 콜 OI 합계, PCR(거래량) = 풋 거래량 합계 ÷ 콜 거래량 합계
  · 평균 IV(%) = 현물가 ±5% 이내 행사가의 유효 IV(0.03 < IV < 3.0) 중
    양방향 호가(bid>0·ask>0·ask ≤ 5×bid)가 있는 레그의 OI 가중 평균.
    양방향 호가 레그가 2개 미만이면 호가 조건만 풀고, 그래도 없으면 None.
  · 신호(tone): PCR(미결제약정) ≥ 1.2 = bear(풋 우위·하락 헤지),
                 PCR ≤ 0.8 = bull(콜 우위), 그 사이 = neutral.
    총 OI < 2,000계약이면 표본 적음(thin)으로 표시하고 tone 은 neutral.
    (2026-12-23 강화: 기존 500 → 2,000. IAK·IYZ·IYT처럼 거래가 얇은 섹터 ETF의 소수 주문이
     PCR을 튀게 해 노이즈가 되는 것을 막는다. 기준값은 결과의 thin_threshold 필드에도 남긴다.)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from zoneinfo import ZoneInfo

    ET = ZoneInfo("America/New_York")
except Exception:  # noqa: BLE001 — zoneinfo 실패 시 표준시(-5h) 고정
    ET = dt.timezone(dt.timedelta(hours=-5))

HERE = Path(__file__).resolve().parent
CACHE_DIR = HERE / ".cache"
KST = dt.timezone(dt.timedelta(hours=9))
MD_API = "https://api.marketdata.app/v1"
UA = "prophet-options-flow/1.0 (+github)"
KEY_ENV = "MARKETDATA_API_KEY"

CACHE_KEEP_DAYS = 7
NEAR_MONEY_PCT = 5.0        # 평균 IV 머니니스 밴드 ±5%
IV_MIN, IV_MAX = 0.03, 3.0  # 유효 IV 범위 (0.0001 자리표시자·비정상 값 제외)
THIN_TOTAL_OI = 2000        # 총 OI 가 이보다 작으면 '표본 적음' (2026-12-23: 500 → 2000, 얇은 ETF 노이즈 차단)
TARGET_DTE_LO, TARGET_DTE_HI = 20, 45   # 대표 만기 선택 창(일)
MIN_DTE = 7                 # 0DTE·초단기 만기 제외 최소 잔존일

# 29개 산업군 → 대표 옵션 ETF. 중복 섹터는 같은 ETF를 공유한다.
# 유일 티커 합집합 = 26개 → 만기목록+체인 각 1회 = 최대 52크레딧/일.
#   - 섹터 전용 ETF: XLE·XLB·XLI·ITA·IYT·XLY·XRT·XLP·IHI·XLV·KBE·XLF·IAK·IGV·XLK·
#     SMH·SOXX·IYZ·XLC·XLU·XLRE·SPY·QQQ·IWM·IBIT·EWY
#   - 전용 ETF 가 없는 산업군은 가까운 업종 ETF 공유:
#     comm-services→XLI · autos/durables-apparel/consumer-services→XLY ·
#     staples-retail/food-bev/household→XLP · realestate-mgmt→XLRE · ai→IGV(software 공유)
SECTOR_OPTION_TICKERS: dict[str, list[str]] = {
    "energy": ["XLE"],
    "materials": ["XLB"],
    "capital-goods": ["XLI", "ITA"],
    "comm-services": ["XLI"],
    "transportation": ["IYT"],
    "autos": ["XLY"],
    "durables-apparel": ["XLY"],
    "consumer-services": ["XLY"],
    "disc-retail": ["XRT"],
    "staples-retail": ["XLP"],
    "food-bev": ["XLP"],
    "household": ["XLP"],
    "health-equip": ["IHI"],
    "pharma-biotech": ["XLV"],
    "banks": ["KBE"],
    "financial-services": ["XLF"],
    "insurance": ["IAK"],
    "software": ["IGV"],
    "ai": ["IGV"],
    "tech-hardware": ["XLK"],
    "semiconductors": ["SMH", "SOXX"],
    "telecom": ["IYZ"],
    "media": ["XLC"],
    "utilities": ["XLU"],
    "reits": ["XLRE"],
    "realestate-mgmt": ["XLRE"],
    "macro": ["SPY", "QQQ", "IWM"],
    "crypto": ["IBIT"],
    "korea": ["EWY"],
}


def option_symbols() -> list[str]:
    """매핑에 등장하는 고유 옵션 티커(26개) — 호출 순서 고정."""
    seen, out = set(), []
    for syms in SECTOR_OPTION_TICKERS.values():
        for s in syms:
            if s not in seen:
                seen.add(s)
                out.append(s)
    return out


# 하루 최대 API 호출(=크레딧) 예산: 티커당 만기목록 1 + 체인 1
def daily_call_budget() -> int:
    return 2 * len(option_symbols())


# ---------------------------------------------------------------------------
# HTTP · 캐시
# ---------------------------------------------------------------------------
def _md_get(key: str, path: str, timeout: int = 25) -> tuple[int, dict | None, dict]:
    """MarketData.app GET → (status, json, headers). 키는 헤더에만 사용."""
    url = MD_API + "/" + path
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + key,
        "Accept": "application/json",
        "User-Agent": UA,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            hd = {k.lower(): v for k, v in r.headers.items()}
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001
                data = None
            return r.status, data, hd
    except urllib.error.HTTPError as e:
        raw = e.read()
        hd = {k.lower(): v for k, v in e.headers.items()}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            data = None
        if e.code in (200, 203):
            return e.code, data, hd
        return e.code, data, hd
    except Exception as e:  # noqa: BLE001
        return 0, {"s": "error", "errmsg": str(e)[:200]}, {}


def _quota(hd: dict) -> dict:
    out = {}
    for src, dst in (("x-api-ratelimit-remaining", "remaining"), ("x-api-ratelimit-limit", "limit"),
                     ("x-api-ratelimit-consumed", "consumed"), ("x-api-ratelimit-reset", "reset")):
        v = (hd or {}).get(src)
        if v is not None:
            try:
                out[dst] = int(str(v))
            except (TypeError, ValueError):
                out[dst] = v
    return out


def _cache_path(cache_date: str) -> Path:
    return CACHE_DIR / f"marketdata_options_{cache_date}.json"


def _load_cache(cache_date: str) -> dict:
    p = _cache_path(cache_date)
    if p.exists():
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and isinstance(doc.get("symbols"), dict):
                return doc
        except Exception:  # noqa: BLE001
            pass
    return {"cache_date": cache_date, "symbols": {}, "errors": []}


def _save_cache(doc: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        p = _cache_path(doc["cache_date"])
        temp = p.with_suffix(".tmp")
        temp.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temp.replace(p)
        # 오래된 캐시 정리(최근 7일만 유지)
        cutoff = dt.datetime.strptime(doc["cache_date"], "%Y-%m-%d").date() - dt.timedelta(days=CACHE_KEEP_DAYS)
        for old in CACHE_DIR.glob("marketdata_options_*.json"):
            m = re.search(r"(\d{4}-\d{2}-\d{2})", old.name)
            if m and dt.date.fromisoformat(m.group(1)) < cutoff:
                try:
                    old.unlink()
                except OSError:
                    pass
    except Exception as e:  # noqa: BLE001
        print(f"  ! 옵션 캐시 저장 실패(무시): {str(e)[:120]}", flush=True)


def _prev_weekdays(ref_date: dt.date, n: int = 5) -> list[str]:
    out, d = [], ref_date - dt.timedelta(days=1)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= dt.timedelta(days=1)
    return out


def _is_monthly(exp: str) -> bool:
    """표준 월물 만기: 세 번째 금요일(15~21일 사이 금요일)."""
    try:
        d = dt.date.fromisoformat(exp)
    except ValueError:
        return False
    return d.weekday() == 4 and 15 <= d.day <= 21


def pick_expiration(expirations: list[str], ref_date: dt.date) -> str | None:
    """0DTE 제외 · 20~45일 창의 '가장 가까운 월물(3번째 금요일)' 우선 → 일반 만기 폴백."""
    items: list[tuple[str, int]] = []
    for e in expirations or []:
        try:
            d = dt.date.fromisoformat(str(e)[:10])
        except ValueError:
            continue
        days = (d - ref_date).days
        if days >= MIN_DTE:
            items.append((d.isoformat(), days))
    if not items:
        return None
    window = [x for x in items if TARGET_DTE_LO <= x[1] <= TARGET_DTE_HI]
    monthly = [x for x in window if _is_monthly(x[0])]
    if monthly:
        return sorted(monthly, key=lambda x: x[1])[0][0]
    if window:
        return sorted(window, key=lambda x: x[1])[0][0]
    # 창 밖이면 0DTE 아닌 가장 가까운 만기
    return sorted(items, key=lambda x: x[1])[0][0]


def fetch_expirations(key: str, sym: str, ref_date: dt.date, budget: dict) -> dict:
    """만기 목록 조회(1크레딧). date 없이 실패하면 최근 평일 date 로 폴백."""
    sym_q = urllib.parse.quote(sym)

    def call(path: str):
        budget["calls"] = budget.get("calls", 0) + 1
        st, data, hd = _md_get(key, path)
        q = _quota(hd)
        if q:
            budget["last_headers"] = q
            budget.setdefault("first_headers", q)
        return st, data

    path = f"options/expirations/{sym_q}/"
    st, data = call(path)
    if st in (200, 203) and isinstance(data, dict) and data.get("expirations"):
        return {"ok": True, "expirations": data["expirations"], "status": st, "path": path}
    tried = []
    for d in _prev_weekdays(ref_date, 4):
        if budget.get("calls", 0) >= budget.get("limit", 10 ** 9):
            break
        p2 = f"options/expirations/{sym_q}/?date={d}"
        st2, data2 = call(p2)
        tried.append(d)
        if st2 in (200, 203) and isinstance(data2, dict) and data2.get("expirations"):
            return {"ok": True, "expirations": data2["expirations"], "status": st2, "path": p2, "fallback_date": d}
    return {"ok": False, "status": st, "errmsg": str((data or {}).get("errmsg") or (data or {}).get("s") or "")[:160],
            "tried_dates": tried}


def fetch_chain(key: str, sym: str, expiration: str, ref_date: dt.date, budget: dict) -> dict:
    """선택한 대표 만기 1개의 옵션 체인 조회(1크레딧). 402 면 최근 거래일 date 로 폴백."""
    sym_q = urllib.parse.quote(sym)

    def call(path: str):
        budget["calls"] = budget.get("calls", 0) + 1
        st, data, hd = _md_get(key, path)
        q = _quota(hd)
        if q:
            budget["last_headers"] = q
            budget.setdefault("first_headers", q)
        return st, data

    path = f"options/chain/{sym_q}/?expiration={expiration}"
    st, data = call(path)
    if st in (200, 203) and isinstance(data, dict) and data.get("s") == "ok" and data.get("optionSymbol"):
        return {"ok": True, "status": st, "chain": data, "path": path}
    errmsg = (data or {}).get("errmsg") if isinstance(data, dict) else None
    candidates: list[str] = []
    m = re.search(r"latest available is (\d{4}-\d{2}-\d{2})", str(errmsg or ""))
    if m:
        candidates.append(m.group(1))
    for d in _prev_weekdays(ref_date, 4):
        if d not in candidates:
            candidates.append(d)
    tried = []
    last_err = {"status": st, "errmsg": str(errmsg or (data or {}).get("s") or "")[:160]}
    for d in candidates:
        if budget.get("calls", 0) >= budget.get("limit", 10 ** 9):
            break
        p2 = f"options/chain/{sym_q}/?expiration={expiration}&date={d}"
        st2, data2 = call(p2)
        tried.append(d)
        if st2 in (200, 203) and isinstance(data2, dict) and data2.get("s") == "ok" and data2.get("optionSymbol"):
            return {"ok": True, "status": st2, "chain": data2, "path": p2, "fallback_date": d}
        last_err = {"status": st2, "errmsg": str((data2 or {}).get("errmsg") or "")[:160]}
    return {"ok": False, "status": last_err.get("status"), "errmsg": last_err.get("errmsg"),
            "tried_dates": tried, "path": path}


# ---------------------------------------------------------------------------
# 체인 → 지표
# ---------------------------------------------------------------------------
def _f(v) -> float:
    try:
        x = float(v)
        return x if x == x and x not in (float("inf"), float("-inf")) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _ts_et(ts) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).astimezone(ET)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def parse_chain(chain: dict, sym: str) -> dict | None:
    """MarketData.app 옵션 체인(컬럼 배열) → PCR·평균 IV 지표."""
    if not isinstance(chain, dict) or not isinstance(chain.get("optionSymbol"), list):
        return None
    n = len(chain["optionSymbol"])
    if not n:
        return None
    col = lambda k: chain.get(k) or [None] * n  # noqa: E731
    sides = col("side")
    strikes = col("strike")
    ivs = col("iv")
    ois = col("openInterest")
    vols = col("volume")
    bids = col("bid")
    asks = col("ask")
    spots = chain.get("underlyingPrice") or []
    spot_vals = [_f(x) for x in spots if _f(x) > 0]
    spot = sorted(spot_vals)[len(spot_vals) // 2] if spot_vals else 0.0

    call_oi = put_oi = call_vol = put_vol = 0.0
    legs = []
    for i in range(n):
        side = str(sides[i] or "").lower()
        k = _f(strikes[i])
        iv = _f(ivs[i])
        oi = _f(ois[i])
        vol = _f(vols[i])
        bid = _f(bids[i])
        ask = _f(asks[i])
        if side == "call":
            call_oi += oi
            call_vol += vol
        elif side == "put":
            put_oi += oi
            put_vol += vol
        else:
            continue
        legs.append((side, k, iv, oi, vol, bid, ask))

    pcr_oi = round(put_oi / call_oi, 3) if call_oi > 0 else None
    pcr_vol = round(put_vol / call_vol, 3) if call_vol > 0 else None

    # 평균 IV: 현물 ±5% 행사가 · 유효 IV(0.03~3.0) · 양방향 호가 우선, OI 가중 평균
    near = [l for l in legs if spot > 0 and abs(l[1] - spot) / spot <= NEAR_MONEY_PCT / 100.0]
    valid = [l for l in near if IV_MIN < l[2] < IV_MAX]
    quoted = [l for l in valid if l[5] > 0 and l[6] > 0 and l[6] <= 5.0 * l[5]]
    use = quoted if len(quoted) >= 2 else valid
    avg_iv = None
    iv_used = "quoted" if len(quoted) >= 2 else ("valid" if valid else None)
    if use:
        wsum = sum(l[2] * l[3] for l in use)
        wtot = sum(l[3] for l in use)
        if wtot > 0:
            avg_iv = wsum / wtot
        else:
            avg_iv = sum(l[2] for l in use) / len(use)
    avg_iv_pct = round(avg_iv * 100.0, 1) if avg_iv is not None else None

    dtes = sorted({int(_f(x)) for x in (chain.get("dte") or []) if _f(x) > 0})
    dte = dtes[0] if dtes else None
    exp_ts = (chain.get("expiration") or [None])[0]
    upd_ts = (chain.get("updated") or [None])[0]
    exp_et = _ts_et(exp_ts)
    upd_et = _ts_et(upd_ts)
    expiration = exp_et.strftime("%Y-%m-%d") if exp_et else None
    data_date = upd_et.strftime("%Y-%m-%d") if upd_et else None
    updated_et = upd_et.strftime("%Y-%m-%d %H:%M ET") if upd_et else None

    total_oi = call_oi + put_oi
    thin = total_oi < THIN_TOTAL_OI
    if pcr_oi is None:
        tone, pcr_label = "neutral", "PCR 없음"
    elif thin:
        tone, pcr_label = "neutral", "표본 적음"
    elif pcr_oi >= 1.2:
        tone, pcr_label = "bear", "풋 우위"
    elif pcr_oi <= 0.8:
        tone, pcr_label = "bull", "콜 우위"
    else:
        tone, pcr_label = "neutral", "중립"

    parts = []
    if pcr_oi is not None:
        parts.append(f"풋/콜 OI 비율 {pcr_oi:.2f}({pcr_label})")
    parts.append(f"평균 IV {avg_iv_pct:.1f}%" if avg_iv_pct is not None else "평균 IV —")
    form = (f"{data_date[5:]} 기준·{expiration[5:]} 만기" if data_date and expiration
            else (f"{expiration} 만기" if expiration else "대표 만기"))
    summ = f"{sym} 옵션({form}) — " + " · ".join(parts)
    if thin:
        summ += f" · OI {int(total_oi):,}계약(표본 적음)"

    return {
        "symbol": sym,
        "data_date": data_date,
        "expiration": expiration,
        "dte": dte,
        "updated_et": updated_et,
        "spot": round(spot, 2) if spot else None,
        "legs": n,
        "call_oi": int(call_oi),
        "put_oi": int(put_oi),
        "total_oi": int(total_oi),
        "call_volume": int(call_vol),
        "put_volume": int(put_vol),
        "pcr_oi": pcr_oi,
        "pcr_volume": pcr_vol,
        "avg_iv_pct": avg_iv_pct,
        "iv_samples": len(use),
        "iv_basis": iv_used,
        "iv_band_pct": NEAR_MONEY_PCT,
        "thin": thin,
        "thin_threshold": THIN_TOTAL_OI,
        "tone": tone,
        "pcr_label": pcr_label,
        "summary": summ,
    }


# ---------------------------------------------------------------------------
# 수집 본체
# ---------------------------------------------------------------------------
def collect_option_flows(sectors: list[dict], prev_options: dict | None = None) -> dict:
    """29개 산업군 옵션 수급 수집 → {'updated_at','sectors','symbols','errors',...}.

    sectors: SECTORS 정의(각 항목 id). prev_options: 이전 sectors.json 의 smart_money.options 맵.
    """
    t0 = time.time()
    now = dt.datetime.now(KST)
    ref_date = dt.datetime.now(ET).date()
    cache_date = now.strftime("%Y-%m-%d")
    key = os.environ.get(KEY_ENV)  # 보안: 환경변수 이름으로만 읽는다(출력·저장 금지)
    prev_options = prev_options or {}
    errors: list[str] = []
    syms_all = option_symbols()
    out = {
        "updated_at": now.isoformat(timespec="seconds"),
        "cache_date": cache_date,
        "source": "MarketData.app — 만기목록(/options/expirations) → 대표 월물 1개 만기 체인(/options/chain?expiration=) · 풋/콜 PCR·평균 IV",
        "api_key_available": bool(key),
        "cache_hit": False,
        "api_calls": 0,
        "daily_call_budget": daily_call_budget(),
        "unique_symbols": len(syms_all),
        "symbols": {},
        "sectors": {},
        "errors": errors,
    }

    def build_sectors(sym_stats: dict) -> None:
        for sec in sectors:
            sid = sec.get("id")
            syms = SECTOR_OPTION_TICKERS.get(sid) or []
            stats = [sym_stats[s] for s in syms if sym_stats.get(s)]
            if stats:
                primary = dict(stats[0])
                primary["symbols"] = syms
                primary["related"] = [
                    {k: st.get(k) for k in ("symbol", "pcr_oi", "pcr_volume", "avg_iv_pct", "tone", "pcr_label")}
                    for st in stats[1:]
                ]
                out["sectors"][sid] = primary
            elif prev_options.get(sid):
                # 이번 수집 실패 → 이전 수집값 그대로 유지(안전 폴백)
                out["sectors"][sid] = prev_options[sid]

    # 오늘 날짜 캐시를 먼저 읽는다 — 키가 없어도 오늘 캐시가 온전하면 캐시로 지표를 재계산한다
    # (크레딧 0. 같은 날 other 실행이 이미 받아 둔 체인을 그대로 활용).
    cache = _load_cache(cache_date)
    need = [s for s in syms_all if s not in (cache.get("symbols") or {})]
    if not key and need:
        errors.append("no_api_key")
        print("  · 옵션 수급: MARKETDATA_API_KEY 없음 — 이전 수집값으로 폴백(API 호출 0)", flush=True)
        build_sectors({})
        out["elapsed_s"] = round(time.time() - t0, 1)
        return out
    if not key and not need:
        print(f"  · 옵션 수급: MARKETDATA_API_KEY 없음 · 오늘 캐시({cache_date}) 26개 ETF 완전 재사용 — API 호출 0으로 재계산",
              flush=True)
    out["cache_hit"] = len(need) == 0
    budget = {"calls": 0, "limit": daily_call_budget()}
    if need:
        print(f"  · 옵션 수급 MarketData.app: {len(need)}/{len(syms_all)}개 ETF · 만기목록→대표 월물 체인"
              f" (캐시 {cache_date} · 하루 예산 {budget['limit']}회)", flush=True)
        for sym in need:
            if budget["calls"] >= budget["limit"]:
                errors.append(f"budget_reached:{sym}")
                break
            rec: dict = {"fetched_at": now.isoformat(timespec="seconds")}
            exp_res = fetch_expirations(key, sym, ref_date, budget)
            if not exp_res.get("ok"):
                rec.update({"ok": False, "status": exp_res.get("status"),
                            "errmsg": f"expirations: {str(exp_res.get('errmsg') or '')[:140]}"})
                cache.setdefault("symbols", {})[sym] = rec
                errors.append(f"{sym}:expirations:{rec['errmsg'][:90]}")
                print(f"    ! {sym:<5} 만기목록 실패(무시): HTTP {exp_res.get('status')} {rec['errmsg'][:100]}", flush=True)
                continue
            exp = pick_expiration(exp_res.get("expirations") or [], ref_date)
            if not exp:
                rec.update({"ok": False, "status": 404, "errmsg": "no expiration >= MIN_DTE"})
                cache.setdefault("symbols", {})[sym] = rec
                errors.append(f"{sym}:no_expiration")
                continue
            rec["expirations_path"] = exp_res.get("path")
            rec["chosen_expiration"] = exp
            if budget["calls"] >= budget["limit"]:
                errors.append(f"budget_reached:{sym}")
                cache.setdefault("symbols", {})[sym] = {"ok": False, "status": 0,
                                                         "errmsg": "daily budget reached before chain", "chosen_expiration": exp}
                break
            ch_res = fetch_chain(key, sym, exp, ref_date, budget)
            if ch_res.get("ok"):
                rec.update({"ok": True, "status": ch_res.get("status"), "path": ch_res.get("path"),
                            "chain": ch_res.get("chain")})
                print(f"    · {sym:<5} 만기 {exp} 체인 {len(ch_res['chain'].get('optionSymbol') or [])}레그 수집", flush=True)
            else:
                rec.update({"ok": False, "status": ch_res.get("status"),
                            "errmsg": str(ch_res.get("errmsg") or "")[:160], "tried_dates": ch_res.get("tried_dates")})
                errors.append(f"{sym}:chain:{rec['errmsg'][:90]}")
                print(f"    ! {sym:<5} 체인({exp}) 실패(무시): HTTP {ch_res.get('status')} {rec['errmsg'][:100]}", flush=True)
            cache.setdefault("symbols", {})[sym] = rec
        cache["updated_at"] = now.isoformat(timespec="seconds")
        cache["last_headers"] = budget.get("last_headers") or {}
        cache["first_headers"] = budget.get("first_headers") or {}
        cache["api_calls"] = int(cache.get("api_calls") or 0) + int(budget.get("calls") or 0)
        cache["errors"] = errors
        _save_cache(cache)
    out["api_calls"] = int(budget.get("calls") or 0)
    out["quota_headers_first"] = budget.get("first_headers") or cache.get("first_headers") or {}
    out["quota_headers_last"] = budget.get("last_headers") or cache.get("last_headers") or {}

    # 캐시(오늘 날짜)에서 지표 재계산 — 같은 날 재실행 시 API 0회
    sym_stats: dict[str, dict] = {}
    ok_n = fail_n = 0
    for sym in syms_all:
        rec = (cache.get("symbols") or {}).get(sym)
        if not rec:
            continue
        if rec.get("ok") and rec.get("chain"):
            st = parse_chain(rec["chain"], sym)
            if st:
                st["chosen_expiration"] = rec.get("chosen_expiration")
                out["symbols"][sym] = st
                sym_stats[sym] = st
                ok_n += 1
                continue
        fail_n += 1
        if rec.get("errmsg"):
            e = f"{sym}:{rec.get('status')}:{str(rec.get('errmsg'))[:80]}"
            if e not in errors:
                errors.append(e)
    build_sectors(sym_stats)
    for sec in sectors:
        sid = sec.get("id")
        o = out["sectors"].get(sid)
        if not o:
            continue
        print(f"  · 📈 옵션 {sec.get('icon', '')} {sec.get('name', sid):<10} {o.get('summary', '')}", flush=True)
    print(f"[옵션 수급] {len(out['sectors'])}개 산업군 · ETF {ok_n}/{len(syms_all)} 성공"
          f"{f' · 실패 {fail_n}' if fail_n else ''} · API 호출 {out['api_calls']}회"
          f"{' (오늘 캐시 재사용)' if out['cache_hit'] else ''} · {time.time() - t0:.1f}s", flush=True)
    out["elapsed_s"] = round(time.time() - t0, 1)
    return out
