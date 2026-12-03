"""真实生活档案、每日日程、实时状态与基于情绪的注意力系统。

归属粒度：
- 静态生活档案（学校、校区、地点/食堂与菜品、固定周课表）：归属 role_id；
- 动态每日日程、实时状态、拟真睡眠事件、今日足迹与注意力：归属 user_id。
"""

from .attention import ACTIVITY_META, compute_attention
from .presets import BUPT_CLASS_PERIODS, apply_bupt_preset
from .sleep import DEFAULT_SLEEP_PROFILE, normalize_sleep_profile

__all__ = [
    "ACTIVITY_META",
    "BUPT_CLASS_PERIODS",
    "DEFAULT_SLEEP_PROFILE",
    "apply_bupt_preset",
    "compute_attention",
    "normalize_sleep_profile",
]
