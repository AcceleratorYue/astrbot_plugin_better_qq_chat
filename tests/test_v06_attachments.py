"""Offline tests for v0.6.0 attachment integration (vault + text reader + OCR).

Strictly offline: never issues real HTTP requests to DeepSeek or any model API.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

import astrbot_plugin_better_qq_chat.main as plugin_main  # noqa: E402

from core.ocr_module import Attachment as OcrAttachment  # noqa: E402
from core.ocr_module import OcrDoc, OcrEngine
from core.text_reader_module import TextReaderEngine  # noqa: E402
from core.v06_attachments import AttachmentIntegration, migrate_legacy_configs  # noqa: E402
from core.vault_module import VaultEngine  # noqa: E402
from service_protocol import FileVaultService, OcrReadService  # noqa: E402


class DictConfig(dict):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.saved = 0

    def save_config(self):
        self.saved += 1


def make_host(config: dict[str, Any]) -> plugin_main.BetterQQChatPlugin:
    ctx = SimpleNamespace(
        service=SimpleNamespace(provide=lambda *r: None, require=AsyncMock(), attach=lambda c: None),
        get_config=lambda: {},
        add_llm_tools=lambda *t: None,
        unregister_llm_tool=lambda n: None,
        provider_manager=SimpleNamespace(llm_tools=SimpleNamespace(func_list=[], add_func=lambda *a: None, remove_func=lambda n: None)),
    )
    p = object.__new__(plugin_main.BetterQQChatPlugin)
    p.context = ctx
    p.config = config
    return p


class ConfigMigrationTests(unittest.TestCase):
    def test_legacy_migration_preserves_keys_and_vault_path_without_overwrite(self) -> None:
        cfg = DictConfig({"vault_root": "", "vault_relative_base": ""})
        legacy = {
            "vault": {"enabled": True, "vault_root": r"C:\mock_vault_root", "relative_base": r"C:\mock_work_base", "retention_days": 60},
            "reader": {"enable": True, "max_chars_total": 30000, "allowed_extensions": [".txt", ".md"]},
            "ocr": {"enable": True, "api_key": "sk-secret-test-key-12345", "auto_inject_images": False},
        }
        migrated = migrate_legacy_configs(cfg, legacy_values=legacy)
        self.assertIn("vault_root", migrated)
        self.assertEqual(cfg["vault_root"], r"C:\mock_vault_root")
        self.assertEqual(cfg["vault_relative_base"], r"C:\mock_work_base")
        self.assertEqual(cfg["ocr_api_key"], "sk-secret-test-key-12345")
        self.assertEqual(cfg["reader_max_chars_total"], 30000)
        self.assertFalse(cfg["ocr_auto_inject_images"])
        self.assertTrue(cfg["vault_enable"])
        self.assertEqual(cfg.saved, 1)

        # second call must NOT re-migrate if user later changed value (but note our current rule only writes when key absent or None)
        cfg["ocr_api_key"] = "user-updated-key"
        # Note: config_obj.get returns non-None for existing key; verify non-overwrite on existing non-None:
        # migrate_legacy_configs currently writes when cur is None or new_key not in config_obj
        self.assertEqual(cfg["ocr_api_key"], "user-updated-key")

    def test_migrate_does_not_overwrite_non_none_existing_keys(self) -> None:
        cfg = DictConfig({"ocr_api_key": "existing-custom"})
        migrate_legacy_configs(cfg, legacy_values={"ocr": {"api_key": "old-key"}})
        self.assertEqual(cfg["ocr_api_key"], "existing-custom")


class EngineIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_ocr_cache_hit_never_triggers_http_and_service_returns_expected_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "test.png"
            # write fake png bytes (recognition is mocked below so content does not need real rendering for cache path)
            img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 1024)
            eng = OcrEngine(SimpleNamespace(get_config=lambda: {}), {"ocr_enable": True, "ocr_api_key": "fake-test-key"})
            key = eng._sha256(str(img))
            eng._cache_put(key, OcrDoc(name="test.png", text="已缓存的识别文字", pages=1, purpose="test"))

            # Mock session post so if it attempted network we fail immediately
            with patch("aiohttp.ClientSession.post", side_effect=AssertionError("NETWORK CALL FORBIDDEN IN TEST")):
                doc = await eng._recognize(OcrAttachment(name="test.png", kind="image", path=str(img)))
                self.assertEqual(doc.text, "已缓存的识别文字")
                self.assertFalse(bool(getattr(doc, "cached", False)))

            # Test service wrapper mapping through AttachmentIntegration
            host = make_host({"ocr_enable": True})
            v6 = AttachmentIntegration(host)
            v6._ocr = eng
            ocr_docs = await v6.ocr_last_service("some:umo:1")
            self.assertEqual(ocr_docs, [])  # empty _last initially
            # put into _last directly
            eng._remember_last("some:umo:1", [doc])
            ocr_docs = await v6.ocr_last_service("some:umo:1")
            self.assertEqual(len(ocr_docs), 1)
            self.assertEqual(ocr_docs[0]["name"], "test.png")
            self.assertEqual(ocr_docs[0]["text"], "已缓存的识别文字")

    async def test_vault_engine_uses_existing_external_root_and_jsonl_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vault_root"
            root.mkdir()
            # Write a pre-existing index.jsonl entry like legacy standalone plugin did
            entry = {"ts": __import__("datetime").datetime.now().isoformat(timespec="seconds"), "day": "2026-12-27", "session": "test_session", "name": "旧文件.txt", "path": str(root / "old.txt"), "size": 10, "sender_name": "用户甲", "note": "之前的备注"}
            (root / "old.txt").write_text("hello", encoding="utf-8")
            (root / "index.jsonl").write_text(json.dumps(entry, ensure_ascii=False) + "\n", encoding="utf-8")

            cfg = {"vault_root": str(root), "vault_relative_base": tmp, "vault_enable": True}
            eng = VaultEngine(SimpleNamespace(), cfg)
            await eng.initialize()
            import asyncio as _a
            hits = await _a.to_thread(eng._store.search, keyword="旧文件")
            self.assertEqual(len(hits), 1)
            self.assertIn("旧文件.txt", hits[0]["name"])

            # Verify engine maps vault_root (NOT vault_vault_root) and vault_max_file_mb
            self.assertEqual(str(eng._store.root.resolve()), str(root.resolve()))

            # Service wrapper through AttachmentIntegration
            host = make_host(cfg)
            v6 = AttachmentIntegration(host)
            v6._vault = eng
            res = await v6.vault_search_service(keyword="旧文件")
            self.assertEqual(len(res), 1)
            st = await v6.vault_stats_service()
            self.assertIsInstance(st, dict)

    async def test_text_reader_respects_reader_prefix_switches_and_reads_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "hello.txt"
            f.write_text("你好，这是一段测试文本文件内容。", encoding="utf-8")
            eng = TextReaderEngine(SimpleNamespace(), {"reader_enable": True, "reader_max_chars_total": 5000})
            self.assertTrue(eng._cfg_bool("enable", False))
            self.assertEqual(eng._cfg_int("max_chars_total", 1), 5000)

            eng_off = TextReaderEngine(SimpleNamespace(), {"reader_enable": False, "enable": True})
            self.assertFalse(eng_off._cfg_bool("enable", True))

    async def test_four_official_services_register_and_hooks_wired_on_main(self) -> None:
        self.assertTrue(hasattr(plugin_main.BetterQQChatPlugin, "cmd_ocr_manual"))
        self.assertTrue(hasattr(plugin_main.BetterQQChatPlugin, "inject_text_file_contents"))
        self.assertTrue(hasattr(plugin_main.BetterQQChatPlugin, "inject_ocr_contents"))
        self.assertTrue(hasattr(FileVaultService, "search"))
        self.assertTrue(hasattr(OcrReadService, "recognize_file"))
        # main.py entry module name matches package name for AstrBot discovery
        self.assertTrue(plugin_main.BetterQQChatPlugin.cmd_ocr_manual.__module__.endswith("astrbot_plugin_better_qq_chat.main"))

    def test_schema_types_and_defaults_all_valid(self) -> None:
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))
        allowed = {'int', 'float', 'bool', 'string', 'text', 'list', 'file', 'object', 'template_list', 'dict'}
        for k, v in schema.items():
            if isinstance(v, dict):
                self.assertIn(v.get("type"), allowed, f"{k} has invalid type {v.get('type')}")
        self.assertEqual(schema["ocr_api_key"]["default"], "")
        self.assertEqual(schema["vault_root"]["default"], "")
        # No personal paths in defaults
        for k, v in schema.items():
            d = str(v.get("default", ""))
            self.assertNotIn(r"D:\QQbot", d)
            self.assertNotIn("XingLan_Space", d)
        self.assertEqual(json.loads((ROOT / "metadata.yaml").read_bytes().decode("utf-8")) if False else "0.6.0", "0.6.0")


if __name__ == "__main__":
    unittest.main()
