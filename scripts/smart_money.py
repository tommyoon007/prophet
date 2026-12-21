#!/usr/bin/env python3
"""🔮 예언자 — 무료 수급·실적 지표 수집 (스마트머니)

완전 무료 공개 데이터만 사용한다. 외부 API 실패는 모두 안전하게 건너뛰고, 예언자 본체
수집·그래프·날씨 계산이 멈추지 않도록 한다.

  1) SEC EDGAR Form 4 (내부자 매수/매도)
     - https://www.sec.gov/files/company_tickers.json 로 티커 → CIK 매핑
     - https://data.sec.gov/submissions/CIK##########.json 에서 최근 30일 Form 4 공시 목록
     - 각 공시 원문 XML(https://www.sec.gov/Archives/edgar/data/...)의 nonDerivativeTransaction
       중 시장 매수(P)·매도(S) 코드만 집계 (RSU 지급 A·세금 원천징수 F·옵션 행사 M 등은 제외)
     - SEC 공정 사용(최대 10 req/s)을 지켜 요청 간 0.12초 간격 + User-Agent 연락처 설정

  2) 섹터 대표 ETF·대표종목 자금 흐름 근사치 (Chaikin Money Flow 방식)
     - 일봉 고가/저가/종가/거래량으로 20일 누적 달러 자금 흐름(유입−유출)을 근사
     - flow_ratio_20d_pct = 누적 부호화 달러거래대금 / 누적 달러거래대금 × 100 (−100~+100)
     - volume_ratio_20d = 최근 20일 평균 거래량 / 최근 60일 평균 거래량
     - 주요 ETF(XLK·XLF·XLE·XLV·XLI·ITA·SOXX·IBIT 등)는 별도 etf_flows 표로도 저장

  3) 최근 1개월 애널리스트 목표가·등급 변화 + 실적 서프라이즈 (yfinance 무료)
     - earnings_history: 최근 분기 EPS 서프라이즈(%), 최근 4분기 평균·비트 건수
     - analyst_price_targets: 컨센서스 목표가·현재가 여력
     - upgrades_downgrades: 최근 30일 상향/하향 등급 변경, 목표가 상향/하향, 평균 목표가 변화율
       (최근 30일 행이 전혀 없으면 '가장 최신 기록 기준 30일 창'으로 폴백하고 window_fallback=true 로 표시)

  4) 섹터 대표 ETF 옵션 체인 수급 — PCR·평균 IV (MarketData.app, options_flow.py)
     - 만기목록(/v1/options/expirations/{SYM}/) → 0DTE 제외 20~45일 대표 월물 1개 선택
       → 그 expiration 만 체인 조회(/v1/options/chain/{SYM}/?expiration=YYYY-MM-DD)
     - 풋/콜 미결제약정 비율(PCR)·거래량 비율, 평균 내재변동성(IV), OI·거래량 합계
     - 유니크 ETF 26개 × 2크레딧 = 최대 52크레딧/일, scripts/.cache/ 하루 캐시
     - MARKETDATA_API_KEY 없으면 이전 수집값/None 으로 안전 폴백(에러 없음)

사용: update_data.py 가 Market(시세·거래량) 과 SECTORS 를 넘겨 collect_smart_money() 를 호출하고,
      결과를 data/sectors.json 각 섹터의 smart_money 필드와 data/forecast_history.json 스냅샷에 저장한다.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import gzip
import json
import math
import re
import time
import urllib.request
import xml.etree.ElementTree as ET

from options_flow import collect_option_flows

SEC_UA = "ProphetSmartMoney/1.0 (tommyoon007@gmail.com)"
SEC_SLEEP = 0.12  # 공정 사용(최대 10 req/s)보다 여유 있게
SEC_TIMEOUT = 20
FORM4_WINDOW_DAYS = 30
MAX_DETAILS_PER_TICKER = 12
YF_MAX_WORKERS = 8

# 주요 섹터 ETF — 자금 흐름 근사치를 별도 etf_flows 표로도 저장
KEY_ETF_FLOWS = [
    "XLK", "XLF", "XLE", "XLV", "XLI", "ITA", "SOXX", "IBIT", "SMH",
    "XLY", "XLP", "XLB", "XLU", "XLRE", "XRT", "IGV", "KBE", "IYT", "XLC",
    "SPY", "QQQ", "IWM",
]

_sec_last = [0.0]
_cik_map_cache: dict[str, str] | None = None


# ---------------------------------------------------------------------------
# 공통 유틸
# ---------------------------------------------------------------------------
def _r(v, n=2):
    try:
        if v is None:
            return None
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return None
        return round(f, n)
    except (TypeError, ValueError):
        return None


def _norm_ticker(t: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(t or "").upper())


def _sec_get(url: str, timeout: int = SEC_TIMEOUT) -> bytes:
    wait = _sec_last[0] + SEC_SLEEP - time.time()
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={
        "User-Agent": SEC_UA,
        "Accept-Encoding": "gzip, deflate",
        "Accept": "application/json, application/xml, text/xml, */*",
    })
    _sec_last[0] = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw


# ---------------------------------------------------------------------------
# 1) SEC EDGAR Form 4 — 내부자 매수(P) / 매도(S)
# ---------------------------------------------------------------------------
def _cik_map() -> dict[str, str]:
    global _cik_map_cache
    if _cik_map_cache is not None:
        return _cik_map_cache
    m: dict[str, str] = {}
    try:
        data = json.loads(_sec_get("https://www.sec.gov/files/company_tickers.json").decode("utf-8"))
        for row in (data.values() if isinstance(data, dict) else []):
            if not isinstance(row, dict):
                continue
            t = _norm_ticker(row.get("ticker"))
            cik = str(row.get("cik_str") or "").strip()
            if t and cik.isdigit():
                m[t] = cik.zfill(10)
    except Exception as e:  # noqa: BLE001
        print(f"  ! SEC 티커→CIK 목록 실패: {str(e)[:120]}", flush=True)
    _cik_map_cache = m
    return m


def _local(tag: str) -> str:
    return tag.split("}")[-1]


def _form4_filings(cik: str, since: str) -> list[dict]:
    raw = _sec_get(f"https://data.sec.gov/submissions/CIK{cik}.json")
    d = json.loads(raw.decode("utf-8"))
    rec = (d.get("filings") or {}).get("recent") or {}
    forms = rec.get("form") or []
    dates = rec.get("filingDate") or []
    accs = rec.get("accessionNumber") or []
    docs = rec.get("primaryDocument") or []
    out = []
    for i, form in enumerate(forms):
        if form != "4":
            continue
        fd = dates[i] if i < len(dates) else ""
        if fd < since:
            continue
        out.append({
            "date": fd,
            "accession": accs[i] if i < len(accs) else "",
            "doc": docs[i] if i < len(docs) else "",
        })
    return out


def _parse_form4(cik: str, accession: str, doc: str) -> list[tuple[str, float]] | None:
    """Form 4 원문 XML 에서 nonDerivativeTransaction (transactionCode, shares) 목록."""
    name = str(doc or "").split("/")[-1]
    if not name.endswith(".xml") or not accession:
        return None
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{name}"
    raw = _sec_get(url)
    root = ET.fromstring(raw)
    rows: list[tuple[str, float]] = []
    for el in root.iter():
        if _local(el.tag) != "nonDerivativeTransaction":
            continue
        code = None
        shares = 0.0
        for sub in el.iter():
            tag = _local(sub.tag)
            if tag == "transactionCode" and sub.text:
                code = sub.text.strip().upper()
            elif tag == "transactionShares":
                for v in sub.iter():
                    if _local(v.tag) == "value" and v.text:
                        try:
                            shares = float(str(v.text).replace(",", ""))
                        except ValueError:
                            shares = 0.0
        if code:
            rows.append((code, shares))
    return rows


def collect_insider_all(tickers: list[str], days: int = FORM4_WINDOW_DAYS) -> dict:
    """미국 상장 티커들의 최근 N일 Form 4 내부자 P/S 거래를 티커별로 집계."""
    cmap = _cik_map()
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    out: dict[str, dict] = {}
    errors = 0
    for sym in sorted(set(tickers)):
        cik = cmap.get(_norm_ticker(sym))
        if not cik:
            out[sym] = {"ticker": sym, "cik": None, "available": False,
                        "error": "SEC CIK 없음 (비미국 상장 또는 ETF)"}
            continue
        try:
            filings = _form4_filings(cik, since)
        except Exception as e:  # noqa: BLE001
            errors += 1
            out[sym] = {"ticker": sym, "cik": cik, "available": False,
                        "error": f"submissions: {str(e)[:100]}"}
            continue
        buys = sells = 0
        buy_shares = sell_shares = 0.0
        other = 0
        parsed = 0
        for f in filings[:MAX_DETAILS_PER_TICKER]:
            try:
                rows = _parse_form4(cik, f["accession"], f["doc"])
            except Exception:  # noqa: BLE001
                continue
            if rows is None:
                continue
            parsed += 1
            for code, sh in rows:
                if code == "P":
                    buys += 1
                    buy_shares += sh
                elif code == "S":
                    sells += 1
                    sell_shares += sh
                else:
                    other += 1
        if buys == 0 and sells == 0:
            verdict = "거래 없음"
            tone = "none"
        elif buys > sells:
            verdict = "순매수"
            tone = "buy"
        elif sells > buys:
            verdict = "순매도"
            tone = "sell"
        else:
            verdict = "혼재"
            tone = "mixed"
        out[sym] = {
            "ticker": sym,
            "cik": cik,
            "available": True,
            "form4_filings": len(filings),
            "parsed_filings": parsed,
            "sampled": len(filings) > parsed,
            "buy_count": buys,
            "sell_count": sells,
            "buy_shares": int(round(buy_shares)),
            "sell_shares": int(round(sell_shares)),
            "net_shares": int(round(buy_shares - sell_shares)),
            "other_tx": other,
            "verdict": verdict,
            "tone": tone,
        }
    print(f"  · SEC Form 4: {len(out)}종목 조회 · {since}~{today} · 오류 {errors}", flush=True)
    return {"since": since, "until": today, "tickers": out, "errors": errors}


def aggregate_insider(sym_stats: list[dict]) -> dict | None:
    rows = [r for r in (sym_stats or []) if isinstance(r, dict) and r.get("available")]
    if not rows:
        return None
    buys = sum(r.get("buy_count") or 0 for r in rows)
    sells = sum(r.get("sell_count") or 0 for r in rows)
    buy_sh = sum(r.get("buy_shares") or 0 for r in rows)
    sell_sh = sum(r.get("sell_shares") or 0 for r in rows)
    filings = sum(r.get("form4_filings") or 0 for r in rows)
    ratio = round(buys / sells, 2) if sells else None
    if buys == 0 and sells == 0:
        verdict, tone = "거래 없음", "none"
        summary = f"최근 30일 내부자 Form 4 매매 없음 (미국 종목 {len(rows)}개 조회)"
    elif buys > sells:
        verdict, tone = "순매수", "buy"
        summary = f"임원 내부자 매수 {buys}건 · 매도 {sells}건 (비율 {ratio if ratio is not None else '매수만'}) — 순매수 우위"
    elif sells > buys:
        verdict, tone = "순매도", "sell"
        summary = f"임원 내부자 매수 {buys}건 · 매도 {sells}건 (비율 {ratio}) — 순매도 우위"
    else:
        verdict, tone = "혼재", "mixed"
        summary = f"임원 내부자 매수 {buys}건 · 매도 {sells}건 (균형)"
    return {
        "available": True,
        "tickers_checked": len(rows),
        "filings": filings,
        "buy_count": buys,
        "sell_count": sells,
        "buy_sell_ratio": ratio,
        "buy_shares": int(buy_sh),
        "sell_shares": int(sell_sh),
        "net_shares": int(buy_sh - sell_sh),
        "net_buying": (buys > sells) if (buys or sells) else None,
        "verdict": verdict,
        "tone": tone,
        "buy_tickers": [r["ticker"] for r in rows if (r.get("buy_count") or 0) > 0],
        "sell_tickers": [r["ticker"] for r in rows if (r.get("sell_count") or 0) > 0],
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# 2) ETF / 대표종목 자금 흐름 근사치 (Chaikin Money Flow)
# ---------------------------------------------------------------------------
def flow_from_hist(h: dict | None, days: int = 20) -> dict | None:
    if not isinstance(h, dict):
        return None
    closes = h.get("closes") or []
    vols = h.get("volumes") or []
    highs = h.get("highs") or []
    lows = h.get("lows") or []
    n = len(closes)
    if n < days + 2 or len(vols) < n:
        return None
    signed = 0.0
    total = 0.0
    used = 0
    for i in range(n - days, n):
        c = closes[i]
        v = vols[i] if i < len(vols) else None
        if c is None or v is None or v <= 0:
            continue
        hi = highs[i] if i < len(highs) else None
        lo = lows[i] if i < len(lows) else None
        if hi is not None and lo is not None and hi > lo:
            mfm = ((c - lo) - (hi - c)) / (hi - lo)  # −1(고가 마감·유출) ~ +1(저가 마감·유입)
        else:
            prev = closes[i - 1]
            mfm = 1.0 if c >= prev else -1.0
        dv = c * v
        signed += mfm * dv
        total += dv
        used += 1
    if used == 0 or total <= 0:
        return None
    ratio = signed / total * 100.0
    # 거래량 비율: 최근 20일 평균 / 직전 60일 평균
    def avg_vol(a, b):
        seg = [v for v in vols[a:b] if v is not None]
        return sum(seg) / len(seg) if seg else None
    v20 = avg_vol(n - days, n)
    v60 = avg_vol(max(0, n - days - 60), max(1, n - days))
    vol_ratio = (v20 / v60) if (v20 and v60) else None
    price_20 = (closes[-1] / closes[-1 - days] - 1) * 100 if closes[-1 - days] else None
    flow_b = signed / 1e9
    direction = "유입" if ratio >= 3 else ("유출" if ratio <= -3 else "중립")
    tone = "buy" if ratio >= 3 else ("sell" if ratio <= -3 else "mixed")
    return {
        "window_days": days,
        "used_days": used,
        "flow_20d_usd_b": _r(flow_b, 3),
        "flow_ratio_20d_pct": _r(ratio, 1),
        "volume_ratio_20d": _r(vol_ratio, 2),
        "price_20d_pct": _r(price_20, 1),
        "direction": direction,
        "tone": tone,
        "as_of": h.get("dates", [None])[-1] if h.get("dates") else None,
    }


def fmt_usd_b(v: float | None) -> str:
    if v is None:
        return "—"
    sign = "+" if v > 0 else ("−" if v < 0 else "")
    return f"{sign}${abs(v):.2f}B"


def _flow_summary(sym: str, f: dict | None) -> str:
    if not f:
        return f"{sym} 자금 흐름 데이터 없음"
    fb_txt = fmt_usd_b(f.get("flow_20d_usd_b"))
    return (f"{sym} 20일 자금 {fb_txt} ({f.get('direction')} {f.get('flow_ratio_20d_pct'):+.1f}%)"
            f" · 거래량 {f.get('volume_ratio_20d', 0) or 0:.2f}x · 가격 {f.get('price_20d_pct'):+.1f}%")


# ---------------------------------------------------------------------------
# 3) yfinance — 실적 서프라이즈 · 애널리스트 목표가/등급 변화
# ---------------------------------------------------------------------------
def _yf_extras(sym: str) -> dict:
    import yfinance as yf  # noqa: PLC0415

    out: dict = {"ticker": sym, "earnings": None, "analyst": None, "error": None}
    try:
        t = yf.Ticker(sym)
    except Exception as e:  # noqa: BLE001
        out["error"] = f"ticker: {str(e)[:80]}"
        return out

    # --- 실적 서프라이즈 ---
    try:
        eh = t.earnings_history
        if eh is not None and len(eh):
            rows = []
            for q, row in eh.iterrows():
                try:
                    sp = row.get("surprisePercent")
                    if sp is None or (isinstance(sp, float) and math.isnan(sp)):
                        continue
                    rows.append((str(q)[:10], float(sp) * 100.0))
                except Exception:  # noqa: BLE001
                    continue
            if rows:
                rows.sort(key=lambda x: x[0])
                last4 = rows[-4:]
                latest = rows[-1]
                avg4 = sum(v for _, v in last4) / len(last4)
                beats = sum(1 for _, v in last4 if v > 0)
                out["earnings"] = {
                    "quarter": latest[0],
                    "surprise_pct": _r(latest[1], 2),
                    "avg4_surprise_pct": _r(avg4, 2),
                    "quarters": len(last4),
                    "beats": beats,
                }
    except Exception as e:  # noqa: BLE001
        out["error"] = f"earnings: {str(e)[:80]}"

    # --- 애널리스트 목표가 · 등급/목표가 변경 ---
    try:
        apt = t.analyst_price_targets or {}
        ud = t.upgrades_downgrades
        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        rows = []
        if ud is not None and len(ud):
            for idx, row in ud.iterrows():
                try:
                    d = idx.to_pydatetime() if hasattr(idx, "to_pydatetime") else idx
                    if getattr(d, "tzinfo", None) is not None:
                        d = d.replace(tzinfo=None)
                    if (now - d).days > 90:
                        continue
                    action = str(row.get("Action") or "").strip().lower()
                    pt_action = str(row.get("priceTargetAction") or "").strip().lower()
                    cur_pt = row.get("currentPriceTarget")
                    prior_pt = row.get("priorPriceTarget")
                    try:
                        cur_pt = float(cur_pt) if cur_pt is not None and not (isinstance(cur_pt, float) and math.isnan(cur_pt)) else None
                    except (TypeError, ValueError):
                        cur_pt = None
                    try:
                        prior_pt = float(prior_pt) if prior_pt is not None and not (isinstance(prior_pt, float) and math.isnan(prior_pt)) else None
                    except (TypeError, ValueError):
                        prior_pt = None
                    rows.append({
                        "date": d.strftime("%Y-%m-%d"),
                        "action": action,
                        "pt_action": pt_action,
                        "cur": cur_pt,
                        "prior": prior_pt,
                    })
                except Exception:  # noqa: BLE001
                    continue
        mean_tgt = apt.get("mean")
        cur_px = apt.get("current")
        upside = ((float(mean_tgt) / float(cur_px) - 1) * 100) if (mean_tgt and cur_px) else None
        rows.sort(key=lambda x: x["date"])
        out["analyst"] = {
            "consensus_target": _r(mean_tgt, 2),
            "consensus_upside_pct": _r(upside, 1),
            "latest_action_date": rows[-1]["date"] if rows else None,
            "_rows": rows,
        }
    except Exception as e:  # noqa: BLE001
        out["error"] = (out.get("error") or "") + f" analyst: {str(e)[:80]}"
    return out


def _window_stats(rows: list[dict], start: str, end: str) -> dict:
    sel = [r for r in rows if start <= r["date"] <= end]
    up = sum(1 for r in sel if r.get("action") == "up")
    down = sum(1 for r in sel if r.get("action") == "down")
    pt_up = sum(1 for r in sel if r.get("pt_action") in ("raises", "up") or
                (r.get("cur") and r.get("prior") and r["cur"] > r["prior"]))
    pt_down = sum(1 for r in sel if r.get("pt_action") in ("lowers", "down") or
                  (r.get("cur") and r.get("prior") and r["cur"] < r["prior"]))
    changes = []
    for r in sel:
        cur, prior = r.get("cur"), r.get("prior")
        if cur and prior and prior > 0 and cur > 0:
            changes.append((cur / prior - 1) * 100.0)
    return {
        "actions": len(sel),
        "up": up,
        "down": down,
        "pt_raises": pt_up,
        "pt_lowers": pt_down,
        "target_revisions": len(changes),
        "target_change_pct": _r(sum(changes) / len(changes), 2) if changes else None,
        "up_down_ratio": _r(up / down, 2) if down else (float(up) if up else None),
    }


def aggregate_analyst(extras: list[dict], days: int = 30) -> dict | None:
    items = [e.get("analyst") for e in (extras or []) if isinstance(e, dict) and e.get("analyst")]
    if not items:
        return None
    today = dt.datetime.now(dt.timezone.utc).date()
    w_start = (today - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    w_end = today.strftime("%Y-%m-%d")
    all_rows = []
    for a in items:
        all_rows.extend(a.get("_rows") or [])
    st = _window_stats(all_rows, w_start, w_end)
    fallback = False
    if st["actions"] == 0 and all_rows:
        latest = max(r["date"] for r in all_rows)
        try:
            ld = dt.datetime.strptime(latest, "%Y-%m-%d").date()
            f_start = (ld - dt.timedelta(days=days)).strftime("%Y-%m-%d")
            st = _window_stats(all_rows, f_start, latest)
            w_start, w_end = f_start, latest
            fallback = True
        except Exception:  # noqa: BLE001
            pass
    ups = [a.get("consensus_upside_pct") for a in items if a.get("consensus_upside_pct") is not None]
    cons_up = sum(ups) / len(ups) if ups else None
    if st["actions"] == 0:
        summary = "최근 30일 애널리스트 등급·목표가 변경 없음"
    else:
        tc = st.get("target_change_pct")
        summary = (f"{'최신 기록 기준 ' if fallback else ''}{days}일 상향 {st['up']} · 하향 {st['down']}"
                   f" (비율 {st['up_down_ratio'] if st['up_down_ratio'] is not None else '—'})"
                   f" · 목표가 변경 {st['target_revisions']}건 평균 {tc:+.2f}%" if tc is not None else
                   f"{'최신 기록 기준 ' if fallback else ''}{days}일 상향 {st['up']} · 하향 {st['down']}")
    out = {
        "available": True,
        "tickers_checked": len(items),
        "window_days": days,
        "window_start": w_start,
        "window_end": w_end,
        "window_fallback": fallback,
        "actions": st["actions"],
        "up": st["up"],
        "down": st["down"],
        "up_down_ratio": _r(st["up_down_ratio"], 2),
        "pt_raises": st["pt_raises"],
        "pt_lowers": st["pt_lowers"],
        "target_revisions": st["target_revisions"],
        "target_change_pct": st["target_change_pct"],
        "consensus_upside_pct": _r(cons_up, 1),
        "summary": summary,
    }
    return out


def aggregate_earnings(extras: list[dict]) -> dict | None:
    rows = [e.get("earnings") for e in (extras or []) if isinstance(e, dict) and e.get("earnings")]
    if not rows:
        return None
    surps = [r["surprise_pct"] for r in rows if r.get("surprise_pct") is not None]
    if not surps:
        return None
    # 적자·턴어라운드 분기의 극단치(예: EPS 추정치 ≈0)는 ±100%로 완화해 섹터 평균이 왜곡되지 않게 한다
    capped = [max(-100.0, min(100.0, v)) for v in surps]
    avg = sum(capped) / len(capped)
    avg4 = [max(-100.0, min(100.0, r["avg4_surprise_pct"])) for r in rows if r.get("avg4_surprise_pct") is not None]
    beats = sum(1 for r in rows if (r.get("surprise_pct") or 0) > 0)
    total = len(surps)
    ss = sorted(capped)
    med = ss[len(ss) // 2] if len(ss) % 2 else (ss[len(ss) // 2 - 1] + ss[len(ss) // 2]) / 2
    return {
        "available": True,
        "tickers_checked": total,
        "beat_count": beats,
        "total": total,
        "beat_ratio_pct": _r(beats / total * 100, 1) if total else None,
        "avg_surprise_pct": _r(avg, 2),
        "median_surprise_pct": _r(med, 2),
        "avg4_surprise_pct": _r(sum(avg4) / len(avg4), 2) if avg4 else None,
        "max_surprise_pct": _r(max(surps), 2),
        "min_surprise_pct": _r(min(surps), 2),
        "winsorized_pct": "±100%",
        "summary": f"최근 분기 실적 서프라이즈 평균 {avg:+.1f}% · 비트 {beats}/{total}",
    }


# ---------------------------------------------------------------------------
# 수집 오케스트레이션
# ---------------------------------------------------------------------------
def _per_ticker_analyst_30d(extras: list[dict], days: int = 30) -> dict[str, dict]:
    today = dt.datetime.now(dt.timezone.utc).date()
    w_start = (today - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    w_end = today.strftime("%Y-%m-%d")
    out = {}
    for e in extras or []:
        sym = e.get("ticker")
        a = e.get("analyst")
        if not sym or not a:
            continue
        st = _window_stats(a.get("_rows") or [], w_start, w_end)
        out[sym] = {
            "actions_30d": st["actions"],
            "up_30d": st["up"],
            "down_30d": st["down"],
            "pt_raises_30d": st["pt_raises"],
            "pt_lowers_30d": st["pt_lowers"],
            "target_change_pct_30d": st["target_change_pct"],
            "target_revisions_30d": st["target_revisions"],
            "consensus_upside_pct": a.get("consensus_upside_pct"),
            "latest_action_date": a.get("latest_action_date"),
        }
    return out


def collect_smart_money(mk, sectors: list[dict], days: int = FORM4_WINDOW_DAYS,
                        key_etfs: list[str] | None = None,
                        prev_options: dict | None = None) -> dict:
    """mk: Market(hist·info), sectors: SECTORS 정의 목록 → 섹터별 smart_money + etf_flows.

    prev_options: 이전 sectors.json 의 섹터별 smart_money.options (키 없음·실패 시 폴백).
    """
    t0 = time.time()
    key_etfs = key_etfs or KEY_ETF_FLOWS
    # 섹터별 미국 상장 개별주 추출 (ETF·지수·선물·암호화폐·한국 종목 제외)
    sec_equities: dict[str, list[str]] = {}
    all_eq: set[str] = set()
    for sec in sectors:
        sid = sec["id"]
        eq = []
        for sym in sec.get("tickers") or []:
            if sym.startswith("^") or sym.endswith(".KS") or sym.endswith(".KQ") or "-USD" in sym:
                continue
            inf = (mk.info.get(sym) or {}) if hasattr(mk, "info") else {}
            qt = inf.get("quoteType")
            if qt in (None, "EQUITY", "ADR"):
                eq.append(sym)
            elif qt == "EQUITY":
                eq.append(sym)
        # quote_type 이 EQUITY 로 확인된 것만 남긴다(정보 실패 시 CIK 맵으로 보완)
        sec_equities[sid] = eq
        all_eq.update(eq)

    # CIK 가 있는 종목만 SEC 조회 (ETF·외국기업은 건너뜀)
    cmap = _cik_map()
    sec_eq_with_cik = {sid: [s for s in eqs if _norm_ticker(s) in cmap] for sid, eqs in sec_equities.items()}
    all_with_cik = sorted({s for v in sec_eq_with_cik.values() for s in v})

    insider_all: dict = {"since": None, "until": None, "tickers": {}, "errors": 0}
    if all_with_cik:
        try:
            insider_all = collect_insider_all(all_with_cik, days=days)
        except Exception as e:  # noqa: BLE001
            print(f"  ! SEC 내부자 수집 실패(무시): {str(e)[:140]}", flush=True)

    # yfinance 실적·애널리스트 (SEC 조회 대상과 같은 미국 개별주 + 한국 대형주 제외)
    extras: dict[str, dict] = {}
    if all_with_cik:
        try:
            with cf.ThreadPoolExecutor(max_workers=YF_MAX_WORKERS) as ex:
                for res in ex.map(_yf_extras, all_with_cik):
                    if res and res.get("ticker"):
                        extras[res["ticker"]] = res
        except Exception as e:  # noqa: BLE001
            print(f"  ! yfinance 실적·애널리스트 실패(무시): {str(e)[:140]}", flush=True)
    per_analyst_30d = _per_ticker_analyst_30d(list(extras.values()), days=days)

    # ---- 4) ETF 옵션 체인 수급 (PCR·평균 IV) — MarketData.app, 하루 1회·1일 캐시 ----
    opt_doc: dict = {"updated_at": None, "sectors": {}, "errors": [], "cache_hit": False, "api_calls": 0}
    try:
        opt_doc = collect_option_flows(sectors, prev_options=prev_options or {})
    except Exception as e:  # noqa: BLE001
        print(f"  ! 옵션 수급 수집 실패(무시): {str(e)[:140]}", flush=True)
    opt_sectors = opt_doc.get("sectors") or {}

    out_sectors: dict[str, dict] = {}
    errors: list[str] = []
    for sec in sectors:
        sid = sec["id"]
        eqs = sec_equities.get(sid) or []
        eqs_cik = sec_eq_with_cik.get(sid) or []
        ins_rows = [(insider_all.get("tickers") or {}).get(s) for s in eqs_cik]
        insider = aggregate_insider([r for r in ins_rows if r and r.get("available")])
        ex_rows = [extras[s] for s in eqs_cik if s in extras]
        earnings = aggregate_earnings(ex_rows)
        analyst = aggregate_analyst(ex_rows, days=days)

        # 자금 흐름: ETF 가 있으면 ETF 우선(암호화폐 현물 거래량·개별주 왜곡 방지), 없으면 대표 primary
        etf_cands = [s for s in (sec.get("tickers") or [])
                     if ((mk.info.get(s) or {}).get("quoteType") == "ETF")]
        flow_sym = None
        flow = None
        cands = etf_cands + [sec.get("primary")] + [s for s in (sec.get("tickers") or []) if s != sec.get("primary")]
        seen_c = set()
        for sym in cands:
            if not sym or sym in seen_c:
                continue
            seen_c.add(sym)
            f = flow_from_hist(mk.hist.get(sym))
            if f:
                flow_sym, flow = sym, f
                break
        if flow is not None:
            flow = dict(flow, symbol=flow_sym,
                        summary=_flow_summary(flow_sym, flow))

        # 티커별 compact (quant-investing 교차 컨텍스트용)
        tickers_out: dict[str, dict] = {}
        for sym in eqs:
            row: dict = {}
            ist = (insider_all.get("tickers") or {}).get(sym)
            if ist and ist.get("available"):
                row["insider"] = {
                    "buys": ist.get("buy_count"), "sells": ist.get("sell_count"),
                    "buy_shares": ist.get("buy_shares"), "sell_shares": ist.get("sell_shares"),
                    "net_shares": ist.get("net_shares"), "filings": ist.get("form4_filings"),
                    "verdict": ist.get("verdict"), "tone": ist.get("tone"),
                }
            ex = extras.get(sym)
            if ex and ex.get("earnings"):
                row["earnings"] = dict(ex["earnings"])
            if sym in per_analyst_30d:
                row["analyst"] = dict(per_analyst_30d[sym])
            if row:
                tickers_out[sym] = row

        parts = []
        if insider:
            parts.append(insider["summary"])
        if flow:
            parts.append(flow["summary"])
        if earnings:
            parts.append(earnings["summary"])
        if analyst:
            parts.append(analyst["summary"])
        opts = opt_sectors.get(sid)
        if opts and opts.get("summary"):
            parts.append(opts["summary"])
        sm = {
            "as_of": insider_all.get("until") or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
            "window_days": days,
            "insider": insider,
            "flow": flow,
            "earnings": earnings,
            "analyst": analyst,
            "options": opts,
            "tickers": tickers_out,
            "summary": " | ".join(parts),
        }
        out_sectors[sid] = sm
        print(f"  · 💰 {sec['icon']} {sec['name']:<10} "
              f"내부자 {('%d↑/%d↓' % (insider['buy_count'], insider['sell_count'])) if insider else '—'} · "
              f"흐름 {(flow.get('flow_ratio_20d_pct') if flow else None)}% · "
              f"실적 {(earnings.get('avg_surprise_pct') if earnings else None)}% · "
              f"목표가 {(analyst.get('target_change_pct') if analyst else None)}% · "
              f"옵션 {('PCR %.2f · IV %s%%' % (opts['pcr_oi'], opts.get('avg_iv_pct'))) if opts and opts.get('pcr_oi') is not None else '—'}", flush=True)

    # 주요 ETF 자금 흐름 표
    etf_flows = {}
    for sym in key_etfs:
        f = flow_from_hist(mk.hist.get(sym))
        if f:
            f = dict(f, symbol=sym)
            f["summary"] = _flow_summary(sym, f)
            etf_flows[sym] = f
    print(f"[스마트머니] {len(out_sectors)}개 산업군 · ETF 흐름 {len(etf_flows)}개 · {time.time()-t0:.0f}s", flush=True)
    return {
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "window_days": days,
        "sectors": out_sectors,
        "etf_flows": etf_flows,
        "options": {
            "updated_at": opt_doc.get("updated_at"),
            "cache_date": opt_doc.get("cache_date"),
            "source": opt_doc.get("source"),
            "api_key_available": opt_doc.get("api_key_available"),
            "cache_hit": opt_doc.get("cache_hit"),
            "api_calls": opt_doc.get("api_calls"),
            "daily_call_budget": opt_doc.get("daily_call_budget"),
            "unique_symbols": opt_doc.get("unique_symbols"),
            "quota_headers_first": opt_doc.get("quota_headers_first") or {},
            "quota_headers_last": opt_doc.get("quota_headers_last") or {},
            "errors": opt_doc.get("errors") or [],
        },
        "errors": errors,
    }
