"""BetterQQChat 官方插件间服务协议（AstrBot 4.30.4+）。"""

from __future__ import annotations

from typing import Protocol

try:
    from .service_compat import service_contract
except ImportError:  # pragma: no cover
    from service_compat import service_contract  # type: ignore[no-redef]


@service_contract("qq-chat")
class QQChatService(Protocol):
    """供其他插件查询当前 QQ 互动状态（反戳开关、最近被戳时间等）。"""

    async def is_poke_back_enabled(self) -> bool:
        """返回被戳反戳开关当前是否启用。"""
        ...

    async def last_poked_at(self, group_id: str = "") -> float:
        """返回指定群（或私聊）最近一次被戳的 Unix 时间戳。"""
        ...
