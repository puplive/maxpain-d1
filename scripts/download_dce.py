"""下载大商所每日行情并写入 CSV（替代手动下载 zip / xlsx）

大商所官网接口受瑞数 JS 挑战保护，普通请求一律 412，只能靠真实 Chrome：
用 subprocess 启动有界面的 Chrome（无头过不了挑战），通过 CDP 连上去，等页面
自己过完挑战（cookie 里有 enable_）后，在页面内用 XHR 调 dayQuotes 接口。

接口口径与官网历史 xlsx 的换算（实测逐字段核对过）：
  成交量 volumn ×2、持仓量 openInterest ×2、持仓量变化 diffI ×2
  成交额 turnover ×20000（接口万元且单边 → xlsx 元且双边）
  行权量 matchQtySum 与 xlsx 一致，不翻倍
  合约过滤：跳过 contractId 为空的小计/总计行、跳过带 F 后缀的月均价合约，
  只保留 DCE_SYMBOLS 里的品种

CSV 与 xlsx 同目录同列名：file/dce/allVarietyFtr{year}/{prefix}_ftr.csv、
allVarietyOpt{year}/{prefix}_opt.csv；convert_dce_xlsx.py 会优先读 CSV。
已有历史 xlsx/pkl 可用 --seed 一次性转成 CSV（已存在不覆盖）。

用法:
  python scripts/download_dce.py --date 20261224          # 补到某天（缺哪几天补哪几天）
  python scripts/download_dce.py --date 202612            # 补某月
  python scripts/download_dce.py --date 2026              # 补全年
  python scripts/download_dce.py --seed                   # 现有全部年份 xlsx/pkl 转 CSV
"""
import argparse
import csv
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DCE_DIR = ROOT / 'file' / 'dce'

sys.path.insert(0, str(Path(__file__).resolve().parent))
from expiry_rules import trading_calendar
from convert_dce_xlsx import DCE_SYMBOLS

PREFIXES = set(DCE_SYMBOLS.values())

# 列顺序与官网 xlsx 保持一致，转换脚本（及以后手工对照 xlsx）都不用改
FTR_COLS = [
    '品种名称', '合约名称', '交易日期', '开盘价', '最高价', '最低价', '收盘价',
    '前结算价', '结算价', '涨跌', '涨跌1', '成交量', '持仓量', '持仓量变化', '成交额',
]
OPT_COLS = [
    '品种名称', '合约名称', '交易日期', '开盘价', '最高价', '最低价', '收盘价',
    '前结算价', '结算价', '涨跌', '涨跌1', 'Delta', '隐含波动率(%)',
    '成交量', '持仓量', '持仓量变化', '成交额', '行权量',
]

CHROME_CANDIDATES = [
    os.environ.get('CHROME_PATH', ''),
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    'google-chrome',
    'chromium',
]


# ---------------------------------------------------------------- 历史转 CSV

def _read_source(xlsx_path: Path) -> pd.DataFrame:
    """读已有 xlsx，优先用同目录较新的 pkl 缓存（与 convert_dce_xlsx 同逻辑）"""
    pkl_path = xlsx_path.with_suffix('.pkl')
    if pkl_path.exists() and pkl_path.stat().st_mtime >= xlsx_path.stat().st_mtime:
        return pd.read_pickle(pkl_path)
    df = pd.read_excel(xlsx_path)
    df.to_pickle(pkl_path)
    return df


def seed_year(year: int) -> int:
    """把某年现有 xlsx/pkl 转成同目录 CSV；已有 CSV 的跳过，返回新生成数量"""
    count = 0
    for folder, suffix, cols in (
        (f'allVarietyFtr{year}', 'ftr', FTR_COLS),
        (f'allVarietyOpt{year}', 'opt', OPT_COLS),
    ):
        for prefix in DCE_SYMBOLS.values():
            xlsx = DCE_DIR / folder / f'{prefix}_{suffix}.xlsx'
            csv_path = xlsx.with_suffix('.csv')
            if csv_path.exists() or not xlsx.exists():
                continue
            df = _read_source(xlsx)
            df = df[[c for c in cols if c in df.columns]].copy()
            df['交易日期'] = (
                df['交易日期'].astype(str)
                .str.replace(r'\.0$', '', regex=True)
                .str.zfill(8)
            )
            df.to_csv(csv_path, index=False)
            count += 1
    return count


def seed_years(years: list[int]):
    for year in sorted(years):
        n = seed_year(year)
        if n:
            print(f'  {year}: 历史 xlsx/pkl → CSV {n} 个文件')


def _all_seed_years() -> list[int]:
    years = set()
    for p in DCE_DIR.glob('allVarietyFtr*'):
        m = re.search(r'(\d{4})$', p.name)
        if m:
            years.add(int(m.group(1)))
    for p in DCE_DIR.glob('allVarietyOpt*'):
        m = re.search(r'(\d{4})$', p.name)
        if m:
            years.add(int(m.group(1)))
    return sorted(years)


# ---------------------------------------------------------------- 本地已有日期

def existing_dates(year: int) -> set[str]:
    """该年期货 CSV 里已有的交易日集合（用期货文件判断，期权同日一起写入）"""
    dates: set[str] = set()
    for prefix in DCE_SYMBOLS.values():
        path = DCE_DIR / f'allVarietyFtr{year}' / f'{prefix}_ftr.csv'
        if not path.exists():
            continue
        try:
            df = pd.read_csv(path, usecols=['交易日期'], dtype={'交易日期': str})
        except (ValueError, OSError):
            continue
        dates.update(
            df['交易日期'].astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(8)
        )
    return dates


def missing_days(date_arg: str) -> tuple[int, list[str]]:
    """解析 --date（年/月/日），返回 (年份, 本地缺少的交易日列表)"""
    date_s = date_arg.replace('-', '')
    if len(date_s) not in (4, 6, 8) or not date_s.isdigit():
        raise ValueError('--date 需为 2026 / 202612 / 20261224')
    year = int(date_s[:4])
    cal = trading_calendar(year, year)
    # trading_calendar 返回 YYYY-MM-DD，这里统一成 YYYYMMDD 与 CSV/参数一致
    all_days = sorted(d.replace('-', '') for days in cal.values() for d in days)
    today = datetime.datetime.now().strftime('%Y%m%d')
    if len(date_s) == 4:
        targets = [d for d in all_days if d <= today]
    elif len(date_s) == 6:
        targets = [d for d in all_days if d.startswith(date_s) and d <= today]
    else:
        targets = [d for d in all_days if d == date_s]
    have = existing_dates(year)
    return year, [d for d in targets if d not in have]


# ---------------------------------------------------------------- Chrome CDP

def _find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if not candidate:
            continue
        if os.path.sep in candidate:
            if os.path.isfile(candidate):
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    raise RuntimeError('找不到 Chrome，可用环境变量 CHROME_PATH 指定')


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class DceBrowser:
    """启动有界面 Chrome 过大商所瑞数挑战，再用 CDP 在页面里请求接口"""

    def __init__(self):
        self.proc = None
        self.ws = None
        self.profile = None
        self.port = _free_port()
        self.msg_id = 0

    def js(self, expr: str, await_promise: bool = False):
        """在页面里执行 JS，返回值的 JSON 可序列化结果"""
        self.msg_id += 1
        target_id = self.msg_id
        self.ws.send(json.dumps({
            'id': target_id,
            'method': 'Runtime.evaluate',
            'params': {
                'expression': expr,
                'returnByValue': True,
                'awaitPromise': await_promise,
            },
        }))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get('id') != target_id:
                continue
            result = msg.get('result', {})
            if 'exceptionDetails' in result:
                raise RuntimeError(
                    json.dumps(result['exceptionDetails'], ensure_ascii=False)[:200]
                )
            return result.get('result', {}).get('value')

    def _wait_ready(self, timeout: float = 60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                title = self.js('document.title') or ''
                cookie = self.js('document.cookie') or ''
                if title == '大连商品交易所' and 'enable_' in cookie:
                    return
            except Exception:
                pass
            time.sleep(0.8)
        raise RuntimeError('Chrome 未能通过大商所官网校验（需要联网、有界面 Chrome）')

    def start(self):
        import websocket  # websocket-client

        chrome = _find_chrome()
        self.profile = tempfile.mkdtemp(prefix='maxpain_dce_')
        self.proc = subprocess.Popen(
            [
                chrome,
                f'--remote-debugging-port={self.port}',
                f'--user-data-dir={self.profile}',
                '--no-first-run',
                '--no-default-browser-check',
                'http://www.dce.com.cn/',
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        target = None
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                    f'http://127.0.0.1:{self.port}/json', timeout=2
                ) as resp:
                    tabs = json.loads(resp.read())
                pages = [
                    t for t in tabs
                    if t.get('type') == 'page' and 'dce.com.cn' in t.get('url', '')
                ]
                if pages:
                    target = pages[0]
                    break
            except Exception:
                pass
            time.sleep(1)
        if not target:
            raise RuntimeError('Chrome 启动后没有找到大商所页面')
        self.ws = websocket.create_connection(
            target['webSocketDebuggerUrl'],
            timeout=120,
            suppress_origin=True,
            max_size=None,
        )
        self._wait_ready()

    def reload(self):
        try:
            self.js('location.reload()')
        except Exception:
            pass
        time.sleep(2)
        self._wait_ready()

    def _xhr(self, trade_type: str, day: str) -> str:
        payload = {
            'contractId': '',
            'lang': 'zh',
            'optionSeries': '',
            'statisticsType': 0,
            'tradeDate': day,
            'tradeType': trade_type,
            'varietyId': 'all',
        }
        # 用 XHR 不用 fetch：实测挑战后的页面里 fetch 会 412，XHR 正常 200
        expr = """(async () => {
          const p = %s;
          return await new Promise((resolve) => {
            const x = new XMLHttpRequest();
            x.open('POST', '/dcereport/publicweb/dailystat/dayQuotes');
            x.setRequestHeader('Content-Type', 'application/json;charset=UTF-8');
            x.onload = () => resolve(x.responseText);
            x.onerror = () => resolve('');
            x.send(JSON.stringify(p));
          });
        })()""" % json.dumps(payload)
        return self.js(expr, await_promise=True) or ''

    def fetch(self, trade_type: str, day: str) -> list[dict]:
        """trade_type: '1' 期货 / '2' 期权；返回 data 列表（非交易日为空）"""
        for attempt in range(2):
            text = self._xhr(trade_type, day)
            try:
                body = json.loads(text)
            except (TypeError, ValueError):
                if attempt == 0:
                    print(f'  ⚠ 接口返回非 JSON，刷新页面重试: {day} type={trade_type}')
                    self.reload()
                    continue
                raise RuntimeError(
                    f'接口返回异常 {day} type={trade_type}: {str(text)[:120]}'
                )
            return body.get('data') or []
        return []

    def stop(self):
        try:
            if self.ws is not None:
                self.ws.close()
        except Exception:
            pass
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
        if self.profile:
            time.sleep(0.5)
            shutil.rmtree(self.profile, ignore_errors=True)


# ---------------------------------------------------------------- 接口数据 → CSV

def _int(value) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return 0


def _turnover(value) -> int:
    """接口成交额单位万元（单边），xlsx 是元（双边）：×20000"""
    try:
        return int(round(float(value) * 20000))
    except (TypeError, ValueError):
        return 0


def _show(value) -> str:
    return '' if value is None else str(value)


def build_rows(day: str, trade_type: str, data: list[dict]) -> dict[str, list[dict]]:
    """把接口返回按品种前缀分组并转成 xlsx 同列结构（口径换算见文件头）"""
    is_opt = trade_type == '2'
    grouped: dict[str, list[dict]] = {}
    for rec in data:
        contract = rec.get('contractId')
        if not contract:
            continue
        if is_opt:
            if not re.search(r'-[CP]-', contract):
                continue
        else:
            # 去掉 l2701F 这类月均价合约，只留正常月份合约
            if not re.fullmatch(r'[a-z]+\d{4}', contract):
                continue
        m = re.match(r'^([a-z]+)', contract)
        prefix = m.group(1) if m else ''
        if prefix not in PREFIXES:
            continue
        common = {
            '品种名称': rec.get('variety', ''),
            '合约名称': contract,
            '交易日期': day,
            '开盘价': _show(rec.get('open')),
            '最高价': _show(rec.get('high')),
            '最低价': _show(rec.get('low')),
            '收盘价': _show(rec.get('close')),
            '前结算价': _show(rec.get('lastClear')),
            '结算价': _show(rec.get('clearPrice')),
            '涨跌': _show(rec.get('diff')),
            '涨跌1': _show(rec.get('diff1')),
            '成交量': _int(rec.get('volumn')) * 2,
            '持仓量': _int(rec.get('openInterest')) * 2,
            '持仓量变化': _int(rec.get('diffI')) * 2,
            '成交额': _turnover(rec.get('turnover')),
        }
        if is_opt:
            common['Delta'] = _show(rec.get('delta'))
            common['隐含波动率(%)'] = _show(rec.get('impliedVolatility'))
            common['行权量'] = _int(rec.get('matchQtySum'))
        grouped.setdefault(prefix, []).append(common)
    return grouped


def append_rows(path: Path, rows: list[dict], cols: list[str]):
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists() and path.stat().st_size > 0
    if exists:
        with open(path, 'rb') as f:
            f.seek(-1, os.SEEK_END)
            needs_newline = f.read(1) != b'\n'
        if needs_newline:
            with open(path, 'a', encoding='utf-8') as f:
                f.write('\n')
    with open(path, 'a' if exists else 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore')
        if not exists:
            writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------------------- 主流程

def download(days: list[str]):
    browser = DceBrowser()
    browser.start()
    try:
        for day in days:
            year = int(day[:4])
            fut_data = browser.fetch('1', day)
            opt_data = browser.fetch('2', day)
            ftr_groups = build_rows(day, '1', fut_data)
            opt_groups = build_rows(day, '2', opt_data)
            if not ftr_groups and not opt_groups:
                print(f'  {day}: 无数据（非交易日）')
                continue
            for prefix, rows in ftr_groups.items():
                path = DCE_DIR / f'allVarietyFtr{year}' / f'{prefix}_ftr.csv'
                append_rows(path, rows, FTR_COLS)
            for prefix, rows in opt_groups.items():
                path = DCE_DIR / f'allVarietyOpt{year}' / f'{prefix}_opt.csv'
                append_rows(path, rows, OPT_COLS)
            ftr_n = sum(len(v) for v in ftr_groups.values())
            opt_n = sum(len(v) for v in opt_groups.values())
            print(f'  {day}: 期货 {ftr_n} 行, 期权 {opt_n} 行')
    finally:
        browser.stop()


def main():
    parser = argparse.ArgumentParser(description='下载大商所每日行情并写成 CSV')
    parser.add_argument('--date', default='', help='2026(全年) / 202612(月) / 20261224(日)')
    parser.add_argument('--seed', action='store_true', help='把现有 xlsx/pkl 历史转成 CSV 后不下载')
    parser.add_argument('--no-seed', action='store_true', help='不自动转换当年历史')
    args = parser.parse_args()

    if args.seed:
        seed_years(_all_seed_years())
        if not args.date:
            return

    if not args.date:
        print('❌ 请指定 --date（2026 / 202612 / 20261224）或 --seed')
        sys.exit(1)

    try:
        year, days = missing_days(args.date)
    except ValueError as exc:
        print(f'❌ {exc}')
        sys.exit(1)

    # 当年还没有 CSV 时，先用已有 xlsx/pkl 补齐历史，避免把整年都当缺口去请求接口
    if not args.no_seed:
        n = seed_year(year)
        if n:
            print(f'  {year}: 已有 xlsx/pkl 转 CSV {n} 个文件')
            _, days = missing_days(args.date)

    if not days:
        print(f'✅ {year} 年 CSV 已是最新，无需下载')
        return

    print(f'📅 需要补 {len(days)} 个交易日: {days[0]} ~ {days[-1]}')
    download(days)
    print('✅ 大商所 CSV 更新完成')


if __name__ == '__main__':
    main()
