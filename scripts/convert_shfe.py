"""SHFE 上期所 xls/xlsx + 每日 .dat → JSON，存入 data/shfe/
月度 xlsx 与官网每日接口（kx{YYYYMMDD}.json）一起读入，按 合约+日期 去重
（每日接口优先：自带官方 DELTA 和行权量），再按品种分组处理
用法: python scripts/convert_shfe.py --date 2026
"""
import argparse, json, os, re, sys, time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / 'data' / 'shfe'
FILE_DIR = ROOT / 'file' / 'shfe'

sys.path.insert(0, str(Path(__file__).resolve().parent))
from expiry_rules import last_trading_day, trading_calendar
from month_chain import build_month_chain, expiry_dte

SHFE_PREFIX_MAP = {s: s for s in [
    'AD','AG','AL','AO','AU','BR','BU','CU','FU','HC','LU','NI','NR','OP',
    'PB','RB','RU','SC','SN','SP','SS','WR','ZN','BC',
]}

SHFE_MULT = {
    'CU': 5, 'AL': 5, 'ZN': 5, 'PB': 5, 'RB': 10,
    'NI': 1, 'SN': 1, 'AU': 1000, 'AG': 15, 'RU': 10,
    'BR': 5, 'AO': 20, 'HC': 10, 'BU': 10, 'FU': 10,
    'SP': 10, 'SS': 5, 'WR': 10, 'LU': 10, 'BC': 5,
    'SC': 1000, 'NR': 10, 'AD': 10, 'OP': 40,
}

# ==== Black 76 期货期权定价（用于反推 SHFE 缺失的 IV/Delta） ====
_RATE = 0.025

def _norm_pdf(x):
    return np.exp(-0.5 * x * x) / np.sqrt(2 * np.pi)

def _norm_cdf(x):
    """Abramowitz & Stegun 近似，精度 ~1.5e-7"""
    x_abs = np.abs(x)
    t = 1 / (1 + 0.2316419 * x_abs)
    a1, a2, a3, a4, a5 = 0.319381530, -0.356563782, 1.781477937, -1.821255978, 1.330274429
    phi = _norm_pdf(x)
    cdf = phi * (a1*t + a2*t**2 + a3*t**3 + a4*t**4 + a5*t**5)
    return np.where(x > 0, 1 - cdf, cdf)

def _black76_price(S, K, T, r, sigma, is_call):
    """Black 76 期货期权定价（向量化）"""
    sqrt_T = np.sqrt(T)
    d1 = (np.log(np.clip(S/K, 0.01, 100)) + 0.5 * sigma**2 * T) / (sigma * sqrt_T)
    d2 = d1 - sigma * sqrt_T
    disc = np.exp(-r * T)
    call = S * _norm_cdf(d1) - K * disc * _norm_cdf(d2)
    put = K * disc * _norm_cdf(-d2) - S * _norm_cdf(-d1)
    return np.where(is_call, call, put)

def _black76_delta(S, K, T, r, sigma, is_call):
    """Black 76 delta（向量化），sigma=0 返回 0"""
    delta = np.zeros(len(S))
    ok = (sigma > 1e-6) & (T > 0) & (S > 0) & (K > 0)
    if not ok.any():
        return delta
    sqrt_T = np.sqrt(T[ok])
    d1 = (np.log(np.clip(S[ok]/K[ok], 0.01, 100)) + 0.5 * sigma[ok]**2 * T[ok]) / (sigma[ok] * sqrt_T)
    d1 = np.clip(d1, -10, 10)
    delta[ok] = np.where(is_call[ok], _norm_cdf(d1), -_norm_cdf(-d1))
    return delta

def _calc_iv_batch(mkt, S, K, T, r, is_call):
    """向量化二分法反推 IV"""
    n = len(mkt)
    iv = np.zeros(n)
    valid = (mkt > 1e-8) & (S > 0) & (K > 0) & (T > 7/365)
    if not valid.any():
        return iv
    lo = np.full(n, 0.001)
    hi = np.full(n, 3.0)
    for _ in range(80):
        mid = (lo + hi) / 2
        p = _black76_price(S, K, T, r, mid, is_call)
        lo = np.where(p < mkt, mid, lo)
        hi = np.where(p >= mkt, mid, hi)
        if np.max(hi[valid] - lo[valid]) < 0.0001:
            break
    iv[valid] = ((lo[valid] + hi[valid]) / 2)
    return iv


def parse_opt_code(code):
    m = re.search(r'\d{4,}([CP])(\d+\.?\d*)$', str(code))
    if m:
        return float(m.group(2)), m.group(1)
    m2 = re.search(r'(\d+\.?\d*)\s*(看涨|看跌|C|P)', str(code))
    if m2:
        t = 'C' if m2.group(2) in ('看涨','C') else 'P'
        return float(m2.group(1)), t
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


def _shfe_expiry(calendar, contract_code):
    """SHFE 到期日：规则见 scripts/expiry_rules.py
    常规为交割月前一月倒数第5个交易日；SC 倒数第13；FU 倒数第10（2025-09 上市）。
    """
    m = re.search(r'[A-Z]+(\d{4})$', str(contract_code))
    if not m:
        return 30
    sym = re.match(r'^[A-Z]+', str(contract_code))
    sym = sym.group(0).upper() if sym else ''
    ym = m.group(1)
    yr = 2000 + int(ym[:2])
    mo = int(ym[2:4])
    expiry = last_trading_day('SHFE', sym, yr, mo, calendar)
    return expiry or 30


def _calc_T_shfe(contract_code, trade_date_str, calendar):
    """Compute T (years) for SHFE using exact expiry
    2027+月份无日历数据时回退到15号近似
    """
    from datetime import datetime, date
    expiry_str = _shfe_expiry(calendar, contract_code)
    if not isinstance(expiry_str, (int, float)):
        td = datetime.strptime(trade_date_str, '%Y-%m-%d').date()
        ex = datetime.strptime(expiry_str, '%Y-%m-%d').date()
        return max((ex - td).days / 365, 7 / 365)
    # Fallback: 2027+无日历 → 近似15号
    m = re.search(r'[A-Z]+(\d{4})$', str(contract_code))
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
    codes = opt_df.loc[valid, '合约'].astype(str)

    n = len(iv)
    T_arr = np.full(n, 30 / 365)
    px_arr = np.full(n, main_px)

    contract_codes = codes.str.extract(r'^([A-Z]{1,2}\d{4})[CP]', expand=False)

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
                t_val = _calc_T_shfe(ccode, trade_date, calendar)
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
    if filtered.empty: return None
    total_cost = (filtered['close'] * filtered['oi']).sum()
    total_oi = filtered['oi'].sum()
    if total_oi == 0 or total_cost == 0: return None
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
        if high - low < 0.01: break
    return round((low + high) / 2, 2)


def _read_shfe_monthly(path):
    """读 SHFE 月度 xlsx，带 pickle 缓存"""
    pkl_path = path.with_suffix('.pkl')
    if pkl_path.exists() and pkl_path.stat().st_mtime >= path.stat().st_mtime:
        df = pd.read_pickle(pkl_path)
    else:
        df = pd.read_excel(path)
        df.to_pickle(pkl_path)
    for i in range(min(5, len(df))):
        if str(df.iloc[i, 0]).strip() == '合约':
            df.columns = [str(v).strip() for v in df.iloc[i].values]
            # 跳过中文 header + 英文 header + 可能的空行
            skip = i + 1
            while skip < len(df) and str(df.iloc[skip, 0]).strip() in ('', 'Contract', '合约'):
                skip += 1
            df = df.iloc[skip:].reset_index(drop=True)
            break
    if '合约' not in df.columns:
        return pd.DataFrame()
    df['合约'] = df['合约'].astype(str).str.strip().str.upper()
    # 统一日期列名: 老文件用 '日期'，新文件用 '交易日期'
    if '日期' in df.columns and '交易日期' not in df.columns:
        df['交易日期'] = df['日期']
    # 过滤非合约行: 合约代码必须是纯ASCII且以字母开头数字结尾 (或含C/P期权标识)
    import re
    df = df[df['合约'].str.match(r'^[A-Z]{1,2}\d+[CP]?\d*$', na=False)].reset_index(drop=True)
    return df


def _read_shfe_daily(path, kind):
    """读官网每日 .dat（JSON）→ 与月度 xlsx 相同的列名。

    期货用 品种代码+交割月 拼合约（cu + 2612 → CU2612），期权直接取 INSTRUMENTID；
    每日接口自带官方 DELTA 和行权量。返回的 DataFrame 由调用方统一做类型清洗。
    """
    raw = json.loads(Path(path).read_text(encoding='utf-8'))
    report_date = str(raw.get('report_date') or '')
    records = []
    for r in raw.get('o_curinstrument') or []:
        if kind == 'fut':
            group = str(r.get('PRODUCTGROUPID') or '').strip()
            if not group:
                # 2020-06-17 之前的每日文件没有 PRODUCTGROUPID，只有 PRODUCTID
                # （ru_f / sc_tas / ru_efp / 总计），只认 _f 结尾的期货合约
                pid = str(r.get('PRODUCTID') or '').strip()
                if pid.endswith('_f'):
                    group = pid[:-2].strip()
            month = str(r.get('DELIVERYMONTH') or '').strip()
            if not (group.isalpha() and month.isdigit()):
                continue  # 跳过「总计」行和 sc_tas 等 TAS 合约
            records.append({
                '合约': (group + month).upper(),
                '交易日期': report_date,
                '开盘价': r.get('OPENPRICE'),
                '最高价': r.get('HIGHESTPRICE'),
                '最低价': r.get('LOWESTPRICE'),
                '收盘价': r.get('CLOSEPRICE'),
                '结算价': r.get('SETTLEMENTPRICE'),
                '成交量': r.get('VOLUME'),
                '持仓量': r.get('OPENINTEREST'),
                '成交金额(万元)': r.get('TURNOVER'),
            })
        else:
            code = str(r.get('INSTRUMENTID') or '').strip()
            if not code:
                continue  # 跳过「总计」行
            records.append({
                '合约': code.upper(),
                '交易日期': report_date,
                '收盘价': r.get('CLOSEPRICE'),
                '结算价': r.get('SETTLEMENTPRICE'),
                '成交量': r.get('VOLUME'),
                '持仓量': r.get('OPENINTEREST'),
                'Delta': r.get('DELTA'),
                '行权量': r.get('EXECVOLUME'),
            })
    return pd.DataFrame(records)


def _clean_num(series):
    return pd.to_numeric(series.astype(str).str.replace(',', '').str.strip(), errors='coerce').fillna(0)


def load_all_futures(year):
    """读所有期货 xlsx，返回 {sym: pd.DataFrame}"""
    fut_dir = FILE_DIR / f'fut{year}'
    all_df = []
    for f in sorted(fut_dir.rglob('*.xls*')):
        df = _read_shfe_monthly(f)
        if not df.empty and ('交易日期' in df.columns or '日期' in df.columns):
            all_df.append(df)
    # 每日接口 JSON（download_shfe_daily.py），补月度 xlsx 的延迟
    for f in sorted(fut_dir.rglob('kx*_fut.json')):
        df = _read_shfe_daily(f, 'fut')
        if not df.empty:
            all_df.append(df)
    if not all_df: return {}
    df = pd.concat(all_df, ignore_index=True)
    df['date'] = pd.to_datetime((df['交易日期'] if '交易日期' in df.columns else df['日期']).astype(str)).dt.strftime('%Y-%m-%d')
    for c in ['开盘价','最高价','最低价','收盘价','结算价','成交量','持仓量','成交金额(万元)']:
        if c in df.columns: df[c] = _clean_num(df[c])

    # 过滤掉期权合约（含 C/P 后缀的，如 SC2605C650）
    df = df[df['合约'].str.match(r'^[A-Z]{1,2}\d+$', na=False)]
    # xlsx 与每日 JSON 可能覆盖同一天；JSON 后拼接，keep='last' 保证每日口径优先
    df = df.drop_duplicates(subset=['合约', 'date'], keep='last').reset_index(drop=True)

    symbols = {}
    for sym, grp in df.groupby(df['合约'].str.extract(r'^([A-Z]+)', expand=False)):
        if sym in SHFE_PREFIX_MAP and len(grp) > 10:
            symbols[sym] = grp
    return symbols


def load_all_options(year):
    """读所有期权 xlsx，返回 {sym: pd.DataFrame}"""
    opt_dir = FILE_DIR / f'opt{year}'
    all_df = []
    for f in sorted(opt_dir.rglob('*.xls*')):
        df = _read_shfe_monthly(f)
        if not df.empty and ('交易日期' in df.columns or '日期' in df.columns):
            all_df.append(df)
    # 每日接口 JSON（download_shfe_daily.py），含官方 DELTA 和行权量
    for f in sorted(opt_dir.rglob('kx*_opt.json')):
        df = _read_shfe_daily(f, 'opt')
        if not df.empty:
            all_df.append(df)
    if not all_df: return {}
    df = pd.concat(all_df, ignore_index=True)
    df['date'] = pd.to_datetime((df['交易日期'] if '交易日期' in df.columns else df['日期']).astype(str)).dt.strftime('%Y-%m-%d')

    # 解析期权
    parsed = df['合约'].apply(parse_opt_code)
    df['strike'] = parsed.apply(lambda x: x[0] if x else None)
    df['type'] = parsed.apply(lambda x: x[1] if x else None)
    df = df.dropna(subset=['strike'])
    df['strike'] = df['strike'].astype(float)

    for c, src in [('oi','持仓量'),('close','收盘价'),('settle','结算价'),('volume','成交量'),('exv','行权量')]:
        if src in df.columns: df[c] = _clean_num(df[src])
    if 'settle' not in df.columns:
        df['settle'] = 0.0
    if 'exv' not in df.columns:
        df['exv'] = 0.0

    df['delta'] = pd.to_numeric(df.get('Delta', pd.Series([0]*len(df))), errors='coerce')
    iv_col = '隐含波动率' if '隐含波动率' in df.columns else None
    df['iv'] = pd.to_numeric(df[iv_col], errors='coerce').fillna(0) / 100 if iv_col else 0
    # xlsx 与每日 JSON 可能覆盖同一天；JSON 后拼接，keep='last' 保证每日口径优先
    df = df.drop_duplicates(subset=['合约', 'date'], keep='last').reset_index(drop=True)

    # 按品种分组
    symbols = {}
    for sym, grp in df.groupby(df['合约'].str.extract(r'^([A-Z]+)', expand=False)):
        if sym in SHFE_PREFIX_MAP and len(grp) > 10:
            symbols[sym] = grp
    return symbols


def process_one(sym, fut, opt, mult=10, date_filter=''):
    """从已过滤的 fut/opt df 计算指标；date_filter 为 202606 / 20260629 时只算对应区间"""
    if fut is None or opt is None: return {}

    # 解析合约月份用于近月连续
    fut = fut.copy()
    fut['contract_ym'] = fut['合约'].str.extract(r'(\d{4})$')[0]

    fut_dates = {}
    fut_nc = {}
    for date, g in fut.groupby('date'):
        # 主力只从当日有成交且 OHLC 完整的合约里选。新挂牌合约只有收盘/结算价、
        # 成交量 0，若当日其它合约缺数据会被误选成主力，生成开盘价为 0 的 K 线
        vol_col = '成交量' if '成交量' in g.columns else None
        valid = g
        if vol_col:
            valid = valid[pd.to_numeric(valid[vol_col], errors='coerce') > 0]
        for col in ('开盘价', '最高价', '最低价', '收盘价'):
            if col in valid.columns:
                valid = valid[pd.to_numeric(valid[col], errors='coerce') > 0]
        if valid.empty:
            print(f'    {sym}: ⚠ {date} 无有效主力合约（成交量>0 且 OHLC 完整），跳过')
            continue
        r = valid.loc[valid[vol_col].idxmax()] if vol_col else valid.iloc[0]
        fut_dates[date] = {'o': float(r.get('开盘价', 0)), 'c': float(r.get('收盘价', 0)),
                           'h': float(r.get('最高价', 0)), 'l': float(r.get('最低价', 0)),
                           'settle': float(r.get('结算价', 0)),
                           'fv': float(r.get('成交量', 0)),
                           'foi': float(r.get('持仓量', 0)),
                           'fto': float(r.get('成交金额(万元)', 0)),
                           'fc': str(r.get('合约', ''))}
        # 近月连续：取成交量>0且收盘价>0中交割月最早的
        close_col = '收盘价'
        if vol_col:
            active = g[(pd.to_numeric(g[vol_col], errors='coerce') > 0) & (pd.to_numeric(g[close_col], errors='coerce') > 0)]
        else:
            active = g[pd.to_numeric(g[close_col], errors='coerce') > 0]
        if not active.empty:
            front = active.sort_values('contract_ym').iloc[0]
            fut_nc[date] = float(front.get(close_col, 0))

    opt_by_date = {str(d): g for d, g in opt.groupby('date')}

    # 先按 --date 过滤出要算的交易日，避免只更新一天时把全年指标全算一遍；
    # calendar 仍用全年 fut 构建，保证 dte 的到期月交易日历完整
    if date_filter:
        dl = len(date_filter)
        if dl >= 8:  # YYYYMMDD
            date_s = f'{date_filter[:4]}-{date_filter[4:6]}-{date_filter[6:8]}'
            if date_s not in fut_dates or date_s not in opt_by_date:
                print(f'    {sym}: ⚠ {date_s} 无数据，跳过')
                return {}
            fut_dates = {date_s: fut_dates[date_s]}
            opt_by_date = {date_s: opt_by_date[date_s]}
        elif dl == 6:  # YYYYMM
            ym = f'{date_filter[:4]}-{date_filter[4:6]}'
            fut_dates = {d: v for d, v in fut_dates.items() if d.startswith(ym)}
            opt_by_date = {d: v for d, v in opt_by_date.items() if d.startswith(ym)}
            if not fut_dates:
                print(f'    {sym}: ⚠ {ym} 无数据，跳过')
                return {}

    calendar = _build_calendar(fut)
    result = {}
    last_iv = {}  # 期权合约 → 最后一个有效 IV，供到期前 7 天反推失效时沿用
    for date, row in sorted(fut_dates.items()):
        if date not in opt_by_date: continue
        o = opt_by_date[date].copy()
        px = row['c']

        # ---- 计算 IV/Delta（SHFE XLSX 缺这两个字段） ----
        day_fut = fut[fut['date'] == date]
        # 反推用结算价口径（交易所官方 Greeks 同样基于结算价）：标的期货结算价、
        # 期权结算价；缺失(0)时回退收盘价
        fut_close = dict(zip(day_fut['合约'], _clean_num(day_fut['收盘价'])))
        fut_settle = dict(zip(day_fut['合约'], _clean_num(day_fut['结算价']))) \
            if '结算价' in day_fut.columns else {}
        fut_price_map = {c: (fut_settle.get(c) or fut_close.get(c) or 0) for c in fut_close}
        # XLSX 无 IV 列 → iv 全为 0，需反推
        if o['iv'].isna().all() or (o['iv'] == 0).all():
            # 匹配每个期权对应的期货合约价
            codes = o['合约']
            parsed_parts = codes.str.extract(r'^([A-Z]{1,2})(\d{4})[CP]', expand=False)
            fcodes = parsed_parts[0].fillna('') + parsed_parts[1].fillna('')
            S_arr = fcodes.map(fut_price_map).fillna(0).values
            S_arr = np.where(S_arr > 0, S_arr, px)
            K_arr = o['strike'].values
            mkt_arr = np.where(o['settle'].values > 0, o['settle'].values, o['close'].values)
            is_call = (o['type'] == 'C').values
            # 按唯一合约码算 T
            unique_codes = codes.str.extract(r'^([A-Z]{1,2}\d{4})[CP]', expand=False).dropna().unique()
            T_map = {c: _calc_T_shfe(c, date, calendar) for c in unique_codes}
            T_map_key = codes.str.extract(r'^([A-Z]{1,2}\d{4})[CP]', expand=False)
            T_arr = T_map_key.map(T_map).fillna(30/365).values

            iv_arr = _calc_iv_batch(mkt_arr, S_arr, K_arr, T_arr, _RATE, is_call)
            # 到期前 7 天 T 被压到下限 7/365，不满足反推条件(T > 7/365) → 整段 IV 归零；
            # 沿用该合约最后一个有效 IV，避免近月（GEX 主体）提前一周从期权链消失
            carry = codes.map(last_iv).to_numpy(dtype=float)
            fill = (iv_arr <= 1e-6) & (T_arr <= 7 / 365 + 1e-12) & np.isfinite(carry)
            iv_arr = np.where(fill, carry, iv_arr)
            ok_iv = iv_arr > 1e-6
            last_iv.update(zip(codes[ok_iv], iv_arr[ok_iv]))
            delta_arr = _black76_delta(S_arr, K_arr, T_arr, _RATE, iv_arr, is_call)
            o['iv'] = iv_arr
            # 每日接口的官方 DELTA 优先；xlsx 无 Delta（NaN）时用反推值
            exch_delta = pd.to_numeric(o['delta'], errors='coerce').values
            ok_exch = np.isfinite(exch_delta) & (np.abs(exch_delta) > 1e-6) & (np.abs(exch_delta) <= 1)
            o['delta'] = np.where(ok_exch, exch_delta, delta_arr)
        # ---- 计算 IV/Delta 结束 ----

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
        gex, gam, veg, gpk = calc_gex(o, px, mult, fut_price_map, date, calendar)

        # 期权成交量/持仓量
        vol_call = cv
        vol_put = pv
        vol_total = round(cv + pv, 2)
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
        from datetime import datetime
        nearest_expiry = None
        nearest_code = None  # 最近到期期权对应的标的期货合约号（如 CU2503）
        nearest_dte = 0
        seen_codes = set()
        for code in o['合约'].str.extract(r'^([A-Z]{1,2}\d{4})[CP]', expand=False).dropna().unique():
            if code in seen_codes:
                continue
            seen_codes.add(code)
            expiry_str = _shfe_expiry(calendar, code)
            if isinstance(expiry_str, str):
                if nearest_expiry is None or expiry_str < nearest_expiry:
                    nearest_expiry = expiry_str
                    nearest_code = code
            else:
                # AKShare只有当年日历，2027+无法精确计算，回退到15号近似
                m2 = re.search(r'[A-Z]+(\d{4})$', str(code))
                if m2:
                    ym2 = m2.group(1)
                    yr2 = 2000 + int(ym2[:2])
                    mo2 = int(ym2[2:4])
                    ref_yr2 = int(date[:4])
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
            _near = o[o['合约'].str.match(rf'^{re.escape(nearest_code)}[CP]')]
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
        ser_all = o['合约'].astype(str).str.extract(r'^([A-Z]{1,2}\d{4})[CP]', expand=False)
        ocm = build_month_chain(ser_all, o['strike'], o['oi'], o['type'], o['iv'],
                                lambda s: expiry_dte(_shfe_expiry(calendar, s), date,
                                                     _calc_T_shfe(s, date, calendar) * 365),
                                px_of=lambda s: fut_close.get(s))

        # oc: 期权对应标的期货的收盘价（按期权持仓量最大的标的合约）
        oc_val = None
        opt_underlying = o['合约'].str.extract(r'^([A-Z]{1,2}\d{4})[CP]')[0]
        if not opt_underlying.isna().all():
            top_u = o.groupby(opt_underlying)['oi'].sum().idxmax()
            fut_match = fut[(fut['date'] == date) & (fut['合约'] == top_u)]
            if not fut_match.empty:
                oc_val = round(float(fut_match['收盘价'].iloc[0]), 2)

        result[date] = {'d': date, 'o': row['o'], 'c': px, 'nc': round(fut_nc.get(date, px), 2),
                        'h': row['h'], 'l': row['l'], 'settle': row['settle'],
                        'mp': mp, 'co': co, 'po': po, 'bec': bec, 'bep': bep,
                        'vr': vr, 'ivs': ivs, 'gex': gex, 'gam': gam, 'veg': veg, 'gpk': gpk, 'oc': oc_val,
                        'oc_chain': oc_chain, 'ocm': ocm,
                        'expiry': nearest_expiry, 'dte': nearest_dte, 'opt_contract': nearest_code,
                        'oi_total': oi_total, 'oi_pcr': oi_pcr, 'oi_max_strike': oi_max_strike,
                        'vol_call': vol_call, 'vol_put': vol_put, 'vol_total': vol_total,
                        'fut_vol': row['fv'], 'fut_oi': row['foi'], 'fut_turnover': row['fto'],
                        'fut_contract': row['fc'],
                        'atm_iv': atm_iv}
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
    parser.add_argument('--symbol', default='')
    parser.add_argument('--upload', action='store_true', help='转换后直接上传到 D1')
    parser.add_argument('--worker-url', default=os.getenv('WORKER_URL', 'https://api.starrysay.com'))
    parser.add_argument('--api-key', default=os.getenv('D1_API_KEY', ''))
    parser.add_argument('--gh-token', default=os.getenv('GH_UPLOAD_TOKEN', ''), help='GitHub Token')
    args = parser.parse_args()

    if args.upload and not args.api_key:
        print('❌ --upload 需要 D1_API_KEY 环境变量')
        sys.exit(1)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    date_filter = args.date if len(args.date) > 4 else None
    target_year = int(args.date[:4]) if args.date else 0
    all_years = sorted(set(int(d.name.replace('fut','')) for d in FILE_DIR.glob('fut*') if d.is_dir() and d.name.replace('fut','').isdigit()))
    years = [y for y in all_years if not target_year or y == target_year]

    for year in years:
        t0 = time.time()
        print(f'\n=== shfe {year} ===')
        fut_by_sym = load_all_futures(year)
        opt_by_sym = load_all_options(year)
        print(f'  期货: {len(fut_by_sym)} 品种, 期权: {len(opt_by_sym)} 品种 ({time.time()-t0:.0f}s)')

        all_syms = set(fut_by_sym) & set(opt_by_sym)
        if args.symbol:
            all_syms = {s for s in all_syms if s == args.symbol.upper()}

        output = {}
        for sym in sorted(all_syms):
            entries = process_one(sym, fut_by_sym[sym], opt_by_sym[sym],
                                  mult=SHFE_MULT.get(sym, 10), date_filter=date_filter)
            if entries:
                records = sorted(entries.values(), key=lambda r: r['d'])
                output[sym] = records
                print(f'  {sym}: {len(records)} 天')

        if output:
            out_path = DATA_DIR / f'{year}.json'
            if out_path.exists():
                existing = json.loads(out_path.read_text())
            else:
                existing = {}
            # 清除不在本次输出中的旧品种（没有期权的品种不再残留）
            for sym in list(existing.keys()):
                if sym not in output:
                    del existing[sym]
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
            print(f'✅ {year}.json ({total} 条, {len(existing)} 品种, {time.time()-t0:.0f}s)')
            if args.upload:
                uploaded = 0
                for sym, records in output.items():
                    print(f'  ↗ {sym} ({len(records)} 条)...')
                    for i in range(0, len(records), 500):
                        n = upload_batch(sym, records[i:i+500], args.worker_url, args.api_key, args.gh_token)
                        uploaded += n
                print(f'  📤 已上传 {uploaded} 条到 D1')

    print(f'\n📦 data/shfe/')


if __name__ == '__main__':
    main()
