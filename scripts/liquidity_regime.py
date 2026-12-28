#!/usr/bin/env python3
"""💧 유동성 체제 배지(확장 / 중립 / 경색) — 표시 전용 · 점수식 미반영.

2014~2026 백테스트(work/shadow-v2-liquidity-backtest/REPORT.md 9절)에서 유동성 4종은
Shadow v2·예언자 적중률을 유의하게 올리지 못해 점수에는 반영하지 않고, 체제 배지만
표시한다. 규칙(표시 전용):

  확장: NET_LIQ 13주 변화 ≥ +2.0% AND M2 YoY ≥ +2.0% AND SOFR−IORB MA5 < 0bp
  경색: NET_LIQ 13주 변화 ≤ −2.0% OR  SOFR−IORB MA5 ≥ +10bp OR  M2 YoY < 0%
  중립: 그 외

입력 출처(우선순위)
  1) 💧 유동성 레이더 공개 JSON — https://tommyoon007.github.io/liquidity-radar/data/liquidity.json
  2) market-crash-alert 공개 JSON — https://tommyoon007.github.io/market-crash-alert/data.json
     (shadowV2.netLiqChg13Pct · shadowV2.liquidityNote.{sofrIorBMa5Bp, m2YoyPct})
  3) 저장소 시드 스냅샷 data/liquidity_regime_seed.json (2026-12-28 백테스트 기준값)
  4) 이전 sectors.json 의 liquidity_regime (마지막 정상값)

실행
  python3 scripts/liquidity_regime.py            # 지금 공개 JSON으로 계산해 출력만
  python3 scripts/liquidity_regime.py --patch    # data/sectors.json · public/data/sectors.json 에 반영
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PUBLIC_DATA = ROOT / "public" / "data"
SEED_FILE = DATA / "liquidity_regime_seed.json"
KST = dt.timezone(dt.timedelta(hours=9))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

RADAR_URL = "https://tommyoon007.github.io/liquidity-radar/data/liquidity.json"
CRASH_URL = "https://tommyoon007.github.io/market-crash-alert/data.json"
DEFAULT_TIMEOUT = 8

# 규칙 임계값 — work/shadow-v2-liquidity-backtest/REPORT.md 9절 그대로.
EXPANSION_NET_LIQ_MIN = 2.0
EXPANSION_M2_MIN = 2.0
EXPANSION_SOFR_BELOW = 0.0
STRESS_NET_LIQ_MAX = -2.0
STRESS_SOFR_MIN = 10.0
STRESS_M2_BELOW = 0.0

RULE_TEXT = ("확장: NET_LIQ 13주 ≥ +2.0% & M2 YoY ≥ +2.0% & SOFR−IORB MA5 < 0bp · "
             "경색: NET_LIQ 13주 ≤ −2.0% | SOFR−IORB MA5 ≥ +10bp | M2 YoY < 0% · 중립: 그 외")
NOTE_TEXT = "표시 전용 유동성 체제 배지 — 매매 지시 아님 · 점수식 미반영 · 2014~2026 백테스트 기준"


def classify_liquidity_regime(net_liq_13w_pct, m2_yoy_pct, sofr_iorb_ma5_bp):
    """NET_LIQ 13주 변화(%) · M2 YoY(%) · SOFR−IORB MA5(bp) → '확장' | '중립' | '경색'.

    None 인 입력은 그 조건을 건너뛴다(SOFR은 2018-04 이전 미가용 → 조건 생략, 백테스트와 동일).
    """
    stress = (
        (net_liq_13w_pct is not None and net_liq_13w_pct <= STRESS_NET_LIQ_MAX)
        or (sofr_iorb_ma5_bp is not None and sofr_iorb_ma5_bp >= STRESS_SOFR_MIN)
        or (m2_yoy_pct is not None and m2_yoy_pct < STRESS_M2_BELOW)
    )
    if stress:
        return "경색"
    expansion = (
        net_liq_13w_pct is not None and net_liq_13w_pct >= EXPANSION_NET_LIQ_MIN
        and m2_yoy_pct is not None and m2_yoy_pct >= EXPANSION_M2_MIN
        and (sofr_iorb_ma5_bp is None or sofr_iorb_ma5_bp < EXPANSION_SOFR_BELOW)
    )
    if expansion:
        return "확장"
    return "중립"


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _day_diff(newer, older):
    try:
        return (dt.date.fromisoformat(str(newer)[:10]) - dt.date.fromisoformat(str(older)[:10])).days
    except ValueError:
        return None


def inputs_from_liquidity_radar(doc):
    """💧 유동성 레이더 liquidity.json(series.points) → 배지 입력 3종 + 각 기준일."""
    series = (doc or {}).get("series") or {}
    out = {}

    sofr_pts = ((series.get("sofr_iorb") or {}).get("points")) or []
    vals = [(str(p[0]), _num(p[1])) for p in sofr_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
    vals = [(d, v) for d, v in vals if v is not None]
    if len(vals) >= 5:
        last5 = vals[-5:]
        out["sofrIorBMa5Bp"] = round(sum(v for _d, v in last5) / 5.0, 1)
        out["sofrDate"] = last5[-1][0]

    net_pts = ((series.get("net_liquidity") or {}).get("points")) or []
    nvals = [(str(p[0]), _num(p[1])) for p in net_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
    nvals = [(d, v) for d, v in nvals if v is not None]
    if len(nvals) >= 14:
        last_day, last_v = nvals[-1]
        base_day, base_v = nvals[-14]
        span = _day_diff(last_day, base_day)
        if base_v and span is not None and 75 <= span <= 110:
            out["netLiqChg13Pct"] = round((last_v / base_v - 1.0) * 100.0, 2)
            out["netLiqDate"] = last_day

    m2_pts = ((series.get("m2_yoy") or {}).get("points")) or []
    mvals = [(str(p[0]), _num(p[1])) for p in m2_pts if isinstance(p, (list, tuple)) and len(p) >= 2]
    mvals = [(d, v) for d, v in mvals if v is not None]
    if mvals:
        out["m2Date"] = mvals[-1][0]
        out["m2YoyPct"] = round(mvals[-1][1], 2)

    meta = (doc or {}).get("meta") or {}
    if meta.get("data_as_of"):
        out["dataAsOf"] = str(meta["data_as_of"])
    return out


def inputs_from_crash_alert(doc):
    """market-crash-alert data.json(shadowV2) → 배지 입력 3종."""
    sv = (doc or {}).get("shadowV2") or {}
    note = sv.get("liquidityNote") or {}
    out = {}
    net = _num(sv.get("netLiqChg13Pct"))
    if net is not None:
        out["netLiqChg13Pct"] = round(net, 2)
        if sv.get("netLiqDate"):
            out["netLiqDate"] = str(sv["netLiqDate"])
    sofr = _num(note.get("sofrIorBMa5Bp"))
    if sofr is None:
        obs = (((doc or {}).get("data") or {}).get("SOFR_IORB_MA5") or {}).get("observations") or []
        if obs and isinstance(obs[0], (list, tuple)) and len(obs[0]) >= 2:
            sofr = _num(obs[0][1])
            out["sofrDate"] = str(obs[0][0])
    if sofr is not None:
        out["sofrIorBMa5Bp"] = round(sofr, 1)
        if note.get("sofrDate"):
            out["sofrDate"] = str(note["sofrDate"])
    m2 = _num(note.get("m2YoyPct"))
    if m2 is not None:
        out["m2YoyPct"] = round(m2, 2)
        if note.get("m2Date"):
            out["m2Date"] = str(note["m2Date"])
    return out


def _has_inputs(inputs):
    return any(_num((inputs or {}).get(k)) is not None
               for k in ("netLiqChg13Pct", "m2YoyPct", "sofrIorBMa5Bp"))


def build_liquidity_regime(inputs, source, source_url=None, fallback=False):
    inputs = dict(inputs or {})
    net = _num(inputs.get("netLiqChg13Pct"))
    m2 = _num(inputs.get("m2YoyPct"))
    sofr = _num(inputs.get("sofrIorBMa5Bp"))
    dates = [inputs.get("netLiqDate"), inputs.get("sofrDate"), inputs.get("m2Date")]
    as_of = max([str(d) for d in dates if d] or [""]) or None
    out = {
        "state": classify_liquidity_regime(net, m2, sofr),
        "netLiqChg13Pct": net,
        "m2YoyPct": m2,
        "sofrIorBMa5Bp": sofr,
        "netLiqDate": inputs.get("netLiqDate"),
        "sofrDate": inputs.get("sofrDate"),
        "m2Date": inputs.get("m2Date"),
        "asOf": as_of,
        "dataAsOf": inputs.get("dataAsOf"),
        "source": source,
        "source_url": source_url,
        "fallback": bool(fallback),
        "rule": RULE_TEXT,
        "note": NOTE_TEXT,
        "updated_at": dt.datetime.now(KST).isoformat(timespec="seconds"),
    }
    return out


def _get_json(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_seed():
    try:
        return json.loads(SEED_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def fetch_liquidity_regime(prev=None, timeout=DEFAULT_TIMEOUT, quiet=False):
    """공개 JSON 2곳 → 시드 스냅샷 → 이전 값 순으로 폴백해 체제 배지를 만든다(실패해도 앱은 계속)."""
    def log(msg):
        if not quiet:
            print(msg, flush=True)

    # 1) 💧 유동성 레이더
    try:
        doc = _get_json(RADAR_URL, timeout)
        inputs = inputs_from_liquidity_radar(doc)
        if _has_inputs(inputs):
            out = build_liquidity_regime(inputs, "유동성 레이더 (tommyoon007/liquidity-radar)", RADAR_URL)
            log(f"  · 유동성 체제(유동성 레이더): {out['state']} — NET_LIQ 13주 {out['netLiqChg13Pct']}% · "
                f"M2 YoY {out['m2YoyPct']}% · SOFR−IORB MA5 {out['sofrIorBMa5Bp']}bp · 기준일 {out['asOf']}")
            return out
    except Exception as e:  # noqa: BLE001
        log(f"  ! 유동성 레이더 fetch 실패({e}) — market-crash-alert 폴백")

    # 2) market-crash-alert data.json (shadowV2)
    try:
        doc = _get_json(CRASH_URL, timeout)
        inputs = inputs_from_crash_alert(doc)
        if all(_num(inputs.get(k)) is not None for k in ("netLiqChg13Pct", "m2YoyPct", "sofrIorBMa5Bp")):
            out = build_liquidity_regime(inputs, "market-crash-alert data.json (shadowV2)", CRASH_URL)
            log(f"  · 유동성 체제(market-crash-alert 폴백): {out['state']} — NET_LIQ 13주 {out['netLiqChg13Pct']}% · "
                f"M2 YoY {out['m2YoyPct']}% · SOFR−IORB MA5 {out['sofrIorBMa5Bp']}bp · 기준일 {out['asOf']}")
            return out
        log("  ! market-crash-alert data.json 에 유동성 참고 값이 아직 없음 — 시드 스냅샷 폴백")
    except Exception as e:  # noqa: BLE001
        log(f"  ! market-crash-alert fetch 실패({e}) — 시드 스냅샷 폴백")

    # 3) 저장소 시드 스냅샷(2026-12-28 백테스트 기준)
    seed = load_seed()
    if seed and _has_inputs(seed):
        out = build_liquidity_regime(seed, "백테스트 기준 스냅샷 (2026-12-28)", None, fallback=True)
        log(f"  · 유동성 체제(시드 폴백): {out['state']} — 기준일 {out['asOf']}")
        return out

    # 4) 이전 sectors.json 값
    if isinstance(prev, dict) and prev.get("state"):
        out = dict(prev)
        out["fallback"] = True
        out["updated_at"] = dt.datetime.now(KST).isoformat(timespec="seconds")
        log(f"  · 유동성 체제(이전값 유지): {out.get('state')}")
        return out
    return None


def patch_sectors(regime=None):
    """data/sectors.json · public/data/sectors.json 에 liquidity_regime 만 갱신한다."""
    path = DATA / "sectors.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    if regime is None:
        regime = fetch_liquidity_regime((doc or {}).get("liquidity_regime"))
    if not regime:
        raise SystemExit("liquidity_regime 계산 실패")
    doc["liquidity_regime"] = regime
    text = json.dumps(doc, ensure_ascii=False, indent=1)
    path.write_text(text, encoding="utf-8")
    (PUBLIC_DATA / "sectors.json").write_text(text, encoding="utf-8")
    print(f"[OK] sectors.json liquidity_regime = {regime['state']} (기준일 {regime['asOf']}, 출처 {regime['source']})")
    return regime


if __name__ == "__main__":
    if "--patch" in sys.argv:
        patch_sectors()
    else:
        print(json.dumps(fetch_liquidity_regime(), ensure_ascii=False, indent=1))
