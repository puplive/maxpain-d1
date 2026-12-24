"""下载郑商所 广期所 中金所数据 存入 ../file/
郑商所年度 zip 被瑞数 JS 挑战拦截（412），改用免挑战的每日行情 txt 按交易日补写
用法: python scripts/download_czce_cffex_gfex.py --year 2026 --month 08
"""
import os
import re
import requests
import zipfile
import datetime
import argparse
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
import subprocess
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

from expiry_rules import trading_calendar

# --- 配置部分 ---
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 脚本所在目录父级

# 各交易所配置
CONFIGS = [
    { # 中金所
        "name": "cffex",
        "base_url": "http://www.cffex.com.cn/sj/historysj/",
        "file_pattern": "{year}{month}/zip/{year}{month}.zip", # month需为两位数字
        "save_dir": os.path.join(PROJECT_ROOT, "file", "cffex"),
        "frequency": "monthly",
        "is_zip": True,
    },
    { # 郑商所-期权
        "name": "czce_option",
        "base_url": "https://www.czce.com.cn/cn/DFSStaticFiles/Option/",
        "file_pattern": "{year}/ALLOPTIONS{year}.zip",
        "save_dir": os.path.join(PROJECT_ROOT, "file", "czce"),
        "frequency": "yearly",
        "is_zip": True,
    },
    { # 郑商所-期货
        "name": "czce_future",
        "base_url": "https://www.czce.com.cn/cn/DFSStaticFiles/Future/",
        "file_pattern": "{year}/ALLFUTURES{year}.zip",
        "save_dir": os.path.join(PROJECT_ROOT, "file", "czce"),
        "frequency": "yearly",
        "is_zip": True,
    },
    { # 广期所-期货
        "name": "gfex_future",
        "base_url": "http://www.gfex.com.cn/gfex/gfexfile/history/",
        "file_pattern": "ALLFUTURES{year}_CSV.zip",
        "save_dir": os.path.join(PROJECT_ROOT, "file", "gfex"),
        "frequency": "yearly",
        "is_zip": True,
    },
    { # 广期所-期权
        "name": "gfex_option",
        "base_url": "http://www.gfex.com.cn/gfex/gfexfile/history/",
        "file_pattern": "ALLOPTIONS{year}_CSV.zip",
        "save_dir": os.path.join(PROJECT_ROOT, "file", "gfex"),
        "frequency": "yearly",
        "is_zip": True,
    },
]

def get_remote_url(config, year, month=None):
    """根据配置和日期生成完整的远程URL"""
    if config["frequency"] == "monthly":
        # 确保月份是两位数字，如 '08'
        url = config["base_url"] + config["file_pattern"].format(year=year, month=f"{month:02d}")
    else:  # yearly
        url = config["base_url"] + config["file_pattern"].format(year=year)
    return url

GFEX_HOST = "www.gfex.com.cn"
_BROWSER_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'


def _url_with_ip(url, ip):
    """把 URL 的域名换成指定 IP（配合 Host 头直连 CDN 节点）。"""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, ip, parts.path, parts.query, parts.fragment))


def _remove_quiet(path):
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def resolve_gfex_nodes(url):
    """用公共 DoH 解析广期所 CDN 全部节点，按文件 Last-Modified 从新到旧返回 (ip, 时间)。

    系统 DNS 可能只解析到一个 EdgeOne 节点，而个别节点缓存停在旧 zip（比如只到 12-15），
    脚本解压后数据看起来没更新；这里直接对比各节点文件时间，挑最新的节点下载。
    """
    ips = []
    for doh in (
        "https://dns.alidns.com/resolve?name=www.gfex.com.cn&type=A",
        "https://doh.pub/dns-query?name=www.gfex.com.cn&type=A",
    ):
        try:
            resp = requests.get(doh, headers={"accept": "application/dns-json"}, timeout=8)
            for item in resp.json().get("Answer", []):
                ip = item.get("data")
                if item.get("type") == 1 and ip and ip not in ips:
                    ips.append(ip)
        except Exception:
            continue
    nodes = []
    for ip in ips:
        try:
            probe = requests.head(
                _url_with_ip(url, ip),
                headers={"Host": GFEX_HOST, "User-Agent": _BROWSER_UA},
                timeout=10,
            )
            if probe.status_code != 200:
                continue
            lm = probe.headers.get("last-modified", "")
            ts = parsedate_to_datetime(lm).timestamp() if lm else 0
            nodes.append((ts, ip, lm))
        except Exception:
            continue
    nodes.sort(reverse=True)
    return [(ip, lm) for _, ip, lm in nodes]


def download_file(url, save_path, ip=None, host_header=None):
    """
    专门针对郑商所反爬策略优化的下载函数；GFEX 可指定 CDN 节点 IP 绕过陈旧缓存
    """
    tmp_path = save_path + '.part'
    try:
        if ip:
            print(f"正在下载: {url} (节点 {ip})")
        else:
            print(f"正在下载: {url}")

        # 1. 伪造一个极其完整的浏览器请求头
        headers = {
            'User-Agent': _BROWSER_UA,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',  # 明确支持压缩
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'none',
            'Cache-Control': 'max-age=0',
        }
        if host_header:
            headers['Host'] = host_header

        # 2. 创建会话，并针对郑商所添加关键的 Referer 头
        session = requests.Session()

        # 【核心修复】对于郑商所，手动设置 Referer 为它的主页
        if 'czce.com.cn' in url:
            # 这一步至关重要：告诉服务器，我们是从它的主页点击过来的
            session.headers.update({'Referer': 'https://www.czce.com.cn/'})
            print("  已为郑商所请求设置 Referer 头")

            # 先访问一下主页，获取可能需要的 Cookie
            try:
                print("  尝试访问主页以获取会话Cookie...")
                session.get('https://www.czce.com.cn', headers=headers, timeout=10, verify=False)
            except Exception as e:
                print(f"  访问主页获取Cookie时出现警告（可忽略）: {e}")

        # 3. 发送主要的下载请求
        request_url = _url_with_ip(url, ip) if ip else url
        response = session.get(
            request_url,
            headers=headers,
            stream=True,
            timeout=30,
            verify=False,  # 绕过SSL验证
            allow_redirects=True
        )

        # 打印服务器返回的HTTP状态码，便于调试
        print(f"  服务器响应状态码: {response.status_code}")
        print(f"  文件更新时间(Last-Modified): {response.headers.get('last-modified', '未知')}")

        # 如果还是 412，打印服务器返回的提示信息（如果有的话）
        if response.status_code == 412:
            print(f"  错误详情: {response.text[:200]}")
            response.raise_for_status()  # 触发异常

        response.raise_for_status()

        # 4. 检查文件大小
        content_length = response.headers.get('content-length')
        if content_length and int(content_length) == 0:
            print(f"警告: 服务器返回文件大小为0，可能数据尚未生成")
            return False

        # 5. 先写临时文件，校验是有效 zip 再替换，避免把旧数据批掉或留下坏文件
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        with open(tmp_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

        if save_path.endswith('.zip') and not zipfile.is_zipfile(tmp_path):
            print(f"警告: 返回内容不是有效 zip（可能命中了 CDN 错误页）: {url}")
            _remove_quiet(tmp_path)
            return False

        os.replace(tmp_path, save_path)
        file_size = os.path.getsize(save_path)
        print(f"文件已保存: {save_path} (大小: {file_size} 字节)")
        return True

    except requests.exceptions.HTTPError as e:
        print(f"下载失败，HTTP错误 {e.response.status_code}: {url}")
        _remove_quiet(tmp_path)
        return False
    except Exception as e:
        print(f"下载失败 {url}: {e}")
        _remove_quiet(tmp_path)
        return False
       


def download_with_curl(url, save_path):
    """
    使用系统curl命令进行下载，模拟地址栏请求（专门针对郑商所）
    """
    print(f"正在通过 curl 命令下载: {url}")
    
    # 确保保存目录存在
    os.makedirs(os.path.dirname(save_path), exist_ok=True)
    
    # 你已验证成功的完整curl命令参数
    cmd = [
        'curl', '-L', '-O', '--compressed',
        '-H', 'User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        '-H', 'Accept: text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
        '-H', 'Accept-Language: zh-CN,zh;q=0.9',
        '--header', 'Referer: https://www.czce.com.cn/',
        '--output', save_path,  # 指定保存路径
        url
    ]
    
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        
        # 检查是否成功
        if result.returncode == 0 and os.path.exists(save_path) and os.path.getsize(save_path) > 0:
            print(f"curl 下载成功: {save_path} (大小: {os.path.getsize(save_path)} 字节)")
            return True
        else:
            print(f"curl 下载失败，返回码: {result.returncode}")
            if result.stderr:
                print(f"错误信息: {result.stderr}")
            # 如果文件存在但大小为0，删除它
            if os.path.exists(save_path) and os.path.getsize(save_path) == 0:
                os.remove(save_path)
            return False
            
    except subprocess.TimeoutExpired:
        print(f"curl 下载超时: {url}")
        return False
    except Exception as e:
        print(f"执行 curl 命令时发生错误: {e}")
        return False
    
def extract_zip(zip_path, extract_to):
    """解压ZIP文件，自动覆盖内部文件"""
    try:
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            zip_ref.extractall(extract_to)
        print(f"解压成功: {zip_path} -> {extract_to}")
        # 如果想解压后删除zip包，取消下一行注释
        os.remove(zip_path) 
        return True
    except Exception as e:
        print(f"解压失败 {zip_path}: {e}")
        return False

CZCE_DIR = os.path.join(PROJECT_ROOT, "file", "czce")

CZCE_DAILY_SPECS = {
    "futures": {
        "dir_prefix": "ALLFUTURES",
        "file_suffix": "FUTURES",
        "url": "https://www.czce.com.cn/cn/DFSStaticFiles/Future/{year}/{day}/FutureDataDaily.txt",
        "title": "郑州商品交易所期货历史行情下载",
        "code_re": re.compile(r"^[A-Z]+\d{3}$"),
        "table_mark": "期货每日行情表",
    },
    "options": {
        "dir_prefix": "ALLOPTIONS",
        "file_suffix": "OPTIONS",
        "url": "https://www.czce.com.cn/cn/DFSStaticFiles/Option/{year}/{day}/OptionDataDaily.txt",
        "title": "郑州商品交易所期权历史行情下载",
        "code_re": re.compile(r"^[A-Z]+\d{3}[CP]\d+$"),
        "table_mark": "期权每日行情表",
    },
}


def _last_czce_date(path):
    """读文件尾部取最后一个 YYYY-MM-DD 日期；文件不存在或没有日期返回 None。"""
    if not path or not os.path.isfile(path):
        return None
    size = os.path.getsize(path)
    chunk = 256 * 1024
    with open(path, "rb") as f:
        if size > chunk:
            f.seek(size - chunk)
        data = f.read()
    found = re.findall(rb"(?m)^(\d{4}-\d{2}-\d{2})\|", data)
    if not found and size > chunk:
        with open(path, "rb") as f:
            found = re.findall(rb"(?m)^(\d{4}-\d{2}-\d{2})\|", f.read())
    return found[-1].decode() if found else None


def _czce_anchor(base_dir, year, spec):
    """返回 (本地最后日期, 品种目录, 单文件路径)；目录优先，兼容 2017-2023 单文件。"""
    folder = os.path.join(base_dir, f'{spec["dir_prefix"]}{year}')
    single = os.path.join(base_dir, f'{spec["dir_prefix"]}{year}.txt')
    if os.path.isdir(folder):
        names = sorted(
            n for n in os.listdir(folder)
            if n.endswith(f'{spec["file_suffix"]}{year}.txt')
        )
        preferred = f'TA{spec["file_suffix"]}{year}.txt'
        pick = preferred if preferred in names else (names[0] if names else None)
        last = _last_czce_date(os.path.join(folder, pick)) if pick else None
        return last, folder, None
    if os.path.isfile(single):
        return _last_czce_date(single), None, single
    return None, None, None


def _fetch_czce_day(url, day, spec):
    """下载某交易日的每日行情 txt，返回 (表头, {品种前缀: [带日期行]})；失败返回 None。"""
    headers = {
        "User-Agent": _BROWSER_UA,
        "Referer": "https://www.czce.com.cn/",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=30)
    except Exception as e:
        print(f"  下载失败 {url}: {e}")
        return None
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        print(f"  下载失败 {url}: HTTP {resp.status_code}")
        return None
    text = resp.content.decode("utf-8-sig")
    lines = text.splitlines()
    if len(lines) < 3 or spec["table_mark"] not in lines[0]:
        print(f"  响应格式异常: {url}")
        return None
    header = lines[1].strip()
    grouped = {}
    for raw in lines[2:]:
        line = raw.rstrip("\r\n")
        code = line.split("|", 1)[0].strip()
        if not spec["code_re"].match(code):
            continue
        prefix = re.match(r"^([A-Z]+)", code).group(1)
        if line.endswith("|"):
            line += " " * 10  # 空字段补位，避免被 convert_czce 的 rstrip('|') 吞掉
        grouped.setdefault(prefix, []).append(f"{day}|{line}")
    return header, grouped


def _append_czce_rows(path, rows, header, title):
    """把带日期行追加到品种 txt；不存在则按官方格式新建（标题行 + 交易日期表头）。"""
    if not os.path.isfile(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        content = f"{title}\n交易日期  |{header}\n" + "\n".join(rows) + "\n"
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return
    with open(path, "rb+") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() > 0:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.seek(0, os.SEEK_END)
                f.write(b"\n")
        f.seek(0, os.SEEK_END)
        f.write(("\n".join(rows) + "\n").encode("utf-8"))


def update_czce_year(year, kind, base_dir=None, today=None):
    """郑商所年度更新：从本地最后日期往后补下每日行情 txt，写回品种 txt。

    年度 zip 有瑞数 412 JS 挑战，但同路径的每日 txt 直接 200；
    写回格式与官方年度包一致，convert_czce 无需改动。
    """
    spec = CZCE_DAILY_SPECS[kind]
    base_dir = base_dir or CZCE_DIR
    today = today or datetime.datetime.now().strftime("%Y-%m-%d")
    last_date, folder, single = _czce_anchor(base_dir, year, spec)
    cal = trading_calendar(year, year)
    all_days = sorted(d for ym in cal for d in cal[ym])
    all_days = [d for d in all_days if d <= today]
    missing = [d for d in all_days if last_date is None or d > last_date]
    print(f"  本地最后日期: {last_date or '无'}，待补交易日: {len(missing)} 天")
    if not missing:
        return

    for day in missing:
        url = spec["url"].format(year=year, day=day.replace("-", ""))
        fetched = _fetch_czce_day(url, day, spec)
        if fetched is None:
            print(f"  {day} 无数据（未发布或非交易日），跳过")
            continue
        header, grouped = fetched
        if not grouped:
            print(f"  {day} 无有效合约行，跳过")
            continue
        if single:
            target = single
            if (_last_czce_date(target) or "") >= day:
                continue
            rows = [r for _, rs in sorted(grouped.items()) for r in rs]
            _append_czce_rows(target, rows, header, None)
        else:
            if folder is None:
                folder = os.path.join(base_dir, f'{spec["dir_prefix"]}{year}')
            for prefix, rows in sorted(grouped.items()):
                target = os.path.join(folder, f'{prefix}{spec["file_suffix"]}{year}.txt')
                if (_last_czce_date(target) or "") >= day:
                    continue
                title = f'\t\t\t\t\t{spec["title"]}({year}{prefix})'
                _append_czce_rows(target, rows, header, title)
        print(f"  {day} 已写入 {len(grouped)} 个品种，{sum(len(v) for v in grouped.values())} 行")


def process_exchange(config, year, month=None):
    print(f"\n--- 开始处理: {config['name']} ---")

    if config["name"] in ("czce_future", "czce_option"):
        kind = "futures" if config["name"] == "czce_future" else "options"
        update_czce_year(year, kind)
        return

    url = get_remote_url(config, year, month)
    filename = os.path.basename(url)
    save_path = os.path.join(config["save_dir"], filename)

    success = False
    if config["name"].startswith("gfex"):
        # 广期所 CDN 个别节点会缓存旧 zip，按 Last-Modified 从新到旧逐节点尝试
        nodes = resolve_gfex_nodes(url)
        for ip, lm in nodes:
            print(f"  节点 {ip} 文件时间: {lm or '未知'}")
        for ip, _ in nodes:
            if download_file(url, save_path, ip=ip, host_header=GFEX_HOST):
                success = True
                break
    if not success:
        success = download_file(url, save_path)
    
    if not success:
        return
    
    # --- 解压逻辑（保持不变） ---
    if config["is_zip"] and save_path.endswith('.zip'):
        # if config["frequency"] == "monthly":
        #     extract_target = os.path.join(config["save_dir"], f"{year}{month:02d}")
        # else:
        dir_name = os.path.splitext(filename)[0]
        extract_target = os.path.join(config["save_dir"], dir_name)
        
        os.makedirs(extract_target, exist_ok=True)
        extract_zip(save_path, extract_target)

def main():
    # 1. 解析命令行参数
    parser = argparse.ArgumentParser(description='下载期货交易所数据')
    parser.add_argument('--year', type=int, help='年份，如 2026；不指定则使用当前系统年份')
    parser.add_argument('--month', type=int, help='月份（1-12），仅对中金所月更数据有效；不指定则使用当前系统月份')
    args = parser.parse_args()

    now = datetime.datetime.now()
    current_year = args.year if args.year is not None else now.year
    current_month = args.month if args.month is not None else now.month

    print(f"===== 开始下载截至 {current_year}年{current_month}月 的累积数据 =====")

    # 中金所
    process_exchange(CONFIGS[0], current_year, current_month)
    # 郑商所与广期所
    for config in CONFIGS[1:]:
        process_exchange(config, current_year)
    
    print("\n===== 所有任务执行完毕 =====")

if __name__ == "__main__":
    main()