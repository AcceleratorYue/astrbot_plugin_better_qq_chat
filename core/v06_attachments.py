"""V0.6 attachment integration: unified management of Vault, Text Reader and OCR engines.

- Migrates legacy standalone plugin config JSON files into prefixed keys (vault_*/reader_*/ocr_*)
  on first start without overwriting user's explicit settings or touching external vault files.
- Consolidates vault's 3 tools into 1 dynamic tool `qq_file_vault` (zero tool registration for reader & OCR).
- Never calls any model API on its own; OCR calls external DeepSeek OCR API only when triggered by incoming
  attachments (per ocr_auto_inject config) or explicit user command / service call, with sha256 caching preserved.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from astrbot.api import logger

from .dynamic_tools import (
    build_function_tool,
    register_dynamic_tools,
    unregister_dynamic_tools,
)
from .ocr_module import Attachment as OcrAttachment
from .ocr_module import OcrEngine
from .text_reader_module import TextReaderEngine
from .vault_module import VaultEngine

LOG = "[better_qq_chat.v06]"

# Legacy config key -> target prefixed key in better_qq_chat
_VAULT_KEY_MAP: dict[str, str] = {
    "enabled": "vault_enable",
    "vault_root": "vault_root",
    "auto_quoted": "vault_auto_quoted",
    "auto_group_at": "vault_auto_group_at",
    "auto_private": "vault_auto_private",
    "include_video": "vault_include_video",
    "max_file_mb": "vault_max_file_mb",
    "max_files_per_message": "vault_max_files_per_message",
    "max_store_gb": "vault_max_store_gb",
    "retention_days": "vault_retention_days",
    "relative_base": "vault_relative_base",
}

_READER_KEY_MAP: dict[str, str] = {
    "enable": "reader_enable",
    "enable_in_groups": "reader_enable_in_groups",
    "enable_in_private": "reader_enable_in_private",
    "allowed_extensions": "reader_allowed_extensions",
    "max_bytes": "reader_max_bytes",
    "max_chars_per_file": "reader_max_chars_per_file",
    "max_chars_total": "reader_max_chars_total",
    "max_files_per_message": "reader_max_files_per_message",
    "reuse_seconds": "reader_reuse_seconds",
    "reuse_max_requests": "reader_reuse_max_requests",
    "cache_files_limit": "reader_cache_files_limit",
    "download_timeout": "reader_download_timeout",
    "notify_failures": "reader_notify_failures",
    "send_ack": "reader_send_ack",
    "auto_summary": "reader_auto_summary",
    "auto_summary_prompt": "reader_auto_summary_prompt",
    "hint": "reader_hint",
}

_OCR_KEY_MAP: dict[str, str] = {
    "enable": "ocr_enable",
    "enable_in_groups": "ocr_enable_in_groups",
    "enable_in_private": "ocr_enable_in_private",
    "auto_inject": "ocr_auto_inject",
    "auto_inject_documents": "ocr_auto_inject_documents",
    "auto_inject_images": "ocr_auto_inject_images",
    "image_min_kb": "ocr_image_min_kb",
    "image_min_side": "ocr_image_min_side",
    "negative_cache_seconds": "ocr_negative_cache_seconds",
    "max_last_sessions": "ocr_max_last_sessions",
    "reuse_seconds": "ocr_reuse_seconds",
    "command_enabled": "ocr_command_enabled",
    "api_key": "ocr_api_key",
    "api_base": "ocr_api_base",
    "purpose": "ocr_purpose",
    "max_files_per_message": "ocr_max_files_per_message",
    "max_file_mb": "ocr_max_file_mb",
    "max_injected_chars": "ocr_max_injected_chars",
    "max_command_chars": "ocr_max_command_chars",
    "request_timeout": "ocr_request_timeout",
    "notify_failures": "ocr_notify_failures",
    "hint": "ocr_hint",
}


def migrate_legacy_configs(
    config_obj: Any,
    *,
    config_dir: Path | None = None,
    legacy_values: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """Migrate legacy standalone plugin config values into bqc's config if target keys are unset.

    ``legacy_values`` may be supplied in tests (mapping short name -> dict) to avoid reading real files.
    Returns list of migrated target keys.
    """
    migrated: list[str] = []

    sources: dict[str, dict[str, Any]] = {}
    if legacy_values is not None:
        sources = legacy_values
    else:
        # Locate AstrBot data/config directory
        cdir = config_dir
        if cdir is None:
            cdir = None
            # Most reliable: the directory of bqc's own config file (data/config)
            cp = getattr(config_obj, "config_path", None)
            if cp:
                cdir = Path(str(cp)).resolve().parent
            if cdir is None or not cdir.is_dir():
                for cand in (Path.cwd() / "data" / "config"):
                    if cand is not None and cand.is_dir():
                        cdir = cand
                        break
        for short, fname in (
            ("vault", "astrbot_plugin_file_vault_config.json"),
            ("reader", "astrbot_plugin_text_file_reader_config.json"),
            ("ocr", "astrbot_plugin_deepseek_ocr_config.json"),
        ):
            fp = cdir / fname
            if fp.is_file():
                try:
                    raw = json.loads(fp.read_text(encoding="utf-8-sig"))
                    if isinstance(raw, dict):
                        sources[short] = raw
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"{LOG} 读取旧配置 {fname} 失败（跳过迁移）: {exc}")

    def _get(k: str, default: Any = None) -> Any:
        try:
            v = config_obj.get(k, default)
            return default if v is None else v
        except Exception:
            return default

    for short, mapping in (("vault", _VAULT_KEY_MAP), ("reader", _READER_KEY_MAP), ("ocr", _OCR_KEY_MAP)):
        legacy = sources.get(short) or {}
        for old_key, new_key in mapping.items():
            if old_key not in legacy:
                continue
            val = legacy[old_key]
            if val is None or (isinstance(val, str) and val.strip() == ""):
                continue
            # Only write when target key is absent, None, or an empty/whitespace string (schema empty default)
            cur = _get(new_key, None)
            is_empty = cur is None or (isinstance(cur, str) and cur.strip() == "")
            if is_empty or new_key not in config_obj:
                try:
                    config_obj[new_key] = val
                    migrated.append(new_key)
                except Exception:  # noqa: BLE001
                    pass

    if migrated:
        # Persist via AstrBotConfig.save_config() if available
        save_fn = getattr(config_obj, "save_config", None)
        if callable(save_fn):
            try:
                save_fn()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"{LOG} 迁移配置持久化失败（内存已生效）: {exc}")
        logger.info(f"{LOG} 已从旧插件配置迁移 {len(migrated)} 项参数: {migrated}")
    return migrated


class AttachmentIntegration:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin
        self.context = plugin.context
        self._vault: VaultEngine | None = None
        self._reader: TextReaderEngine | None = None
        self._ocr: OcrEngine | None = None
        self._tools: list[str] = []

    # ------------------------------------------------------------------
    # Lifecycle & one-shot config migration
    # ------------------------------------------------------------------
    async def start(self) -> None:
        # 1) Migrate legacy configs (checks config file existence; also runs only if keys missing)
        try:
            migrate_legacy_configs(self.plugin.config)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{LOG} 配置迁移异常（使用默认配置继续）: {exc}")

        # 2) Initialize engines sharing host config so all see migrated keys immediately
        cfg = self.plugin.config
        self._vault = VaultEngine(self.context, cfg)
        self._reader = TextReaderEngine(self.context, cfg)
        self._ocr = OcrEngine(self.context, cfg)

        try:
            await self._vault.initialize()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{LOG} VaultEngine 初始化异常: {exc}")

        self._register_vault_tool()

    async def stop(self) -> None:
        unregister_dynamic_tools(self.context, self._tools)
        self._tools = []
        for eng in (self._vault, self._ocr, self._reader):
            if eng is not None and callable(getattr(eng, "terminate", None)):
                try:
                    await eng.terminate()
                except BaseException:  # noqa: BLE001
                    pass

    def _register_vault_tool(self) -> None:
        if not self._tool_switch_enabled("vault_tool_enabled", True):
            return
        tool = build_function_tool(
            "qq_file_vault",
            [
                {
                    "name": "action",
                    "type": "string",
                    "description": "save(归档文件)/search(检索仓库文件)/stats(查看仓库容量与统计)",
                },
                {
                    "name": "source",
                    "type": "string",
                    "description": "action=save 时必填：http(s) 下载链接或本机文件路径（须位于允许的工作区目录内）",
                },
                {"name": "name", "type": "string", "description": "save 时可选指定保存文件名"},
                {"name": "note", "type": "string", "description": "save 时可选备注说明（方便以后检索）"},
                {"name": "keyword", "type": "string", "description": "search 时可选关键词（匹配文件名、路径、发送者或备注）"},
                {"name": "session", "type": "string", "description": "search 时可选会话过滤（如群号或 GroupMessage）"},
                {"name": "day", "type": "string", "description": "search 时可选日期过滤（YYYY-MM-DD）"},
                {"name": "limit", "type": "number", "description": "search 时最多返回条数（默认 20）"},
            ],
            "管理长期文件仓库（保存文件到不受临时清理影响的目录、检索历史归档文件、查看仓库占用统计）。",
            self.tool_file_vault,
        )
        self._tools = register_dynamic_tools(self.context, [tool])

    def _tool_switch_enabled(self, key: str, default: bool) -> bool:
        val = self.plugin.config.get(key, default) if hasattr(self.plugin.config, "get") else default
        if isinstance(val, str):
            return val.strip().lower() in ("1", "true", "yes", "on")
        return bool(val) if val is not None else default

    # ------------------------------------------------------------------
    # Message hooks
    # ------------------------------------------------------------------
    async def on_message_attachments(self, event: Any):
        """Unified entry for vault auto-archive and text-file pre-caching."""
        # 1) Vault auto capture (non-blocking background spawn internally)
        try:
            if self._vault is not None:
                await self._vault._auto_capture(event)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{LOG} vault auto_capture 异常（忽略）: {exc}")

        # 2) Text file pre-caching (reader's cache_file_messages is an asyncgen when auto_summary yields LLM request)
        try:
            if self._reader is not None:
                gen = self._reader.cache_file_messages(event)
                if hasattr(gen, "__aiter__"):
                    async for item in gen:
                        yield item
                else:
                    await gen
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{LOG} text_reader pre-cache 异常（忽略）: {exc}")

    async def inject_text_reader(self, event: Any, req: Any) -> None:
        if self._reader is None:
            return
        try:
            await self._reader.inject_file_content(event, req)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{LOG} 文本附件注入失败（不影响主请求）: {exc}")

    async def inject_ocr(self, event: Any, req: Any) -> None:
        if self._ocr is None:
            return
        try:
            await self._ocr.inject_ocr(event, req)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{LOG} OCR 注入异常（不影响主请求）: {exc}")

    async def cmd_ocr_manual(self, event: Any):
        if self._ocr is None:
            return
        try:
            async for item in self._ocr.command_ocr(event):
                yield item
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"OCR 执行异常：{exc}")

    # ------------------------------------------------------------------
    # Consolidated vault tool
    # ------------------------------------------------------------------
    async def tool_file_vault(
        self,
        event: Any,
        action: str = "search",
        source: str = "",
        name: str = "",
        note: str = "",
        keyword: str = "",
        session: str = "",
        day: str = "",
        limit: int = 20,
    ) -> str:
        if not self._tool_switch_enabled("vault_tool_enabled", True) or self._vault is None:
            return "文件仓库工具未开启。"
        act = str(action or "search").strip().lower()
        if act == "save":
            return await self._vault.vault_save(event, source=source, name=name, note=note)
        if act == "search":
            try:
                lim = max(1, min(200, int(limit or 20)))
            except Exception:  # noqa: BLE001
                lim = 20
            return await self._vault.vault_search(event, keyword=keyword, session=session, day=day, limit=lim)
        if act == "stats":
            return await self._vault.vault_stats(event)
        return "未知 action，可选：save / search / stats。"

    # ------------------------------------------------------------------
    # Official service methods (file-vault, ocr-read)
    # ------------------------------------------------------------------
    async def vault_search_service(self, keyword: str = "", *, session: str = "", day: str = "", limit: int = 20) -> list[dict[str, Any]]:
        import asyncio
        if self._vault is None:
            return []
        return await asyncio.to_thread(
            self._vault._store.search,
            keyword=str(keyword or ""),
            session=str(session or ""),
            day=str(day or ""),
            limit=max(1, min(100, int(limit or 20))),
        )

    async def vault_stats_service(self) -> dict[str, Any]:
        import asyncio
        if self._vault is None:
            return {}
        return await asyncio.to_thread(self._vault._store.stats)

    async def ocr_last_service(self, umo: str) -> list[dict[str, Any]]:
        if self._ocr is None:
            return []
        entry = self._ocr._last.get(str(umo or ""))
        if not entry:
            return []
        _ts, docs, _idx = entry
        out = []
        for doc in docs:
            att = getattr(doc, "attachment", None)
            dname = getattr(att, "name", None) or getattr(doc, "name", "") or ""
            dkind = getattr(att, "kind", None) or ("image" if str(dname).lower().endswith((".png", ".jpg", ".jpeg", ".webp")) else "document")
            out.append({
                "name": str(dname),
                "kind": str(dkind),
                "text": str(getattr(doc, "text", "") or ""),
                "error": str(getattr(doc, "error", "") or ""),
                "truncated": bool(getattr(doc, "truncated", False)),
            })
        return out

    async def ocr_recognize_service(self, file_path: str, *, purpose: str = "") -> dict[str, Any]:
        if self._ocr is None:
            return {"ok": False, "error": "OCR 引擎未初始化", "text": ""}
        p = Path(str(file_path or "").strip())
        if not p.is_file():
            return {"ok": False, "error": f"文件不存在: {p}", "text": ""}
        att = OcrAttachment(name=p.name, kind="image", path=str(p))
        doc = await self._ocr._recognize(att)
        dname = getattr(doc, "name", "") or p.name
        derr = str(getattr(doc, "error", "") or "")
        dtext = str(getattr(doc, "text", "") or "")
        return {
            "ok": (not derr) and bool(dtext or not hasattr(doc, "error")),
            "name": str(dname),
            "text": dtext,
            "error": derr,
            "truncated": bool(getattr(doc, "truncated", False)),
            "purpose": str(purpose or getattr(doc, "purpose", "") or purpose),
        }
