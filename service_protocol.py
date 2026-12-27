"""BetterQQChat 官方插件间服务协议（AstrBot 4.30.4+）。"""

from __future__ import annotations

from typing import Any, Protocol

try:
    from .service_compat import service_contract
except ImportError:  # pragma: no cover
    from service_compat import service_contract  # type: ignore[no-redef]


@service_contract("qq-chat")
class QQChatService(Protocol):
    """供其他插件查询当前 QQ 互动状态与发送输入状态。"""

    async def is_poke_back_enabled(self) -> bool:
        """返回被戳反戳开关当前是否启用。"""
        ...

    async def last_poked_at(self, group_id: str = "") -> float:
        """返回指定群（或私聊）最近一次被戳的 Unix 时间戳。"""
        ...

    async def send_typing_status(self, user_id: str, event_type: int = 1) -> bool:
        """发送私聊「对方正在输入…」状态（内置 5 秒节流，仅私聊生效）。"""
        ...


@service_contract("forward-reader")
class ForwardReaderService(Protocol):
    """合并转发内容解析与摘要服务（集成自 forward_reader，所有方法均为异步，纯本地查询不调模型）。"""

    async def summarize_event(self, event: object, max_chars: int | None = None) -> str:
        """摘要当前消息顶层携带的合并转发（供场景、门控、档案使用）。"""
        ...

    async def expand_event(
        self, event: object, max_chars: int | None = None, max_nodes: int | None = None
    ) -> str:
        """完整展开当前消息顶层携带的合并转发（含引用到的合并转发）。"""
        ...

    async def summarize_forward_id(self, forward_id: str, max_chars: int | None = None) -> str:
        """按 forward_id 获取简短摘要。"""
        ...

    async def expand_forward_id(
        self, forward_id: str, offset: int = 0, limit: int | None = None, max_chars: int | None = None
    ) -> str:
        """按 forward_id 分页展开合并转发节点（供工具翻页或长包查阅）。"""
        ...

    async def has_forward(self, event: object) -> bool:
        """判断事件是否直接带有合并转发（不发起网络请求）。"""
        ...


@service_contract("file-vault")
class FileVaultService(Protocol):
    """供其他插件检索已归档的文件仓库记录（合并自 file_vault 插件）。"""

    async def search(
        self,
        keyword: str = "",
        *,
        session: str = "",
        day: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """按条件检索文件仓库记录。"""
        ...

    async def stats(self) -> dict[str, Any]:
        """返回文件仓库占用空间、文件数与会话统计。"""
        ...


@service_contract("ocr-read")
class OcrReadService(Protocol):
    """供其他插件查询最近一次 OCR 结果与识别本地图片/文档（合并自 deepseek_ocr 插件）。"""

    async def last_ocr(self, umo: str) -> list[dict[str, Any]]:
        """返回指定会话最近一次识别到的文档/图片 OCR 摘要列表。"""
        ...

    async def recognize_file(
        self, file_path: str, *, purpose: str = ""
    ) -> dict[str, Any]:
        """对本地已有图片/文档执行一次 OCR 识别（仅在主动调用此方法时消耗外部 OCR API）。"""
        ...
