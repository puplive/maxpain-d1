# 注意
只解决问题 不做多余的延伸 验证；把讨论有结果的结论记录在文档里 尤其是写进系统的那些
# MaxPain D1 项目

期权 Max Pain 数据流水线 → 前端回测/训练页面。

## 项目结构

```
├── .github/workflows/daily-update.yml  # 全量数据更新 workflow（手动触发）
├── scripts/
│   ├── expiry_rules.py                 # 期权到期日规则（三所统一维护）
│   ├── convert_czce.py                 # CZCE 官网 TXT → data/czce/*.json
│   ├── convert_dce_xlsx.py             # DCE 官网 XLSX/CSV → data/dce/*.json（CSV 优先）
│   ├── download_dce.py                 # DCE 每日行情接口 → CSV（Chrome CDP 过瑞数挑战）
│   ├── download_czce_cffex_gfex.py     # CZCE 每日 txt 增量 + CFFEX/GFEX 年度 zip 下载
│   ├── convert_shfe.py                 # SHFE 官网 XLSX → data/shfe/*.json
│   ├── fetch_data.py                   # AKShare 拉取（次要路径，仅 CZCE，不稳定）
│   ├── build_web_data.py               # data/*.json → web/data/*.json（合并去重+计算衍生指标）
│   ├── market_holidays.py              # 中美市场休市日历（CN 取 expiry_rules，US 按纽交所规则推算）
│   ├── intl_expiries.py                # CME/ICE 国际期权参考到期日（按交易所规则推算）
│   ├── upload_to_d1.py                 # JSON → POST /api/update → D1
│   └── requirements.txt
├── data/
│   ├── czce/                           # CZCE 预处理后的 JSON（按年）
│   ├── dce/                            # DCE 预处理后的 JSON（按年）
│   └── shfe/                           # SHFE 预处理后的 JSON（按年）
├── file/                               # 官网下载的原始文件（不入 git）
│   ├── czce/                           # CZCE 官网 TXT 文件
│   ├── dce/                            # DCE 官网 XLSX 文件
│   └── shfe/                           # SHFE 官网 XLSX 文件
├── worker/
│   ├── wrangler.toml                   # Worker 名: maxpain-api, D1 绑定, API_KEY
│   ├── schema.sql                      # daily_data 表结构
│   ├── package.json                    # wrangler ^4.0.0
│   └── src/index.ts                    # Worker 代码（含 backtest_params 表 CRUD）
├── web/
│   ├── data/                           # 前端静态数据（由 build_web_data.py 生成）
│   │   ├── index.json                  # 品种列表 + 合约乘数
│   │   ├── expiries.json               # 各品种期权到期日历 + CME/ICE 参考到期日（app 日历页用）
│   │   ├── holidays.json               # 中美市场休市日历（app 日历页用）
│   │   ├── screen.json                 # 各品种全部历史日线轻量字段（含净对冲 hdg、Call/Put 墙，app 看板筛选用）
│   │   └── {symbol}.json               # 按品种拆分的全量数据
│   ├── index.html                      # 回测页面
│   ├── train.html                      # 模拟训练
│   └── notes.html                      # 交易笔记页（目录/搜索自动生成，追加 section 即可）
├── strategy_rules.md                   # 策略规则文档（可能滞后）
├── strategy_playbook.md                # 期权微观结构 × 日K 执行手册（研究笔记汇总）
└── .gitignore
```

## 核心 API（Worker）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/data?symbol=TA` | 品种全部数据 |
| POST | `/api/update` | 上传数据（需 Authorization Bearer / X-GitHub-Token） |
| GET | `/api/symbols` | DB 已有品种列表 |
| DELETE | `/api/data?symbol=TA` | 删除品种数据（需鉴权） |
| GET | `/api/stats` | 各品种统计 |
| POST | `/api/params` | 保存参数配置（含 vol_filter_low/vol_filter_high、mp_band/be_band/band） |
| GET | `/api/params?symbol=TA` | 读取参数配置 |

Worker 域名: `maxpain-api.136320309workersdev.workers.dev`
自定义域名: `api.starrysay.com`（DNS 解析到 Cloudflare，Worker 路由绑定）

## 数据流（主要路径）

```
交易所官网 TXT/XLSX → 转换脚本 → data/{czce,dce,shfe}/*.json（按年拆分）
                                        ↓
                               build_web_data.py（跨年合并去重，全量写入）
                                        ↓
                               web/data/{symbol}.json（按品种）
```

前端（`index.html` / `train.html`）直接从 `web/data/` 目录加载静态 JSON 文件，不走 Worker API。支持 GitHub Pages 或任何静态托管。

### 构建前端静态数据

```bash
python scripts/build_web_data.py
```

流程：
1. 读取 `data/` 下所有 `*.json`（不限目录层级、不限年份）
2. 按品种+日期去重合并，排序后写入 `web/data/{symbol}.json`
3. 同时生成 `web/data/index.json`（品种列表 + 合约乘数 + 名称映射）、
   `web/data/expiries.json`（各品种期权到期日历，app 日历页使用）、
   `web/data/screen.json`（各品种全部历史日线的筛选字段，app 看板筛选用；
   每行除轻量字段外还预计算净对冲 `hdg`（ΣΔ×OI，从 oc_chain 汇总，带符号）
   与 Call/Put 墙 `cw`/`pw`（±20% 带内 Γ×OI 最集中的行权价，按月链 ocm 口径
   同 `derivatives.py`，旧数据回退聚合链+近月 dte）。存全历史是为了「全部」
   分位窗口；筛选时后端按条件窗口截尾部、对原始字段现算滚动分位；
   不要改回让后端解析完整品种文件，单文件含 oc_chain，逐个解析会卡死）
4. 每个记录包含：`d, o, c, h, l, settle, mp, co, po, bec, bep, vr, ivs, gex, oc_chain, ocm, expiry, dte, oi_total, oi_pcr, oi_max_strike, vol_call, vol_put, vol_total, fut_vol, fut_oi, fut_turnover, atm_iv`
   （`settle` 是主力期货合约当日结算价，供前端按交易所口径算涨跌幅；旧数据没有该字段）

> 前端所有计算（MP 趋势、止损、信号判定等）均在浏览器端完成，数据文件只提供原始指标。

### 看板筛选（原子条件 + 分位目标）

- 条件模型：`窗口(1/2/3/5/10/20) + 左指标 + 行为 + 目标 + 聚合(any/last/all)`，
  多个条件按「同时满足(and) / 任一满足(or)」组合，范围限定在看板已选品种内。
- 白名单统一在 `app/backend/app/services/screener.py`：指标（价格区间/收盘/MP/BEC/BEP/
  Gamma峰值/Call墙/Put墙/GEX/OI PCR/IV偏斜/量比/ATM IV/净对冲）、行为（突破/站上/
  跌破/上穿/下穿）、聚合方式。前端选项由 `GET /screen/meta` 驱动，加指标或行为只改注册表。
- 目标三选一：对比指标（另一个单值指标）、固定值、分位阈值（`type=percentile`）。
  分位目标是通用机制：任意单值指标都能用，筛选时对原始字段按近 20/60/120/300 日
  或全部历史（`window=0`，从上市首日到当日；含当日、缺失跳过、样本不足 20 个
  该日不判断）现算滚动分位 0~1，再套 above/below/cross_up/cross_down；
  上穿 = 前一日分位 ≤ 阈值且当日 > 阈值（刚突破）。「全部」会读 screen.json
  全历史行（筛选前按条件窗口截尾的逻辑仍保留），67 个品种实测约 0.2s/次。
- 净对冲 `hdg` = ΣΔ×OI（手，带符号，与附图 hdg 同口径）。方向语义：上穿 0.95
  = 多头对冲需求极端，下穿 0.05 = 空头极端；筛「任一方向极值」用两条条件 OR。
- 数据侧：`screen.json` 存每品种全部历史轻量行（含逐日 `hdg` 与预计算的
  `cw`/`pw`），筛选时现算分位、不预生成分位列；只有「全部」条件会加载全历史，
  其余条件只取尾部。不要改成运行时解析完整品种文件。

### 到期日历与休市日（app 日历页）

- `expiries.json`：国内六所的到期记录（每个品种按到期日去重），另由
  `scripts/intl_expiries.py` 按交易所规则推算 CME/ICE 参考到期日，交易所字段为
  `cme` / `ice`、`last_date` 为空。覆盖 GC/SI/HG/CL/ZC/ZS/ZM/ZL/SB/CT，
  前端用「外」前缀区分（SI 与国内工业硅重名）。国际日期按纽交所休市日近似
  计算交易日，CME/ICE 个别品种在部分假日的交易安排不同，只作参考。
- `holidays.json`：`scripts/market_holidays.py` 生成。`market=CN` 取
  `expiry_rules.CN_HOLIDAYS` 的休市区间（只保留工作日），节日名称在
  `CN_HOLIDAY_LABELS` 按区间顺序配对；`market=US` 按纽交所全天休市规则推算
  （元旦周六不补休、六月节从 2022 年起、含国葬临时休市）。
- app 后端接口：`GET /api/expiries`、`GET /api/holidays`，均读 `web/data/`
  下对应文件，文件缺失时返回空列表。新增年份时 CN 休市表在 `expiry_rules.py` 补，
  名称在 `market_holidays.py` 同步补。

### 期权链口径（oc_chain / ocm）

- `oc_chain`：全月份按行权价汇总的轻量链，含 OI/IV/成交量/收盘价/Δ加权对冲当量，
  供 MP/BEC/BEP、OI 类指标（Pin、OI 重心、25Δ）和 Δ 类指标使用。
- `ocm`：按月拆分的轻量链 `[{"dte": 12, "f": 5141.0, "k": [[strike, co, po, civ, piv], ...]}, ...]`，
  只保留 OI 占比 ≥1% 的月份（最近月始终保留：临近到期 OI 很小但 Gamma ∝ 1/√T
  、且到期前常被钉在某个行权价附近，贡献不可忽略），按 dte 升序；
  `dte` 是距到期自然日（与记录 `dte` 一致，到期当天为 0；日历缺失时回退 T×365）；
  `f` 是该月标的期货收盘价（contango/backwardation 下各月不同，Gamma/Vanna/Charm
  的 S 用它而不是主力价；转换时读不到则省略，读取方回退记录的 `oc` 主力价）；
  由 `scripts/month_chain.py` 生成。
- T 敏感指标（Call/Put Wall、Gamma 峰值、Magnet、ZeroGamma、Vanna、Charm）
  在 app 后端和旧页都逐月用各自的 `dte` 与 `f` 计算再汇总，避免远月被当成近月、
  也避免用主力价近似远月标的价。ZeroGamma 扫描时把假设价格相对主力的变动同幅
  加到各月 `f` 上。旧数据没有 `ocm`/`f` 时回退聚合链 + 近月 `dte` + 主力标的价。
  Δ 类指标不需要这种处理：Δ 在转换时已按各合约自己的到期与标的期货价算好，
  聚合只是 ΣΔ×OI。
- 持仓归属假设：Γ/Δ 类指标统一按「期权卖方群体」口径——把全部 OI 视为卖出期权
  一方（做市商与非做市商卖权者）的空头持仓，Call 正 / Put 负是对冲方向代理，
  不区分具体持有人。ZeroGamma、Call/Put Wall、Gamma 峰值、Magnet、净对冲/
  DEX、Vanna/Charm、再平衡流量、Gamma 场景、Vega 都用这个口径。
- GEX 特例：期权卖方净空 Gamma，`gex` = −ΣΓ×OI×乘数×S²×0.01，恒为负——卖方只有
  加速、不钉住（钉住需要买方净多 Gamma，模型里不存在）。强度看绝对值/分位，方向交给
  hdg/DEX 与价格结构。旧页/新 app 附图都画 |GEX| 红绿拼接柱：柱以 50% 中线（零轴）
  上下居中，总高=|GEX|；红=卖出看跌分量从下往上、绿=卖出看涨分量从上往下，拼接点在
  中线上方=卖P占比过半，下方=卖C占比过半。占比按显示带内 Γ×OI 拆分，有按月链 `ocm`
  时逐月用各自 dte 与标的期货价 `f` 汇总（旧数据回退近月 dte 的聚合链；无 IV 时退化为 OI 占比；
  app 后端字段 `gex_c`/`gex_p`，均 ≤0、相加等于 `gex`）。绿多=Gamma 集中在卖C侧
  （涨时被迫追买、跌时平多解除），红多=在卖P侧（跌时被迫追卖、涨时平空解除）。
  柱高随近月到期临近自然抬升（近月 Γ∝1/√T、OI 占比也最高），到期月份离链时台阶
  回落——这是期限结构，不是数据缺失。筛选中 `gex` 分位越低 = |GEX| 越大 = 加速力越强。
- 附图被动执行类指标（`app/backend/app/services/subchart.py`）：
  `gflow` 是 ΣΓ×OI×S×当日 ATR 波幅的预计再平衡手数；`gexp` 是 dte≤7 月份
  Γ×OI 占全部月份的比例；`vanna` 是 IV 降 1 点的手数；`charm` 是时间流逝 1 天的手数。
  `exv` 是转换脚本写入的当日合计行权量（手）：CZCE/DCE/GFEX 原始文件有该字段，
  SHFE/CFFEX 没有，读不到时按 0。`gflow/gexp` 依赖 `ocm`，旧数据没有 `ocm` 时为 0。
  `liqp` 是强平/被动减仓的代理：期货持仓量日减幅(%)×当日涨跌幅(%)
  （只统计减仓日、按涨跌方向带符号），不假设保证金率——保证金数据行情里没有。
  期现背离组（附图「期现背离」）：`ret` 是期货收盘日涨跌幅(%)，`iv_chg` 是
  ATM IV 日变化(vol 点)，各自 60 日滚动 z-score（`z_ret`/`z_iv`，样本不足或
  缺失为 0、截断 ±4）后共用一条对称刻度；`ret_pct`/`iv_pct` 是两者在近 60 个
  有效值中的分位（0~1），悬停面板显示；`atm_iv` 是 IV 绝对水平（小数），前端
  用单独刻度叠画作背景参考；读法见 `strategy_playbook.md` 1.4。
- 旧数据没有 `ocm` 时自动回退「全月份 + 近月 dte」口径，重跑转换脚本后生效；
  转换脚本改动后仍需 `python scripts/build_web_data.py` 才会写到 `web/data/`。

### 期权到期日规则

统一维护在 `scripts/expiry_rules.py`，三个转换脚本只调用 `last_trading_day()`，
不要在别处硬编码交易日计数。规则按「交易所 + 品种 + 合约交割月」区分，历史重建
使用当时生效的口径。

| 交易所 | 交割月范围 | 最后交易日 |
|--------|-----------|-----------|
| DCE | <= 2412 | 交割月前一月第 5 个交易日 |
| DCE | >= 2501 | 交割月前一月第 12 个交易日（大商所〔2023〕65 号，C/M 无特殊） |
| CZCE | <= 1904 | 交割月前两月倒数第 5 个交易日 |
| CZCE | 1905 ~ 2312 | 交割月前一月第 3 个交易日（白糖 1909 起） |
| CZCE | >= 2401 | 交割月前一月第 15 个日历日（含）之前的倒数第 3 个交易日 |
| CZCE | >= 2711 | 常规改为前一月第 13 个交易日（2026-11-06 公告） |
| CZCE AP/CJ/PX | >= 2501 | 交割月前两月倒数第 3 个交易日（系列期权；2711 起改为前两月第 13 个交易日） |
| SHFE | 常规 | 交割月前一月倒数第 5 个交易日 |
| SHFE | FU | 交割月前一月倒数第 10 个交易日（2025-09-10 上市） |
| SHFE | SC | 交割月前一月倒数第 13 个交易日 |
| GFEX | 常规 | 标的期货交割月前一月第 5 个交易日（规则在 `convert_gfex.py`，不在 expiry_rules.py） |

GFEX 到期月交易日历未覆盖时（跨年合约、原始文件只到当月）按该月第 5 个工作日近似，
不要用固定 15 号；等该月交易日数据到齐后重跑转换脚本即自动修正。

交易日历不再依赖 AKShare：`expiry_rules.py` 里的 `CN_HOLIDAYS` 休市表（2014–2027）
配合 `trading_calendar()` 生成「周一至周五扣除休市日」。周末调休补班交易所也不开市，
所以周末一律不是交易日。2014–2026 的区间已与新浪交易日历逐日核对一致，且包含
2024-02-09 除夕休市、2020 春节延至 02-02 这类特殊口径；2027 来自国办发明电〔2026〕10号。
每年 11 月国务院公布次年放假安排后，在 `CN_HOLIDAYS` 补下一年即可（不补则该年
只按周一至周五近似，会把节假日当交易日）。CZCE/DCE/SHFE 转换脚本的 `_build_calendar()`
都从这里取日历，再用期货实际成交日补充。

历史数据里 `expiry/dte/gex` 的 T 都取决于该规则；改动后需重跑对应年份的转换脚本，
再执行 `python scripts/build_web_data.py`。CZCE 三位合约码（如 TA602）只有 1 位年份，
转换脚本用交易日所在年份推断年代，不要改回固定 `+2020`。

### 带宽参数（前端可调）

前端从 `oc_chain` 重算指标，带宽按品种保存在 `backtest_params`：

| 参数 | 默认 | 作用 |
|------|------|------|
| `mp_band` | 20 | MP(痛点)计算的行权价过滤带（现价±%），参与信号 |
| `be_band` | 20 | BEC/BEP(盈亏平衡)计算的行权价过滤带（现价±%），参与信号 |
| `band` | 20 | 不参与信号的显示指标共用带：Gamma峰值/Wall/ZeroGamma/Vanna/Charm/Magnet/Pin/OI重心/25Δ |

- 重算时机：`runBacktest` / 运行蒙特卡洛 / 优化参数 前调用 `applyBandParams()`，带宽不变时用数组上的 `_bandKey` 跳过。
- BEC/BEP 精确重算依赖转换脚本写入 `oc_chain` 的 `cwc/pwc`（OI加权期权收盘价）；旧数据缺该字段时回退到已存的 `bec/bep`。
- Gamma峰值旧前端与 app 后端同口径：按 `ocm` 逐月 dte 汇总，旧数据无 `ocm` 时回退聚合链+近月 `dte`。旧页 Call/Put Wall 仍按聚合链近月 `dte` 口径。

### 次要路径（AKShare 拉取 CZCE）

如遇到 `fetch_data.py`，它仍通过 AKShare 拉取 CZCE 数据，直接计算后上传 D1 或导出 JSON，但 AKShare 不稳定，不推荐作为日常使用。

## 数据获取流程

收盘后每日更新（各所原始文件下载到 `file/` 后）一条命令：
```bash
python scripts/run_all_parallel.py 20261130   # 也支持整月 202611
```
它先补下上期所每日 .dat、大商所每日接口 CSV（会短暂弹出 Chrome 过瑞数挑战，已是最新则不弹），
再并行转换六所（各转换脚本均支持年/月/日粒度，单日只算当天），
最后执行 `build_web_data.py`。下面分所步骤中的「构建前端数据」在整条流水线里只需跑一次。

### CZCE（郑商所）

1. 年度 zip 被瑞数 JS 挑战拦截（普通请求 412），改用免挑战的每日行情 txt 增量补写：
```bash
python scripts/download_czce_cffex_gfex.py --year 2026
```
   按 `expiry_rules` 交易日历只补本地文件最后一个日期之后的交易日，每天传 `--year` 不会重复下载；
   txt 存到 `file/czce/ALLFUTURES{year}/`、`ALLOPTIONS{year}/`，行尾 `|` 会补空格避免转换时丢最后一列。
   同一脚本还会下载 CFFEX/GFEX 年度 zip；GFEX 的 CDN 个别节点会缓存旧文件，脚本用 DoH 查全部
   节点并按 `Last-Modified` 从新到旧逐个尝试，下载先写 `.part` 校验 zip 再替换。
2. 运行转换：
```bash
python scripts/convert_czce.py --date 2026            # 全年
python scripts/convert_czce.py --date 202606          # 某月
python scripts/convert_czce.py --date 20260629        # 某天
```
3. 构建前端数据：
```bash
python scripts/build_web_data.py
```

### DCE（大商所）

改用官网每日行情接口，不再手动下载 zip/xlsx：
```bash
python scripts/download_dce.py --date 20261224        # 补到某天（缺哪几天补哪几天）
python scripts/download_dce.py --date 202612          # 某月
python scripts/download_dce.py --date 2026            # 全年
python scripts/download_dce.py --seed                 # 现有全部年份 xlsx/pkl 转 CSV
```
- 官网接口有瑞数 JS 挑战，普通请求一律 412，必须启动**有界面** Chrome（无头/Playwright
  都过不了挑战），通过 CDP 连上后在页面内用 XHR 调 `dayQuotes`（fetch 会 412）。
  脚本每次用临时 profile，约 13 秒过挑战；本地已是最新时不会启动 Chrome。
- 数据存 `file/dce/allVarietyFtr{year}/{prefix}_ftr.csv`、`allVarietyOpt{year}/{prefix}_opt.csv`，
  列名和官网 xlsx 完全一致。接口是单边口径、xlsx 是双边口径：成交量/持仓量/持仓量变化 ×2，
  成交额 ×20000（万元→元），行权量 `matchQtySum` 与 xlsx 一致不翻倍；
  跳过 `contractId` 为空的小计行和 `l2701F` 这类月均价合约，只保留 `DCE_SYMBOLS` 里的品种。
- 历史 2020–2026 已用 `--seed` 转成 CSV；`convert_dce_xlsx.py` 优先读 CSV，没有 CSV 时回退
  xlsx + 同目录 `.pkl` 缓存（读 xlsx 很慢，日常不要走回退路径）。
运行转换：
```bash
python scripts/convert_dce_xlsx.py --date 2026        # 全年
python scripts/convert_dce_xlsx.py --date 20260629 --symbol M  # 单品种
```
构建前端数据：
```bash
python scripts/build_web_data.py
```

### SHFE（上期所）

1. 去官网下载 XLSX 到 `file/shfe/`（期货 `fut2026/`，期权 `opt2026/`）；
   官网打包数据有约一个月延迟，最近的数据用每日接口补：
```bash
python scripts/download_shfe_daily.py --date 20261130   # 某天
python scripts/download_shfe_daily.py --date 202611     # 整月工作日
```
   接口为 `https://www.shfe.com.cn/data/tradedata/{future,option}/dailydata/kx{YYYYMMDD}.dat`，
   非交易日返回 404 自动跳过；URL 末尾的 `params=时间戳` 只是网页防缓存参数，可省略。
   文件存到 `file/shfe/fut{year}/kx*_fut.json`、`opt{year}/kx*_opt.json`，
   转换脚本与月度 XLSX 合并后按「合约+日期」去重（每日 JSON 优先）。
2. 运行转换：
```bash
python scripts/convert_shfe.py --date 2026            # 全年
python scripts/convert_shfe.py --date 20260629        # 某天
```
3. 构建前端数据：
```bash
python scripts/build_web_data.py
```

> SHFE 的 XLSX 缺少 Delta/隐含波动率字段，由 Black-76 反推。每日 `.dat` 自带官方
> DELTA 和行权量（xlsx 没有），转换时有效值优先用官方 DELTA。IV 仍由结算价反推：
> 反推输入统一用**结算价**（期权结算价 + 标的期货结算价，缺失时回退收盘价），与
> 交易所官方 Greeks 口径一致：用 CZCE/DCE 数据验证，结算价反推可复现官方 Delta
> 到 1% 量级（加权误差），收盘价反推则差 4~7%。所以 SHFE 的 IVS/GEX/25Δ/净对冲按
> 结算价口径计算，但仍不如交易所直接给出的 Greeks 稳（IV 是模型反推的）。
> 到期前 7 天 T 被压到下限 7/365，不满足反推条件（要求 T > 7/365），IV 原本整段失效、
> 近月提前一周从 GEX/期权链消失；转换脚本现在沿用每个合约最后一个有效 IV 填补这 7 天。
> GFEX/CFFEX 同为反推 IV，同口径处理。
>
> 主力 K 线只从当日「成交量>0 且开/高/低/收都>0」的合约里选成交量最大者：新挂牌合约
> 只有收盘/结算价、成交量 0（如 RU2703），不能当主力，否则会生成开盘价为 0 的 K 线；
> 选不到就跳过该日。2020-06-17 之前的每日 `.dat` 是旧字段（`PRODUCTID` 如 `ru_f`，
> 没有 `PRODUCTGROUPID`），转换脚本会回退解析，只认 `_f` 后缀，`sc_tas`/EFP/总计行跳过。

## 部署

### Worker

Cloudflare Dashboard 已关联 GitHub 仓库，Worker 自动部署。配置在 Dashboard 中设置：
- **Root directory**: `worker`
- **Build command**: `npm install`（或空，视情况）
- **Deploy command**: `npx wrangler deploy`

推送到 main 分支后 Cloudflare 自动部署，无需本地手动执行 `wrangler deploy`，也**不要**使用 GitHub Actions 部署（Workers CI/CD 互斥）。

`wrangler.toml` 在 `worker/` 目录下，包含 D1 绑定和 API_KEY 环境变量。

### 前端的 API_BASE

`web/index.html` 的 `API_BASE` 指向 `https://api.starrysay.com/data/`（Workers 路由绑定）。静态部署时直接改为相对路径即可。

## GitHub Actions 工作流

`daily-update.yml` 支持两种模式：
- **data_source: local**（推荐）：上传 `data/` 目录下所有 JSON 到 D1
  ```bash
  python scripts/upload_to_d1.py --data-dir data --symbol TA --year 202606
  ```
- **data_source: akshare**（不稳定）：通过 AKShare 拉取 CZCE 数据后上传

### GitHub Secrets

| Secret | 值 |
|--------|---|
| `WORKER_URL` | `https://api.starrysay.com` |
| `D1_API_KEY` | 与 wrangler.toml 中 `API_KEY` 一致 |

## D1 数据库

表: `daily_data`，PRIMARY KEY (symbol, date)
字段: symbol, date, open, close, high, low, mp, co, po, bec, bep, vr, ivs, gex, oc_chain, expiry, dte, oi_total, oi_pcr, oi_max_strike, vol_call, vol_put, vol_total, fut_vol, fut_oi, fut_turnover, atm_iv

表: `backtest_params`，PRIMARY KEY (symbol)
字段: symbol, lookback, min_pct, max_pos, margin, be_th, entry_atr_mult, atr_period, atr_mult, lock_pct, vol_filter_low, vol_filter_high, capital, cap_limit, skip_count, mp_band, be_band, band

> 已有远程库新增 `mp_band/be_band/band` 时需各执行一次：
> `ALTER TABLE backtest_params ADD COLUMN mp_band REAL DEFAULT 20;`（`be_band`、`band` 同理）

远程操作：
```bash
cd worker
npx wrangler d1 execute maxpain-db --remote --command "SELECT ..."
```

## 前端

两个 HTML 页面（`web/index.html`、`web/train.html`），内联 JS，无构建工具。

指标说明：旧页为右下角 ? 悬浮球（`HELP_GROUPS` 内联在 `web/index.html`）；新 app 为
`app/frontend/src/components/IndicatorHelp.vue`（Naive UI NFloatButton + NDrawer），
挂在 `MainLayout.vue` 全站可用。新增或改色指标时同步补文案。

期权上市前：没有期权数据的记录 `expiry` 为空，`mp` 可能留有历史占位值；旧页、训练页
和新 app 回测图都按 `expiry == null` 跳过 MP 的绘制和价格轴范围（如纸浆 2025-09-10 前）。

### 参数优化与同步（旧页 → 新 app）

参数优化仍用旧页，保存到 Worker D1 `backtest_params`（snake_case，百分比存 0~100，
`cap_limit` 单位万元）；新 app 参数存本地 SQLite `strategy_params`（strategy=`maxpain_v5`，
camelCase，百分比存小数）。旧页调完参后运行：

```bash
cd app/backend
.venv/bin/python -m scripts.sync_legacy_params --overwrite
```

不带 `--overwrite` 只补本地缺失品种；旧库没有参数的品种跳过（用新默认值）。
Worker 走 Cloudflare，urllib 请求必须带浏览器 UA，否则 403。

### 回测策略核心逻辑

- **方向判断**：21 日 MP 的 EMA 方向（非线性回归），带 threshold 缓冲
- **入场条件**：price 与 MP 同侧（做多：prevClose > prevMp；做空：prevClose < prevMp）
- **出场条件**：方向反转 / ATR 追踪止损 + 保本锁
- **停损计算**：
  - 入场第二天：重新算 ATR 追踪止损（prevClose ± ATR × ATR_MULT）
  - 第三天起：直接用前一天 stopCurve 算好的值
- **仓位**：权益 < 50万 → 满仓，>= 50万 → 权益 × 仓位%
- **交易成本**：固定 10 元/手 × 2（双边）
