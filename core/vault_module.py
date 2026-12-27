"""文件仓库：把聊天里的附件长期归档到独立目录。

只做三件事：

1. 在「引用消息带文件 / 群里 @ 且带文件 / 私聊发文件」时，把附件另存到
   独立目录（默认 ``D:\\QQbot\\file_vault``），不受 AstrBot 临时目录清理影响；
2. 不动 AstrBot 原生的附件下载逻辑（原生仍会把文件放到 ``data\\temp``，
   依赖它的插件照常工作）；
3. 注册 ``vault_save`` / ``vault_search`` / ``vault_stats`` 三个工具，
   模型可以按需把临时文件、URL 或工作区文件收进仓库，并按关键词检索。
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent
from astrbot.api.message_components import File, Reply, Video
from astrbot.api.star import Context

from .vault_storage import VaultStore, safe_session

DEFAULT_ROOT = ""
DEFAULT_BASE = ""
CAPTURE_TIMEOUT = 120



def _local_path(component: Any) -> Path | None:
    if isinstance(component, File):
        # File.file 是同步下载属性；在异步上下文中读取会触发 AstrBot 4.30
        # 的“同步等待下载”警告并返回空字符串。File 的本地路径在 file_ 上。
        raw = str(getattr(component, "file_", "") or "").strip()
    else:
        raw = str(
            getattr(component, "file_", "")
            or getattr(component, "file", "")
            or ""
        ).strip()
    if not raw:
        return None
    if raw.startswith("file://"):
        parsed = urlparse(raw)
        raw = unquote(parsed.path)
        if raw.startswith("/") and len(raw) > 2 and raw[2] == ":":
            raw = raw[1:]
    try:
        path = Path(raw)
    except (OSError, ValueError):
        return None
    try:
        return path if path.is_file() else None
    except OSError:
        return None


class VaultEngine:
    def __init__(self, context: Context, config: Any = None) -> None:
        # plain engine, Star handled by main host
        self._config = config if isinstance(config, dict) else {}
        default_root = ""
        try:
            from astrbot.api.star import StarTools
            default_root = str(StarTools.get_data_dir("astrbot_plugin_better_qq_chat") / "file_vault")
        except Exception:
            default_root = str(Path.cwd() / "data" / "plugin_data" / "astrbot_plugin_better_qq_chat" / "file_vault")
        root = self._str_cfg("vault_root", default_root) or default_root
        self._store = VaultStore(
            Path(root),
            max_file_bytes=self._int_cfg("max_file_mb", 200, 0) * 1024 * 1024,
            max_store_bytes=self._int_cfg("max_store_gb", 2, 0) * 1073741824,
            retention_days=self._int_cfg("retention_days", 90, 0),
        )
        raw_base = self._str_cfg("relative_base", DEFAULT_BASE) or str(Path.cwd())
        self._base = Path(raw_base).expanduser().resolve()
        # 自动归档走后台任务：最多 2 个并发，不阻塞消息处理
        self._capture_sem = asyncio.Semaphore(2)
        self._background_tasks: set[asyncio.Task] = set()

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)

        def _done(t: asyncio.Task) -> None:
            self._background_tasks.discard(t)
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                logger.warning("[vault] 后台任务异常: %s", exc)

        task.add_done_callback(_done)

    async def initialize(self) -> None:
        self._store.ensure()
        stats = self._store.stats()
        logger.info(
            "[vault] 文件仓库已加载：%s（%d 个文件，%.1f MB；配额 %.1f GB，保留 %d 天）",
            stats["root"],
            stats["files"],
            stats["bytes"] / 1048576,
            self._store.max_store_bytes / 1073741824 if self._store.max_store_bytes else 0.0,
            self._store.retention_days,
        )
        # 保留期/配额清理放到后台，避免拖慢插件启动
        if self._store.retention_days > 0 or self._store.max_store_bytes > 0:
            self._spawn(self._run_cleanup())

    async def _run_cleanup(self) -> None:
        try:
            result = await self._store.cleanup()
            if result.get("removed"):
                logger.info(
                    "[vault] 启动清理：删除 %s 个过期/超限文件，释放 %.1f MB",
                    result.get("removed"),
                    result.get("bytes", 0) / 1048576,
                )
        except Exception:  # noqa: BLE001
            logger.debug("[vault] 启动清理失败", exc_info=True)

    async def terminate(self) -> None:
        task = getattr(self, "_cleanup_task", None)
        self._cleanup_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:
                pass

    def _cfg(self, key: str, default: Any) -> Any:
        if not isinstance(self._config, dict):
            return default
        # Smart namespace: keys already starting with vault_ are used directly; others prefixed vault_
        pk = key if str(key).startswith("vault_") else f"vault_{key}"
        if pk in self._config and self._config[pk] is not None:
            return self._config[pk]
        # legacy "enabled" -> unified "vault_enable"
        if key == "enabled" and "vault_enable" in self._config and self._config["vault_enable"] is not None:
            return self._config["vault_enable"]
        value = self._config.get(key, default)
        return default if value is None else value

    def _str_cfg(self, key: str, default: str) -> str:
        value = str(self._cfg(key, default) or "").strip()
        return value or default

    def _bool_cfg(self, key: str, default: bool) -> bool:
        v = self._cfg(key, default)
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on")
        return bool(v)

    def _int_cfg(self, key: str, default: int, minimum: int) -> int:
        try:
            value = int(self._cfg(key, default))
        except (TypeError, ValueError):
            value = default
        return max(minimum, value)

    # ------------------------------------------------------------ 自动归档
    async def _auto_capture(self, event: AstrMessageEvent) -> None:
        if not self._bool_cfg("enabled", True):
            return
        if event.get_extra("_file_vault_scanned"):
            return
        event.set_extra("_file_vault_scanned", True)
        try:
            targets = self._pick_targets(event)
            if not targets:
                return
            limit = self._int_cfg("max_files_per_message", 3, 1)
            for component, kind in targets[:limit]:
                # 后台归档：不阻塞消息处理；_capture 内部用信号量限制并发
                self._spawn(self._capture(event, component, kind))
        except Exception:  # noqa: BLE001
            logger.debug("[vault] 自动归档失败", exc_info=True)

    def _pick_targets(self, event: AstrMessageEvent) -> list[tuple[Any, str]]:
        components = list(getattr(event.message_obj, "message", []) or [])
        direct: list[Any] = []
        quoted: list[Any] = []
        for comp in components:
            if isinstance(comp, File):
                direct.append(comp)
            elif isinstance(comp, Video) and self._bool_cfg("include_video", False):
                direct.append(comp)
            elif isinstance(comp, Reply) and comp.chain:
                for sub in comp.chain:
                    if isinstance(sub, File):
                        quoted.append(sub)
                    elif isinstance(sub, Video) and self._bool_cfg("include_video", False):
                        quoted.append(sub)

        targets: list[tuple[Any, str]] = []
        if quoted and self._bool_cfg("auto_quoted", True):
            targets.extend((comp, "quoted") for comp in quoted)
        if direct:
            if event.is_private_chat():
                if self._bool_cfg("auto_private", True):
                    targets.extend((comp, "private") for comp in direct)
            elif getattr(event, "is_at_or_wake_command", False):
                if self._bool_cfg("auto_group_at", True):
                    targets.extend((comp, "group_at") for comp in direct)
        return targets

    async def _capture(self, event: AstrMessageEvent, component: Any, kind: str) -> None:
        name = str(getattr(component, "name", "") or "") or "file"
        umo = event.unified_msg_origin
        sender_id = str(event.get_sender_id() or "")
        sender_name = str(event.get_sender_name() or "")
        message_id = str(getattr(event.message_obj, "message_id", "") or "")

        async def _save() -> dict:
            local = _local_path(component)
            if local is not None:
                return await self._store.save_path(
                    local, name=name, umo=umo, sender_id=sender_id,
                    sender_name=sender_name, message_id=message_id, kind=kind,
                )
            url = str(getattr(component, "url", "") or "").strip()
            if not url and isinstance(component, File):
                candidate = str(getattr(component, "file_", "") or "").strip()
                if candidate.startswith(("http://", "https://")):
                    url = candidate
            if url.startswith(("http://", "https://")):
                return await self._store.save_url(
                    url, name=name, umo=umo, sender_id=sender_id,
                    sender_name=sender_name, message_id=message_id, kind=kind,
                )
            return {"ok": False, "error": "没有可用的本地路径或下载链接"}

        try:
            async with self._capture_sem:
                result = await asyncio.wait_for(_save(), timeout=CAPTURE_TIMEOUT)
        except asyncio.TimeoutError:
            logger.warning("[vault] 归档超时：%s", name)
            return
        except Exception:  # noqa: BLE001
            logger.debug("[vault] 归档异常", exc_info=True)
            return
        if result.get("ok"):
            logger.info(
                "[vault] 已归档 %s -> %s%s",
                name,
                result.get("path"),
                "（去重）" if result.get("duplicate") else "",
            )
        else:
            logger.warning("[vault] 归档跳过 %s：%s", name, result.get("error"))

    # ------------------------------------------------------------ 工具
    async def vault_save(
        self,
        event: AstrMessageEvent,
        source: str = "",
        name: str = "",
        note: str = "",
    ) -> str:
        """把文件长期收进文件仓库（独立目录，不受 AstrBot 临时文件清理影响）。

        适用场景：把工作区里的产物、临时目录里的附件、或某个直链永久留档。
        仓库按「会话/日期」分目录保存；同一内容跨天/跨会话复用已有文件。
        本机路径限制在 relative_base 以内。
        注意：返回的是本机路径，不要原样贴到群聊里。

        Args:
            source(string): 必填。http(s) 下载链接，或本机文件路径；本机文件必须位于工作区 relative_base 之内（相对路径按该目录解析，例如 "out/report.png"），越界路径会被拒绝
            name(string): 可选。另存后的文件名，留空则用源文件名
            note(string): 可选。备注，会写进索引，便于以后检索
        """
        if not self._bool_cfg("enabled", True):
            return "文件仓库未启用。"
        raw = str(source or "").strip()
        if not raw:
            return "缺少 source：请给 http(s) 链接或本机文件路径。"
        umo = event.unified_msg_origin
        sender_id = str(event.get_sender_id() or "")
        sender_name = str(event.get_sender_name() or "")
        message_id = str(getattr(event.message_obj, "message_id", "") or "")

        if raw.startswith(("http://", "https://")):
            result = await self._store.save_url(
                raw, name=name or Path(urlparse(raw).path).name or "download",
                umo=umo, sender_id=sender_id, sender_name=sender_name,
                message_id=message_id, kind="tool", note=note,
            )
        else:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = self._base / path
            try:
                resolved = path.resolve()
                base_resolved = self._base
            except OSError:
                return f"无法解析路径：{path}"
            if not resolved.is_relative_to(base_resolved):
                return (
                    f"路径不在允许的范围内：只允许 {base_resolved} 以内的文件"
                    f"（可在插件配置 relative_base 调整）。收到：{resolved}"
                )
            if not resolved.is_file():
                return f"找不到文件：{resolved}"
            path = resolved
            result = await self._store.save_path(
                path, name=name or path.name, umo=umo, sender_id=sender_id,
                sender_name=sender_name, message_id=message_id, kind="tool", note=note,
            )

        if not result.get("ok"):
            return f"保存失败：{result.get('error')}"
        tip = "（内容相同，已复用已有文件）" if result.get("duplicate") else ""
        return (
            f"已保存到文件仓库{tip}\n"
            f"path: {result['path']}\n"
            f"size: {result['size']} bytes\n"
            f"sha256: {result['sha256'][:16]}…"
        )
    async def vault_search(
        self,
        event: AstrMessageEvent,
        keyword: str = "",
        session: str = "",
        day: str = "",
        limit: int = 20,
    ) -> str:
        """检索文件仓库里归档过的文件（按文件名、路径、发送者或备注）。

        返回按时间倒序的列表，每行包含日期、会话、发送者、文件名、大小和仓库内路径。

        Args:
            keyword(string): 可选。关键词，匹配文件名/路径/发送者/备注
            session(string): 可选。会话过滤，例如 "123456" 或 "GroupMessage"
            day(string): 可选。日期过滤，格式 YYYY-MM-DD
            limit(int): 可选。最多返回多少条，默认 20，最大 200
        """
        import asyncio as _aio
        hits = await _aio.to_thread(
            self._store.search,
            keyword=str(keyword or ""),
            session=str(session or ""),
            day=str(day or ""),
            limit=limit,
        )
        if not hits:
            return "文件仓库里没有匹配的记录。"
        lines = [f"共 {len(hits)} 条（最多显示 {limit} 条）："]
        for entry in hits:
            size = int(entry.get("size") or 0)
            lines.append(
                f"- {entry.get('day')} {str(entry.get('ts'))[11:19]} "
                f"[{entry.get('session')}] {entry.get('sender_name') or entry.get('sender_id')} "
                f"{entry.get('name')} ({size / 1024:.1f} KB / {size / 1048576:.2f} MB) "
                f"-> {entry.get('path')}"
            )
        return "\n".join(lines)
    async def vault_stats(self, event: AstrMessageEvent) -> str:
        """查看文件仓库的总体情况：根目录、文件数、记录数、占用空间与涉及的会话。"""
        stats = self._store.stats()
        sessions = "、".join(stats["sessions"][:8]) or "（空）"
        quota = (
            f"{stats['max_store_bytes'] / 1073741824:.1f} GB"
            if stats.get("max_store_bytes")
            else "不限"
        )
        retention = (
            f"{stats['retention_days']} 天"
            if stats.get("retention_days")
            else "不限"
        )
        return (
            f"文件仓库：{stats['root']}\n"
            f"唯一文件 {stats['files']} 个，索引记录 {stats['records']} 条，"
            f"占用 {stats['bytes'] / 1048576:.1f} MB（配额 {quota}，保留 {retention}）\n"
            f"会话：{sessions}"
        )


__all__ = ["VaultEngine", "safe_session"]
