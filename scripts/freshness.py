#!/usr/bin/env python3
"""🕒 기준일(as_of) 신선도 판정 — 파생·크래시·스냅샷·미니앱 교차 데이터 공통 컷오프

2026-12-23 데이터 필터링 강화: 오래된 교차 데이터가 실제 신호처럼 점수·shadow 보정에
섞이지 않도록 **미국 거래일 기준 3거래일 초과 시 자동 제외(stale)** 로 통일한다.

기준 선택 이유
  · 달력일 3일로 자르면 금요일 종가·데이터가 주말을 지나 월요일(2일)·화요일(3일)엔
    살아 있어도 수요일(4일)에 바로 잘려, 정상적인 주말 간격까지 오래된 데이터로
    취급하는 문제가 생긴다.
  · 반대로 달력일 4~7일 허용(기존 4~7일)은 주말 + 공휴일이 겹치면 5~6일 묵은
    스냅샷이 신호로 섞일 수 있다.
  · 그래서 **주말(토·일)과 미국 증시 휴장일(뉴욕증권거래소 기준)을 뺀 거래일 경과 수**로
    센다. `as_of` 당일은 0거래일, 다음 거래일은 1거래일 …
      금요일 데이터 → 월요일 1 · 화요일 2 · 수요일 3(허용) · 목요일 4(제외)
      월요일(휴장) 전 금요일 데이터 → 화요일 1 · 수요일 2 · 목요일 3(허용) · 금요일 4(제외)
    즉 "3거래일 초과(>=4거래일)" 부터 stale 이다.

미국 증시 휴장일(2025~2028)은 규칙으로 계산한다 — 새해·마틴루터킹·대통령의 날·
성금요일(부활절 계산)·메모리얼데이·준틴스·독립기념일·노동절·추수감사절·크리스마스,
토요일이면 전날 금요일 / 일요일이면 다음 월요일로 대체(observed).
(예외 휴장 — 9·11, 대통령 국장 등 — 은 반영하지 않으며, 그런 날은 1거래일 더 신선하게
계산될 수 있으나 안전 방향(과도 제외보다는 허용)으로 둔다.)
"""
from __future__ import annotations

import datetime as dt

MAX_TRADING_DAYS = 3          # 허용하는 최대 거래일 경과 수(초과 시 stale)
_CACHE: dict[int, set[dt.date]] = {}


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """해당 월의 n번째 weekday(월=0 … 일=6). n=-1 이면 마지막."""
    if n > 0:
        d = dt.date(year, month, 1)
        off = (weekday - d.weekday()) % 7
        return d + dt.timedelta(days=off + 7 * (n - 1))
    d = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
    off = (d.weekday() - weekday) % 7
    return d - dt.timedelta(days=off)


def _easter(year: int) -> dt.date:
    """익명 그레고리력 알고리즘 → 부활절(성금요일 계산용)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return dt.date(year, month, day)


def _observed(d: dt.date) -> dt.date:
    """주말 휴일 대체 — 토요일은 전날 금요일, 일요일은 다음 월요일."""
    if d.weekday() == 5:
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def us_market_holidays(year: int) -> set[dt.date]:
    """NYSE 정규 휴장일(2025~2028 규칙 계산, observed 반영)."""
    if year in _CACHE:
        return _CACHE[year]
    hs = {
        _observed(dt.date(year, 1, 1)),                # New Year's Day
        _nth_weekday(year, 1, 0, 3),                   # Martin Luther King Jr. Day (3rd Mon Jan)
        _nth_weekday(year, 2, 0, 3),                   # Washington's Birthday (3rd Mon Feb)
        _easter(year) - dt.timedelta(days=2),          # Good Friday
        _nth_weekday(year, 5, 0, -1),                  # Memorial Day (last Mon May)
        _observed(dt.date(year, 6, 19)),               # Juneteenth
        _observed(dt.date(year, 7, 4)),                # Independence Day
        _nth_weekday(year, 9, 0, 1),                   # Labor Day (1st Mon Sep)
        _nth_weekday(year, 11, 3, 4),                  # Thanksgiving (4th Thu Nov)
        _observed(dt.date(year, 12, 25)),              # Christmas
    }
    # 다음 해 1월 1일이 토요일이면 그해 12월 마지막 금요일(예: 2028-01-01 토 → 2027-12-31)이 대체 휴장
    nxt = _observed(dt.date(year + 1, 1, 1))
    if nxt.year == year:
        hs.add(nxt)
    _CACHE[year] = hs
    return hs


def is_trading_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in us_market_holidays(d.year)


def parse_date(as_of) -> dt.date | None:
    """'YYYY-MM-DD' 또는 ISO 시각 문자열 앞 10자리 → date. 실패 시 None."""
    if isinstance(as_of, dt.datetime):
        return as_of.date()
    if isinstance(as_of, dt.date):
        return as_of
    s = str(as_of or "").strip()[:10]
    try:
        return dt.date.fromisoformat(s)
    except Exception:  # noqa: BLE001
        return None


def calendar_days_since(as_of, today: dt.date | None = None) -> int | None:
    d = parse_date(as_of)
    if d is None:
        return None
    today = today or dt.date.today()
    return (today - d).days


def trading_days_since(as_of, today: dt.date | None = None) -> int | None:
    """as_of 다음 날부터 today 까지(둘 다 포함)의 미국 거래일 수. as_of=today → 0.

    as_of 가 미래면 0, 파싱 불가면 None.
    """
    d = parse_date(as_of)
    if d is None:
        return None
    today = today or dt.date.today()
    if d >= today:
        return 0
    n = 0
    cur = d + dt.timedelta(days=1)
    while cur <= today:
        if is_trading_day(cur):
            n += 1
        cur += dt.timedelta(days=1)
    return n


def staleness(as_of, today: dt.date | None = None, max_trading_days: int = MAX_TRADING_DAYS) -> dict:
    """as_of 기준 신선도 판정 dict.

    반환: {stale, as_of, age_days, trading_days, max_trading_days, reason}
      · stale=True 이면 점수·shadow 보정에서 제외하고 reason 을 그대로 노출한다.
      · 기준일이 없거나 해석 불가면 stale=True('기준일 없음').
    """
    today = today or dt.date.today()
    td = trading_days_since(as_of, today)
    cd = calendar_days_since(as_of, today)
    if td is None:
        return {"stale": True, "as_of": as_of, "age_days": None, "trading_days": None,
                "max_trading_days": max_trading_days,
                "reason": f"기준일 없음/해석 불가({as_of}) — 제외"}
    if td > max_trading_days:
        return {"stale": True, "as_of": parse_date(as_of).isoformat(), "age_days": cd, "trading_days": td,
                "max_trading_days": max_trading_days,
                "reason": f"기준일 {parse_date(as_of).isoformat()} · 거래일 {td}일 경과(허용 {max_trading_days}거래일 초과, 달력 {cd}일) — 제외"}
    return {"stale": False, "as_of": parse_date(as_of).isoformat(), "age_days": cd, "trading_days": td,
            "max_trading_days": max_trading_days,
            "reason": f"기준일 {parse_date(as_of).isoformat()} · 거래일 {td}일 경과(허용 {max_trading_days}거래일 이내)"}


def is_stale(as_of, today: dt.date | None = None, max_trading_days: int = MAX_TRADING_DAYS) -> bool:
    return bool(staleness(as_of, today, max_trading_days)["stale"])
