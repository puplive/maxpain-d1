"""国际期权参考到期日（CME 集团 + ICE）。

日历页同时展示与内盘品种对应的外盘期权到期日，只作参考：
- COMEX GC/SI/HG：交割月前一月倒数第 4 个交易日；若落在周五或假日前一天，
  再往前挪一个交易日
- NYMEX CL：交割月前一月 26 日往前数第 7 个交易日
- CBOT ZC/ZS/ZM/ZL：交割月前一月最后一个交易日之前至少 2 个交易日的最后一个周五；
  该周五若是假日，取前一个交易日
- ICE SB：交割月前一月 15 日，遇周末/假日顺延到下一个交易日
- ICE CT：常规月（3/5/7/10/12）为第一通知日前至少 5 个交易日的最后一个周五
  （通知日 = 交割月首个交易日前 5 个交易日），1/9/11 月为当月第三个周五

美市交易日按纽交所休市日近似（market_holidays.us_holiday_dates）；
CME/ICE 个别品种在部分假日的交易安排不同，日期只作参考。
"""

from __future__ import annotations

import datetime as _dt

from market_holidays import (
    is_us_business_day,
    prev_us_business_day,
    us_business_days,
    us_holiday_dates,
)

# (代码, 名称, 交易所, 规则, 合约月份)
_PRODUCTS = (
    ('GC', '美黄金', 'cme', 'comex', range(1, 13)),
    ('SI', '美白银', 'cme', 'comex', range(1, 13)),
    ('HG', '美铜', 'cme', 'comex', range(1, 13)),
    ('CL', '美原油', 'cme', 'nymex', range(1, 13)),
    ('ZC', '美玉米', 'cme', 'cbot', range(1, 13)),
    ('ZS', '美大豆', 'cme', 'cbot', range(1, 13)),
    ('ZM', '美豆粕', 'cme', 'cbot', range(1, 13)),
    ('ZL', '美豆油', 'cme', 'cbot', range(1, 13)),
    ('SB', '原糖', 'ice', 'ice_sugar', range(1, 13)),
    ('CT', '美棉花', 'ice', 'ice_cotton', (1, 3, 5, 7, 9, 10, 11, 12)),
)


def _prev_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def _business_days_between(
    start: _dt.date, end: _dt.date, holidays: frozenset[_dt.date]
) -> int:
    """(start, end] 内的美市交易日数。"""
    count = 0
    day = start + _dt.timedelta(days=1)
    while day <= end:
        if is_us_business_day(day, holidays):
            count += 1
        day += _dt.timedelta(days=1)
    return count


def _comex(year: int, month: int, holidays: frozenset[_dt.date]) -> _dt.date:
    """COMEX 金属期权：交割月前一月倒数第 4 个交易日。"""
    py, pm = _prev_month(year, month)
    expiry = us_business_days(py, pm, holidays)[-4]
    if expiry.weekday() == 4 or expiry + _dt.timedelta(days=1) in holidays:
        expiry = prev_us_business_day(expiry, holidays)
    return expiry


def _nymex(year: int, month: int, holidays: frozenset[_dt.date]) -> _dt.date:
    """NYMEX WTI 期权：前一月 26 日往前数第 7 个交易日。"""
    py, pm = _prev_month(year, month)
    day = _dt.date(py, pm, 26)
    remaining = 7
    while remaining:
        day -= _dt.timedelta(days=1)
        if is_us_business_day(day, holidays):
            remaining -= 1
    return day


def _cbot(year: int, month: int, holidays: frozenset[_dt.date]) -> _dt.date:
    """CBOT 农产品期权：月度最后交易日前至少 2 个交易日的最后一个周五。"""
    py, pm = _prev_month(year, month)
    last_day = us_business_days(py, pm, holidays)[-1]
    friday = last_day
    while friday.weekday() != 4:
        friday -= _dt.timedelta(days=1)
    while _business_days_between(friday, last_day, holidays) < 2:
        friday -= _dt.timedelta(days=7)
    if not is_us_business_day(friday, holidays):
        friday = prev_us_business_day(friday, holidays)
    return friday


def _ice_sugar(year: int, month: int, holidays: frozenset[_dt.date]) -> _dt.date:
    """ICE 原糖期权：前一月 15 日，遇周末/假日顺延。"""
    py, pm = _prev_month(year, month)
    day = _dt.date(py, pm, 15)
    while not is_us_business_day(day, holidays):
        day += _dt.timedelta(days=1)
    return day


def _third_friday(year: int, month: int) -> _dt.date:
    day = _dt.date(year, month, 1)
    day += _dt.timedelta(days=(4 - day.weekday()) % 7)
    return day + _dt.timedelta(weeks=2)


def _ice_cotton(year: int, month: int, holidays: frozenset[_dt.date]) -> _dt.date:
    """ICE 棉花期权：常规月看第一通知日，1/9/11 月为当月第三个周五。"""
    if month in (1, 9, 11):
        return _third_friday(year, month)
    first_day = us_business_days(year, month, holidays)[0]
    notice = first_day
    remaining = 5
    while remaining:
        notice -= _dt.timedelta(days=1)
        if is_us_business_day(notice, holidays):
            remaining -= 1

    friday = notice
    while friday.weekday() != 4:
        friday -= _dt.timedelta(days=1)
    while _business_days_between(friday, notice, holidays) < 5:
        friday -= _dt.timedelta(days=7)
    if not is_us_business_day(friday, holidays):
        friday = prev_us_business_day(friday, holidays)
    return friday


_RULES = {
    'comex': _comex,
    'nymex': _nymex,
    'cbot': _cbot,
    'ice_sugar': _ice_sugar,
    'ice_cotton': _ice_cotton,
}


def intl_expiries(start_year: int = 2014, end_year: int = 2027) -> list[dict]:
    """生成国际期权到期记录，字段与 expiries.json 中的国内记录一致。"""
    holidays = us_holiday_dates()
    items = []
    for symbol, name, exchange, rule, months in _PRODUCTS:
        expiry_of = _RULES[rule]
        for year in range(start_year, end_year + 1):
            for month in months:
                items.append({
                    'symbol': symbol,
                    'name': name,
                    'exchange': exchange,
                    'expiry': expiry_of(year, month, holidays).isoformat(),
                    'contract': f'{symbol}{year % 100:02d}{month:02d}',
                    'last_date': None,
                })

    # 同一品种偶尔有两个月份同一天到期（如 ICE 棉花的 9 月系列和 10 月常规），
    # 日历按日期展示，只保留后生成的常规月
    unique = {}
    for item in items:
        unique[(item['symbol'], item['expiry'])] = item
    return list(unique.values())
