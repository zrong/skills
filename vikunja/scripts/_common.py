"""任务查询和升级验收共用的密钥解析与 ISO 周规则。"""

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

LOCAL_TZ = timezone(timedelta(hours=8))


def _resolve_api_key(config: dict, section: str) -> str:
    for old in ("token", "token_env", "api_token", "api_token_env"):
        if old in config:
            raise ValueError(f"[{section}] 的 {old} 请改名为 api_key / api_key_env")
    direct = config.get("api_key", "")
    env_name = config.get("api_key_env", "")
    if not isinstance(direct, str) or not isinstance(env_name, str):
        raise ValueError(f"[{section}] api_key / api_key_env 必须为字符串")
    return direct or (os.environ.get(env_name, "") if env_name else "")


def _week_range(week_str: str) -> tuple:
    """从 ISO 周字符串 (如 '2026-W14') 计算该周的周一和周日"""
    monday = datetime.strptime(week_str + "-1", "%G-W%V-%u").replace(tzinfo=LOCAL_TZ)
    sunday = monday + timedelta(days=6)
    sunday = sunday.replace(hour=23, minute=59, second=59)
    return monday, sunday


def _parse_vikunja_datetime(value: Any) -> Optional[datetime]:
    """解析 Vikunja 时间字段，空日期返回 None。"""
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("0001-01-01"):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(LOCAL_TZ)
    except ValueError:
        return None


def _task_effective_datetime(task: dict) -> Optional[datetime]:
    """任务日期优先使用 end_date，未设置时使用 done_at。"""
    return _parse_vikunja_datetime(task.get("end_date")) or _parse_vikunja_datetime(
        task.get("done_at")
    )


def _task_in_range(task: dict, start: datetime, end: datetime) -> bool:
    effective_dt = _task_effective_datetime(task)
    return effective_dt is not None and start <= effective_dt <= end
