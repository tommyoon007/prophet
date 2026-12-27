#!/usr/bin/env python3
"""🧩 Pickle 미니앱 4종 → 예언자 `miniapp_signals.json` 교차 브리지 (결정론적 · 피클 한도 0)

Pickle 미니앱의 데이터·상태는 워크스페이스 안에만 있어 GitHub Actions 가 직접 읽지 못한다.
이 스크립트는 이미 매일 깨어나는 예약 작업(📈 미국장 마감 브리핑 12:00 · 🔮 예언자 13:00 ·
🔌 반도체 가격 피벗 감시 20:00)이 실행될 때 그 자리에서 미니앱의 **공개 시장 신호만** 뽑아
`data/miniapp_signals.json` · `public/data/miniapp_signals.json` 으로 내보낸다.
(보유 수량·평단·계좌·전화번호 같은 개인정보는 담지 않는다 — 티커·가격·추세·건수뿐.)

읽는 곳
  1) 🔌 반도체 가격 추적  `.mini-apps/<id>/semi_prices.db`  chips 표 — DRAM·NAND 현물가/고정가 추세·피벗
  2) 📡 이평선 레이더       `.mini-apps/<id>/radar_cache.json` (없으면 repos/stock-radar/data/radar.json)
                          보유 28종목+관심 1(총 29종목)의 150일·300일·150주·300주선 위치 → 상승 근접 / 하락 근접 / 이탈 / 유지
                          파생 레이더 전용 추가 티커(SPY·QQQ·DIA·IWM·TSLA·COIN·AMD)는 Yahoo 공개 시세로 보강
  3) 🗂️ 종목 뉴스_앨범      `.mini-apps/<id>/news_album.db` news_items — 종목별 일별 뉴스 건수·호악재 급증
  4) 📈 매일 증시_브리핑    `mini-apps/market-briefings/index.html` BRIEFINGS — 최신 마감 브리핑 심리(톤) vs 실제 지수 흐름

쓰는 곳
  repos/prophet/data/miniapp_signals.json
  repos/prophet/public/data/miniapp_signals.json   (Cloudflare Pages 공개 — 파생 레이더 배지 · 승률표 채점이 읽음)

사용
  python3 scripts/export_miniapp_bridge.py                 # 4종 전부 갱신 + 기록 히스토리 병합
  python3 scripts/export_miniapp_bridge.py --source semi   # 한 소스만 갱신(나머지는 기존 값 유지)
  python3 scripts/export_miniapp_bridge.py --dry           # 파일 쓰지 않고 요약만
  python3 scripts/export_miniapp_bridge.py --no-extras     # Yahoo 추가 티커 조회 생략
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

from freshness import MAX_TRADING_DAYS, staleness

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # repos/prophet
WORKSPACE = Path(os.environ.get("PICKLE_WORKSPACE") or ("/workspace" if Path("/workspace").exists() else ROOT.parent.parent))
MINIAPP_ROOT = Path(os.environ.get("MINIAPP_ROOT") or (WORKSPACE / "mini-apps"))
STATE_ROOT = Path(os.environ.get("MINIAPP_STATE_ROOT") or (WORKSPACE / ".mini-apps"))
DATA_DIR = ROOT / "data"
PUB_DATA_DIR = ROOT / "public" / "data"
OUT_DATA = DATA_DIR / "miniapp_signals.json"
OUT_PUB = PUB_DATA_DIR / "miniapp_signals.json"

KST = dt.timezone(dt.timedelta(hours=9))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 miniapp-bridge/1.0")

NEAR_PCT = 3.0                 # 이평선 ±3% 안 → '근접' (상승 근접/하락 근접)
CONFLUENCE_TOL_PCT = 1.5       # 옵션벽·VPOC 가격대에 150/300일선이 ±1.5% 안 → 3중 합류(승률표 채점)
RADAR_HISTORY_MAX = 30
NEWS_HISTORY_MAX = 45
SEMI_HISTORY_MAX = 60

EXTRA_TICKERS = ["SPY", "QQQ", "DIA", "IWM", "TSLA", "COIN", "AMD"]  # 파생 레이더 US 종목 중 보유 28종목+관심 1 밖
WATCH_ONLY_TICKERS = {"GFUZ"}  # 2026-12-21 전량 매도 — 감시 명단엔 유지, '보유' 집계에서만 제외
CHART_HOSTS = ["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com"]


# ───────────────────────────── 공용 유틸 ─────────────────────────────

def now_kst() -> dt.datetime:
    return dt.datetime.now(KST)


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


def _pct(new, old):
    try:
        new, old = float(new), float(old)
        if old == 0:
            return None
        return (new / old - 1.0) * 100.0
    except (TypeError, ValueError):
        return None


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def write_json_atomic(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
            f.write("\n")
        os.replace(tmp, str(path))
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _find_state_file(name: str, fallbacks: list[Path]) -> Path | None:
    """`.mini-apps/*/<name>` 중 가장 최근에 갱신된 파일 → 없으면 fallback 경로."""
    cands = []
    try:
        for p in STATE_ROOT.glob(f"*/{name}"):
            if p.is_file():
                cands.append(p)
    except OSError:
        pass
    for p in sorted(cands, key=lambda x: x.stat().st_mtime, reverse=True):
        return p
    for p in fallbacks:
        if p.is_file():
            return p
    return None


def _date(s: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except Exception:  # noqa: BLE001
        return None


# ─────────────────────────── 1) 🔌 반도체 가격 추적 ───────────────────────────

SEMI_SPOT = [
    ("dram5_spot", "DDR5 16Gb 현물가", 0.5, MAX_TRADING_DAYS),
    ("dram4_spot", "DDR4 8Gb 현물가", 0.3, MAX_TRADING_DAYS),
    ("nand512_spot", "512Gb TLC NAND 웨이퍼", 0.2, MAX_TRADING_DAYS),
]
SEMI_CONTRACT = [
    ("dram5_contract", "DDR5 16Gb 고정거래가"),
    ("dram4_contract", "PC DDR4 8Gb 고정거래가"),
    ("nand128_contract", "128Gb MLC NAND 고정거래가"),
]


def _series_stats(points, asof=None):
    """points: [(d, price)] 오름차순. asof 이하 최신 시점 기준 추세 통계."""
    if asof:
        points = [p for p in points if p[0] <= asof]
    if not points:
        return None
    d_last, p_last = points[-1]
    chg = _pct(p_last, points[-2][1]) if len(points) >= 2 else None
    streak = 0
    for i in range(len(points) - 1, 0, -1):
        step = _pct(points[i][1], points[i - 1][1])
        if step is None or step == 0:
            break
        if streak == 0:
            streak = 1 if step > 0 else -1
        elif (streak > 0 and step > 0):
            streak += 1
        elif (streak < 0 and step < 0):
            streak -= 1
        else:
            break
    chg5 = _pct(p_last, points[-6][1]) if len(points) >= 6 else _pct(p_last, points[0][1])
    chg20 = _pct(p_last, points[-21][1]) if len(points) >= 21 else None
    prior_step = None
    if abs(streak) >= 1 and len(points) > abs(streak) + 1:
        prior_step = _pct(points[-abs(streak)][1], points[-abs(streak) - 1][1])
    return {
        "date": d_last, "price": _r(p_last, 3), "points": len(points),
        "chg_pct": _r(chg, 2), "chg_5_pct": _r(chg5, 2), "chg_20_pct": _r(chg20, 2),
        "streak": streak, "prior_step_pct": _r(prior_step, 2),
    }


def _trend_of(streak, chg5):
    if streak >= 3 or (chg5 is not None and chg5 >= 3.0):
        return "상승"
    if streak <= -3 or (chg5 is not None and chg5 <= -3.0):
        return "하락"
    return "피벗/횡보"


def _semi_signal_at(series: dict, asof: str):
    """asof 시점의 반도체 현물 종합 신호 — 가중 평균(상승 +1 · 횡보 0 · 하락 -1)을 ±0.5로 가름."""
    vals, weights, parts = [], [], {}
    d0 = _date(asof)
    for key, label, w, max_stale_days in SEMI_SPOT:
        st = _series_stats(series.get(key) or [], asof)
        if not st:
            continue
        st_stal = staleness(st["date"], d0, max_stale_days) if d0 else {"stale": True, "reason": "asof 없음"}
        if st_stal["stale"]:
            parts[key] = {"trend": None, "stale": True, "stale_reason": st_stal["reason"]}
            continue
        trend = _trend_of(st["streak"], st["chg_5_pct"])
        parts[key] = {"trend": trend, "stale": False}
        vals.append({"상승": 1.0, "피벗/횡보": 0.0, "하락": -1.0}[trend] * w)
        weights.append(w)
    if not weights:
        return "피벗/횡보", 0.0, parts
    score = sum(vals) / sum(weights)
    signal = "상승" if score >= 0.5 else ("하락" if score <= -0.5 else "피벗/횡보")
    return signal, round(score, 2), parts


def _load_chips(db_path: Path):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        series = defaultdict(list)
        for r in conn.execute("SELECT key, d, price FROM chips ORDER BY key, d"):
            if r["price"] is None:
                continue
            series[r["key"]].append((r["d"], float(r["price"])))
        info = {}
        try:
            for r in conn.execute("SELECT key, label, unit FROM chip_info"):
                info[r["key"]] = {"label": r["label"], "unit": r["unit"]}
        except sqlite3.Error:
            pass
        return dict(series), info
    finally:
        conn.close()


def build_semiconductor(db_path: Path | None) -> dict | None:
    if not db_path or not db_path.is_file():
        return None
    series, info = _load_chips(db_path)
    if not series:
        return None

    # 현물 기준일 = DRAM5 → DRAM4 순으로 가장 최신 날짜
    spot_dates = [series[k][-1][0] for k, *_ in SEMI_SPOT if series.get(k)]
    if not spot_dates:
        return None
    asof = max(spot_dates)
    overall, score, _ = _semi_signal_at(series, asof)

    items, trend_map = {}, {}
    for key, label, _w, max_stale_days in SEMI_SPOT:
        st = _series_stats(series.get(key) or [], asof) if series.get(key) else None
        if not st:
            continue
        st_stal = staleness(st["date"], _date(asof), max_stale_days)
        stale = (not _date(asof)) or st_stal["stale"]
        age = st_stal.get("age_days")
        trend = None if stale else _trend_of(st["streak"], st["chg_5_pct"])
        trend_map[key] = trend
        pivot_up = bool(st["streak"] >= 3 and st["prior_step_pct"] is not None and st["prior_step_pct"] < 0)
        pivot_down = bool(st["streak"] <= -3 and st["prior_step_pct"] is not None and st["prior_step_pct"] > 0)
        items[key] = {
            "label": (info.get(key) or {}).get("label") or label,
            "unit": (info.get(key) or {}).get("unit") or "$",
            "date": st["date"], "price": st["price"],
            "chg_pct": st["chg_pct"], "streak": st["streak"],
            "chg_5_pct": st["chg_5_pct"], "chg_20_pct": st["chg_20_pct"],
            "trend": trend, "stale": stale, "stale_days": age if stale else None,
            "stale_trading_days": st_stal.get("trading_days") if stale else None,
            "stale_reason": (st_stal.get("reason") if stale else None),
            "pivot_up": pivot_up, "pivot_down": pivot_down,
        }

    contracts = {}
    for key, label in SEMI_CONTRACT:
        pts = series.get(key) or []
        if len(pts) < 1:
            continue
        d_last, p_last = pts[-1]
        mom = _pct(p_last, pts[-2][1]) if len(pts) >= 2 else None
        prev_mom = _pct(pts[-2][1], pts[-3][1]) if len(pts) >= 3 else None
        if mom is None:
            trend = "보합"
        elif mom >= 0.3:
            trend = "상승"
        elif mom <= -0.3:
            trend = "하락"
        else:
            trend = "보합"
        phase = None
        if trend == "상승" and prev_mom is not None:
            phase = "가속" if mom > prev_mom else "둔화"
        elif trend == "하락" and prev_mom is not None and prev_mom >= 0:
            phase = "하락 전환"
        contracts[key] = {
            "label": (info.get(key) or {}).get("label") or label,
            "date": d_last, "price": _r(p_last, 2), "mom_pct": _r(mom, 2),
            "prev_mom_pct": _r(prev_mom, 2), "trend": trend, "phase": phase,
        }

    # 히스토리 — DRAM5 현물 날짜별(없으면 DRAM4) 과거 신호 백필 → 승률표 채점 표본
    base_key = "dram5_spot" if series.get("dram5_spot") else "dram4_spot"
    hist = []
    for d, _p in series.get(base_key, [])[-SEMI_HISTORY_MAX:]:
        sig, sc, _parts = _semi_signal_at(series, d)
        st = _series_stats(series.get(base_key) or [], d)
        hist.append({"date": d, "signal": sig, "score": sc,
                     "spot_chg_pct": st["chg_pct"] if st else None,
                     "streak": st["streak"] if st else None})

    pivot_up_keys = [k for k, v in items.items() if v.get("pivot_up")]
    pivot_down_keys = [k for k, v in items.items() if v.get("pivot_down")]

    bits = []
    for key, short in (("dram5_spot", "DDR5"), ("dram4_spot", "DDR4"), ("nand512_spot", "NAND")):
        it = items.get(key)
        if not it:
            continue
        if it["stale"]:
            bits.append(f"{short} 데이터 {it['date'][5:]} 기준(노후)")
        else:
            bits.append(f"{short} {it['trend']} ({it['chg_5_pct']:+.1f}%·{it['streak']:+d}회 연속)" if it["chg_5_pct"] is not None else f"{short} {it['trend']}")
    cb = []
    for key, short in (("dram5_contract", "DDR5 고정"), ("dram4_contract", "DDR4 고정"), ("nand128_contract", "NAND 고정")):
        c = contracts.get(key)
        if c and c.get("mom_pct") is not None:
            cb.append(f"{short} {c['mom_pct']:+.1f}%" + (f"({c['phase']})" if c.get("phase") else ""))
    summary = f"반도체 현물 {asof}: {overall} (점수 {score:+.2f}) · " + " · ".join(bits or ["현물 데이터 없음"])
    if cb:
        summary += " | " + " · ".join(cb)

    # asof 자체가 오래됐으면(거래일 3일 초과) 예언자 온도 보정(+3/−3p)에서 제외한다
    asof_st = staleness(asof, now_kst().date(), MAX_TRADING_DAYS)
    if asof_st["stale"]:
        summary += f" | ⚠️ 기준일 초과(거래일 {asof_st.get('trading_days')}일) — 온도 보정 제외"

    return {
        "asof": asof, "signal": overall, "score": score,
        "stale": asof_st["stale"],
        "stale_reason": asof_st["reason"] if asof_st["stale"] else None,
        "stale_policy": f"현물 기준일이 미국 거래일 {MAX_TRADING_DAYS}거래일 초과 시 stale — 반도체 온도 보정 제외",
        "signals": {k: v for k, v in trend_map.items()},
        "items": items, "contracts": contracts,
        "pivot": {"up": pivot_up_keys, "down": pivot_down_keys},
        "history": hist,
        "summary": summary,
    }


# ─────────────────────────── 2) 📡 이평선 레이더 ───────────────────────────

LINE_KEYS = [("d150", "150일선"), ("d300", "300일선"), ("w150", "150주선"), ("w300", "300주선")]
CODE_LABEL = {"S": "상승 근접", "H": "하락 근접", "B": "이탈", "U": "지지 유지", "-": "없음"}
CODE_SIDE = {"S": "저항 테스트", "H": "지지 테스트", "B": "이탈(선 아래)", "U": "선 위 유지", "-": ""}


def _ma_code(dist) -> str:
    if dist is None:
        return "-"
    try:
        d = float(dist)
    except (TypeError, ValueError):
        return "-"
    if d < 0:
        return "S" if abs(d) <= NEAR_PCT else "B"
    return "H" if abs(d) <= NEAR_PCT else "U"


def _arrow(dist, dist5):
    try:
        diff = abs(float(dist)) - abs(float(dist5 if dist5 is not None else dist))
    except (TypeError, ValueError):
        return "·"
    if diff < -0.03:
        return "▲"
    if diff > 0.03:
        return "▼"
    return "·"


def _ticker_block(name, close, asof, change_pct, rsi14, lines_raw, supplemental=False):
    if not isinstance(lines_raw, dict) or not lines_raw:
        return None
    lines = {}
    ok_lines = []
    for key, label in LINE_KEYS:
        ln = lines_raw.get(key) or {}
        if not ln.get("ok") or ln.get("dist") is None:
            lines[key] = {"label": label, "code": "-", "status": CODE_LABEL["-"], "ma": None,
                          "dist_pct": None, "dist5_pct": None, "arrow": "·"}
            continue
        dist = _r(ln.get("dist"), 2)
        dist5 = _r(ln.get("dist5"), 2)
        code = _ma_code(dist)
        cell = {
            "label": label, "code": code, "status": CODE_LABEL[code], "side": CODE_SIDE[code],
            "ma": _r(ln.get("ma"), 2), "dist_pct": dist, "dist5_pct": dist5,
            "arrow": _arrow(dist, dist5),
        }
        lines[key] = cell
        ok_lines.append((key, label, cell))
    if not ok_lines:
        return None
    nearest_key, nearest_label, nearest_cell = min(ok_lines, key=lambda x: abs(x[2]["dist_pct"] or 0))
    code = nearest_cell["code"]
    out = {
        "name": name, "close": _r(close, 2), "asof": asof,
        "change_pct": _r(change_pct, 2), "rsi14": _r(rsi14, 1),
        "nearest": nearest_key, "nearest_label": nearest_label,
        "nearest_dist_pct": nearest_cell["dist_pct"],
        "status": nearest_cell["status"], "status_code": code, "side": nearest_cell.get("side"),
        "lines": lines,
    }
    if supplemental:
        out["supplemental"] = True
    return out


def _radar_ticker_row(tk, row, supplemental=False):
    if not isinstance(row, dict):
        return None
    return _ticker_block(row.get("name") or tk, row.get("close"), row.get("asof"),
                         row.get("change_pct"), row.get("rsi14"), row.get("lines"), supplemental)


def _radar_counts(tickers: dict):
    counts = {k: {"S": 0, "H": 0, "B": 0, "U": 0, "-": 0} for k, _ in LINE_KEYS}
    for row in tickers.values():
        for key, _label in LINE_KEYS:
            c = ((row.get("lines") or {}).get(key) or {}).get("code") or "-"
            counts[key][c] = counts[key].get(c, 0) + 1
    return counts


# ── 추가 티커(SPY·QQQ·DIA·IWM·TSLA·COIN·AMD) Yahoo 보강 ──
def _yahoo_daily(ticker, tries=2):
    sym = ticker.replace(".", "-")
    for attempt in range(tries):
        host = CHART_HOSTS[attempt % len(CHART_HOSTS)]
        url = (f"{host}/v8/finance/chart/{sym}?range=10y&interval=1d&includePrePost=false")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as res:
                payload = json.loads(res.read().decode("utf-8"))
            result = ((payload.get("chart") or {}).get("result") or [None])[0]
            if not result:
                raise ValueError("empty chart")
            ts = result.get("timestamp") or []
            quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
            closes = quote.get("close") or []
            bars = []
            for t, c in zip(ts, closes):
                if c is None:
                    continue
                price = float(c)
                if price > 0:
                    bars.append((int(t), price))
            if len(bars) < 30:
                raise ValueError(f"too few bars {len(bars)}")
            return bars
        except Exception as exc:  # noqa: BLE001
            if attempt == tries - 1:
                print(f"  · Yahoo 보강 실패 {ticker}: {str(exc)[:90]}", flush=True)
            time.sleep(1.0)
    return None


def _sma(values, window):
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def _weekly_closes(bars):
    weeks = {}
    for ts, close in bars:
        d = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).date()
        y, w, _ = d.isocalendar()
        weeks[(y, w)] = close
    return [weeks[k] for k in sorted(weeks)]


def _fetch_extra_ticker(ticker):
    bars = _yahoo_daily(ticker)
    if not bars:
        return None
    closes = [c for _, c in bars]
    last_ts, last_close = bars[-1]
    asof = dt.datetime.fromtimestamp(last_ts, tz=dt.timezone.utc).strftime("%Y-%m-%d")
    prev = closes[-2] if len(closes) >= 2 else last_close
    close_5ago = closes[-6] if len(closes) >= 6 else closes[0]
    wcloses = _weekly_closes(bars)

    def entry(ma, ma_prev, base_prev):
        if ma is None:
            return {"ma": None, "dist": None, "dist5": None, "ok": False}
        d = _pct(last_close, ma)
        d5 = _pct(base_prev, ma_prev) if (ma_prev and base_prev) else d
        return {"ma": round(ma, 2), "dist": round(d, 2), "dist5": round(d5, 2), "ok": True}

    ma150 = _sma(closes, 150)
    ma300 = _sma(closes, 300)
    ma150_prev = _sma(closes[:-5], 150) if len(closes) > 155 else None
    ma300_prev = _sma(closes[:-5], 300) if len(closes) > 305 else None
    w150 = _sma(wcloses, 150)
    w300 = _sma(wcloses, 300)
    w150_prev = _sma(wcloses[:-1], 150) if len(wcloses) > 150 else None
    w300_prev = _sma(wcloses[:-1], 300) if len(wcloses) > 300 else None
    lines = {
        "d150": entry(ma150, ma150_prev, close_5ago),
        "d300": entry(ma300, ma300_prev, close_5ago),
        "w150": entry(w150, w150_prev, close_5ago),
        "w300": entry(w300, w300_prev, close_5ago),
    }
    return {"name": ticker, "close": round(last_close, 2), "asof": asof,
            "change_pct": round(_pct(last_close, prev) or 0.0, 2), "rsi14": None, "lines": lines}


def _radar_doc(path: Path):
    """radar_cache.json(미니앱 상태 래퍼) 또는 radar.json 원본에서 데이터 본문을 꺼낸다."""
    raw = read_json(path)
    if isinstance(raw, dict) and isinstance(raw.get("data"), dict) and isinstance(raw["data"].get("tickers"), dict):
        return raw["data"]
    if isinstance(raw, dict) and isinstance(raw.get("tickers"), dict):
        return raw
    return None


def _radar_doc_key(doc: dict) -> tuple:
    """최신 우선 비교 키 — generated_at(ISO) → 없으면 종목 asof 최대값."""
    ts = 0.0
    g = doc.get("generated_at")
    if isinstance(g, str) and g:
        try:
            ts = dt.datetime.fromisoformat(g.replace("Z", "+00:00")).timestamp()
        except ValueError:
            ts = 0.0
    asofs = [str(v.get("asof")) for v in (doc.get("tickers") or {}).values()
             if isinstance(v, dict) and v.get("asof")]
    asof = max(asofs) if asofs else ""
    if ts == 0.0 and asof:
        try:
            ts = dt.datetime.fromisoformat(asof + "T00:00:00+00:00").timestamp()
        except ValueError:
            ts = 0.0
    return (ts, asof)


def _pick_radar_doc() -> tuple[Path | None, dict | None]:
    """미니앱 상태 캐시(radar_cache.json)와 리포 radar.json 중 더 최신 데이터를 고른다.
    미니앱 캐시는 페이지를 열어 /api/load 가 돌아야만 갱신되므로, 캐시가 멈춰 있으면
    리포의 최신 radar.json 을 쓴다(무조건 캐시를 우선하지 않는다)."""
    paths: list[Path] = []
    try:
        paths.extend(sorted(STATE_ROOT.glob("*/radar_cache.json")))
    except OSError:
        pass
    paths.append(WORKSPACE / "repos" / "stock-radar" / "data" / "radar.json")
    best = None
    for p in paths:
        if not p.is_file():
            continue
        doc = _radar_doc(p)
        if not doc:
            continue
        key = _radar_doc_key(doc)
        if best is None or key > best[0]:
            best = (key, p, doc)
    if best is None:
        return None, None
    return best[1], best[2]


def build_radar(prev_block: dict | None, fetch_extras: bool = True) -> dict | None:
    cache_path, doc = _pick_radar_doc()
    source = None
    if cache_path and doc:
        source = (f"📡 이평선 레이더 미니앱 상태 ({cache_path.name})" if cache_path.name == "radar_cache.json"
                  else f"📡 이평선 레이더 ({cache_path.name})")
    if not doc and prev_block:
        # 네트워크/로컬 파일이 모두 없으면 기존 블록 유지
        return prev_block
    if not doc:
        return None
    tickers = {}
    for tk, row in (doc.get("tickers") or {}).items():
        blk = _radar_ticker_row(tk, row, supplemental=False)
        if blk:
            tickers[tk] = blk
    if not tickers:
        return None

    # 추가 티커 — Yahoo 공개 시세 보강(실패 시 기존 값 유지)
    extra = {}
    prev_extra = (prev_block or {}).get("extra") or {}
    if fetch_extras:
        for tk in EXTRA_TICKERS:
            raw_row = _fetch_extra_ticker(tk)
            blk = _radar_ticker_row(tk, raw_row, supplemental=True) if raw_row else None
            if blk:
                extra[tk] = blk
            elif tk in prev_extra:
                extra[tk] = prev_extra[tk]
            time.sleep(0.25)
    else:
        extra = dict(prev_extra)

    data_date = max((t.get("asof") for t in tickers.values() if t.get("asof")), default=None)
    all_rows = {**tickers, **extra}
    counts = _radar_counts(all_rows)
    counts_tickers = _radar_counts(tickers)

    def _cnt(c):
        return f"상승근접 {c['S']}·하락근접 {c['H']}·이탈 {c['B']}·유지 {c['U']}"

    watch_only = sum(1 for tk in tickers if tk in WATCH_ONLY_TICKERS)
    head = (f"보유 {len(tickers) - watch_only}종목+관심 {watch_only}" if watch_only
            else f"보유 {len(tickers)}종목")
    summary = (f"이평선 레이더({data_date}) {head} — "
               f"150일선 {_cnt(counts_tickers['d150'])} / 300일선 {_cnt(counts_tickers['d300'])}"
               + (f" · 지수·추가 {len(extra)}종목 보강" if extra else ""))

    hist = []
    prev_hist = (prev_block or {}).get("history") or []
    if isinstance(prev_hist, list):
        hist = [e for e in prev_hist if isinstance(e, dict) and e.get("date")]
    if data_date:
        # 기록 히스토리에는 코드(상승근접 S·하락근접 H·이탈 B·유지 U)와 선 가격(ma)을 함께 남긴다
        # — 승률표의 '옵션벽+매물대+150/300일선 3중 합류' 채점이 같은 가격대 합류를 계산할 수 있도록.
        def _hist_row(t):
            return {"c": [t["lines"][k]["code"] for k, _ in LINE_KEYS],
                    "ma": [t["lines"][k]["ma"] for k, _ in LINE_KEYS]}
        entry = {"date": data_date,
                 "tickers": {tk: _hist_row(t) for tk, t in tickers.items()},
                 "extra": {tk: _hist_row(t) for tk, t in extra.items()}}
        hist = [e for e in hist if e.get("date") != data_date]
        hist.append(entry)
        hist.sort(key=lambda e: e["date"])
        hist = hist[-RADAR_HISTORY_MAX:]

    return {
        "source": source,
        "data_date": data_date,
        "generated_at_kst": doc.get("generated_at_kst"),
        "generated_at": doc.get("generated_at"),
        "stale": staleness(data_date, now_kst().date(), MAX_TRADING_DAYS)["stale"],
        "stale_reason": staleness(data_date, now_kst().date(), MAX_TRADING_DAYS)["reason"],
        "near_pct": NEAR_PCT,
        "confluence_tol_pct": CONFLUENCE_TOL_PCT,
        "code_labels": CODE_LABEL,
        "count": len(tickers), "extra_count": len(extra),
        "counts": counts, "counts_tickers": counts_tickers,
        "lines": {k: {"label": lbl} for k, lbl in LINE_KEYS},
        "tickers": tickers, "extra": extra,
        "history": hist,
        "summary": summary,
    }


# ─────────────────────────── 3) 🗂️ 종목 뉴스_앨범 ───────────────────────────

def _load_miniapp_sentiment():
    """미니앱 종목 뉴스_앨범 app.py 의 classify_sentiment 를 그대로 불러와 같은 규칙으로 분류한다."""
    path = MINIAPP_ROOT / "stock-news-album" / "app.py"
    try:
        src = path.read_text(encoding="utf-8")
        i = src.index("\n_BULL_TERMS = [")
        j = src.index('\n@app.get("/api/load")')
        ns = {"re": re}
        exec(compile(src[i:j], str(path), "exec"), ns)  # noqa: S102 - 신뢰하는 로컬 미니앱 소스
        fn = ns.get("classify_sentiment")
        if callable(fn):
            return fn
    except Exception as exc:  # noqa: BLE001
        print(f"  · 뉴스 감성 분류기 로드 실패(중립 처리): {str(exc)[:100]}", flush=True)
    return lambda *a, **k: "neutral"


# 중복 기사 제거(H-1) — 같은 날·같은 종목에서 제목이 같거나 토큰 Jaccard ≥ 0.55 면 같은 사건 기사로 본다.
# 통신사 재전송·제휴 매체 재게재(DIS·MSTR·NVDA 등)가 뉴스 급증 건수를 부풀리지 않도록 제거 후 건수로 급증 판정.
NEWS_TITLE_DUP_JACCARD = 0.55
_NEWS_STOPWORDS = frozenset((
    "a an the and or but of to in on at for from with by as is are was were be been being it its "
    "this that these those into over after before amid than then will would can could may might "
    "not no yes what how why who whom when where which while about against under onto via "
    "s t their there here has have had do does did so if up down out new says said say "
    "more most now just you your we our they them he she his her i my me us also still one two get gets"
).split())
_NEWS_TOKEN_RE = re.compile(r"[a-z0-9]+|[\uac00-\ud7a3]+")
_NEWS_OUTLET_RE = re.compile(r"\s+(?:[-\u2013\u2014]|[|\uff5c])\s*([^-\u2013\u2014|\uff5c]{2,40})\s*$")
_NEWS_OUTLET_HINTS = (
    "reuters", "bloomberg", "cnbc", "marketwatch", "barron", "seeking alpha", "motley fool",
    "benzinga", "nasdaq", "fxempire", "trefis", "tikr", "247 wall", "24/7 wall", "globe and mail",
    "investing.com", "yahoo", "zacks", "stock titan", "gurufocus", "simply wall", "thestreet",
    "cnn", "bbc", "financial times", "wall street journal", "associated press", "decrypt",
    "coindesk", "coinpedia", "coinmarketcap", "bitcoin magazine", "tradingview", "quantisnow",
    "insider monkey", "guardian", "verge", "techcrunch",
)


def _strip_outlet_suffix(title: str) -> str:
    """제목 끝 '- Yahoo Finance' · '| Bloomberg' · '｜Global Money Club' 같은 매체 꼬리표만 잘라낸다."""
    s = (title or "").strip()
    m = _NEWS_OUTLET_RE.search(s)
    if not m:
        return s
    tail = m.group(1).strip()
    low = tail.lower().rstrip(".")
    if any(h in low for h in _NEWS_OUTLET_HINTS):
        return s[:m.start()].strip()
    words = tail.split()
    if 1 <= len(words) <= 3 and not re.search(r"[0-9?:]", tail):
        return s[:m.start()].strip()
    return s


def _news_title_tokens(title: str) -> list[str]:
    """제목 정규화 — 소문자·매체 꼬리표/문장부호 제거 후 단어 토큰(불용어 제외)."""
    s = _strip_outlet_suffix(title or "").lower()
    for ch in ("\u2019", "\u2018", "\u201c", "\u201d"):
        s = s.replace(ch, "")
    toks = _NEWS_TOKEN_RE.findall(s)
    return [t for t in toks if len(t) > 1 and t not in _NEWS_STOPWORDS]


def _token_jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def build_news(db_path: Path | None) -> dict | None:
    if not db_path or not db_path.is_file():
        return None
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, ticker, title, title_ko, summary, summary_ko, date_kst, published_ts "
            "FROM news_items ORDER BY COALESCE(published_ts, 0), id"
        ).fetchall()
    except sqlite3.Error:
        conn.close()
        return None
    conn.close()
    if not rows:
        return None
    classify = _load_miniapp_sentiment()

    # (date_kst[:10], ticker) 묶음 — 먼저 올라온 기사(published_ts, id 순)를 대표로 남기고 중복은 버린다.
    grouped = defaultdict(list)
    for r in rows:
        tk = (r["ticker"] or "").upper().strip()
        d = (r["date_kst"] or "")[:10]
        if not tk or not d:
            continue
        grouped[(d, tk)].append(r)

    daily = defaultdict(lambda: defaultdict(lambda: {"n": 0, "raw_n": 0, "bull": 0, "bear": 0, "neutral": 0}))
    dropped_dups = 0
    for (d, tk), grp in grouped.items():
        cell = daily[d][tk]
        cell["raw_n"] = len(grp)
        kept = []  # [(정규화 제목, 토큰)]
        for r in grp:
            title = (r["title"] or "").strip() or (r["title_ko"] or "").strip()
            toks = _news_title_tokens(title)
            norm = " ".join(toks)
            if norm and any(norm == k_norm or _token_jaccard(toks, k_toks) >= NEWS_TITLE_DUP_JACCARD
                            for k_norm, k_toks in kept):
                dropped_dups += 1
                continue
            if norm:
                kept.append((norm, toks))
            s = classify(r["title"] or "", r["title_ko"] or "", r["summary"] or "", r["summary_ko"] or "")
            cell["n"] += 1
            cell[s if s in ("bull", "bear", "neutral") else "neutral"] += 1

    dates = sorted(daily.keys())
    if not dates:
        return None
    asof = dates[-1]

    def _tone(bull, bear):
        if bull > bear:
            return "호재 우위"
        if bear > bull:
            return "악재 우위"
        return "중립"

    def _flag(surge, bull, bear):
        if not surge:
            return None
        if bull > bear:
            return "호재 급증"
        if bear > bull:
            return "악재 급증"
        return "뉴스 급증"

    def _stats_for(d: str):
        d0 = _date(d)
        out = {}
        for tk, cell in daily[d].items():
            prior = 0
            if d0:
                for back in range(1, 8):
                    pd = (d0 - dt.timedelta(days=back)).isoformat()
                    prior += int((daily.get(pd, {}).get(tk) or {}).get("n") or 0)
            base = prior / 7.0
            n = cell["n"]
            surge = bool(n >= 3 and n >= 2.0 * max(base, 1.0) and (n - base) >= 2.0)
            out[tk] = {"n": n, "raw_n": cell.get("raw_n", n), "base": round(base, 1), "ratio": round(n / max(base, 0.5), 1),
                       "surge": surge, "flag": _flag(surge, cell["bull"], cell["bear"]),
                       "tone": _tone(cell["bull"], cell["bear"]),
                       "bull": cell["bull"], "bear": cell["bear"], "neutral": cell["neutral"]}
        return out

    hist = []
    for d in dates[-NEWS_HISTORY_MAX:]:
        hist.append({"date": d, "tickers": _stats_for(d)})

    # 현재 블록 — 종목별 최근 날짜와 최근 3영업일, 그리고 최근 급증 이력
    tickers_cur = {}
    recent_dates = dates[-10:]
    all_tickers = sorted({tk for d in dates[-14:] for tk in daily[d]})
    for tk in all_tickers:
        seen = []
        for d in recent_dates:
            cell = daily.get(d, {}).get(tk)
            if not cell:
                continue
            st = _stats_for(d).get(tk)
            if st:
                seen.append({"date": d, **st})
        if not seen:
            continue
        last = seen[-1]
        last_d = _date(last["date"])
        age = (_date(asof) - last_d).days if (last_d and _date(asof)) else 999
        surges = [s for s in seen if s["surge"]]
        last_surge = surges[-1] if surges else None
        surge_age = None
        if last_surge and _date(asof) and _date(last_surge["date"]):
            surge_age = (_date(asof) - _date(last_surge["date"])).days
        tickers_cur[tk] = {
            "last_date": last["date"], "last_n": last["n"], "last_tone": last["tone"],
            "last_age_days": age,
            "recent": seen[-5:],
            "last_surge_date": last_surge["date"] if last_surge else None,
            "last_surge_flag": last_surge["flag"] if last_surge else None,
            "last_surge_tone": last_surge["tone"] if last_surge else None,
            "last_surge_n": last_surge["n"] if last_surge else None,
            "last_surge_base": last_surge["base"] if last_surge else None,
            "surge_age_days": surge_age,
        }

    surges_today = []
    for tk, st in (hist[-1]["tickers"] or {}).items() if hist else []:
        if st.get("surge"):
            surges_today.append({"ticker": tk, **st})

    summary = (f"종목 뉴스 앨범(기준 {asof}, 최근 {len(recent_dates)}일): 추적 {len(tickers_cur)}종목 · "
               f"급증 {sum(1 for t in tickers_cur.values() if t['surge_age_days'] is not None and t['surge_age_days'] <= 3)}종목"
               f" · 중복 기사 {dropped_dups}건 제거")
    if surges_today:
        summary += " · 당일 " + ", ".join(f"{x['ticker']} {x['n']}건({x['tone']})" for x in surges_today[:5])

    _ns_st = staleness(asof, now_kst().date(), MAX_TRADING_DAYS)
    return {
        "asof": asof,
        "stale": _ns_st["stale"],
        "stale_reason": _ns_st["reason"],
        "window_dates": [dates[max(0, len(dates) - 10)], asof],
        "count": len(tickers_cur),
        "tickers": tickers_cur,
        "surges_today": surges_today,
        "history": hist,
        "summary": summary,
    }


# ─────────────────────────── 4) 📈 매일 증시_브리핑 ───────────────────────────

IDX_RE = re.compile(r"(다우|S&P500|나스닥|러셀2000|VIX)\s*([\d,]+(?:\.\d+)?)\s*\(([+-]?[\d.]+)%\)")
IDX_KEYS = {"다우": "dow", "S&P500": "sp500", "나스닥": "nasdaq", "러셀2000": "russell", "VIX": "vix"}
MOVE_RE = re.compile(r"([+-]\d+\.\d+)%")
POS_WORDS = ["랠리", "급등", "폭등", "강세", "반등", "호조", "호재", "회복", "훈풍", "순유입",
             "상향", "안도", "신기록", "돌파", "최대 실적", "흥행", "수혜"]
NEG_WORDS = ["급락", "폭락", "약세", "부진", "쇼크", "실망", "우려", "순유출", "충격", "매파",
             "하향", "침체", "둔화", "경계", "위축"]


def _load_briefings():
    path = MINIAPP_ROOT / "market-briefings" / "index.html"
    try:
        html = path.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"const\s+BRIEFINGS\s*=\s*(\[.*?\n\]);", html, re.S)
    if not m:
        return None
    try:
        arr = json.loads(m.group(1))
    except Exception:  # noqa: BLE001
        return None
    return arr if isinstance(arr, list) else None


def _score_briefing(entry: dict) -> dict:
    secs = [str(s) for s in (entry.get("sections") or [])]
    first = secs[0] if secs else ""
    moves = {}
    for name, _val, chg in IDX_RE.findall(first):
        try:
            moves[IDX_KEYS[name]] = float(chg)
        except ValueError:
            pass
    idx = [moves[k] for k in ("dow", "sp500", "nasdaq", "russell") if k in moves]
    index_avg = sum(idx) / len(idx) if idx else None
    vix_chg = moves.get("vix")

    s3 = next((s for s in secs if s.strip().startswith("3)")), "")
    mv = [float(x) for x in MOVE_RE.findall(s3)]
    up = sum(1 for v in mv if v > 0)
    down = sum(1 for v in mv if v < 0)
    breadth = ((up - down) / len(mv)) if mv else None
    mover_avg = (sum(mv) / len(mv)) if mv else None

    flow_score = 0.0
    if index_avg is not None:
        flow_score += _clamp(index_avg / 1.0, -2.0, 2.0)
    if vix_chg is not None:
        flow_score -= _clamp(vix_chg / 10.0, -1.0, 1.0)
    if breadth is not None:
        flow_score += breadth
    flow_score = round(flow_score, 2)

    s2 = next((s for s in secs if s.strip().startswith("2)")), "")
    pos = sum(s2.count(w) for w in POS_WORDS)
    neg = sum(s2.count(w) for w in NEG_WORDS)
    mood_score = round(_clamp((pos - neg) / 2.0, -2.0, 2.0), 2)

    tone_score = round(0.8 * flow_score + 0.2 * mood_score, 2)
    tone = "긍정" if tone_score >= 0.75 else ("부정" if tone_score <= -0.75 else "혼조")

    if flow_score >= 1.0 and mood_score <= -0.5:
        mvf = "브리핑 신중론 vs 실제 지수 강세"
    elif flow_score <= -1.0 and mood_score >= 0.5:
        mvf = "브리핑 낙관론 vs 실제 지수 약세"
    else:
        mvf = "일치"

    return {
        "tone": tone, "tone_score": tone_score,
        "index_moves": {k: _r(v, 2) for k, v in moves.items()},
        "index_avg_pct": _r(index_avg, 2), "vix_chg_pct": _r(vix_chg, 2),
        "mover_breadth": {"up": up, "down": down, "avg_pct": _r(mover_avg, 2)},
        "flow_score": flow_score, "mood_score": mood_score, "mood_vs_flow": mvf,
    }


def build_briefing() -> dict | None:
    arr = _load_briefings()
    if not arr:
        return None
    closes = [b for b in arr if isinstance(b, dict) and b.get("kind") == "마감"]
    if not closes:
        return None
    closes_sorted = sorted(closes, key=lambda b: str(b.get("date") or ""))
    latest = closes_sorted[-1]
    scored = _score_briefing(latest)

    # 거시 ETF 자금 흐름(예언자 sectors.json macro smart_money) — 있으면 '실제 수급' 교차 확인
    macro_flow_dir = macro_flow_20d = None
    sec_doc = read_json(DATA_DIR / "sectors.json")
    if isinstance(sec_doc, dict):
        for sec in sec_doc.get("sectors") or []:
            if sec.get("id") == "macro":
                fl = ((sec.get("smart_money") or {}).get("flow") or {})
                macro_flow_dir = fl.get("direction")
                macro_flow_20d = _r(fl.get("flow_20d_usd_b"), 2)
                break

    hist = []
    for b in closes_sorted:
        sc = _score_briefing(b)
        hist.append({"date": b.get("date"), "tone": sc["tone"], "tone_score": sc["tone_score"],
                     "index_avg_pct": sc["index_avg_pct"], "vix_chg_pct": sc["vix_chg_pct"],
                     "mood_vs_flow": sc["mood_vs_flow"]})

    title = str(latest.get("title") or "")
    date_s = str(latest.get("date") or "")
    bits = [f"미국장 마감 브리핑({date_s[5:]}) 심리 '{scored['tone']}' ({scored['tone_score']:+.2f})"]
    if scored["index_avg_pct"] is not None:
        bits.append(f"지수 평균 {scored['index_avg_pct']:+.2f}%")
    if scored["vix_chg_pct"] is not None:
        bits.append(f"VIX {scored['vix_chg_pct']:+.1f}%")
    bits.append(scored["mood_vs_flow"])
    if macro_flow_dir:
        bits.append(f"매크로 ETF 자금 {macro_flow_dir}" + (f"({macro_flow_20d:+.1f}B$)" if macro_flow_20d is not None else ""))
    summary = " · ".join(bits)

    _br_st = staleness(date_s, now_kst().date(), MAX_TRADING_DAYS)
    return {
        "asof": date_s, "id": latest.get("id"), "kind": latest.get("kind"), "title": title,
        "stale": _br_st["stale"],
        "stale_reason": _br_st["reason"],
        **scored,
        "macro_flow_direction": macro_flow_dir, "macro_flow_20d_usd_b": macro_flow_20d,
        "history": hist,
        "summary": summary,
    }


# ───────────────────────────── 메인 ─────────────────────────────

ALL_SOURCES = ("semi", "radar", "news", "briefing")


def main() -> int:
    ap = argparse.ArgumentParser(description="Pickle 미니앱 4종 → 예언자 miniapp_signals.json 브리지")
    ap.add_argument("--source", default="all", help="all 또는 쉼표 구분: semi,radar,news,briefing")
    ap.add_argument("--no-extras", action="store_true", help="추가 티커(SPY·QQQ·DIA·IWM 등) Yahoo 조회 생략")
    ap.add_argument("--dry", action="store_true", help="파일을 쓰지 않고 요약만 출력")
    args = ap.parse_args()

    srcs = [s.strip() for s in str(args.source).split(",") if s.strip()]
    if not srcs or "all" in srcs:
        srcs = list(ALL_SOURCES)
    bad = [s for s in srcs if s not in ALL_SOURCES]
    if bad:
        print(f"알 수 없는 --source: {bad}", file=sys.stderr)
        return 2

    prev = read_json(OUT_DATA) or read_json(OUT_PUB) or {}
    doc = dict(prev)
    doc.setdefault("version", 1)
    hist = dict(prev.get("history") or {})
    errors = []

    print(f"[miniapp-bridge] 작업공간 {WORKSPACE} · 갱신 소스 {srcs}")
    if "semi" in srcs:
        try:
            db = _find_state_file("semi_prices.db", [])
            semi = build_semiconductor(db)
            if semi:
                doc["semiconductor"] = {k: v for k, v in semi.items() if k != "history"}
                hist["semiconductor"] = semi["history"]
                print("  · 반도체:", semi["summary"])
            else:
                errors.append("semi: semi_prices.db 없음/빈 DB")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"semi: {exc}")
            print("  ! 반도체 추출 실패:", exc)

    if "radar" in srcs:
        try:
            radar = build_radar(prev.get("moving_average_radar"), fetch_extras=not args.no_extras)
            if radar:
                doc["moving_average_radar"] = {k: v for k, v in radar.items() if k != "history"}
                hist["radar"] = radar["history"]
                print("  · 이평선:", radar["summary"])
            else:
                errors.append("radar: radar 데이터 없음")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"radar: {exc}")
            print("  ! 이평선 추출 실패:", exc)

    if "news" in srcs:
        try:
            db = _find_state_file("news_album.db", [])
            news = build_news(db)
            if news:
                doc["news_surge"] = {k: v for k, v in news.items() if k != "history"}
                hist["news"] = news["history"]
                print("  · 뉴스:", news["summary"])
            else:
                errors.append("news: news_album.db 없음/빈 DB")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"news: {exc}")
            print("  ! 뉴스 추출 실패:", exc)

    if "briefing" in srcs:
        try:
            briefing = build_briefing()
            if briefing:
                doc["market_briefing"] = {k: v for k, v in briefing.items() if k != "history"}
                hist["briefing"] = briefing["history"]
                print("  · 브리핑:", briefing["summary"])
            else:
                errors.append("briefing: BRIEFINGS 없음")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"briefing: {exc}")
            print("  ! 브리핑 추출 실패:", exc)

    now = now_kst()
    doc["version"] = 1
    doc["updated_at"] = now.isoformat(timespec="seconds")
    doc["updated_at_kst"] = now.strftime("%Y-%m-%d %H:%M KST")
    doc["note"] = ("Pickle 미니앱 4종(🔌 반도체 가격 추적 · 📡 이평선 레이더 · 🗂️ 종목 뉴스_앨범 · 📈 매일 증시_브리핑)에서 "
                   "추출한 공개 시장 신호 스냅샷. 티커·가격·추세·건수만 담고 보유 수량·평단·계좌 등 개인정보는 담지 않습니다.")
    doc["sources"] = [
        "🔌 반도체 가격 추적 — TrendForce·DRAMeXchange 공개 현물가/고정거래가 추세·피벗",
        "📡 이평선 레이더 — 보유 28종목+관심 1(총 29종목) + 지수·추가 7종목(SPY·QQQ·DIA·IWM·TSLA·COIN·AMD) 150/300일·주선 위치",
        "🗂️ 종목 뉴스_앨범 — 종목별 일별 뉴스 건수·호악재 급증(제목 유사 중복 기사 제거 후, 최근 45일 히스토리)",
        "📈 매일 증시_브리핑 — 미국장 마감 브리핑 심리 톤 vs 실제 지수·종목 흐름",
    ]
    doc["history"] = {k: hist.get(k) for k in ("semiconductor", "radar", "news", "briefing") if hist.get(k) is not None}
    doc["errors"] = errors

    parts = []
    for key in ("semiconductor", "moving_average_radar", "news_surge", "market_briefing"):
        if isinstance(doc.get(key), dict) and doc[key].get("summary"):
            parts.append(doc[key]["summary"])
    doc["summary"] = " | ".join(parts)

    out_text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    print(f"  · 요약: {doc['summary']}")
    print(f"  · JSON 크기: {len(out_text.encode('utf-8')) / 1024:.1f} KB" + (f" · 경고 {errors}" if errors else ""))
    if args.dry:
        print("[dry] 파일 쓰기 생략")
        return 0
    write_json_atomic(OUT_DATA, doc)
    write_json_atomic(OUT_PUB, doc)
    print(f"  · wrote {OUT_DATA.relative_to(ROOT)} · {OUT_PUB.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
