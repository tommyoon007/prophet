#!/usr/bin/env python3
"""🔗 예언자 교차 지표 소스 — mnav(마이크로스트래티지·BTC) · stock-radar(보유 28종목+관심 1 이평선)

기존 crash_radar.py(market-crash-alert 위험지수) 연동에 더해, 다른 공개 앱의 JSON을 안전하게 읽어온다.
실패해도 예외를 던지지 않고 None(또는 빈 요약)을 돌려줘 예언자 본체 수집·그래프가 멈추지 않게 한다.

  - mnav/data.json · mnav/ma.json · mnav/history.json
      BTC MVRV Z-Score·실현가격, 주봉 이동평균(150·300·480·500·524주 등) 현재가 위치, MSTR mNAV
  - stock-radar/data/radar.json
      보유 28종목+관심 1(총 29종목)의 150일·300일·150주·300주선 위/아래·지지 테스트 비율

사용: update_data.py 가 매 실행(fetch_cross_sources)에서 읽고
  - sectors.json 의 crypto 섹터(cross)·macro 섹터(cross) 및 최상위 cross_indicators
  - data/forecast_history.json 일일 기준점 스냅샷의 cross 필드
에 기록한다. 기존 ai_overlay.json · 3갈래 미래 곡선 로직은 건드리지 않는다.
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.request
from pathlib import Path

from freshness import MAX_TRADING_DAYS, staleness

KST = dt.timezone(dt.timedelta(hours=9))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
MNAV_DATA_URL = "https://tommyoon007.github.io/mnav/data.json"
MNAV_MA_URL = "https://tommyoon007.github.io/mnav/ma.json"
MNAV_HISTORY_URL = "https://tommyoon007.github.io/mnav/history.json"
STOCK_RADAR_URL = "https://tommyoon007.github.io/stock-radar/data/radar.json"
TIMEOUT = 20

# 로컬 레포 사본(오프라인 폴백) — prophet/ 옆 형제 디렉터리
_SIBLING_FALLBACK = {
    MNAV_DATA_URL: ("mnav", "data.json"),
    MNAV_MA_URL: ("mnav", "ma.json"),
    MNAV_HISTORY_URL: ("mnav", "history.json"),
    STOCK_RADAR_URL: ("stock-radar", "data", "radar.json"),
}

# 예언자 crypto 섹터와 무관한 주봉선까지 모두 남기되 요약에는 핵심 4개를 쓴다
KEY_WEEKLY = ("150", "300", "480", "500", "524")
NEAR_SUPPORT_PCT = 3.0  # 현재가가 선 위 0~+3% 안이면 '지지 테스트' 중으로 본다


def _fetch_json(url: str, timeout: int = TIMEOUT):
    """공개 JSON 조회 — 실패 시 로컬 형제 레포 사본 → None."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json",
                                                    "Accept-Encoding": "identity", "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"  · 교차 지표 fetch 실패 {url} ({str(e)[:100]}) — 로컬 사본 시도", flush=True)
    fb = _SIBLING_FALLBACK.get(url)
    if fb:
        p = Path(__file__).resolve().parent.parent.parent.joinpath(*fb)
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                return None
    return None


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


# ---------------------------------------------------------------------------
# mnav — BTC MVRV Z-Score · 주봉선 상태 · MSTR mNAV
# ---------------------------------------------------------------------------
def build_mnav_cross(data: dict | None, ma: dict | None, hist: list | None) -> dict | None:
    if not isinstance(ma, dict) and not isinstance(data, dict):
        return None
    out: dict = {"source": "mnav", "data_url": MNAV_DATA_URL, "ma_url": MNAV_MA_URL,
                 "fetched_at": dt.datetime.now(KST).isoformat(timespec="seconds")}
    if isinstance(data, dict):
        out.update({
            "updated_at": data.get("updatedAt"), "as_of": data.get("asOf"),
            "btc_holdings": data.get("btcHoldings"), "adso": data.get("adso"), "fdso": data.get("fdso"),
            "usd_reserve_b": data.get("usdReserveUsdB"), "debt_b": data.get("debtUsdB"),
            "preferred_b": data.get("preferredUsdB"), "capital_source": data.get("source"),
        })
    if isinstance(ma, dict):
        out["ma_updated_at"] = ma.get("updatedAt")
        mv = ma.get("mvrvZ") or {}
        out["mvrv_z"] = _r(mv.get("zScore"), 3)
        out["mvrv_date"] = mv.get("date")
        out["mvrv_btc_close"] = _r(mv.get("btcClose"), 2)
        out["realized_price"] = _r(mv.get("realizedPrice"), 2)
        out["mvrv_slope"] = mv.get("slope")
        out["mvrv_source"] = mv.get("source")
        sym = (ma.get("symbols") or {}).get("BTC-USD") or {}
        price = sym.get("lastPrice")
        out["btc_price"] = _r(price, 2)
        out["btc_last_daily"] = sym.get("lastDailyDate")
        out["btc_last_weekly"] = sym.get("lastWeeklyDate")
        weekly = {}
        for period, cell in (sym.get("weekly") or {}).items():
            if not isinstance(cell, dict) or not cell.get("available"):
                continue
            prev_sum, closed = cell.get("prevSum"), cell.get("closedSma")
            try:
                p = float(period)
                sma = (float(prev_sum) + float(price)) / p if (prev_sum is not None and price is not None) else closed
            except (TypeError, ValueError):
                sma = closed
            dist = ((float(price) / float(sma) - 1.0) * 100.0) if (price is not None and sma) else None
            weekly[str(period)] = {
                "sma": _r(sma, 2), "closed_sma": _r(closed, 2),
                "dist_pct": _r(dist, 2), "above": (dist is not None and dist >= 0),
            }
        out["weekly_lines"] = weekly
        out["key_weekly"] = {k: weekly[k] for k in KEY_WEEKLY if k in weekly}
    if isinstance(hist, list) and hist:
        last = hist[-1] if isinstance(hist[-1], dict) else None
        if last:
            out["mstr_mnav"] = _r(last.get("mnav"), 4)
            out["mstr_mnav_date"] = last.get("date")
            out["mstr_price"] = _r(last.get("mstr"), 2)
            out["btc_per_share"] = last.get("btcPerShare")
    # 🌪️ BTC 변동성 지수(DVOL, Deribit) — mnav ma.json 의 dvol 을 그대로 읽는다(표시 전용 참고)
    dv = ma.get("dvol") if isinstance(ma, dict) else None
    if isinstance(dv, dict) and dv.get("close") is not None:
        out["dvol"] = {
            "date": dv.get("date"),
            "close": _r(dv.get("close"), 1),
            "chg7_pct": _r(dv.get("chg7Pct"), 1),
            "pctile_1y": _r(dv.get("pctile1y"), 1),
            "pctile_all": _r(dv.get("pctileAll"), 1),
            "zone": dv.get("zone"),
            "zone_level": dv.get("zoneLevel"),
            "source": dv.get("source"),
        }
    out["summary"] = _mnav_summary(out)
    return out


def _mnav_summary(m: dict) -> str:
    bits = []
    if m.get("btc_price") is not None:
        bits.append(f"BTC ${m['btc_price']:,.0f}")
    if m.get("mvrv_z") is not None:
        bits.append(f"MVRV Z {m['mvrv_z']:+.2f}" + (f" ({m['mvrv_date'][5:]})" if m.get("mvrv_date") else ""))
    kw = m.get("key_weekly") or {}
    for k in ("150", "480"):
        c = kw.get(k)
        if c and c.get("dist_pct") is not None:
            bits.append(f"{k}주선 {c['dist_pct']:+.1f}% {'위' if c['above'] else '아래'}")
    if m.get("mstr_mnav") is not None:
        bits.append(f"MSTR mNAV {m['mstr_mnav']:.2f}")
    return " · ".join(bits)


# ---------------------------------------------------------------------------
# stock-radar — 보유 28종목+관심 1 이평선 위치·지지 테스트 비율
# ---------------------------------------------------------------------------
_LINES = (("d150", "150일선"), ("d300", "300일선"), ("w150", "150주선"), ("w300", "300주선"))
# 2026-12-21 GFUZ 전량 매도 — 감시 명단(stock-radar)에는 그대로 두고 '보유' 집계에서만 뺀다.
WATCH_ONLY_TICKERS = {"GFUZ"}


def build_radar_cross(radar: dict | None) -> dict | None:
    if not isinstance(radar, dict):
        return None
    tickers = radar.get("tickers") or {}
    if not isinstance(tickers, dict) or not tickers:
        return None
    total = len(tickers)
    watch_only = sum(1 for tk in tickers if tk in WATCH_ONLY_TICKERS)
    count_total = radar.get("count") or total
    lines: dict[str, dict] = {}
    near: list[dict] = []
    rsi_vals = []
    for key, label in _LINES:
        dists = []
        above = near_n = broken = 0
        for tk, row in tickers.items():
            if not isinstance(row, dict):
                continue
            ln = (row.get("lines") or {}).get(key) or {}
            d = ln.get("dist")
            try:
                d = float(d)
            except (TypeError, ValueError):
                continue
            dists.append(d)
            if d >= 0:
                above += 1
                if d <= NEAR_SUPPORT_PCT:
                    near_n += 1
                    near.append({"ticker": tk, "line": key, "line_name": label, "dist_pct": _r(d, 2)})
            else:
                broken += 1
        n = len(dists)
        lines[key] = {
            "label": label, "n": n,
            "above": above, "above_pct": _r(above / n * 100, 1) if n else None,
            "near_support": near_n, "near_support_pct": _r(near_n / n * 100, 1) if n else None,
            "broken": broken, "broken_pct": _r(broken / n * 100, 1) if n else None,
            "avg_dist_pct": _r(sum(dists) / n, 2) if n else None,
        }
    for tk, row in tickers.items():
        if isinstance(row, dict) and row.get("rsi14") is not None:
            try:
                rsi_vals.append(float(row["rsi14"]))
            except (TypeError, ValueError):
                pass
    near.sort(key=lambda x: (x["line"], x["dist_pct"]))
    out = {
        "source": "stock-radar", "url": STOCK_RADAR_URL,
        "generated_at": radar.get("generated_at"), "generated_at_kst": radar.get("generated_at_kst"),
        "count": count_total,
        "count_held": max(count_total - watch_only, 0),
        "count_watch_only": watch_only,
        "lines": lines,
        "near_support": near[:20],
        "near_support_total": len(near),
        "avg_rsi": _r(sum(rsi_vals) / len(rsi_vals), 1) if rsi_vals else None,
        "rsi_overbought": sum(1 for v in rsi_vals if v >= 70),
        "rsi_oversold": sum(1 for v in rsi_vals if v <= 30),
        "fetched_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
    }
    out["summary"] = _radar_summary(out)
    return out


def _radar_summary(r: dict) -> str:
    ln = r.get("lines") or {}
    total = r.get("count")
    watch_only = r.get("count_watch_only") or 0
    if total and watch_only:
        head = f"보유 {r.get('count_held', total - watch_only)}종목+관심 {watch_only} (총 {total}종목)"
    else:
        head = f"보유 {total}종목"
    bits = [head]
    for key in ("d150", "d300", "w150", "w300"):
        c = ln.get(key) or {}
        if c.get("n"):
            bits.append(f"{c['label']} 위 {c['above']}/{c['n']}({c['above_pct']:.0f}%)·지지테스트 {c['near_support']}")
    if r.get("avg_rsi") is not None:
        bits.append(f"평균 RSI {r['avg_rsi']}")
    return " · ".join(bits)


def fetch_cross_sources() -> dict:
    """mnav·stock-radar 공개 JSON을 읽어 {'mnav': ..., 'stock_radar': ..., 'errors': [...]} 로 돌려준다."""
    errors: list[str] = []
    mnav_data = _fetch_json(MNAV_DATA_URL)
    mnav_ma = _fetch_json(MNAV_MA_URL)
    mnav_hist = _fetch_json(MNAV_HISTORY_URL)
    radar = _fetch_json(STOCK_RADAR_URL)
    if mnav_data is None and mnav_ma is None:
        errors.append("mnav 조회 실패")
    if radar is None:
        errors.append("stock-radar 조회 실패")
    mnav = build_mnav_cross(mnav_data, mnav_ma, mnav_hist if isinstance(mnav_hist, list) else None)
    rad = build_radar_cross(radar if isinstance(radar, dict) else None)
    return {"mnav": mnav, "stock_radar": rad, "errors": errors}


# ---------------------------------------------------------------------------
# 🧩 Pickle 미니앱 4종 브리지 — scripts/export_miniapp_bridge.py 가 만든 data/miniapp_signals.json
#   (🔌 반도체 가격 추적 · 📡 이평선 레이더 · 🗂️ 종목 뉴스_앨범 · 📈 매일 증시_브리핑)
#   미니앱 신호는 워크스페이스에서만 읽을 수 있어, 예약 작업이 브리지 스크립트로 이 파일에 내보낸다.
# ---------------------------------------------------------------------------
MINIAPP_URL = "https://prophet-383.pages.dev/data/miniapp_signals.json"
_MINIAPP_LOCAL = (
    Path(__file__).resolve().parent.parent / "data" / "miniapp_signals.json",
    Path(__file__).resolve().parent.parent / "public" / "data" / "miniapp_signals.json",
)
_MINIAPP_SECTIONS = ("semiconductor", "moving_average_radar", "news_surge", "market_briefing")


def load_miniapp_signals() -> dict | None:
    """로컬 data/ → public/data/ → 공개 URL 순으로 miniapp_signals.json 을 읽는다. 실패하면 None."""
    for p in _MINIAPP_LOCAL:
        try:
            if p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(d, dict) and any(k in d for k in _MINIAPP_SECTIONS):
                    return d
        except Exception:  # noqa: BLE001
            continue
    d = _fetch_json(MINIAPP_URL)
    return d if isinstance(d, dict) and any(k in d for k in _MINIAPP_SECTIONS) else None


def _today_kst() -> dt.date:
    return dt.datetime.now(KST).date()


def build_miniapp_cross(doc: dict | None) -> dict | None:
    """미니앱 브리지 문서 → 예언자 sectors.json·forecast_history 에 싣는 압축 교차 블록."""
    if not isinstance(doc, dict):
        return None
    semi = doc.get("semiconductor") or {}
    radar = doc.get("moving_average_radar") or {}
    news = doc.get("news_surge") or {}
    brief = doc.get("market_briefing") or {}
    if not (semi or radar or news or brief):
        return None
    surges = []
    for tk, t in (news.get("tickers") or {}).items():
        if not isinstance(t, dict):
            continue
        age = t.get("surge_age_days")
        if age is not None and age <= 3:
            surges.append({"ticker": tk, "date": t.get("last_surge_date"),
                           "flag": t.get("last_surge_flag"), "n": t.get("last_surge_n")})
    out = {
        "source": "pickle-miniapps", "url": MINIAPP_URL,
        "updated_at": doc.get("updated_at"), "updated_at_kst": doc.get("updated_at_kst"),
        "stale_policy": f"각 미니앱 신호의 asof가 미국 거래일 {MAX_TRADING_DAYS}거래일 초과 시 stale — 점수 보정에서 제외",
        "semiconductor": {
            "asof": semi.get("asof"), "signal": semi.get("signal"), "score": semi.get("score"),
            "signals": semi.get("signals"), "contracts": semi.get("contracts"),
            "summary": semi.get("summary"),
            "stale": bool(semi.get("stale")) or staleness(semi.get("asof"), _today_kst())["stale"],
            "stale_reason": semi.get("stale_reason") or staleness(semi.get("asof"), _today_kst())["reason"],
        },
        "market_briefing": {
            "asof": brief.get("asof"), "tone": brief.get("tone"), "tone_score": brief.get("tone_score"),
            "index_avg_pct": brief.get("index_avg_pct"), "vix_chg_pct": brief.get("vix_chg_pct"),
            "mood_vs_flow": brief.get("mood_vs_flow"),
            "macro_flow_direction": brief.get("macro_flow_direction"),
            "summary": brief.get("summary"),
            "stale": staleness(brief.get("asof"), _today_kst())["stale"],
        },
        "moving_average_radar": {
            "data_date": radar.get("data_date"), "count": radar.get("count"),
            "extra_count": radar.get("extra_count"), "counts_tickers": radar.get("counts_tickers"),
            "summary": radar.get("summary"),
            "stale": staleness(radar.get("data_date"), _today_kst())["stale"],
        },
        "news_surge": {
            "asof": news.get("asof"), "count": news.get("count"),
            "recent_surges": surges, "summary": news.get("summary"),
            "stale": staleness(news.get("asof"), _today_kst())["stale"],
        },
        "fetched_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
    }
    out["summary"] = " | ".join(x for x in (semi.get("summary"), brief.get("summary"), news.get("summary")) if x)
    return out


def semiconductor_weather_adjust(miniapp_cross: dict | None) -> tuple[float, str | None]:
    """반도체 현물 신호 → 예언자 `semiconductors` 섹터 온도 보정(상승 +3p · 하락 -3p · 횡보 0).

    현물 기준일(asof)이 미국 거래일 3거래일을 초과하면 stale → 보정하지 않는다(0, None).
    """
    semi = (miniapp_cross or {}).get("semiconductor") or {}
    if semi.get("stale") or staleness(semi.get("asof"), _today_kst())["stale"]:
        return 0.0, None
    sig = semi.get("signal")
    if sig == "상승":
        return 3.0, sig
    if sig == "하락":
        return -3.0, sig
    if sig == "피벗/횡보":
        return 0.0, sig
    return 0.0, None
