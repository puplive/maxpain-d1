"""下载上期所/能源中心每日行情 .dat（JSON），补历史 XLSX 的约一个月延迟
期货: https://www.shfe.com.cn/data/tradedata/future/dailydata/kx{YYYYMMDD}.dat
期权: https://www.shfe.com.cn/data/tradedata/option/dailydata/kx{YYYYMMDD}.dat

官网历史 XLSX 打包延迟约一个月，每日接口当天收盘后即有全量数据（含官方
DELTA、行权量和 INE 品种）。非交易日接口返回 404，自动跳过；URL 末尾常见的
params=时间戳 只是网页防缓存参数，可以省略。

用法:
  python scripts/download_shfe_daily.py --date 20261130
  python scripts/download_shfe_daily.py --date 202611      # 整月工作日
保存:
  file/shfe/fut{year}/kx{YYYYMMDD}_fut.json
  file/shfe/opt{year}/kx{YYYYMMDD}_opt.json
"""
import argparse
import json
from datetime import date, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
FILE_DIR = ROOT / 'file' / 'shfe'
BASE = 'https://www.shfe.com.cn/data/tradedata'
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                  'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36',
}

# (接口路径里的类型, 目录与文件名后缀)
KINDS = (('future', 'fut'), ('option', 'opt'))


def iter_dates(arg: str):
    """YYYYMMDD 单日；YYYYMM 展开成该月工作日（节假日靠接口 404 跳过）"""
    if len(arg) == 8 and arg.isdigit():
        yield arg
    elif len(arg) == 6 and arg.isdigit():
        year, month = int(arg[:4]), int(arg[4:6])
        day = date(year, month, 1)
        while day.month == month:
            if day.weekday() < 5:
                yield day.strftime('%Y%m%d')
            day += timedelta(days=1)
    else:
        raise SystemExit('❌ --date 需要 YYYYMMDD 或 YYYYMM')


def fetch(url: str):
    """返回 JSON；404（非交易日）返回 None，其余错误抛异常"""
    resp = requests.get(url, headers=HEADERS, timeout=60)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def main():
    parser = argparse.ArgumentParser(description='下载上期所每日行情 .dat')
    parser.add_argument('--date', required=True,
                        help='20261130(某天) / 202611(整月工作日)')
    args = parser.parse_args()

    saved = skipped = 0
    for ds in iter_dates(args.date):
        year = ds[:4]
        for kind, tag in KINDS:
            url = f'{BASE}/{kind}/dailydata/kx{ds}.dat'
            try:
                payload = fetch(url)
            except Exception as exc:
                print(f'❌ {kind} {ds}: {exc}')
                continue
            if payload is None:
                skipped += 1
                continue

            report_date = str(payload.get('report_date') or '')
            if report_date and report_date != ds:
                print(f'⚠ {kind} {ds}: 返回 report_date={report_date}，按请求日期保存')

            out = FILE_DIR / f'{tag}{year}' / f'kx{ds}_{tag}.json'
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            rows = len(payload.get('o_curinstrument') or [])
            saved += 1
            print(f'✅ {kind} {ds}: {rows} 行 → {out.relative_to(ROOT)}')

    print(f'\n完成: 保存 {saved} 个文件，跳过 {skipped} 个无数据请求（非交易日）')


if __name__ == '__main__':
    main()
