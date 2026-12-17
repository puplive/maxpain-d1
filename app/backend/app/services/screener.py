"""看板筛选：原子条件 + 组合器。

一个条件 = 窗口 + 左指标 + 行为 + 目标（指标/固定值/分位阈值）+ 聚合方式，
例如「近3日 + 价格区间 + 突破过 + Gamma峰值 + 任一日」，
或「近3日 + 净对冲 + 上穿 + 0.95（近60日分位）+ 任一日」。
多个条件默认 AND 叠加，也可以切换为 OR。
指标和行为都用白名单维护，后续加行为只改这里的注册表。
"""

from .data_source import load_screen_tail, load_symbols

# 左指标白名单：range 用当日最高/最低价，value 取单个数值字段
INDICATORS = [
    {"id": "price", "label": "价格区间", "kind": "range"},
    {"id": "close", "label": "收盘价", "kind": "value", "field": "c"},
    {"id": "mp", "label": "MP", "kind": "value", "field": "mp"},
    {"id": "bec", "label": "BEC", "kind": "value", "field": "bec"},
    {"id": "bep", "label": "BEP", "kind": "value", "field": "bep"},
    {"id": "gpk", "label": "Gamma峰值", "kind": "value", "field": "gpk"},
    # Call/Put 墙：±20% 带内 Γ×OI 最集中的行权价，build_web_data 预计算写进 screen.json
    {"id": "cw", "label": "Call墙", "kind": "value", "field": "cw"},
    {"id": "pw", "label": "Put墙", "kind": "value", "field": "pw"},
    # 卖方净空 Gamma 恒为负，分位越低=|GEX|越大=对冲加速力越强
    {"id": "gex", "label": "GEX(卖方净空)", "kind": "value", "field": "gex"},
    {"id": "oi_pcr", "label": "OI PCR", "kind": "value", "field": "oi_pcr"},
    {"id": "ivs", "label": "IV偏斜", "kind": "value", "field": "ivs"},
    {"id": "vr", "label": "量比", "kind": "value", "field": "vr"},
    {"id": "atm_iv", "label": "ATM IV", "kind": "value", "field": "atm_iv"},
    # 净对冲 ΣΔ×OI（手，带符号，口径同附图 hdg）；配合分位目标筛极值
    {"id": "hdg", "label": "净对冲", "kind": "value", "field": "hdg"},
]
_INDICATOR_MAP = {item["id"]: item for item in INDICATORS}

# 行为白名单：kinds 表示适用的左指标类型（range 价格区间 / value 单值）
BEHAVIORS = [
    {"id": "break", "label": "突破过（区间覆盖）", "kinds": ["range"]},
    {"id": "range_above", "label": "站上（区间在目标上方）", "kinds": ["range"]},
    {"id": "range_below", "label": "跌破（区间在目标下方）", "kinds": ["range"]},
    {"id": "above", "label": "站上", "kinds": ["value"]},
    {"id": "below", "label": "跌破", "kinds": ["value"]},
    {"id": "cross_up", "label": "上穿", "kinds": ["value"]},
    {"id": "cross_down", "label": "下穿", "kinds": ["value"]},
]
_BEHAVIOR_MAP = {item["id"]: item for item in BEHAVIORS}

AGGREGATES = [
    {"id": "any", "label": "任一日"},
    {"id": "last", "label": "最近一日"},
    {"id": "all", "label": "每日"},
]

WINDOWS = [1, 2, 3, 5, 10, 20]

# 分位目标：左侧单值指标在近 N 根日线（含当日）中的分位（0~1），
# 任意单值指标都能用；0 表示全部历史（品种上市以来至当日）；样本不足 20 个时该日不参与判断
PCT_ALL = 0
PCT_WINDOWS = [20, 60, 120, 300, PCT_ALL]
PCT_MIN_SAMPLES = 20

_BEHAVIOR_VERB = {
    "break": "区间覆盖",
    "range_above": "站上",
    "range_below": "跌破",
    "above": "站上",
    "below": "跌破",
    "cross_up": "上穿",
    "cross_down": "下穿",
}


def screen_meta() -> dict:
    """返回前端条件构建器需要的选项。"""
    return {
        "windows": WINDOWS,
        "pctl_windows": PCT_WINDOWS,
        "aggregates": AGGREGATES,
        "indicators": [
            {key: item[key] for key in ("id", "label", "kind")}
            for item in INDICATORS
        ],
        "behaviors": [
            {"id": item["id"], "label": item["label"], "kinds": item["kinds"]}
            for item in BEHAVIORS
        ],
    }


def validate_conditions(conditions: list[dict]) -> None:
    """校验条件白名单；不合法时抛 ValueError（接口转成 400）。"""
    for cond in conditions:
        left = _INDICATOR_MAP.get(cond["left"])
        if left is None:
            raise ValueError(f"unknown indicator: {cond['left']}")

        behavior = _BEHAVIOR_MAP.get(cond["behavior"])
        if behavior is None:
            raise ValueError(f"unknown behavior: {cond['behavior']}")
        if left["kind"] not in behavior["kinds"]:
            raise ValueError(
                f"behavior {behavior['id']} does not apply to {left['id']}"
            )

        target = cond["target"]
        if target["type"] == "indicator":
            target_ind = _INDICATOR_MAP.get(str(target["value"]))
            if target_ind is None or target_ind["kind"] != "value":
                raise ValueError(f"invalid target indicator: {target['value']}")
        elif target["type"] == "percentile":
            if left["kind"] != "value":
                raise ValueError("percentile target requires a value indicator")
            if target.get("window") not in PCT_WINDOWS:
                raise ValueError(f"invalid percentile window: {target.get('window')}")
            value = target["value"]
            if not isinstance(value, (int, float)) or not 0 <= float(value) <= 1:
                raise ValueError("percentile threshold must be between 0 and 1")
        elif not isinstance(target["value"], (int, float)):
            raise ValueError("fixed target must be a number")


def _target_of(cond: dict, row: dict):
    """取条件在某一交易日的目标值；指标缺失时返回 None。"""
    target = cond["target"]
    if target["type"] == "value":
        return float(target["value"])
    field = _INDICATOR_MAP[target["value"]]["field"]
    value = row.get(field)
    return float(value) if value is not None else None


def _target_label(cond: dict) -> str:
    target = cond["target"]
    if target["type"] == "value":
        return ""
    return _INDICATOR_MAP[target["value"]]["label"]


def _fmt(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def _range_match(cond: dict, rows: list[dict], index: int) -> bool:
    """价格区间在窗口内的第 index 天是否满足条件。"""
    row = rows[index]
    target = _target_of(cond, row)
    if target is None:
        return False

    low, high = row.get("l"), row.get("h")
    if low is None or high is None:
        return False
    behavior = cond["behavior"]
    if behavior == "break":
        return float(low) <= target <= float(high)
    if behavior == "range_above":
        return float(low) > target
    return float(high) < target


def _percentile_series(
    rows: list[dict], field: str, window: int, start_index: int = 0
) -> list[float | None]:
    """单值指标在近 window 根日线（含当日）中的分位 0~1；缺失值跳过。

    window <= 0 表示全部历史（从第一根到当日）；只算 start_index 之后的行，
    调用方传条件窗口起点，避免在全历史行上逐日重算。
    """
    ranks: list[float | None] = [None] * len(rows)
    for index in range(start_index, len(rows)):
        value = rows[index].get(field)
        if value is None:
            continue
        start = 0 if window <= 0 else max(0, index - window + 1)
        samples = [
            float(item[field])
            for item in rows[start:index + 1]
            if item.get(field) is not None
        ]
        if len(samples) >= PCT_MIN_SAMPLES:
            ranks[index] = sum(1 for item in samples if item <= float(value)) / len(samples)
    return ranks


def _value_series(
    cond: dict, rows: list[dict]
) -> tuple[list[float | None], list[float | None]]:
    """左侧指标序列与目标序列；分位目标时左值换成滚动分位、目标是固定阈值。"""
    left = _INDICATOR_MAP[cond["left"]]
    field = left["field"]
    target = cond["target"]
    if target["type"] == "percentile":
        # 上穿/下穿要读前一日，多算一根
        start_index = max(0, len(rows) - int(cond["window"]) - 1)
        ranks = _percentile_series(
            rows, field, int(target["window"]), start_index
        )
        return ranks, [float(target["value"])] * len(rows)
    values = [
        float(row[field]) if row.get(field) is not None else None for row in rows
    ]
    return values, [_target_of(cond, row) for row in rows]


def _value_match(
    cond: dict,
    left_values: list[float | None],
    target_values: list[float | None],
    index: int,
) -> bool:
    """单值指标在窗口内的第 index 天是否满足条件。"""
    value = left_values[index]
    target = target_values[index]
    if value is None or target is None:
        return False

    behavior = cond["behavior"]
    if behavior == "above":
        return value > target
    if behavior == "below":
        return value < target

    # 上穿/下穿需要和前一交易日比较
    if index == 0:
        return False
    prev_value = left_values[index - 1]
    prev_target = target_values[index - 1]
    if prev_value is None or prev_target is None:
        return False
    if behavior == "cross_up":
        return prev_value <= prev_target and value > target
    return prev_value >= prev_target and value < target


def _describe(cond: dict, rows: list[dict], index: int) -> str:
    """命中说明，例如「11-06 区间覆盖 Gamma峰值 3200」。"""
    row = rows[index]
    target = cond["target"]
    if target["type"] == "percentile":
        window = int(target["window"])
        scope = "全部历史分位" if window <= 0 else f"近{window}日分位"
        target_text = f"{_fmt(float(target['value']))}（{scope}）"
    else:
        value = _target_of(cond, row) or 0.0
        target_label = _target_label(cond)
        target_text = (
            f"{target_label} {_fmt(value)}" if target_label else _fmt(value)
        )

    left = _INDICATOR_MAP[cond["left"]]
    verb = _BEHAVIOR_VERB[cond["behavior"]]
    if left["kind"] == "range":
        return f"{str(row['d'])[5:]} 价格{verb} {target_text}"
    return f"{str(row['d'])[5:]} {left['label']}{verb} {target_text}"


def _eval_condition(cond: dict, rows: list[dict]) -> str | None:
    """在最近 window 根日线上评估一个条件；命中返回说明。"""
    window = int(cond["window"])
    n = len(rows)
    if n == 0:
        return None
    start = max(0, n - window)
    indices = list(range(start, n))
    if not indices:
        return None

    aggregate = cond["aggregate"]
    if aggregate == "last":
        indices = [n - 1]
    elif aggregate == "any":
        # 从新到旧，说明里展示最近一次命中
        indices = list(reversed(indices))

    left = _INDICATOR_MAP[cond["left"]]
    if left["kind"] == "range":
        hits = [index for index in indices if _range_match(cond, rows, index)]
    else:
        left_values, target_values = _value_series(cond, rows)
        hits = [
            index
            for index in indices
            if _value_match(cond, left_values, target_values, index)
        ]
    if aggregate == "all":
        if len(hits) != len(indices):
            return None
        note = _describe(cond, rows, indices[-1])
        return f"{note}（连续{len(indices)}日）"
    if not hits:
        return None
    return _describe(cond, rows, hits[0])


def screen(
    conditions: list[dict],
    combine: str = "and",
    symbols: list[str] | None = None,
) -> list[dict]:
    """在 symbols 范围内筛选（为空表示全部品种）；conditions 已通过校验。"""
    def _need(cond: dict) -> int:
        """条件需要的尾部长度：条件窗口 + 1 根（前一日）或 + 分位窗口。"""
        target = cond["target"]
        if target["type"] == "percentile":
            window = int(target["window"])
            if window <= 0:
                return int(cond["window"]) + 1
            return int(cond["window"]) + window
        return int(cond["window"]) + 1

    def _uses_all_history(cond: dict) -> bool:
        target = cond["target"]
        return (
            target["type"] == "percentile"
            and int(target["window"]) <= 0
        )

    # 「全部分位」要看上市以来全部样本，其余条件只读尾部即可
    load_all = any(_uses_all_history(cond) for cond in conditions)
    tail = None if load_all else max(_need(cond) for cond in conditions)
    scope = set(symbols or [])

    matched = []
    for info in load_symbols():
        if scope and info["symbol"] not in scope:
            continue
        rows = load_screen_tail(info["symbol"], tail)
        if not rows:
            continue

        results = [_eval_condition(cond, rows) for cond in conditions]
        if combine == "and":
            if any(note is None for note in results):
                continue
        elif all(note is None for note in results):
            continue

        notes = [note for note in results if note]
        matched.append(
            {
                "symbol": info["symbol"],
                "name": info["name"],
                "date": rows[-1]["d"],
                "note": "；".join(notes),
            }
        )

    matched.sort(key=lambda item: item["symbol"])
    return matched
