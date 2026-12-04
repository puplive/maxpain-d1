"""CZCE 郑商所 txt → JSON，存入 data/czce/
一批读完所有 txt，再按品种分组处理
用法:
  python scripts/convert_czce.py --date 2026          # 全年
  python scripts/convert_czce.py --date 202606        # 某月
  python scripts/convert_czce.py --date 20260629      # 某天
"""
import argparse, json, os, re, sys, time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / 'data' / 'czce'
FILE_DIR = ROOT / 'file' / 'czce'

sys.path.insert(0, str(Path(__file__).resolve().parent))
from expiry_rules import last_trading_day, trading_calendar
from month_chain import build_month_chain, expiry_dte

CZCE_PREFIX_MAP = {
    'TA': 'TA', 'MA': 'MA', 'SA': 'SA', 'SR': 'SR', 'CF': 'CF',
    'RM': 'RM', 'OI': 'OI', 'PK': 'PK', 'PF': 'PF', 'SM': 'SM',
    'SF': 'SF', 'UR': 'UR', 'AP': 'AP', 'CJ': 'CJ', 'FG': 'FG',
    'PX': 'PX', 'SH': 'SH', 'CY': 'CY',
}

CZCE_MULT = {
    'TA': 5, 'MA': 10, 'SA': 20, 'SR': 10, 'CF': 5,
    'RM': 10, 'OI': 10, 'PK': 5, 'PF': 5, 'SM': 5,
    'SF': 5, 'UR': 20, 'AP': 10, 'CJ': 5, 'FG': 20,
    'PX': 5, 'SH': 30,
}


def parse_opt_code(code: str):
    """CZCE 期权合约代码: TA602C4000 → (4000.0, 'C')"""
    m = re.search(r'([CP])(\d+)$', str(code))
    if m:
        return float(m.group(2)), m.group(1)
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


def _czce_expiry(calendar, contract_code, ref_date=None):
    """CZCE 到期日：规则见 scripts/expiry_rules.py
    含 2019（前一月第3个交易日）、2024（15日前倒数第3）、2026-11（2711 起第13个）
    三次调整；AP/CJ/PX 为前二个月倒数第3。
    3 位合约码只有 1 位年份，用 ref_date（交易日）判断年代。
    """
    m = re.search(r'[A-Z]+(\d{3})$', str(contract_code))
    if not m:
        return 30
    sym = re.match(r'^[A-Z]+', str(contract_code))
    sym = sym.group(0).upper() if sym else ''
    ym = m.group(1)
    ref_year = int(ref_date[:4]) if ref_date else 2020
    yr = 2010 + int(ym[0])
    while yr < ref_year - 5:
        yr += 10
    while yr > ref_year + 5:
        yr -= 10
    mo = int(ym[1:3])
    expiry = last_trading_day('CZCE', sym, yr, mo, calendar)
    return expiry or 30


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


def _calc_T(contract_code, trade_date_str, calendar):
    """Compute T (years) using exact expiry from calendar
    2027+月份无日历数据时回退到15号近似
    """
    from datetime import datetime, date
    expiry_str = _czce_expiry(calendar, contract_code, trade_date_str)
    if not isinstance(expiry_str, (int, float)):
        td = datetime.strptime(trade_date_str, '%Y-%m-%d').date()
        ex = datetime.strptime(expiry_str, '%Y-%m-%d').date()
        return max((ex - td).days / 365, 7 / 365)
    # Fallback: 2027+无日历 → 近似15号
    m = re.search(r'[A-Z]+(\d{3})$', str(contract_code))
    if m:
        ym = m.group(1)
        ref_yr = int(trade_date_str[:4])
        cy = (ref_yr // 10) * 10 + int(ym[0])
        mo = int(ym[1:3])
        if mo == 1:
            mo = 12; cy -= 1
        else:
            mo -= 1
        expiry = date(cy, mo, 15)  # 2027+月份回退到15号近似
        td = datetime.strptime(trade_date_str, '%Y-%m-%d').date()
        return max((expiry - td).days / 365, 7 / 365)
    return 30 / 365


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
    codes = opt_df.loc[valid, '合约代码'].astype(str)

    n = len(iv)
    T_arr = np.full(n, 30 / 365)
    px_arr = np.full(n, main_px)

    contract_codes = codes.str.extract(r'^([A-Z]+\d{3})[CP]', expand=False)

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
                t_val = _calc_T(ccode, trade_date, calendar)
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
    total_cost = (filtered['close'] * filtered['oi']).sum()
    total_oi = filtered['oi'].sum()
    if total_oi == 0 or total_cost == 0:
        return None
    low, high = px * 0.7, px * 1.3
    for _ in range(100):
        mid = (low + high) / 2
        if is_call:
            v = (np.maximum(mid - filtered['strike'].values, 0) * filtered['oi'].values).sum()
            if v < total_cost: low = mid
            else: high = mid
        else:
            v = (np.maximum(filtered['strike'].values - mid, 0) * filtered['oi'].values).sum()
            if v < total_cost: high = mid
            else: low = mid
        if high - low < 0.01:
            break
    return round((low + high) / 2, 2)


def _read_czce_txt(path) -> pd.DataFrame | None:
    """读取 CZCE 的管道分隔 txt 文件（兼容单文件和按品种拆分两种格式）"""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
        if len(lines) < 3:
            return None
        # 第一行标题，第二行表头，第三行起数据
        header_line = lines[1].rstrip('\n\r').rstrip('|')  # 2017-2023 末尾有 |
        headers = [h.strip() for h in header_line.split('|')]
        # 统一列名：2017-2023 用品种代码/空盘量，2024+ 用合约代码/持仓量
        col_rename = {'品种代码': '合约代码', '空盘量': '持仓量'}
        headers = [col_rename.get(h, h) for h in headers]
        rows = []
        for line in lines[2:]:
            line = line.rstrip('\n\r').rstrip('|')
            if not line:
                continue
            vals = [v.strip() for v in line.split('|')]
            if len(vals) >= len(headers):
                rows.append(vals[:len(headers)])
        if not rows:
            return None
        df = pd.DataFrame(rows, columns=headers)
        return df
    except Exception:
        return None


def _clean_num(series):
    return pd.to_numeric(series.astype(str).str.replace(',', '').str.strip(), errors='coerce').fillna(0)


def load_all_futures(year):
    """读所有 CZCE 期货 txt，返回 {sym: pd.DataFrame}（兼容单文件和目录两种格式）"""
    fut_path = FILE_DIR / f'ALLFUTURES{year}'
    all_df = []
    if fut_path.is_dir():
        # 2024+ 按品种拆分目录
        files = sorted(fut_path.glob('*FUTURES*.txt'))
    elif fut_path.with_suffix('.txt').exists():
        # 2017-2023 单文件
        files = [fut_path.with_suffix('.txt')]
    else:
        return {}
    for f in files:
        df = _read_czce_txt(f)
        if df is not None and '交易日期' in df.columns and '合约代码' in df.columns:
            all_df.append(df)
    if not all_df:
        return {}
    df = pd.concat(all_df, ignore_index=True)
    df['date'] = df['交易日期'].astype(str).str.strip()
    for c in ['今开盘', '最高价', '最低价', '今收盘', '今结算', '成交量(手)', '持仓量', '成交额(万元)']:
        if c in df.columns:
            df[c] = _clean_num(df[c])

    symbols = {}
    for sym, grp in df.groupby(df['合约代码'].astype(str).str.extract(r'^([A-Z]+)', expand=False)):
        if sym in CZCE_PREFIX_MAP and len(grp) > 10:
            symbols[sym] = grp
    return symbols


def load_all_options(year):
    """读所有 CZCE 期权 txt，返回 {sym: pd.DataFrame}（兼容单文件和目录两种格式）"""
    opt_path = FILE_DIR / f'ALLOPTIONS{year}'
    all_df = []
    if opt_path.is_dir():
        files = sorted(opt_path.glob('*OPTIONS*.txt'))
    elif opt_path.with_suffix('.txt').exists():
        files = [opt_path.with_suffix('.txt')]
    else:
        return {}
    for f in files:
        df = _read_czce_txt(f)
        if df is not None and '交易日期' in df.columns and '合约代码' in df.columns:
            all_df.append(df)
    if not all_df:
        return {}
    df = pd.concat(all_df, ignore_index=True)
    df['date'] = df['交易日期'].astype(str).str.strip()

    parsed = df['合约代码'].apply(parse_opt_code)
    df['strike'] = parsed.apply(lambda x: x[0] if x else None)
    df['type'] = parsed.apply(lambda x: x[1] if x else None)
    df = df.dropna(subset=['strike'])
    df['strike'] = df['strike'].astype(float)

    for c, src in [('oi', '持仓量'), ('close', '今收盘'), ('volume', '成交量(手)'),
                   ('exv', '行权量')]:
        if src in df.columns:
            df[c] = _clean_num(df[src])

    df['delta'] = pd.to_numeric(df.get('DELTA', pd.Series([0]*len(df))), errors='coerce').fillna(0)
    iv_col = '隐含波动率' if '隐含波动率' in df.columns else None
    df['iv'] = pd.to_numeric(df[iv_col], errors='coerce').fillna(0) / 100 if iv_col else 0

    symbols = {}
    for sym, grp in df.groupby(df['合约代码'].astype(str).str.extract(r'^([A-Z]+)', expand=False)):
        if sym in CZCE_PREFIX_MAP and len(grp) > 10:
            symbols[sym] = grp
    return symbols


def process_one(sym, fut, opt, date=None, mult=10):
    """从已过滤的 fut/opt df 计算指标"""
    if fut is None or opt is None:
        return {}

    # 解析合约月份用于近月连续（CZCE 合约码如 TA601 → 601）
    fut = fut.copy()
    fut['contract_ym'] = fut['合约代码'].astype(str).str.extract(r'(\d{3})$')[0]

    fut_dates = {}
    fut_nc = {}
    for date_i, g in fut.groupby('date'):
        vol_col = '成交量(手)' if '成交量(手)' in g.columns else None
        if '成交量(手)' in g.columns:
            idx = g['成交量(手)'].idxmax()
        else:
            idx = g.index[0]
        r = g.loc[idx]
        if r.get('今收盘', 0) > 0:
            fut_dates[date_i] = {'o': float(r.get('今开盘', 0)), 'c': float(r.get('今收盘', 0)),
                                 'h': float(r.get('最高价', 0)), 'l': float(r.get('最低价', 0)),
                                 'settle': float(r.get('今结算', 0)),
                                 'fv': float(r.get('成交量(手)', 0)),
                                 'foi': float(r.get('持仓量', 0)),
                                 'fto': float(r.get('成交额(万元)', 0)),
                                 'fc': str(r.get('合约代码', ''))}
        # 近月连续：取成交量>0且收盘价>0中交割月最早的
        if vol_col:
            active = g[(pd.to_numeric(g[vol_col], errors='coerce') > 0) & (pd.to_numeric(g['今收盘'], errors='coerce') > 0)]
        else:
            active = g[pd.to_numeric(g['今收盘'], errors='coerce') > 0]
        if not active.empty:
            front = active.sort_values('contract_ym').iloc[0]
            fut_nc[date_i] = float(front.get('今收盘', 0))

    opt_by_date = {str(d): g for d, g in opt.groupby('date')}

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
    for date, row in sorted(fut_dates.items()):
        if date not in opt_by_date:
            continue
        o = opt_by_date[date]
        px = row['c']

        # 一次过滤，重复用
        calls = o[o['type'] == 'C']
        puts = o[o['type'] == 'P']
        rng = 0.20
        near = o[o['strike'].between(px*(1-rng), px*(1+rng))]

        mp = calc_max_pain(near if len(near) > 0 else o)
        co = float(calls[calls['strike'] > px]['oi'].sum())
        po = float(puts[puts['strike'] < px]['oi'].sum())
        bec = calc_be(near, px, True) if len(near) > 0 else None
        bep = calc_be(near, px, False) if len(near) > 0 else None
        cv = float(calls['volume'].sum())
        pv = float(puts['volume'].sum())
        vr = round(cv/pv, 2) if pv > 0 else None
        civ = calls[calls['delta'].between(0.20, 0.30)]['iv'].mean()
        piv = puts[puts['delta'].between(-0.30, -0.20)]['iv'].mean()
        ivs = round(piv - civ, 4) if (pd.notna(civ) and pd.notna(piv)) else None
        day_fut = fut[fut['date'] == date]
        fut_prices = dict(zip(day_fut['合约代码'], pd.to_numeric(day_fut['今收盘'], errors='coerce')))
        gex, gam, veg, gpk = calc_gex(o, px, mult, fut_prices, date, calendar)

        # 期权成交量/持仓量
        vol_call = cv
        vol_put = pv
        vol_total = round(cv + pv, 2)
        # 当日合计行权量（手），只有到期日附近非零
        exv = int(o['exv'].sum()) if 'exv' in o.columns else 0
        oi_total = float(o['oi'].sum())
        call_oi_all = float(calls['oi'].sum())
        put_oi_all = float(puts['oi'].sum())
        oi_pcr = round(put_oi_all / call_oi_all, 2) if call_oi_all > 0 else None
        strike_oi = o.groupby('strike')['oi'].sum()
        oi_max_strike = int(strike_oi.idxmax()) if not strike_oi.empty else None
        if not o.empty:
            atm_idx = (o['strike'] - px).abs().idxmin()
            atm_iv = float(o.loc[atm_idx, 'iv']) if pd.notna(o.loc[atm_idx, 'iv']) else None
        else:
            atm_iv = None

        # 最近到期日（用 regex 提取唯一合约码，避免 iterrows）
        from datetime import datetime, date as dt_date
        nearest_expiry = None
        nearest_code = None  # 最近到期期权对应的标的期货合约号（如 TA201）
        nearest_dte = 0
        seen_codes = set()
        for code in o['合约代码'].str.extract(r'^([A-Z]+\d{3})[CP]', expand=False).dropna().unique():
            if code in seen_codes:
                continue
            seen_codes.add(code)
            expiry_str = _czce_expiry(calendar, code, date)
            if isinstance(expiry_str, str):
                if nearest_expiry is None or expiry_str < nearest_expiry:
                    nearest_expiry = expiry_str
                    nearest_code = code
            else:
                # AKShare只有当年日历，2027+无法精确计算，回退到15号近似
                m2 = re.search(r'[A-Z]+(\d{3})$', str(code))
                if m2:
                    ym2 = m2.group(1)
                    ref_yr2 = int(date[:4])
                    cy2 = (ref_yr2 // 10) * 10 + int(ym2[0])
                    mo2 = int(ym2[1:3])
                    if mo2 == 1:
                        mo2 = 12; cy2 -= 1
                    else:
                        mo2 -= 1
                    approx = f'{cy2:04d}-{mo2:02d}-15'  # 2027+月份回退到15号近似
                    if nearest_expiry is None or approx < nearest_expiry:
                        nearest_expiry = approx
                        nearest_code = code
        if nearest_expiry:
            td = datetime.strptime(date, '%Y-%m-%d').date()
            ex = datetime.strptime(nearest_expiry, '%Y-%m-%d').date()
            nearest_dte = (ex - td).days

        # OI chain: [{s,co,po,civ,piv,cvol,pvol,cclose,pclose}, ...]
        pt_oi = o.pivot_table(index='strike', columns='type', values='oi', aggfunc='sum', fill_value=0)
        pt_iv = o.pivot_table(index='strike', columns='type', values='iv', aggfunc='mean')
        pt_vol = o.pivot_table(index='strike', columns='type', values='volume', aggfunc='sum')
        pt_close = o.pivot_table(index='strike', columns='type', values='close', aggfunc='mean')
        # OI加权收盘价(供前端按可调带宽重算BE): Σ(close×oi)/Σoi
        _o3 = o.assign(_cost=pd.to_numeric(o['close'], errors='coerce').fillna(0) * pd.to_numeric(o['oi'], errors='coerce').fillna(0))
        pt_wc = _o3.pivot_table(index='strike', columns='type', values='_cost', aggfunc='sum', fill_value=0)
        # Δ加权对冲当量(全月份可加) + 最近月Δ(单合约)
        _o2 = o.assign(_dw=pd.to_numeric(o['delta'], errors='coerce').fillna(0) * pd.to_numeric(o['oi'], errors='coerce').fillna(0))
        pt_dw = _o2.pivot_table(index='strike', columns='type', values='_dw', aggfunc='sum', fill_value=0)
        pt_nd = pd.DataFrame()
        if nearest_code:
            _near = o[o['合约代码'].str.match(rf'^{re.escape(nearest_code)}[CP]')]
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
        ser_all = o['合约代码'].astype(str).str.extract(r'^([A-Z]+\d{3})[CP]', expand=False)
        ocm = build_month_chain(ser_all, o['strike'], o['oi'], o['type'], o['iv'],
                                lambda s: expiry_dte(_czce_expiry(calendar, s, date), date,
                                                     _calc_T(s, date, calendar) * 365),
                                px_of=lambda s: fut_prices.get(s))

        # oc: 期权对应标的期货的收盘价（按期权持仓量最大的标的合约）
        oc_val = None
        opt_underlying = o['合约代码'].str.extract(r'^([A-Z]+\d{3})[CP]')[0]
        if not opt_underlying.isna().all():
            top_u = o.groupby(opt_underlying)['oi'].sum().idxmax()
            fut_match = fut[(fut['date'] == date) & (fut['合约代码'] == top_u)]
            if not fut_match.empty:
                oc_val = round(float(fut_match['今收盘'].iloc[0]), 2)

        result[date] = {'d': date, 'o': row['o'], 'c': px, 'nc': round(fut_nc.get(date, px), 2), 'oc': oc_val,
                        'h': row['h'], 'l': row['l'], 'settle': row['settle'],
                        'mp': mp, 'co': co, 'po': po, 'bec': bec, 'bep': bep,
                        'vr': vr, 'ivs': ivs, 'gex': gex, 'gam': gam, 'veg': veg, 'gpk': gpk,
                        'oc_chain': oc_chain, 'ocm': ocm,
                        'expiry': nearest_expiry, 'dte': nearest_dte, 'opt_contract': nearest_code,
                        'oi_total': oi_total, 'oi_pcr': oi_pcr, 'oi_max_strike': oi_max_strike,
                        'vol_call': vol_call, 'vol_put': vol_put, 'vol_total': vol_total,
                        'exv': exv,
                        'fut_vol': row['fv'], 'fut_oi': row['foi'], 'fut_turnover': row['fto'],
                        'fut_contract': row['fc'],
                        'atm_iv': atm_iv}
    return result


def main():
    parser = argparse.ArgumentParser(description='CZCE txt → JSON')
    parser.add_argument('--date', default='', help='2026(全年) / 202606(月) / 20260629(日)')
    parser.add_argument('--symbol', default='', help='仅处理某品种')
    args = parser.parse_args()

    if not args.date:
        print('❌ 请指定 --date（2026 / 202606 / 20260629）')
        sys.exit(1)

    date_filter = args.date if len(args.date) > 4 else None
    year = int(args.date[:4])

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    print(f'\n=== czce {year} ===')
    fut_by_sym = load_all_futures(year)
    opt_by_sym = load_all_options(year)
    print(f'  期货: {len(fut_by_sym)} 品种, 期权: {len(opt_by_sym)} 品种 ({time.time()-t0:.0f}s)')

    all_syms = set(fut_by_sym) & set(opt_by_sym)
    if args.symbol:
        all_syms = {s for s in all_syms if s == args.symbol.upper()}

    output = {}
    syms = sorted(all_syms)

    def _run_one(sym):
        return process_one(sym, fut_by_sym[sym], opt_by_sym[sym], date=date_filter, mult=CZCE_MULT.get(sym, 10))

    if len(syms) <= 1:
        for sym in syms:
            entries = _run_one(sym)
            if entries:
                records = sorted(entries.values(), key=lambda r: r['d'])
                output[sym] = records
                print(f'  {sym}: {len(records)} 天')
    else:
        n_workers = min(os.cpu_count() or 4, len(syms))
        print(f'并行处理 {len(syms)} 个品种 (workers={n_workers})')
        from concurrent.futures import ProcessPoolExecutor, as_completed
        with ProcessPoolExecutor(max_workers=n_workers) as pool:
            fut_map = {pool.submit(process_one, sym, fut_by_sym[sym], opt_by_sym[sym],
                                   date_filter, CZCE_MULT.get(sym, 10)): sym
                       for sym in syms}
            for f in as_completed(fut_map):
                sym = fut_map[f]
                entries = f.result()
                if entries:
                    records = sorted(entries.values(), key=lambda r: r['d'])
                    output[sym] = records
                    print(f'  {sym}: {len(records)} 天')

    if output:
        out = DATA_DIR / f'{year}.json'
        # 合并到已有文件（追加/更新，不丢失旧数据）
        if out.exists() and out.stat().st_size > 0:
            existing = json.loads(out.read_text())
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
        out.write_text(json.dumps(existing, ensure_ascii=False))
        print(f'✅ {year}.json ({sum(len(v) for v in existing.values())} 条, {len(existing)} 品种, {time.time()-t0:.0f}s)')

    if not date_filter:
        print(f'\n📦 data/czce/')


if __name__ == '__main__':
    main()
