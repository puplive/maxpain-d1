# run_all_parallel.py
# python run_all_parallel.py 20260824
""" 收盘后每日更新：先补下上期所每日 .dat（月度 XLSX 延迟约一个月），
再并行转换六所，最后构建前端数据。
用法: python scripts/run_all_parallel.py 20261130   # 单日
      python scripts/run_all_parallel.py 202611     # 整月
"""
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

if len(sys.argv) < 2:
    print("❌ 请指定日期")
    print("用法: python run_all_parallel.py YYYYMMDD")
    sys.exit(1)

date_day = sys.argv[1]
# date_month = date_day[:6]

print(f"📅 日期: {date_day}")
# print(f"📅 GFEX月份: {date_month}")

# 上期所每日 .dat 先落盘，convert_shfe 才能读到当天数据；非交易日接口 404 自动跳过
subprocess.run(f"python scripts/download_shfe_daily.py --date {date_day}", shell=True)
# 大商所每日行情走官网接口写入 CSV（会短暂弹出 Chrome 过瑞数挑战）；已是最新则不弹
subprocess.run(f"python scripts/download_dce.py --date {date_day}", shell=True)

commands = [
    f"python scripts/convert_czce.py --date {date_day}",
    f"python scripts/convert_dce_xlsx.py --date {date_day}",
    f"python scripts/convert_cffex.py --date {date_day}",
    f"python scripts/convert_gfex.py --date {date_day}",
    f"python scripts/convert_shfe.py --date {date_day}",
]

def run(cmd):
    print(f"▶️  {cmd}")
    subprocess.run(cmd, shell=True)

with ThreadPoolExecutor(max_workers=5) as executor:
    executor.map(run, commands)

print("✅ 转换完成，构建中...")
subprocess.run("python scripts/build_web_data.py", shell=True)