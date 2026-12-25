"""将 DCE xlsx 原始数据转为 JSON，按年份存入 data/ 目录，可选直接上传 D1
用法:
  python scripts/convert_dce_xlsx.py --date 2026              # 全年
  python scripts/convert_dce_xlsx.py --date 202606            # 某月
  python scripts/convert_dce_xlsx.py --date 20260629          # 某天
  python scripts/convert_dce_xlsx.py --date 20260629 --upload # 转换并上传
输出:
  data/dce/2025.json  → { "M": [...], "C": [...], ... }
"""
import argparse, json, os, re, sys
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / 'data' / 'dce'
XLSX_DIR = ROOT / 'file' / 'dce'

sys.path.insert(0, str(Path(__file__).resolve().parent))
from expiry_rules import last_trading_day, trading_calendar
from month_chain import build_month_chain, expiry_dte

DCE_SYMBOLS = {
    'M': 'm', 'C': 'c', 'L': 'l', 'V': 'v', 'PP': 'pp',
    'I': 'i', 'PG': 'pg', 'Y': 'y', 'P': 'p', 'A': 'a',
    'B': 'b', 'EG': 'eg', 'EB': 'eb', 'JD': 'jd', 'CS': 'cs',
    'LH': 'lh', 'LG': 'lg', 'JM': 'jm', 'FB': 'fb',
}

DCE_MULT = {
    'M': 10, 'C': 10, 'L': 5, 'V': 5, 'PP': 5,
    'I': 100, 'PG': 20, 'Y': 10, 'P': 10, 'A': 10,
    'B': 10, 'EG': 10, 'EB': 5, 'JD': 10, 'CS': 10,
    'LH': 16, 'LG': 90,
}


def parse_opt_code(code: str):
    m = re.search(r'[CP]-(\d+\.?\d*)$', str(code))
    if m:
        return float(m.group(1)), code[m.start()]
    return None


def _build_calendar(fut):
    """构建交易日历: {YYYY-MM: [date1, date2, ...]}
    由 expiry_rules 的本地休市表生成（含 2027 年），再用期货实际数据补充，
    不再依赖 AKShare（其数据只到 2026 年底）。
    """
    dates = sorted(fut['date'].astype(str).unique())
    if not dates:
        return {}
    cal = trading_calendar(int(dates[0][:4]) - 1, int(dates[-1][:4]) + 1)
    for d in dates:
        ym = d[:7]
        if d not in cal.setdefault(ym, []):
            cal[ym].append(d)
    for month_dates in cal.values():
        month_dates.sort()
    return cal


def _dce_expiry(calendar, contract_code):
    """DCE 到期日：规则见 scripts/expiry_rules.py
    2501 系列起为交割月前一月第12个交易日，之前第5个；C/M 无特殊规则。
    """
    m = re.search(r'[a-z]+(\d{4})$', str(contract_code))
    if not m:
        return 30
    sym = re.match(r'^[a-z]+', str(contract_code))
    sym = sym.group(0).upper() if sym else ''
    ym = m.group(1)
    yr = 2000 + int(ym[:2])
    mo = int(ym[2:4])
    expiry = last_trading_day('DCE', sym, yr, mo, calendar)
    return expiry or 30


def _calc_T_dce(contract_code, trade_date_str, calendar):
    """Compute T (years) for DCE using exact expiry
    2027+月份无日历数据时回退到15号近似
    """
    from datetime import datetime, date
    expiry_str = _dce_expiry(calendar, contract_code)
    if not isinstance(expiry_str, (int, float)):
        td = datetime.strptime(trade_date_str, '%Y-%m-%d').date()
        ex = datetime.strptime(expiry_str, '%Y-%m-%d').date()
        return max((ex - td).days / 365, 7 / 365)
    # Fallback: 2027+无日历 → 近似15号
    m = re.search(r'[a-z]+(\d{4})$', str(contract_code))
    if m:
        ym = m.group(1)
        yr = 2000 + int(ym[:2])
        mo = int(ym[2:4])
        ref_yr = int(trade_date_str[:4])
        if yr < ref_yr - 2:
            yr += 100
        if mo == 1:
            mo = 12; yr -= 1
        else:
            mo -= 1
        expiry = date(yr, mo, 15)  # 2027+月份回退到15号近似
        td = datetime.strptime(trade_date_str, '%Y-%m-%d').date()
        return max((expiry - td).days / 365, 7 / 365)
    return 30 / 365


def calc_max_pain(opt_df):
    if opt_df.empty:
        return 0
    strikes_arr = np.sort(opt_df['strike'].unique())
    if len(strikes_arr) == 0:
        return 0
    type_arr = opt_df['type'].values
    strike_arr = opt_df['strike'].values
    oi_arr = opt_df['oi'].values

    best_s = int(strikes_arr[0])
    best_val = float('inf')
    for s in strikes_arr:
        call_mask = (strike_arr < s) & (type_arr == 'C')
        put_mask = (strike_arr > s) & (type_arr == 'P')
        val = float(((s - strike_arr[call_mask]) * oi_arr[call_mask]).sum() +
                    ((strike_arr[put_mask] - s) * oi_arr[put_mask]).sum())
        if val < best_val:
            best_val, best_s = val, int(s)
    return best_s


# GEX T/px 缓存
_T_CACHE: dict[tuple[str, str], tuple[float, float]] = {}


def calc_gex(opt_df, main_px, mult, fut_prices, trade_date, calendar):
    """期权卖方净 Gamma Exposure (GEX)，恒为负；向量化 + 到期日缓存"""
    from datetime import datetime, date

    iv = pd.to_numeric(opt_df.get('iv', pd.Series(0)), errors='coerce')
    oi = pd.to_numeric(opt_df.get('oi', pd.Series(0)), errors='coerce').fillna(0)
    strike = pd.to_numeric(opt_df.get('strike', pd.Series(0)), errors='coerce')

    valid = iv.notna() & (iv > 1e-6) & (oi > 0) & strike.notna() & (strike > 0)
    if not valid.any():
        return 0.0, 0.0, 0.0, 0

    iv, oi, strike = iv[valid], oi[valid], strike[valid]
    names = opt_df.loc[valid, '合约名称'].astype(str)

    n = len(iv)
    T_arr = np.full(n, 30 / 365)
    px_arr = np.full(n, main_px)

    contract_codes = names.str.extract(r'^(.+?)-', expand=False)

    for ccode in contract_codes.dropna().unique():
        ckey = (ccode, trade_date)
        if ckey in _T_CACHE:
            t_val, p_val = _T_CACHE[ckey]
        else:
            p_val = fut_prices.get(ccode, main_px)
            if p_val is None or p_val <= 0:
                p_val = main_px
                t_val = 30 / 365
            else:
                t_val = _calc_T_dce(ccode, trade_date, calendar)
            _T_CACHE[ckey] = (t_val, p_val)

        mask = (contract_codes == ccode)
        T_arr[mask] = t_val
        px_arr[mask] = p_val

    # 向量化 gamma 计算
    sqrt_T = np.sqrt(T_arr)
    d1 = (np.log(px_arr / strike) + 0.5 * iv**2 * T_arr) / (iv * sqrt_T)
    pdf = np.exp(-0.5 * d1 * d1) / np.sqrt(2 * np.pi)
    gamma = pdf / (px_arr * iv * sqrt_T)
    # 期权卖方群体口径：全部 OI 视为卖方空头，卖方净 Gamma 恒为负
    gex = -gamma * oi * mult * px_arr * px_arr * 0.01
    # 价格±1%时对冲手数的变化(手) / 期权持仓对IV的敏感度(元/1%IV)
    gam = gamma * oi * px_arr * 0.01
    veg = pdf * px_arr * sqrt_T * oi * mult * 0.01

    # ±20%带内 Γ×OI 最集中的行权价(与MP同过滤)
    band = (strike.values >= main_px * 0.8) & (strike.values <= main_px * 1.2)
    gpk = 0
    if band.any():
        w = pd.Series(gamma[band] * oi.values[band]).groupby(strike.values[band]).sum()
        gpk = int(w.idxmax())

    return round(float(gex.sum()), 2), round(float(gam.sum()), 1), round(float(veg.sum()), 0), gpk


def calc_be(opt_df, px, is_call):
    filtered = opt_df[opt_df['type'] == ('C' if is_call else 'P')]
    if filtered.empty:
        return None
    total_cost = (filtered['opt_close'] * filtered['oi']).sum()
    total_oi = filtered['oi'].sum()
    if total_oi == 0 or total_cost == 0:
        return None
    low, high = px * 0.7, px * 1.3
    for _ in range(100):
        mid = (low + high) / 2
        if is_call:
            intrinsic = (np.maximum(mid - filtered['strike'].values, 0) * filtered['oi'].values).sum()
        else:
            intrinsic = (np.maximum(filtered['strike'].values - mid, 0) * filtered['oi'].values).sum()
        if is_call:
            if intrinsic < total_cost: low = mid
            else: high = mid
        else:
            if intrinsic < total_cost: high = mid
            else: low = mid
        if high - low < 0.01:
            break
    return round((low + high) / 2, 2)


def _read_cached_xlsx(path):
    """读 xlsx 并缓存为同目录 .pkl，后续秒读"""
    pkl_path = path.with_suffix('.pkl')
    if pkl_path.exists() and pkl_path.stat().st_mtime >= path.stat().st_mtime:
        return pd.read_pickle(pkl_path)
    df = pd.read_excel(path)
    df.to_pickle(pkl_path)
    return df


def _read_table(csv_path: Path, xlsx_path: Path):
    """优先读同目录 CSV（历史 xlsx 转出或每日接口增量写入），没有时回退 xlsx+pkl"""
    if csv_path.exists():
        # 历史行带千分位逗号、接口新行不带，统一按字符串读，后面各列本来就 to_numeric
        return pd.read_csv(csv_path, dtype=str)
    return _read_cached_xlsx(xlsx_path)


def process_symbol(sym, prefix, year, date=None):
    """处理单个品种某一年"""
    ftr_year = f'allVarietyFtr{year}'
    opt_year = f'allVarietyOpt{year}'

    ftr_csv = XLSX_DIR / ftr_year / f'{prefix}_ftr.csv'
    opt_csv = XLSX_DIR / opt_year / f'{prefix}_opt.csv'
    ftr_file = XLSX_DIR / ftr_year / f'{prefix}_ftr.xlsx'
    opt_file = XLSX_DIR / opt_year / f'{prefix}_opt.xlsx'

    if not ftr_csv.exists() and not ftr_file.exists():
        return {}

    # 读期货（CSV 优先，xlsx 走 pickle 缓存）
    fut = _read_table(ftr_csv, ftr_file)
    fut['date'] = pd.to_datetime(fut['交易日期'].astype(str), format='%Y%m%d').dt.strftime('%Y-%m-%d')
    for c in ['成交量', '收盘价', '开盘价', '最高价', '最低价', '持仓量', '成交额']:
        fut[c] = fut[c].astype(str).str.replace(',', '')
    fut['volume'] = pd.to_numeric(fut['成交量'], errors='coerce').fillna(0)
    fut['close'] = pd.to_numeric(fut['收盘价'], errors='coerce').fillna(0)
    fut['open'] = pd.to_numeric(fut['开盘价'], errors='coerce').fillna(0)
    fut['high'] = pd.to_numeric(fut['最高价'], errors='coerce').fillna(0)
    fut['low'] = pd.to_numeric(fut['最低价'], errors='coerce').fillna(0)
    fut['open_interest'] = pd.to_numeric(fut['持仓量'], errors='coerce').fillna(0)
    fut['turnover'] = pd.to_numeric(fut['成交额'], errors='coerce').fillna(0)
    if '结算价' in fut.columns:
        fut['settle'] = pd.to_numeric(fut['结算价'].astype(str).str.replace(',', ''), errors='coerce').fillna(0)
    else:
        fut['settle'] = 0.0

    # 解析合约月份，用于近月连续
    fut['contract_ym'] = fut['合约名称'].str.extract(r'(\d{4})$')[0]

    fut_dates = {}
    fut_nc = {}
    for dt, group in fut.groupby('date'):
        idx = group['volume'].idxmax()
        row = group.loc[idx]
        if row['close'] > 0:
            fut_dates[dt] = row
        # 近月连续：取成交量>0中交割月最早的且收盘价>0
        active = group[(group['volume'] > 0) & (group['close'] > 0)]
        if not active.empty:
            front = active.sort_values('contract_ym').iloc[0]
            fut_nc[dt] = float(front['close'])
    for dt, group in fut.groupby('date'):
        idx = group['volume'].idxmax()
        row = group.loc[idx]
        if row['close'] > 0:
            fut_dates[dt] = row

    if not opt_csv.exists() and not opt_file.exists():
        return {}

    # 读期权（CSV 优先）
    opt_all = _read_table(opt_csv, opt_file)
    opt_all['date'] = pd.to_datetime(opt_all['交易日期'].astype(str), format='%Y%m%d').dt.strftime('%Y-%m-%d')

    parsed = opt_all['合约名称'].apply(parse_opt_code)
    opt_all['strike'] = parsed.apply(lambda x: x[0] if x else None)
    opt_all['type'] = parsed.apply(lambda x: x[1] if x else None)
    opt_all = opt_all.dropna(subset=['strike'])
    opt_all['strike'] = opt_all['strike'].astype(float)

    for src in ['持仓量', '收盘价', '成交量']:
        opt_all[src] = opt_all[src].astype(str).str.replace(',', '')
    opt_all['oi'] = pd.to_numeric(opt_all['持仓量'], errors='coerce').fillna(0)
    opt_all['opt_close'] = pd.to_numeric(opt_all['收盘价'], errors='coerce').fillna(0)
    opt_all['opt_volume'] = pd.to_numeric(opt_all['成交量'], errors='coerce').fillna(0)
    opt_all['delta'] = pd.to_numeric(opt_all['Delta'], errors='coerce')
    opt_all['iv'] = pd.to_numeric(opt_all['隐含波动率(%)'], errors='coerce').fillna(0) / 100
    if '行权量' in opt_all.columns:
        opt_all['exv'] = pd.to_numeric(
            opt_all['行权量'].astype(str).str.replace(',', ''), errors='coerce'
        ).fillna(0)
    else:
        opt_all['exv'] = 0.0

    opt_by_date = {str(d): g for d, g in opt_all.groupby('date')}

    if date:
        dl = len(date)
        if dl >= 8:  # YYYYMMDD 或 YYYY-MM-DD
            date_s = f'{date[:4]}-{date[4:6]}-{date[6:8]}' if '-' not in date else date
            if date_s in fut_dates and date_s in opt_by_date:
                fut_dates = {date_s: fut_dates[date_s]}
                opt_by_date = {date_s: opt_by_date[date_s]}
                print(f'    {sym}: --date {date_s}')
            else:
                print(f'    {sym}: ⚠ {date_s} 无数据，跳过')
                return {}
        elif dl == 6:  # YYYYMM
            ym = f'{date[:4]}-{date[4:6]}'
            fut_dates = {d: v for d, v in fut_dates.items() if d.startswith(ym)}
            opt_by_date = {d: v for d, v in opt_by_date.items() if d.startswith(ym)}
            if not fut_dates:
                print(f'    {sym}: ⚠ {ym} 无数据，跳过')
                return {}
            print(f'    {sym}: --date {ym} ({len(fut_dates)} 天)')

    calendar = _build_calendar(fut)
    result = {}
    for dt, row in sorted(fut_dates.items()):
        if dt not in opt_by_date:
            continue
        opt = opt_by_date[dt]
        px = float(row['close'])

        # 一次过滤，重复用
        calls = opt[opt['type'] == 'C']
        puts = opt[opt['type'] == 'P']
        rng = 0.20
        near = opt[opt['strike'].between(px * (1 - rng), px * (1 + rng))]

        mp = calc_max_pain(near if len(near) > 0 else opt)

        co = float(calls[calls['strike'] > px]['oi'].sum())
        po = float(puts[puts['strike'] < px]['oi'].sum())

        bec = calc_be(near, px, True) if len(near) > 0 else None
        bep = calc_be(near, px, False) if len(near) > 0 else None

        cv = float(calls['opt_volume'].sum())
        pv = float(puts['opt_volume'].sum())
        vr = round(cv / pv, 2) if pv > 0 else None

        civ = calls[calls['delta'].between(0.20, 0.30)]['iv'].mean()
        piv = puts[puts['delta'].between(-0.30, -0.20)]['iv'].mean()
        ivs = round(piv - civ, 4) if (pd.notna(civ) and pd.notna(piv)) else None

        day_fut = fut[fut['date'] == dt]
        fut_prices = dict(zip(day_fut['合约名称'], day_fut['close']))
        gex, gam, veg, gpk = calc_gex(opt, px, DCE_MULT.get(sym, 10), fut_prices, dt, calendar)

        # 期权成交量/持仓量
        vol_call = cv
        vol_put = pv
        vol_total = round(cv + pv, 2)
        # 当日合计行权量（手），只有到期日附近非零
        exv = int(opt['exv'].sum())
        oi_total = float(opt['oi'].sum())
        call_oi_all = float(calls['oi'].sum())
        put_oi_all = float(puts['oi'].sum())
        oi_pcr = round(put_oi_all / call_oi_all, 2) if call_oi_all > 0 else None
        strike_oi = opt.groupby('strike')['oi'].sum()
        oi_max_strike = int(strike_oi.idxmax()) if not strike_oi.empty else None
        if not opt.empty:
            atm_idx = (opt['strike'] - px).abs().idxmin()
            atm_iv = float(opt.loc[atm_idx, 'iv']) if pd.notna(opt.loc[atm_idx, 'iv']) else None
        else:
            atm_iv = None

        # 最近到期日（用 regex 提取唯一合约码，避免 iterrows）
        from datetime import datetime
        nearest_expiry = None
        nearest_code = None  # 最近到期期权对应的标的期货合约号（如 m2201）
        nearest_dte = 0
        seen_codes = set()
        for code in opt['合约名称'].str.extract(r'^(.+?)-', expand=False).dropna().unique():
            if code in seen_codes:
                continue
            seen_codes.add(code)
            expiry_str = _dce_expiry(calendar, code)
            if isinstance(expiry_str, str):
                if nearest_expiry is None or expiry_str < nearest_expiry:
                    nearest_expiry = expiry_str
                    nearest_code = code
            else:
                # AKShare只有当年日历，2027+无法精确计算，回退到15号近似
                m2 = re.search(r'[a-z]+(\d{4})$', str(code))
                if m2:
                    ym2 = m2.group(1)
                    yr2 = 2000 + int(ym2[:2])
                    mo2 = int(ym2[2:4])
                    ref_yr2 = int(dt[:4])
                    if yr2 < ref_yr2 - 2:
                        yr2 += 100
                    if mo2 == 1:
                        mo2 = 12; yr2 -= 1
                    else:
                        mo2 -= 1
                    approx = f'{yr2:04d}-{mo2:02d}-15'  # 2027+月份回退到15号近似
                    if nearest_expiry is None or approx < nearest_expiry:
                        nearest_expiry = approx
                        nearest_code = code
        if nearest_expiry:
            td = datetime.strptime(dt, '%Y-%m-%d').date()
            ex = datetime.strptime(nearest_expiry, '%Y-%m-%d').date()
            nearest_dte = (ex - td).days

        # OI chain: [{s,co,po,civ,piv,cvol,pvol,cclose,pclose}, ...]
        pt_oi = opt.pivot_table(index='strike', columns='type', values='oi', aggfunc='sum', fill_value=0)
        pt_iv = opt.pivot_table(index='strike', columns='type', values='iv', aggfunc='mean')
        pt_vol = opt.pivot_table(index='strike', columns='type', values='opt_volume', aggfunc='sum')
        pt_close = opt.pivot_table(index='strike', columns='type', values='opt_close', aggfunc='mean')
        # OI加权收盘价(供前端按可调带宽重算BE): Σ(close×oi)/Σoi
        _o3 = opt.assign(_cost=pd.to_numeric(opt['opt_close'], errors='coerce').fillna(0) * pd.to_numeric(opt['oi'], errors='coerce').fillna(0))
        pt_wc = _o3.pivot_table(index='strike', columns='type', values='_cost', aggfunc='sum', fill_value=0)
        # Δ加权对冲当量(全月份可加) + 最近月Δ(单合约)
        _o2 = opt.assign(_dw=pd.to_numeric(opt['delta'], errors='coerce').fillna(0) * pd.to_numeric(opt['oi'], errors='coerce').fillna(0))
        pt_dw = _o2.pivot_table(index='strike', columns='type', values='_dw', aggfunc='sum', fill_value=0)
        pt_nd = pd.DataFrame()
        if nearest_code:
            _near = opt[opt['合约名称'].str.startswith(f'{nearest_code}-')]
            if not _near.empty:
                pt_nd = _near.pivot_table(index='strike', columns='type', values='delta', aggfunc='first')
        chain_list = []
        for s in pt_oi.index:
            n = int(s)
            ro = pt_oi.loc[s]
            co_v = int(ro.get('C', 0))
            po_v = int(ro.get('P', 0))
            if co_v <= 0 and po_v <= 0:
                continue
            item = {'s': n, 'co': co_v, 'po': po_v}
            if s in pt_iv.index:
                riv = pt_iv.loc[s]
                if pd.notna(riv.get('C')) and riv['C'] > 0: item['civ'] = round(float(riv['C']), 4)
                if pd.notna(riv.get('P')) and riv['P'] > 0: item['piv'] = round(float(riv['P']), 4)
            if s in pt_vol.index:
                rv = pt_vol.loc[s]
                if rv.get('C', 0) > 0: item['cvol'] = int(rv['C'])
                if rv.get('P', 0) > 0: item['pvol'] = int(rv['P'])
            if s in pt_close.index:
                rc = pt_close.loc[s]
                if rc.get('C', 0) > 0: item['cclose'] = round(float(rc['C']), 2)
                if rc.get('P', 0) > 0: item['pclose'] = round(float(rc['P']), 2)
            if s in pt_wc.index:
                rwc = pt_wc.loc[s]
                if co_v > 0 and rwc.get('C', 0) > 0: item['cwc'] = round(float(rwc['C']) / co_v, 6)
                if po_v > 0 and rwc.get('P', 0) > 0: item['pwc'] = round(float(rwc['P']) / po_v, 6)
            if s in pt_dw.index:
                rdw = pt_dw.loc[s]
                if rdw.get('C', 0) != 0: item['cdw'] = round(float(rdw['C']), 1)
                if rdw.get('P', 0) != 0: item['pdw'] = round(float(rdw['P']), 1)
            if s in pt_nd.index:
                rnd = pt_nd.loc[s]
                if pd.notna(rnd.get('C')): item['cd'] = round(float(rnd['C']), 3)
                if pd.notna(rnd.get('P')): item['pd'] = round(float(rnd['P']), 3)
            chain_list.append(item)
        oc_chain = json.dumps(chain_list, separators=(',', ':'))

        # 按月轻量链：后端逐月用各自 dte 算 Gamma 类指标再汇总
        ser_all = opt['合约名称'].astype(str).str.extract(r'^([a-zA-Z]+\d{4})', expand=False)
        ocm = build_month_chain(ser_all, opt['strike'], opt['oi'], opt['type'], opt['iv'],
                                lambda s: expiry_dte(_dce_expiry(calendar, s), dt,
                                                     _calc_T_dce(s, dt, calendar) * 365),
                                px_of=lambda s: fut_prices.get(s))

        # oc: 期权对应标的期货的收盘价（按期权持仓量最大的标的合约）
        oc_val = None
        opt_underlying = opt['合约名称'].str.extract(r'^(.+?)-')[0]
        if not opt_underlying.isna().all():
            top_u = opt.groupby(opt_underlying)['oi'].sum().idxmax()
            fut_match = fut[(fut['date'] == dt) & (fut['合约名称'] == top_u)]
            if not fut_match.empty:
                oc_val = round(float(fut_match['close'].iloc[0]), 2)

        result[dt] = {
            'd': dt, 'o': round(float(row['open']), 2), 'c': round(px, 2),
            'h': round(float(row['high']), 2), 'l': round(float(row['low']), 2),
            'settle': round(float(row.get('settle', 0)), 2),
            'nc': round(fut_nc.get(dt, px), 2), 'oc': oc_val,
            'mp': mp, 'co': co, 'po': po,
            'bec': bec, 'bep': bep, 'vr': vr, 'ivs': ivs, 'gex': gex, 'gam': gam, 'veg': veg, 'gpk': gpk,
            'oc_chain': oc_chain, 'ocm': ocm,
            'expiry': nearest_expiry, 'dte': nearest_dte, 'opt_contract': nearest_code,
            'oi_total': oi_total, 'oi_pcr': oi_pcr, 'oi_max_strike': oi_max_strike,
            'vol_call': vol_call, 'vol_put': vol_put, 'vol_total': vol_total,
            'exv': exv,
            'fut_vol': float(row['volume']),
            'fut_oi': float(row['open_interest']),
            'fut_turnover': float(row['turnover']),
            'fut_contract': str(row['合约名称']),
            'atm_iv': atm_iv,
        }

    return result


def upload_batch(symbol, records, worker_url, api_key, gh_token=''):
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {api_key}',
        'X-GitHub-Token': gh_token,
        'User-Agent': 'MaxPain/1.0',
    }
    payload = json.dumps({'symbol': symbol, 'data': records}).encode('utf-8')
    req = Request(f'{worker_url}/api/update', data=payload, headers=headers, method='POST')
    try:
        with urlopen(req, timeout=120) as resp:
            r = json.loads(resp.read())
            if r.get('ok'):
                return r['count']
            print(f'    ⚠ {symbol}: {r}')
    except HTTPError as e:
        print(f'    ❌ {symbol}: HTTP {e.code}')
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', default='', help='2026(全年) / 202606(月) / 20260629(日)')
    parser.add_argument('--symbol', default='', help='仅处理某品种')
    parser.add_argument('--upload', action='store_true', help='转换后直接上传到 D1')
    parser.add_argument('--worker-url', default=os.getenv('WORKER_URL', 'https://api.starrysay.com'))
    parser.add_argument('--api-key', default=os.getenv('D1_API_KEY', ''))
    parser.add_argument('--gh-token', default=os.getenv('GH_UPLOAD_TOKEN', ''), help='GitHub Token')
    args = parser.parse_args()

    if not args.date:
        print('❌ 请指定 --date（2026 / 202606 / 20260629）')
        sys.exit(1)

    if args.upload and not args.api_key:
        print('❌ --upload 需要 D1_API_KEY 环境变量')
        sys.exit(1)

    date_filter = args.date if len(args.date) > 4 else None
    year = int(args.date[:4])

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    print(f'\n=== dce {year} ===')
    output = {}
    tasks = [(sym, prefix) for sym, prefix in DCE_SYMBOLS.items()
             if not args.symbol or sym == args.symbol.upper()]

    if len(tasks) == 1:
        # 单品种串行
        for sym, prefix in tasks:
            entries = process_symbol(sym, prefix, year, date=date_filter)
            if entries:
                records = sorted(entries.values(), key=lambda r: r['d'])
                output[sym] = records
                print(f'  {sym}: {len(records)} 天')
    else:
        n_workers = min(os.cpu_count() or 4, len(tasks))
        print(f'并行处理 {len(tasks)} 个品种 (workers={n_workers})')
        from concurrent.futures import ProcessPoolExecutor, as_completed
        with ProcessPoolExecutor(max_workers=n_workers) as pool:
            fut_map = {pool.submit(process_symbol, sym, prefix, year, date_filter): sym
                       for sym, prefix in tasks}
            for f in as_completed(fut_map):
                sym = fut_map[f]
                entries = f.result()
                if entries:
                    records = sorted(entries.values(), key=lambda r: r['d'])
                    output[sym] = records
                    print(f'  {sym}: {len(records)} 天')

    if output:
        out_path = DATA_DIR / f'{year}.json'
        # 合并到已有文件（追加/更新，不丢失旧数据）
        if out_path.exists():
            existing = json.loads(out_path.read_text())
        else:
            existing = {}
        for sym, records in output.items():
            if sym not in existing:
                existing[sym] = records
            else:
                by_date = {r['d']: i for i, r in enumerate(existing[sym])}
                for rec in records:
                    if rec['d'] in by_date:
                        existing[sym][by_date[rec['d']]] = rec
                    else:
                        existing[sym].append(rec)
                existing[sym].sort(key=lambda r: r['d'])
        out_path.write_text(json.dumps(existing, ensure_ascii=False))
        total = sum(len(v) for v in existing.values())
        print(f'✅ {year}.json ({total} 条, {len(existing)} 品种)')

        if args.upload:
            uploaded = 0
            for sym, records in output.items():
                print(f'  ↗ {sym} ({len(records)} 条)...')
                for i in range(0, len(records), 500):
                    n = upload_batch(sym, records[i:i+500], args.worker_url, args.api_key, args.gh_token)
                    uploaded += n
            print(f'  📤 已上传 {uploaded} 条到 D1')

    print(f'\n📦 data/dce/')


if __name__ == '__main__':
    main()
