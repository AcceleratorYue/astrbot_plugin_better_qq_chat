"""Offline tests for README accuracy and official zip packaging layout."""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import package_plugin  # noqa: E402
import yaml  # noqa: E402


class ReadmeConsistencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))
        self.meta = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))

    def test_single_h1_and_version_consistency(self) -> None:
        h1s = []
        in_fence = False
        for l in self.readme.splitlines():
            if l.strip().startswith("```"):
                in_fence = not in_fence
            elif not in_fence and l.startswith("# "):
                h1s.append(l)
        self.assertEqual(len(h1s), 1, f"README should have exactly 1 H1 title, got {h1s}")
        ver = str(self.meta["version"])
        self.assertIn(f"`v{ver}`", self.readme)
        self.assertIn(">=4.30.4", self.readme)
        self.assertNotIn(">=4.24", self.readme)
        # Historical update blocks must not be dumped at the top of README
        self.assertNotIn("**v0.5.0 更新**", self.readme)
        self.assertNotIn("**v0.6.0 更新", self.readme)

    def test_no_personal_or_hardcoded_machine_values(self) -> None:
        for kw in ("星澜", "澜澜", "2394211873", "3909610392", "751966140", "gemini_relay_source", "starryapi", r"D:\QQbot", "XingLan_Space"):
            self.assertNotIn(kw, self.readme, f"README contains personal string {kw}")
        # schema default for avatar vision provider must be empty (opt-in only)
        self.assertEqual(self.schema["avatar_vision_provider_id"]["default"], "")

    def test_all_switch_names_ending_in_enabled_exist_in_schema(self) -> None:
        refs = set(re.findall(r"`([a-z0-9_]+_enabled)`", self.readme))
        missing = sorted(r for r in refs if r not in self.schema)
        self.assertEqual(missing, [], f"README references non-existent *_enabled schema keys: {missing}")

    def test_all_22_default_and_7_admin_tools_documented(self) -> None:
        expected_default = {
            # main.py static tools (8)
            "qq_poke", "qq_react", "qq_recall", "qq_avatar", "qq_like", "qq_like_info", "qq_emoji_likes", "qq_forward",
            # v0.5 tier-1 & tier-2 (8)
            "qq_group_info", "qq_group_files", "qq_account_lists", "qq_set_status",
            "qq_dice_rps", "qq_send_face", "qq_send_forward_pack", "qq_read_forward",
            # vault consolidated (1)
            "qq_file_vault",
            # group identity (4)
            "qq_group_member_identity", "qq_group_admin_list", "qq_group_member_birthday", "qq_group_upcoming_birthdays",
            # profile card (1)
            "qq_profile_card",
        }
        expected_admin = {
            "qq_group_admin_mod", "qq_group_manage", "qq_group_notice_essence",
            "qq_group_file_manage", "qq_profile_manage", "qq_request_manage", "qq_qzone_post",
        }
        self.assertEqual(len(expected_default), 22)
        for t in sorted(expected_default | expected_admin):
            self.assertIn(f"`{t}`", self.readme, f"Tool {t} missing from README")


class PackageLayoutTests(unittest.TestCase):
    def test_package_zip_has_top_level_plugin_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "pkg.zip"
            out, count = package_plugin.build_zip(target)
            self.assertTrue(out.is_file())
            self.assertGreater(count, 10)
            with zipfile.ZipFile(out) as zf:
                names = zf.namelist()
            for n in names:
                self.assertTrue(n.startswith("astrbot_plugin_better_qq_chat/"), f"bad zip entry path: {n}")
            self.assertIn("astrbot_plugin_better_qq_chat/metadata.yaml", names)
            self.assertIn("astrbot_plugin_better_qq_chat/views/suite/index.html", names)
            self.assertFalse(any(n.startswith("astrbot_plugin_better_qq_chat/data/") for n in names))
            self.assertFalse(any(n.startswith("astrbot_plugin_better_qq_chat/tests/") for n in names))


if __name__ == "__main__":
    unittest.main()
