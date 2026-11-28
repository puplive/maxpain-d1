"""中美市场休市日历。

数据来自 build_web_data.py 生成的 web/data/holidays.json：
CN 是国内交易所休市日（来自 expiry_rules.CN_HOLIDAYS），
US 是纽交所全天休市日（按规则推算，供外盘参考）。
"""

import json

from fastapi import APIRouter

from ..config import settings
from ..schemas import HolidayEvent

router = APIRouter(prefix="/holidays", tags=["holidays"])


@router.get("", response_model=list[HolidayEvent])
def list_holidays() -> list[dict]:
    """返回全部休市日；文件缺失时返回空列表。"""
    path = settings.web_data_dir / "holidays.json"
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("items", [])
