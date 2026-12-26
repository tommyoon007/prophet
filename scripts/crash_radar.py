#!/usr/bin/env python3
"""🛡️ 크래시 레이더 연동 — market-crash-alert 위험지수(0~100) 순수 Python 포트 + 예언자 보정 모델.

market-crash-alert(tommyoon007/market-crash-alert)의 app.js 위험지수 계산식을 그대로 옮겨
GitHub Pages의 data.json 만으로 총점·등급·그룹 점수를 계산한다(quickjs 의존 없음).
또한 이 위험지수를 예언자(🔮)의 기상 온도와 3개월 미래 곡선 보정에 반영하는
거시 리스크 드래그 / 애널리스트 낙관 편향 보정 함수도 함께 제공한다.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import urllib.request

from freshness import MAX_TRADING_DAYS, staleness

KST = dt.timezone(dt.timedelta(hours=9))
CRASH_DATA_URL = "https://tommyoon007.github.io/market-crash-alert/data.json"
CRASH_APP_URL = "https://tommyoon007.github.io/market-crash-alert/"
LOCAL_FALLBACK = ("market-crash-alert", "data.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# ---------------------------------------------------------------------------
# market-crash-alert app.js INDICATORS (id, group, weight, inverse, noMomentum, bands)
# bands: (min, max, score, status, label) — min 계열은 value >= min, max 계열은 value <= max
# ---------------------------------------------------------------------------
CRASH_INDICATORS = [
    dict(id='BAMLH0A0HYM2', name='HY OAS', group='credit', weight=20, inverse=False, no_momentum=False,
         bands=[(8, None, 5, 'extreme', '극단 위험'), (6, None, 4, 'danger', '고위험'), (5, None, 3, 'warning', '경계'), (4, None, 2, 'caution', '주의'), (3, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='BAMLH0A3HYC', name='CCC OAS', group='credit', weight=12, inverse=False, no_momentum=False,
         bands=[(12, None, 5, 'extreme', '극단 위험'), (10, None, 4, 'danger', '고위험'), (8, None, 3, 'warning', '경계'), (6, None, 2, 'caution', '주의'), (5, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='HY_OAS_CHG20', name='HY OAS 20일 변화', group='credit', weight=22, inverse=False, no_momentum=True,
         bands=[(0.75, None, 5, 'extreme', '급격한 확대'), (0.4, None, 4, 'danger', '빠른 확대'), (0.2, None, 3, 'warning', '확대 경계'), (0.08, None, 2, 'caution', '주의'), (0, None, 1, 'safe', '보합'), (None, None, 0, 'verylow', '축소')]),
    dict(id='CCC_HY_GAP', name='CCC − HY 격차', group='credit', weight=18, inverse=False, no_momentum=False,
         bands=[(9, None, 5, 'extreme', '극단 위험'), (7.5, None, 4, 'danger', '고위험'), (6.5, None, 3, 'warning', '경계'), (5.5, None, 2, 'caution', '주의'), (4.75, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='BAMLC0A0CM', name='IG OAS', group='credit', weight=16, inverse=False, no_momentum=False,
         bands=[(3.5, None, 5, 'extreme', '극단 위험'), (2.4, None, 4, 'danger', '고위험'), (1.9, None, 3, 'warning', '경계'), (1.45, None, 2, 'caution', '주의'), (1.1, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='HYG_CHG20', name='HYG 20일 변화', group='credit', weight=12, inverse=True, no_momentum=True,
         bands=[(None, -8, 5, 'extreme', '급락'), (None, -5, 4, 'danger', '고위험'), (None, -3.5, 3, 'warning', '하락 경계'), (None, -2, 2, 'caution', '주의'), (None, -0.5, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='VIXCLS', name='VIX', group='market', weight=15, inverse=False, no_momentum=False,
         bands=[(40, None, 5, 'extreme', '극단 위험'), (30, None, 4, 'danger', '고위험'), (25, None, 3, 'warning', '경계'), (20, None, 2, 'caution', '주의'), (15, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='VIX_TERM', name='VIX 기간구조(3M/1M)', group='market', weight=15, inverse=True, no_momentum=False,
         bands=[(None, 0.85, 5, 'extreme', '깊은 역전'), (None, 0.93, 4, 'danger', '강한 역전'), (None, 1, 3, 'warning', '역전 임박'), (None, 1.06, 2, 'caution', '평탄'), (None, 1.18, 1, 'safe', '보통'), (None, None, 0, 'verylow', '가파른 콘탱고')]),
    dict(id='MOVE', name='MOVE', group='market', weight=13, inverse=False, no_momentum=False,
         bands=[(155, None, 5, 'extreme', '극단 위험'), (140, None, 4, 'danger', '고위험'), (130, None, 3, 'warning', '경계'), (120, None, 2, 'caution', '주의'), (100, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='SP500_200MA_GAP', name='S&P 500 200일선 이격', group='market', weight=9, inverse=True, no_momentum=False,
         bands=[(None, -20, 5, 'extreme', '깊은 이탈'), (None, -12, 4, 'danger', '고위험'), (None, -7, 3, 'warning', '추세 이탈'), (None, -3, 2, 'caution', '주의'), (None, 2, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='KRE_CHG20', name='지역은행 20일 변화', group='market', weight=9, inverse=True, no_momentum=True,
         bands=[(None, -25, 5, 'extreme', '급락'), (None, -15, 4, 'danger', '고위험'), (None, -9, 3, 'warning', '하락 경계'), (None, -4, 2, 'caution', '주의'), (None, 2, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='VVIX', name='VVIX', group='market', weight=23, inverse=False, no_momentum=False,
         bands=[(140, None, 5, 'extreme', '극단 위험'), (120, None, 4, 'danger', '고위험'), (105, None, 3, 'warning', '경계'), (90, None, 2, 'caution', '주의'), (75, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='OPT_PCR', name='옵션 풋/콜 비율', group='market', weight=8, inverse=False, no_momentum=False,
         bands=[(4.0, None, 5, 'extreme', '극단 위험'), (3.5, None, 4, 'danger', '고위험'), (3.0, None, 3, 'warning', '경계'), (2.7, None, 2, 'caution', '주의'), (1.9, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='OPT_SKEW', name='옵션 풋/콜 IV 스큐', group='market', weight=8, inverse=False, no_momentum=False,
         bands=[(9.5, None, 5, 'extreme', '극단 위험'), (7.5, None, 4, 'danger', '고위험'), (6.0, None, 3, 'warning', '경계'), (4.8, None, 2, 'caution', '주의'), (3.5, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='NFCI', name='NFCI', group='financial', weight=20, inverse=False, no_momentum=False,
         bands=[(1, None, 5, 'extreme', '극단 위험'), (0.5, None, 4, 'danger', '고위험'), (0.25, None, 3, 'warning', '경계'), (0, None, 2, 'caution', '주의'), (-0.5, None, 1, 'safe', '완화적'), (None, None, 0, 'verylow', '매우 완화적')]),
    dict(id='SOFR_IORB_MA5', name='SOFR − IORB (5일 평균)', group='financial', weight=25, inverse=False, no_momentum=False,
         bands=[(20, None, 5, 'extreme', '극단 위험'), (10, None, 4, 'danger', '고위험'), (5, None, 3, 'warning', '경계'), (2, None, 2, 'caution', '주의'), (0, None, 1, 'safe', '보통'), (None, None, 0, 'verylow', '낮음')]),
    dict(id='NET_LIQ_CHG13', name='연준 순유동성 13주 변화', group='financial', weight=35, inverse=True, no_momentum=False,
         bands=[(None, -7, 5, 'extreme', '극단 축소'), (None, -5, 4, 'danger', '급격한 축소'), (None, -3, 3, 'warning', '축소 경계'), (None, -1.5, 2, 'caution', '주의'), (None, 0, 1, 'safe', '약한 축소'), (None, None, 0, 'verylow', '유동성 확대')]),
    dict(id='DFII10_CHG20', name='10Y 실질금리 20일 변화', group='financial', weight=20, inverse=False, no_momentum=True,
         bands=[(0.6, None, 5, 'extreme', '극단 급등'), (0.37, None, 4, 'danger', '가파른 급등'), (0.27, None, 3, 'warning', '경계'), (0.15, None, 2, 'caution', '주의'), (0, None, 1, 'safe', '보합'), (None, None, 0, 'verylow', '완화')]),
    dict(id='T10Y2Y', name='10Y - 2Y', group='recession', weight=30, inverse=True, no_momentum=False,
         bands=[(None, -1, 5, 'extreme', '깊은 역전'), (None, -0.5, 4, 'danger', '강한 역전'), (None, 0, 3, 'warning', '역전'), (None, 0.25, 2, 'caution', '역전 해소·평탄'), (None, 0.75, 1, 'safe', '완만한 정상화'), (None, None, 0, 'verylow', '양의 금리차')]),
    dict(id='T10Y3M', name='10Y - 3M', group='recession', weight=30, inverse=True, no_momentum=False,
         bands=[(None, -1, 5, 'extreme', '깊은 역전'), (None, -0.5, 4, 'danger', '강한 역전'), (None, 0, 3, 'warning', '역전'), (None, 0.25, 2, 'caution', '역전 해소·평탄'), (None, 1, 1, 'safe', '완만한 정상화'), (None, None, 0, 'verylow', '양의 금리차')]),
    dict(id='SAHMREALTIME', name='Sahm Rule', group='recession', weight=40, inverse=False, no_momentum=False,
         bands=[(0.5, None, 5, 'extreme', '공식 신호 기준 도달'), (0.4, None, 4, 'danger', '매우 근접'), (0.3, None, 3, 'warning', '상승 경계'), (0.2, None, 2, 'caution', '주의'), (0.1, None, 1, 'safe', '초기 상승'), (None, None, 0, 'verylow', '낮음')]),
]

CRASH_GROUPS = {
    "credit": {"label": "신용 위험", "weight": 38},
    "market": {"label": "시장 스트레스", "weight": 37},
    "financial": {"label": "금융여건", "weight": 15},
    "recession": {"label": "경기침체 신호", "weight": 10},
}

CRASH_MODEL = dict(level_weight=0.55, percentile_weight=0.45, percentile_low=0.60, percentile_high=0.95,
                   momentum_weight=0.18, momentum_cap=2.5,
                   momentum_steps=((5, 0.50), (20, 0.35)))

OVERALL_RISK_BANDS = [
    (0, 9, "극안정", "지표 전반이 역사적 저점, 과도한 안도감만 유의"),
    (10, 19, "매우 낮음", "신용·경기 모두 평온한 확장 구간"),
    (20, 29, "낮음", "일상적인 시장 변동 범위"),
    (30, 39, "관심", "일부 선행 지표가 평균 위로 고개를 드는 구간"),
    (40, 49, "주의", "단기 변동성·금리·은행주 약세 등 경계 신호 누적"),
    (50, 59, "경계", "스트레스가 뚜렷해 공격적 추격 매수 자제, 현금·방어 비중 점검"),
    (60, 69, "고위험", "본격적인 위험 회피·신용 경색 진행 (62점 이상 긴급 경보)"),
    (70, 79, "심각", "대형 조정·약세장 전환 위험이 큰 구간"),
    (80, 89, "위기", "유동성·신용 충격이 시장 전반으로 번지는 구간"),
    (90, 100, "극단 공황", "2008년·2020년 쇼크급 시스템 위기 구간"),
]

STATUS_TEXT = {"verylow": "매우 낮음", "safe": "낮음", "caution": "주의", "warning": "경계",
               "danger": "고위험", "extreme": "극단 위험", "unknown": "판단 보류"}


def _latest_obs(series):
    obs = (series or {}).get("observations") or []
    best = None
    for row in obs:
        if isinstance(row, list) and len(row) >= 2 and row[1] is not None:
            if best is None or str(row[0]) > str(best[0]):
                best = row
    return (best[0], float(best[1])) if best else (None, None)


def _clean_obs(series):
    obs = (series or {}).get("observations") or []
    out = []
    for row in obs:
        if isinstance(row, list) and len(row) >= 2 and row[1] is not None:
            try:
                out.append([str(row[0]), float(row[1])])
            except (TypeError, ValueError):
                continue
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def _get_risk_band(value, ind):
    for band in ind["bands"]:
        lo, hi, _score, _status, _label = band
        if ind["inverse"]:
            if hi is None or value <= hi:
                return band
        else:
            if lo is None or value >= lo:
                return band
    return ind["bands"][-1]


def _percentile_of(quantiles, value):
    if not quantiles or len(quantiles) < 2:
        return None
    if value <= quantiles[0][1]:
        return 0.005
    if value >= quantiles[-1][1]:
        return 0.995
    for i in range(1, len(quantiles)):
        if value <= quantiles[i][1]:
            low_p, low_v = quantiles[i - 1]
            high_p, high_v = quantiles[i]
            span = high_v - low_v
            ratio = 0.5 if span == 0 else (value - low_v) / span
            return low_p + (high_p - low_p) * ratio
    return 0.995


def _risk_percentile(ind, value, obs_series):
    cal = (obs_series or {}).get("calibration") or {}
    raw = _percentile_of(cal.get("quantiles"), value)
    if raw is None:
        return None
    return 1 - raw if ind["inverse"] else raw


def _normalize_percentile(p):
    span = CRASH_MODEL["percentile_high"] - CRASH_MODEL["percentile_low"]
    if not span:
        return 0.0
    return max(0.0, min(1.0, (p - CRASH_MODEL["percentile_low"]) / span))


def _momentum_z(ind, series, offset=0):
    if ind["no_momentum"]:
        return 0.0
    obs = _clean_obs(series)
    cal = (series or {}).get("calibration") or {}
    if offset >= len(obs):
        return 0.0
    latest_value = obs[offset][1]
    direction = -1 if ind["inverse"] else 1
    changes = cal.get("change") or {}
    weighted = 0.0
    weight_used = 0.0
    for step, weight in CRASH_MODEL["momentum_steps"]:
        if offset + step >= len(obs):
            continue
        prev_value = obs[offset + step][1]
        stats = changes.get(str(step)) or {}
        deviation = stats.get("std")
        try:
            deviation = float(deviation)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(deviation) or deviation <= 0:
            continue
        weighted += weight * ((direction * (latest_value - prev_value)) / deviation)
        weight_used += weight
    if not weight_used:
        return 0.0
    z = weighted / weight_used
    cap = CRASH_MODEL["momentum_cap"]
    return max(-cap, min(cap, z))


def _indicator_contribution(ind, series, offset=0):
    obs = _clean_obs(series)
    if offset >= len(obs):
        return None
    value = obs[offset][1]
    band = _get_risk_band(value, ind)
    level = band[2] / 5.0
    pct = _risk_percentile(ind, value, series)
    relative = None if pct is None else _normalize_percentile(pct)
    if relative is not None:
        contribution = CRASH_MODEL["level_weight"] * level + CRASH_MODEL["percentile_weight"] * relative
    else:
        contribution = level
    return dict(indicator=ind, value=value, date=obs[offset][0], score=band[2], band=band,
                contribution=max(0.0, min(1.0, contribution)), momentum=_momentum_z(ind, series, offset))


def _apply_momentum(base, momentum):
    value = 100 * base * (1 + CRASH_MODEL["momentum_weight"] * momentum)
    return int(round(max(0.0, min(100.0, value))))


def _blend(items):
    weight_sum = sum(it["indicator"]["weight"] for it in items)
    if not weight_sum:
        return 0.0, 0.0, 0
    contribution = sum(it["indicator"]["weight"] * it["contribution"] for it in items) / weight_sum
    momentum = sum(it["indicator"]["weight"] * it["momentum"] for it in items) / weight_sum
    return contribution, momentum, _apply_momentum(contribution, momentum)


def build_risk_state(data, offset=0):
    items = []
    for ind in CRASH_INDICATORS:
        series = (data or {}).get(ind["id"])
        if not series:
            continue
        item = _indicator_contribution(ind, series, offset)
        if item:
            items.append(item)
    if not items:
        return dict(score=None, base=None, momentum=0.0, available_count=0, groups={}, details=[])
    groups = {}
    for key, config in CRASH_GROUPS.items():
        gi = [it for it in items if it["indicator"]["group"] == key]
        if not gi:
            groups[key] = dict(label=config["label"], weight=config["weight"], base=None, momentum=0.0, score=None)
            continue
        base, mom, score = _blend(gi)
        groups[key] = dict(label=config["label"], weight=config["weight"], base=base, momentum=mom, score=score)
    wsum = 0.0
    base_sum = 0.0
    mom_sum = 0.0
    for key, config in CRASH_GROUPS.items():
        g = groups[key]
        if g["score"] is None:
            continue
        wsum += config["weight"]
        base_sum += config["weight"] * g["base"]
        mom_sum += config["weight"] * g["momentum"]
    if not wsum:
        return dict(score=None, base=None, momentum=0.0, available_count=len(items), groups=groups, details=items)
    base = base_sum / wsum
    momentum = mom_sum / wsum
    return dict(score=_apply_momentum(base, momentum), base=base, momentum=momentum,
                available_count=len(items), groups=groups, details=items)


def overall_status(score):
    if score is None:
        return "unknown"
    if score >= 75:
        return "extreme"
    if score >= 62:
        return "danger"
    if score >= 48:
        return "warning"
    if score >= 34:
        return "caution"
    if score >= 20:
        return "safe"
    return "verylow"


def overall_band(score):
    if score is None:
        return None
    for lo, hi, label, meaning in OVERALL_RISK_BANDS:
        if lo <= score <= hi:
            return dict(label=label, meaning=meaning)
    return None


def _kst(iso_utc):
    if not iso_utc:
        return None
    try:
        d = dt.datetime.fromisoformat(str(iso_utc).replace("Z", "+00:00"))
        return d.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")
    except Exception:  # noqa: BLE001
        return str(iso_utc)


def compute_crash_radar(payload):
    """data.json → 예언자가 쓰는 요약 dict."""
    data = (payload or {}).get("data") or {}
    state = build_risk_state(data)
    score = state.get("score")
    if score is None:
        return None

    def latest(ind_id):
        return _latest_obs(data.get(ind_id))[1]

    groups = {k: (g.get("score") if g.get("score") is not None else None) for k, g in state["groups"].items()}
    band = overall_band(score) or {}
    status = overall_status(score)
    latest_obs_dates = [d for d, _v in (_latest_obs(data.get(i["id"])) for i in CRASH_INDICATORS) if d]
    latest_observation = (payload or {}).get("latest_observation") or (max(latest_obs_dates) if latest_obs_dates else None)
    obs_age_days = None
    if latest_observation:
        try:
            obs_dt = dt.datetime.strptime(latest_observation, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
            obs_age_days = (dt.datetime.now(dt.timezone.utc) - obs_dt).days
        except Exception:  # noqa: BLE001
            obs_age_days = None
    # 2026-12-23 필터링 강화: 달력일 4일 → 미국 거래일 3거래일 초과 시 stale(주말·NYSE 휴장 제외).
    # stale 이면 예언자 보정(기상 감점·3개월 기대)에서 자동 제외한다(update_data.py).
    obs_st = staleness(latest_observation, dt.datetime.now(KST).date(), MAX_TRADING_DAYS)

    def r(v, n=2):
        return None if v is None else round(float(v), n)

    return dict(
        source="tommyoon007/market-crash-alert",
        source_url=CRASH_APP_URL,
        data_url=CRASH_DATA_URL,
        score=score,
        status=status,
        status_text=STATUS_TEXT.get(status, "—"),
        band_label=band.get("label"),
        band_meaning=band.get("meaning"),
        groups=groups,
        momentum=r(state.get("momentum"), 2),
        vix=r(latest("VIXCLS")),
        vvix=r(latest("VVIX")),
        hy_oas=r(latest("BAMLH0A0HYM2")),
        hy_oas_chg20=r(latest("HY_OAS_CHG20")),
        hyg=r(latest("HYG")),
        hyg_chg20=r(latest("HYG_CHG20")),
        yield_spread_10y2y=r(latest("T10Y2Y")),
        yield_spread_10y3m=r(latest("T10Y3M")),
        sp500_200ma_gap=r(latest("SP500_200MA_GAP")),
        kre_chg20=r(latest("KRE_CHG20")),
        latest_observation=latest_observation,
        obs_age_days=obs_age_days,
        obs_age_trading_days=obs_st.get("trading_days"),
        updated_at=(payload or {}).get("updated_at"),
        updated_at_kst=_kst((payload or {}).get("updated_at")),
        fetched_at=dt.datetime.now(KST).isoformat(timespec="seconds"),
        live=True,
        stale=obs_st["stale"],
        stale_reason=(obs_st["reason"] if obs_st["stale"] else None),
        stale_policy=f"latest_observation 기준 미국 거래일 {MAX_TRADING_DAYS}거래일 초과 시 stale — 점수·보정에서 제외(주말·NYSE 휴장 제외)",
    )


def fetch_crash_radar(prev=None, timeout=25):
    """GitHub Pages의 market-crash-alert data.json 을 받아 요약한다.
    실패하면 로컬 사본 → 이전 sectors.json의 crash_radar 순으로 폴백한다."""
    payload = None
    try:
        req = urllib.request.Request(CRASH_DATA_URL, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"  ! 크래시 레이더 fetch 실패({e}) — 로컬/이전값 폴백 시도", flush=True)
    if payload is None:
        from pathlib import Path
        local = Path(__file__).resolve().parent.parent.parent.joinpath(*LOCAL_FALLBACK)
        if local.exists():
            try:
                payload = json.loads(local.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                payload = None
    if payload is not None:
        try:
            out = compute_crash_radar(payload)
            if out:
                return out
        except Exception as e:  # noqa: BLE001
            print(f"  ! 크래시 레이더 계산 실패(무시): {e}", flush=True)
    if prev:
        stale = dict(prev)
        stale["live"] = False
        stale["stale"] = True
        stale["stale_reason"] = "이전 sectors.json 크래시 레이더 폴백(실시간 조회 실패) — stale, 점수·보정에서 제외"
        return stale
    return None


# ---------------------------------------------------------------------------
# 🔮 예언자 보정 모델 — 거시 리스크 드래그 + 애널리스트 낙관 편향 보정
# ---------------------------------------------------------------------------
# 섹터별 크래시 위험 민감도(베타): 크립토·한국·반도체가 가장 민감, 방어주가 가장 둔감
SECTOR_RISK_BETA = {
    # GICS 25개 산업군
    "energy": 0.85, "materials": 1.10, "capital-goods": 1.00, "comm-services": 0.95,
    "transportation": 1.05, "autos": 1.25, "durables-apparel": 1.15,
    "consumer-services": 1.05, "disc-retail": 1.20, "staples-retail": 0.50,
    "food-bev": 0.45, "household": 0.45, "health-equip": 0.65,
    "pharma-biotech": 0.60, "banks": 1.20, "financial-services": 1.15,
    "insurance": 0.95, "software": 1.20, "tech-hardware": 1.10,
    "semiconductors": 1.35, "telecom": 0.70, "media": 1.05,
    "utilities": 0.60, "reits": 1.10, "realestate-mgmt": 1.25,
    # AI·인공지능 테마 (2026-12-24 신설)
    "ai": 1.30,
    # 거시·크립토·한국 3개 축
    "macro": 0.90, "crypto": 1.60, "korea": 1.35,
    # 구 15개 체계 호환
    "semi-ai": 1.35, "tech": 1.15, "comm": 0.95, "cons-disc": 1.25,
    "cons-stap": 0.45, "finance": 1.15, "healthcare": 0.65, "industrial": 1.00,
    "realestate": 1.15,
}

CALIB = dict(
    analyst_cap_pct=14.0,        # 월가 목표가 여력 포화 상한(±14%/년) — 낙관 편향 보정
    analyst_scale_pct=42.0,      # tanh 포화 스케일: 14*tanh(목표가여력/42)
    analyst_conf_min=0.45,       # 기상 온도가 낮은 섹터는 애널리스트 목표가 신뢰도를 깎는다
    tone_scale_pct=7.0,          # 기상 온도 (score-50)/50 * 7
    trend_scale=0.18,            # 최근 6개월 수익률(±30%로 캡) × 0.18
    trend_cap_pct=30.0,
    ma150_drag_max_pct=4.0,      # 150일선 아래 −10%~−40% 구간에서 최대 −4%
    baseline_12m_pct=5.0,        # 장기 시장 드리프트 기준선
    w_analyst=0.45, w_tone=0.25, w_trend=0.18, w_baseline=0.12,  # 목표가 있을 때
    w_tone_na=0.35, w_trend_na=0.30, w_baseline_na=0.35,        # 목표가 없을 때
    stress_threshold=25.0,       # 크래시 스트레스 시작점(0~100)
    stress_span=65.0,
    drag_max_12m_pct=20.0,       # 스트레스 100·β1일 때 최대 −20%/년
    weather_penalty_max_pts=10.0,  # 같은 조건에서 기상 온도 최대 감점
    horizon_days=60, trading_days=252,
)


def macro_stress(crash):
    """총점과 그룹 점수(신용·시장)를 섞은 거시 스트레스 지수(0~100)."""
    if not crash or crash.get("score") is None:
        return None
    g = crash.get("groups") or {}
    credit = g.get("credit")
    market = g.get("market")
    credit = crash.get("score") if credit is None else credit
    market = crash.get("score") if market is None else market
    return 0.65 * crash["score"] + 0.20 * credit + 0.15 * market


def stress_ratio(crash):
    ms = macro_stress(crash)
    if ms is None:
        return 0.0, None
    return max(0.0, min(1.0, (ms - CALIB["stress_threshold"]) / CALIB["stress_span"])), ms


def risk_drag_12m(stress, beta):
    return -((stress ** 1.15) * CALIB["drag_max_12m_pct"] * beta)


def weather_penalty(stress, beta):
    return (stress ** 1.15) * CALIB["weather_penalty_max_pts"] * beta


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def calibrate_future(future, base_score, primary_metrics, crash, beta=1.0):
    """future(원계 목표가 여력) + 기상 점수 + 추세 + 크래시 레이더 → 보정된 3개월 기대.

    반환: (calibrated dict, weather_penalty_points)"""
    stress, ms = stress_ratio(crash)

    raw_tu = future.get("target_upside_pct") if future else None
    tone_12m = ((base_score if base_score is not None else 50.0) - 50.0) / 50.0 * CALIB["tone_scale_pct"]
    r6 = (primary_metrics or {}).get("change_6m_pct")
    trend_12m = _clamp(r6, -CALIB["trend_cap_pct"], CALIB["trend_cap_pct"]) * CALIB["trend_scale"] if r6 is not None else 0.0
    dist150 = (primary_metrics or {}).get("dist_ma150_pct")
    trend_drag_12m = -_clamp((-dist150 - 10.0) / 30.0, 0.0, 1.0) * CALIB["ma150_drag_max_pct"] if dist150 is not None else 0.0
    baseline_12m = CALIB["baseline_12m_pct"]
    analyst_12m = None
    analyst_conf = None
    if raw_tu is not None:
        analyst_conf = _clamp(CALIB["analyst_conf_min"] + (1.0 - CALIB["analyst_conf_min"]) * _clamp((base_score if base_score is not None else 50.0) / 60.0, 0.0, 1.0),
                              CALIB["analyst_conf_min"], 1.0)
        analyst_12m = CALIB["analyst_cap_pct"] * math.tanh(raw_tu / CALIB["analyst_scale_pct"]) * analyst_conf
    drag = risk_drag_12m(stress, beta)

    if analyst_12m is not None:
        exp_12m = (CALIB["w_analyst"] * analyst_12m + CALIB["w_tone"] * tone_12m
                   + CALIB["w_trend"] * trend_12m + CALIB["w_baseline"] * baseline_12m
                   + trend_drag_12m + drag)
    else:
        exp_12m = (CALIB["w_tone_na"] * tone_12m + CALIB["w_trend_na"] * trend_12m
                   + CALIB["w_baseline_na"] * baseline_12m + trend_drag_12m + drag)
    exp_3m = ((1.0 + exp_12m / 100.0) ** (CALIB["horizon_days"] / CALIB["trading_days"]) - 1.0) * 100.0
    penalty = weather_penalty(stress, beta)

    direction = "상향" if exp_3m >= 0.5 else ("하향" if exp_3m <= -0.5 else "보합")
    cal = dict(
        expected_3m_pct=round(exp_3m, 2),
        expected_12m_pct=round(exp_12m, 2),
        analyst_12m_pct=round(analyst_12m, 2) if analyst_12m is not None else None,
        analyst_conf=round(analyst_conf, 2) if analyst_conf is not None else None,
        tone_12m_pct=round(tone_12m, 2),
        trend_12m_pct=round(trend_12m, 2),
        trend_drag_pct=round(trend_drag_12m, 2),
        risk_drag_pct=round(drag, 2),
        risk_beta=beta,
        crash_score=(crash or {}).get("score") if crash else None,
        macro_stress=round(ms, 1) if ms is not None else None,
        stress_ratio=round(stress, 3),
        direction=direction,
    )
    return cal, round(penalty, 2)
