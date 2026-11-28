"""中美市场休市日历（参考口径）。

- 中国：直接取 expiry_rules.CN_HOLIDAYS 的交易所休市区间，只输出工作日；
  节日名称按每年区间的顺序从 CN_HOLIDAY_LABELS 配对（新增年份时两边一起加）。
- 美国：按纽交所（NYSE）全天休市规则推算，包含周末顺延、元旦周六不补休、
  总统/议员国葬等临时休市。CME/ICE 个别品种在部分假日的交易安排与纽交所不同，
  这里统一按纽交所口径近似，只作参考。

输出统一为 {date, name, market}，market 取 'CN' / 'US'。
交易日计算也走这里：us_holiday_dates() + is_us_business_day()。
"""

from __future__ import annotations

import datetime as _dt
from functools import lru_cache

from expiry_rules import CN_HOLIDAYS

# 与 expiry_rules.CN_HOLIDAYS 每年的休市区间按顺序一一对应；
# 跨年区间（2018-12-31 ~ 2019-01-01）整体算元旦。
CN_HOLIDAY_LABELS = {
    2014: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'],
    2015: ['元旦', '春节', '清明', '劳动节', '端午', '抗战胜利纪念日', '国庆'],
    2016: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'],
    2017: ['元旦', '春节', '清明', '劳动节', '端午', '国庆·中秋'],
    2018: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆', '元旦'],
    2019: ['春节', '清明', '劳动节', '端午', '中秋', '国庆'],
    2020: ['元旦', '春节', '清明', '劳动节', '端午', '国庆·中秋'],
    2021: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'],
    2022: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'],
    2023: ['元旦', '春节', '清明', '劳动节', '端午', '国庆·中秋'],
    2024: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'],
    2025: ['元旦', '春节', '清明', '劳动节', '端午', '国庆·中秋'],
    2026: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'],
    2027: ['元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆'],
}


def _days(start: str, end: str):
    """展开 [start, end] 的每一天。"""
    day = _dt.date.fromisoformat(start)
    last = _dt.date.fromisoformat(end)
    while day <= last:
        yield day
        day += _dt.timedelta(days=1)


def cn_holidays() -> list[dict]:
    """国内交易所休市日（只保留工作日，周末本来就不开市）。"""
    items = []
    for year in sorted(CN_HOLIDAYS):
        labels = CN_HOLIDAY_LABELS.get(year, [])
        for index, (start, end) in enumerate(CN_HOLIDAYS[year]):
            name = labels[index] if index < len(labels) else '休市'
            for day in _days(start, end):
                if day.weekday() >= 5:
                    continue
                items.append({
                    'date': day.isoformat(),
                    'name': name,
                    'market': 'CN',
                })
    items.sort(key=lambda item: item['date'])
    return items


def _easter(year: int) -> _dt.date:
    """复活节（Anonymous Gregorian algorithm），用于耶稣受难日。"""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return _dt.date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> _dt.date:
    """当月第 n 个星期 weekday（0=周一）。"""
    day = _dt.date(year, month, 1)
    day += _dt.timedelta(days=(weekday - day.weekday()) % 7)
    return day + _dt.timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> _dt.date:
    """当月最后一个星期 weekday（0=周一）。"""
    day = (
        _dt.date(year, month + 1, 1) - _dt.timedelta(days=1)
        if month < 12
        else _dt.date(year, 12, 31)
    )
    return day - _dt.timedelta(days=(day.weekday() - weekday) % 7)


def _observed_fixed(day: _dt.date) -> _dt.date:
    """固定日期节日：周六提前到周五，周日顺延到周一。"""
    if day.weekday() == 5:
        return day - _dt.timedelta(days=1)
    if day.weekday() == 6:
        return day + _dt.timedelta(days=1)
    return day


def us_market_holidays(start_year: int = 2014, end_year: int = 2027) -> list[dict]:
    """纽交所全天休市日。元旦周六不补休（年末例外），六月节从 2022 年开始。"""
    days: dict[_dt.date, str] = {}
    for year in range(start_year, end_year + 1):
        new_year = _dt.date(year, 1, 1)
        if new_year.weekday() == 6:  # 周日 -> 1/2
            days[_dt.date(year, 1, 2)] = '元旦'
        elif new_year.weekday() != 5:  # 周六不补休
            days[new_year] = '元旦'

        days[_nth_weekday(year, 1, 0, 3)] = '马丁·路德·金日'
        days[_nth_weekday(year, 2, 0, 3)] = '总统日'
        days[_easter(year) - _dt.timedelta(days=2)] = '耶稣受难日'
        days[_last_weekday(year, 5, 0)] = '阵亡将士纪念日'
        if year >= 2022:
            days[_observed_fixed(_dt.date(year, 6, 19))] = '六月节'
        days[_observed_fixed(_dt.date(year, 7, 4))] = '独立日'
        days[_nth_weekday(year, 9, 0, 1)] = '劳动节'
        days[_nth_weekday(year, 11, 3, 4)] = '感恩节'
        days[_observed_fixed(_dt.date(year, 12, 25))] = '圣诞节'

    # 临时休市：总统/前总统国葬
    days[_dt.date(2018, 12, 5)] = '全国哀悼（老布什国葬）'
    days[_dt.date(2025, 1, 9)] = '全国哀悼（卡特国葬）'

    items = [
        {'date': day.isoformat(), 'name': name, 'market': 'US'}
        for day, name in sorted(days.items())
        if start_year <= day.year <= end_year
    ]
    return items


@lru_cache(maxsize=4)
def us_holiday_dates(
    start_year: int = 2013, end_year: int = 2028
) -> frozenset[_dt.date]:
    """美市休市日集合；覆盖国际期权到期计算需要的年月边界。"""
    return frozenset(
        _dt.date.fromisoformat(item['date'])
        for item in us_market_holidays(start_year, end_year)
    )


def is_us_business_day(day: _dt.date, holidays: frozenset[_dt.date]) -> bool:
    return day.weekday() < 5 and day not in holidays


def us_business_days(
    year: int, month: int, holidays: frozenset[_dt.date]
) -> list[_dt.date]:
    """某月的全部美市交易日。"""
    first = _dt.date(year, month, 1)
    last = (
        _dt.date(year, month + 1, 1) - _dt.timedelta(days=1)
        if month < 12
        else _dt.date(year, 12, 31)
    )
    return [
        first + _dt.timedelta(days=i)
        for i in range((last - first).days + 1)
        if is_us_business_day(first + _dt.timedelta(days=i), holidays)
    ]


def prev_us_business_day(day: _dt.date, holidays: frozenset[_dt.date]) -> _dt.date:
    day -= _dt.timedelta(days=1)
    while not is_us_business_day(day, holidays):
        day -= _dt.timedelta(days=1)
    return day
