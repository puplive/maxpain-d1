"""将 data/czce/*.json + data/dce/*.json 合并拆分成 web/data/{symbol}.json
并生成 web/data/index.json（品种列表）、expiries.json（期权日历）、
holidays.json（中美休市日历）、screen.json（看板筛选用轻量数据）

用法: python scripts/build_web_data.py
"""
import json
import math
from pathlib import Path

from intl_expiries import intl_expiries
from market_holidays import cn_holidays, us_market_holidays

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / 'data'
OUT_DIR = ROOT / 'web' / 'data'

SYMBOL_CFG = {
    # CZCE
    'TA': {'name': 'PTA',     'exchange': 'czce', 'mult': 5},
    'MA': {'name': '甲醇',    'exchange': 'czce', 'mult': 10},
    'SA': {'name': '纯碱',    'exchange': 'czce', 'mult': 20},
    'SR': {'name': '白糖',    'exchange': 'czce', 'mult': 10},
    'CF': {'name': '棉花',    'exchange': 'czce', 'mult': 5},
    'RM': {'name': '菜粕',    'exchange': 'czce', 'mult': 10},
    'OI': {'name': '菜油',    'exchange': 'czce', 'mult': 10},
    'PK': {'name': '花生',    'exchange': 'czce', 'mult': 5},
    'PF': {'name': '短纤',    'exchange': 'czce', 'mult': 5},
    'SM': {'name': '锰硅',    'exchange': 'czce', 'mult': 5},
    'SF': {'name': '硅铁',    'exchange': 'czce', 'mult': 5},
    'UR': {'name': '尿素',    'exchange': 'czce', 'mult': 20},
    'AP': {'name': '苹果',    'exchange': 'czce', 'mult': 10},
    'CJ': {'name': '红枣',    'exchange': 'czce', 'mult': 5},
    'FG': {'name': '玻璃',    'exchange': 'czce', 'mult': 20},
    'PX': {'name': '对二甲苯', 'exchange': 'czce', 'mult': 5},
    'SH': {'name': '烧碱',    'exchange': 'czce', 'mult': 30},
    # DCE
    'C':  {'name': '玉米',     'exchange': 'dce', 'mult': 10},
    'M':  {'name': '豆粕',     'exchange': 'dce', 'mult': 10},
    'I':  {'name': '铁矿石',   'exchange': 'dce', 'mult': 100},
    'PG': {'name': '液化石油气','exchange': 'dce', 'mult': 20},
    'L':  {'name': '聚乙烯',   'exchange': 'dce', 'mult': 5},
    'V':  {'name': '聚氯乙烯', 'exchange': 'dce', 'mult': 5},
    'PP': {'name': '聚丙烯',   'exchange': 'dce', 'mult': 5},
    'P':  {'name': '棕榈油',   'exchange': 'dce', 'mult': 10},
    'A':  {'name': '豆一',     'exchange': 'dce', 'mult': 10},
    'B':  {'name': '豆二',     'exchange': 'dce', 'mult': 10},
    'Y':  {'name': '豆油',     'exchange': 'dce', 'mult': 10},
    'EG': {'name': '乙二醇',   'exchange': 'dce', 'mult': 10},
    'EB': {'name': '苯乙烯',   'exchange': 'dce', 'mult': 5},
    'JD': {'name': '鸡蛋',     'exchange': 'dce', 'mult': 10},
    'CS': {'name': '玉米淀粉', 'exchange': 'dce', 'mult': 10},
    'LH': {'name': '生猪',     'exchange': 'dce', 'mult': 16},
    'LG': {'name': '原木',     'exchange': 'dce', 'mult': 90},
    'JM': {'name': '焦煤',     'exchange': 'dce', 'mult': 60},
    # SHFE
    'CU': {'name': '铜',       'exchange': 'shfe', 'mult': 5},
    'AU': {'name': '黄金',     'exchange': 'shfe', 'mult': 1000},
    'AG': {'name': '白银',     'exchange': 'shfe', 'mult': 15},
    'RB': {'name': '螺纹钢',   'exchange': 'shfe', 'mult': 10},
    'AL': {'name': '铝',       'exchange': 'shfe', 'mult': 5},
    'AD': {'name': '铸造铝合金','exchange': 'shfe', 'mult': 10},
    'OP': {'name': '胶版印刷纸','exchange': 'shfe', 'mult': 40},
    'ZN': {'name': '锌',       'exchange': 'shfe', 'mult': 5},
    'PB': {'name': '铅',       'exchange': 'shfe', 'mult': 5},
    'NI': {'name': '镍',       'exchange': 'shfe', 'mult': 1},
    'SN': {'name': '锡',       'exchange': 'shfe', 'mult': 1},
    'RU': {'name': '橡胶',     'exchange': 'shfe', 'mult': 10},
    'BR': {'name': '丁二烯橡胶','exchange': 'shfe', 'mult': 5},
    'AO': {'name': '氧化铝',   'exchange': 'shfe', 'mult': 20},
    'FU': {'name': '燃料油',   'exchange': 'shfe', 'mult': 10},
    'BU': {'name': '沥青',     'exchange': 'shfe', 'mult': 10},
    'SP': {'name': '纸浆',     'exchange': 'shfe', 'mult': 10},
    'HC': {'name': '热轧卷板', 'exchange': 'shfe', 'mult': 10},
    'SS': {'name': '不锈钢',   'exchange': 'shfe', 'mult': 5},
    'LU': {'name': '低硫燃料油','exchange': 'ine', 'mult': 10},
    # INE
    'SC': {'name': '原油',     'exchange': 'ine', 'mult': 1000},
    'NR': {'name': '20号胶',   'exchange': 'ine', 'mult': 10},
    'BC': {'name': '国际铜',   'exchange': 'ine', 'mult': 5},
    # CFFEX
    'IF': {'name': '沪深300',  'exchange': 'cffex', 'mult': 300},
    'IH': {'name': '上证50',   'exchange': 'cffex', 'mult': 300},
    'IM': {'name': '中证1000', 'exchange': 'cffex', 'mult': 200},
    # GFEX
    'SI': {'name': '工业硅',   'exchange': 'gfex', 'mult': 5},
    'LC': {'name': '碳酸锂',   'exchange': 'gfex', 'mult': 1},
    'PS': {'name': '多晶硅',   'exchange': 'gfex', 'mult': 3},
    'PD': {'name': '钯',       'exchange': 'gfex', 'mult': 1000},
    'PT': {'name': '铂',       'exchange': 'gfex', 'mult': 1000},
    'LI': {'name': '氢氧化锂', 'exchange': 'gfex', 'mult': 1},
}

# 各品种合约乘数（跨交易所统一）
SYM_MULT = {sym: cfg['mult'] for sym, cfg in SYMBOL_CFG.items()}

# 看板筛选需要的字段（与 app/backend/app/services/data_source.py 的 TAIL_FIELDS 一致）
SCREEN_FIELDS = (
    'd', 'o', 'h', 'l', 'c',
    'mp', 'bec', 'bep', 'gpk', 'gex',
    'oi_pcr', 'ivs', 'vr', 'atm_iv',
)

# screen.json 存每个品种全部历史的轻量字段（不含 oc_chain）：
# 后端筛选时现算分位，其中「全部分位」需要完整历史样本

_WALL_BAND = 0.2  # Call/Put 墙的 Gamma 统计带（现价 ±20%，同 gpk 口径）
_SQRT_1_2PI = 0.3989422804014327


def _net_hedge(rec: dict) -> float | None:
    """ΣΔ×OI（手，带符号）：期权链 cdw + pdw 合计；无链或无对冲当量时返回 None。"""
    raw = rec.get('oc_chain')
    if not raw:
        return None
    try:
        chain = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(chain, list):
        return None
    total = 0.0
    found = False
    for item in chain:
        if not isinstance(item, dict):
            continue
        for key in ('cdw', 'pdw'):
            value = item.get(key)
            if isinstance(value, (int, float)):
                total += float(value)
                found = True
    return total if found else None


def _finite(value: object) -> float:
    """有限数值转 float；None/非法值返回 0（与后端 derivatives.py 的 _entry_num 一致）。"""
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    return 0.0


def _call_put_walls(rec: dict) -> tuple[float | None, float | None]:
    """Call墙/Put墙：±20% 带内 Γ×OI 最集中的行权价（Call / Put 分开取）。

    口径同 app/backend/app/services/derivatives.py：有按月链 ocm 时逐月用
    各自 dte 与标的期货价 f 汇总，旧数据回退到聚合链 oc_chain + 近月 dte。
    """
    raw_chain = rec.get('oc_chain')
    close = rec.get('c')
    if not raw_chain or close is None:
        return None, None
    try:
        chain = json.loads(raw_chain) if isinstance(raw_chain, str) else raw_chain
    except (TypeError, ValueError):
        return None, None
    if not isinstance(chain, list) or not chain:
        return None, None
    close = float(close)
    if close <= 0:
        return None, None
    oc = rec.get('oc')
    spot = float(oc) if isinstance(oc, (int, float)) and oc > 0 else close
    low, high = close * (1 - _WALL_BAND), close * (1 + _WALL_BAND)
    call_gamma: dict[float, float] = {}
    put_gamma: dict[float, float] = {}

    def add_gamma(strike, co, po, civ, piv, fwd, t, sqrt_t):
        if co > 0 and civ > 0:
            d1 = (math.log(fwd / strike) + 0.5 * civ * civ * t) / (civ * sqrt_t)
            gamma = (
                _SQRT_1_2PI * math.exp(-0.5 * d1 * d1)
                / (fwd * civ * sqrt_t) * co
            )
            call_gamma[strike] = call_gamma.get(strike, 0.0) + gamma
        if po > 0 and piv > 0:
            d1 = (math.log(fwd / strike) + 0.5 * piv * piv * t) / (piv * sqrt_t)
            gamma = (
                _SQRT_1_2PI * math.exp(-0.5 * d1 * d1)
                / (fwd * piv * sqrt_t) * po
            )
            put_gamma[strike] = put_gamma.get(strike, 0.0) + gamma

    months = rec.get('ocm')
    if isinstance(months, str):
        try:
            months = json.loads(months)
        except (TypeError, ValueError):
            months = None
    if isinstance(months, list) and months:
        for month in months:
            if not isinstance(month, dict):
                continue
            dte = month.get('dte')
            t = (
                float(dte) / 365
                if isinstance(dte, (int, float)) and dte > 0
                else 1 / 365
            )
            sqrt_t = math.sqrt(t)
            fwd_val = month.get('f')
            fwd = (
                float(fwd_val)
                if isinstance(fwd_val, (int, float))
                and math.isfinite(fwd_val)
                and fwd_val > 0
                else spot
            )
            for entry in month.get('k') or []:
                if not isinstance(entry, (list, tuple)) or len(entry) < 5:
                    continue
                strike = entry[0]
                if not isinstance(strike, (int, float)) or strike <= 0:
                    continue
                strike = float(strike)
                if strike < low or strike > high:
                    continue
                add_gamma(
                    strike, _finite(entry[1]), _finite(entry[2]),
                    _finite(entry[3]), _finite(entry[4]), fwd, t, sqrt_t,
                )
    else:
        dte = rec.get('dte')
        t = (
            float(dte) / 365
            if isinstance(dte, (int, float)) and dte > 0
            else 1 / 365
        )
        sqrt_t = math.sqrt(t)
        for item in chain:
            if not isinstance(item, dict):
                continue
            strike = item.get('s')
            if not isinstance(strike, (int, float)) or strike <= 0:
                continue
            strike = float(strike)
            if strike < low or strike > high:
                continue
            add_gamma(
                strike, _finite(item.get('co')), _finite(item.get('po')),
                _finite(item.get('civ')), _finite(item.get('piv')),
                spot, t, sqrt_t,
            )
    cw = max(call_gamma, key=call_gamma.get) if call_gamma else None
    pw = max(put_gamma, key=put_gamma.get) if put_gamma else None
    return (
        round(cw, 2) if cw is not None else None,
        round(pw, 2) if pw is not None else None,
    )


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 收集所有数据: {sym: {date: record}}
    pool: dict[str, dict[str, dict]] = {}

    for json_path in sorted(DATA_DIR.rglob('*.json')):
        data = json.loads(json_path.read_text())
        for sym, records in data.items():
            if sym not in pool:
                pool[sym] = {}
            for rec in records:
                pool[sym][rec['d']] = rec

    # 排序、去重后写出
    symbols = sorted(pool.keys())
    for sym in symbols:
        records = sorted(pool[sym].values(), key=lambda r: r['d'])
        (OUT_DIR / f'{sym}.json').write_text(json.dumps(records, ensure_ascii=False))

    # index.json；交易所供前端下拉框标注品种归属
    names = {sym: SYMBOL_CFG[sym]['name'] for sym in symbols if sym in SYMBOL_CFG}
    mults = {sym: SYM_MULT[sym] for sym in symbols if sym in SYM_MULT}
    exchanges = {
        sym: SYMBOL_CFG[sym]['exchange'] for sym in symbols if sym in SYMBOL_CFG
    }
    index = {
        'symbols': symbols,
        'names': names,
        'mult': mults,
        'exchange': exchanges,
    }
    (OUT_DIR / 'index.json').write_text(json.dumps(index, ensure_ascii=False))

    # 期权到期日历：每个品种历史上出现过的到期日
    # expiry 是当天「最近到期」的日期，近月合约逐日滚动，所以每个品种的最新一条
    # 就是下一个到期日；按品种去重后供 app 日历页使用
    expiry_items = []
    for sym in symbols:
        cfg = SYMBOL_CFG.get(sym, {})
        seen = set()
        for rec in sorted(pool[sym].values(), key=lambda r: r['d']):
            exp = rec.get('expiry')
            if not isinstance(exp, str) or exp in seen:
                continue
            seen.add(exp)
            expiry_items.append({
                'symbol': sym,
                'name': cfg.get('name', sym),
                'exchange': cfg.get('exchange', ''),
                'expiry': exp,
                'contract': rec.get('opt_contract'),
                'last_date': rec['d'],
            })
    # 国际期权参考到期日：与内盘品种对应的 CME/ICE 品种，按交易所规则推算
    expiry_items.extend(intl_expiries())
    expiry_items.sort(key=lambda item: (item['expiry'], item['symbol']))
    (OUT_DIR / 'expiries.json').write_text(
        json.dumps({'items': expiry_items}, ensure_ascii=False)
    )

    # 中美市场休市日历：国内取 expiry_rules 的休市区间，美国按纽交所规则推算
    holiday_items = cn_holidays() + us_market_holidays()
    holiday_items.sort(key=lambda item: (item['date'], item['market']))
    (OUT_DIR / 'holidays.json').write_text(
        json.dumps({'items': holiday_items}, ensure_ascii=False)
    )

    # 看板筛选用轻量数据：整份品种文件含 oc_chain，全量解析太慢。
    # 存全部历史日线的轻量字段，后端筛选时按条件窗口截尾部、现算分位；
    # 净对冲 hdg（ΣΔ×OI，带符号）与 Call/Put 墙由完整记录现算写入
    screen_rows = {}
    for sym in symbols:
        rows = sorted(pool[sym].values(), key=lambda r: r['d'])
        tail_rows = []
        for rec in rows:
            item = {key: rec.get(key) for key in SCREEN_FIELDS}
            hedge = _net_hedge(rec)
            item['hdg'] = round(hedge, 2) if hedge is not None else None
            cw, pw = _call_put_walls(rec)
            item['cw'] = cw
            item['pw'] = pw
            tail_rows.append(item)
        screen_rows[sym] = tail_rows
    (OUT_DIR / 'screen.json').write_text(
        json.dumps(screen_rows, ensure_ascii=False, separators=(',', ':'))
    )

    total = sum(len(pool[sym]) for sym in symbols)
    print(
        f'✅ {len(symbols)} 品种, {total} 条, {len(expiry_items)} 个到期日, '
        f'{len(holiday_items)} 个休市日 → {OUT_DIR}/'
    )


if __name__ == '__main__':
    main()
