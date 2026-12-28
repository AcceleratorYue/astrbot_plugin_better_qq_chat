"""Offline tests for v0.7.0 WebUI & config schema organization (no API/model calls)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from astrbot.core.message.interactive_ui import ViewSpec  # noqa: E402

from core.webui_api import (  # noqa: E402
    SECTIONS,
    apply_settings,
    build_bootstrap,
    build_status,
    register_web_apis,
    unregister_web_apis,
)


class FakeConfig(dict):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.save_calls = 0

    def save_config(self) -> None:
        self.save_calls += 1


def make_fake_plugin(cfg_overrides: dict[str, Any] | None = None):
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))
    defaults = {k: v.get("default") for k, v in schema.items() if isinstance(v, dict)}
    defaults.update(cfg_overrides or {})
    cfg = FakeConfig(defaults)

    web_apis: list = []
    ctx = SimpleNamespace(
        registered_web_apis=web_apis,
        register_web_api=lambda r, h, m, d: (web_apis.append((r, h, m, d))),
        service=SimpleNamespace(probe=lambda owner, sid: sid in ("qq-chat", "forward-reader", "file-vault", "ocr-read")),
        provider_manager=SimpleNamespace(
            llm_tools=SimpleNamespace(func_list=[SimpleNamespace(name="qq_poke", active=True), SimpleNamespace(name="qq_file_vault", active=True)])
        ),
        get_config=lambda: {"provider_settings": {"websearch_deepseek_key": ["inherited-deepseek-key"]}},
    )
    p = SimpleNamespace(
        context=ctx,
        config=cfg,
        name="astrbot_plugin_better_qq_chat",
        plugin_id="acceleratoryue/astrbot_plugin_better_qq_chat",
        version="0.7.0",
        plugin_root=str(ROOT),
        _v05=SimpleNamespace(_registered_tool_names=["qq_group_info"]),
        _v06=SimpleNamespace(_tools=["qq_file_vault"], _vault=None),
    )
    return p


class MetadataAndSchemaTests(unittest.TestCase):
    def test_metadata_views_pass_official_viewspec_validation(self) -> None:
        import yaml
        meta = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))
        views = meta.get("views") or []
        self.assertEqual(len(views), 1)
        spec = ViewSpec.model_validate(views[0])
        self.assertEqual(spec.target, "plugin_page")
        self.assertEqual(spec.name, "suite")
        self.assertEqual(spec.actions, [])
        # Entry file convention views/suite/index.html must exist
        entry = ROOT / spec.entry
        self.assertTrue(entry.is_file())
        icon_rel = (spec.icon or "")
        self.assertTrue((ROOT / icon_rel).is_file())
        html = entry.read_text(encoding="utf-8")
        self.assertIn("AstrBotPluginView", html)
        self.assertIn("apiGet", html)
        self.assertIn("apiPost", html)

    def test_schema_sections_cover_every_key_once_and_conditions_valid(self) -> None:
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(len(schema), 155)
        all_sec_keys = []
        for sec in SECTIONS:
            for f in sec["fields"]:
                all_sec_keys.append(f["key"])
        self.assertEqual(len(all_sec_keys), len(set(all_sec_keys)), "duplicate keys across sections")
        self.assertEqual(set(all_sec_keys), set(schema.keys()), "sections must cover all schema keys exactly")

        allowed_types = {"int", "float", "bool", "string", "text", "list", "file", "object", "template_list", "dict"}
        for k, item in schema.items():
            self.assertIn(item.get("type"), allowed_types, f"bad type on {k}")
            cond = item.get("condition")
            if cond:
                self.assertIsInstance(cond, dict)
                for ck, cv in cond.items():
                    self.assertIn(ck, schema, f"condition on {k} references missing key {ck}")
                    # Official AstrBotConfigV4 uses strict !== equality (no lists)
                    self.assertIsInstance(cv, (bool, str, int, float), f"condition value on {k}.{ck} must be scalar")


class BootstrapAndSecurityTests(unittest.TestCase):
    def test_bootstrap_never_exposes_plaintext_api_key(self) -> None:
        p = make_fake_plugin({"ocr_api_key": "sk-super-secret-987654321"})
        b = build_bootstrap(p)
        self.assertTrue(b["ok"])
        self.assertEqual(b["config"]["ocr_api_key"], "")
        self.assertTrue(b["secrets"]["ocr_api_key"]["configured"])
        masked = b["secrets"]["ocr_api_key"]["masked"]
        self.assertNotIn("super-secret", masked)
        self.assertTrue(masked.startswith("sk-s") and masked.endswith("4321"))
        # serialized payload never contains raw secret anywhere
        self.assertNotIn("sk-super-secret-987654321", json.dumps(b, ensure_ascii=False))
        self.assertEqual(b["ocr_key_source"], "explicit")

    def test_status_reports_four_services_and_tools_without_network(self) -> None:
        p = make_fake_plugin()
        st = build_status(p)
        self.assertTrue(st["ok"])
        self.assertEqual(len(st["services"]), 4)
        self.assertTrue(all(s["ok"] for s in st["services"]))
        self.assertEqual(st["tools"]["total"], 2)
        self.assertEqual(st["ocr"]["key_source"], "inherited")
        self.assertFalse(st["tools"]["admin_master_enabled"])


class SaveValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_save_coerces_types_protects_secret_and_persists(self) -> None:
        p = make_fake_plugin({"ocr_api_key": "sk-existing-key"})
        res = await apply_settings(
            p,
            {
                "settings": {
                    "fwd_max_images": "5",
                    "enable_forward_read": True,
                    "owner_qq_list": ["123 456", "999", "123456"],
                    "ocr_api_key": "sk-****existing",  # masked placeholder must NOT overwrite
                    "unknown_nonexistent_key": "hack",
                    "poke_back_mode": "only_if_no_llm_poke",
                }
            },
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(p.config["fwd_max_images"], 5)
        self.assertEqual(p.config["owner_qq_list"], ["123456", "999"])
        self.assertEqual(p.config["ocr_api_key"], "sk-existing-key")  # preserved
        self.assertNotIn("unknown_nonexistent_key", p.config)
        self.assertEqual(p.config.save_calls, 1)

    async def test_clear_api_key_and_danger_confirmation_required(self) -> None:
        p = make_fake_plugin({"ocr_api_key": "sk-old", "admin_ops_master_enabled": False})
        # clear api key
        r1 = await apply_settings(p, {"clear_api_key": True, "settings": {}})
        self.assertTrue(r1["ok"])
        self.assertEqual(p.config["ocr_api_key"], "")

        # master admin ON without confirm_danger rejected
        r2 = await apply_settings(p, {"settings": {"admin_ops_master_enabled": True}, "confirm_danger": False})
        self.assertFalse(r2["ok"])
        self.assertFalse(p.config["admin_ops_master_enabled"])

        # with confirm_danger accepted (without reload)
        r3 = await apply_settings(p, {"settings": {"admin_ops_master_enabled": True}, "confirm_danger": True})
        self.assertTrue(r3["ok"])
        self.assertTrue(p.config["admin_ops_master_enabled"])
        self.assertFalse(r3["reload_scheduled"])

    def test_register_and_unregister_web_apis_no_leak(self) -> None:
        p = make_fake_plugin()
        count1 = register_web_apis(p.context, p)
        self.assertEqual(count1, 4)
        self.assertEqual(len(p.context.registered_web_apis), 4)
        # re-register (simulating hot reload on same context) should not duplicate
        count2 = register_web_apis(p.context, p)
        self.assertEqual(count2, 4)
        self.assertEqual(len(p.context.registered_web_apis), 4)
        # unregister removes all our routes cleanly
        unregister_web_apis(p.context, "astrbot_plugin_better_qq_chat")
        self.assertEqual(len(p.context.registered_web_apis), 0)


if __name__ == "__main__":
    unittest.main()
