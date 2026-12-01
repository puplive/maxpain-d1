"""将 data/czce/*.json + data/dce/*.json 合并拆分成 web/data/{symbol}.json
并生成 web/data/index.json（品种列表）、expiries.json（期权日历）、
holidays.json（中美休市日历）、screen.json（看板筛选用轻量尾部数据）

用法: python scripts/build_web_data.py
"""
import json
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

# 看板筛选支持的窗口（与后端 screener.py 的 WINDOWS 一致）
SCREEN_WINDOWS = (1, 2, 3, 5, 10, 20)
# 分位目标的回看窗口（与后端 screener.py 的 PCT_WINDOWS 一致）；
# 分位由后端在筛选时对原始字段现算，这里只需保证尾部回看长度够用
PCT_WINDOWS = (20, 60, 120)
SCREEN_TAIL = max(SCREEN_WINDOWS) + max(PCT_WINDOWS)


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

    # 看板筛选用轻量尾部数据：整份品种文件含 oc_chain，全量解析太慢。
    # 尾部长度 = 条件窗口上限 + 分位窗口上限，保证 120 日分位能回溯；
    # 净对冲 hdg 由 oc_chain 现算写入（ΣΔ×OI，带符号，口径同附图），
    # 分位本身不预计算，由后端筛选时对任意单值指标现算
    screen_tail = {}
    for sym in symbols:
        rows = sorted(pool[sym].values(), key=lambda r: r['d'])[-SCREEN_TAIL:]
        tail_rows = []
        for rec in rows:
            item = {key: rec.get(key) for key in SCREEN_FIELDS}
            hedge = _net_hedge(rec)
            item['hdg'] = round(hedge, 2) if hedge is not None else None
            tail_rows.append(item)
        screen_tail[sym] = tail_rows
    (OUT_DIR / 'screen.json').write_text(
        json.dumps(screen_tail, ensure_ascii=False, separators=(',', ':'))
    )

    total = sum(len(pool[sym]) for sym in symbols)
    print(
        f'✅ {len(symbols)} 品种, {total} 条, {len(expiry_items)} 个到期日, '
        f'{len(holiday_items)} 个休市日 → {OUT_DIR}/'
    )


if __name__ == '__main__':
    main()
