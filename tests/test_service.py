import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PLUGINS_DIR = ROOT.parent
if str(PLUGINS_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGINS_DIR))

from astrbot.core.star.plugin_service import PluginServiceRegistry
from astrbot.core.star.star import StarMetadata
from astrbot.core.utils.plugin_scope import plugin_scope

import astrbot_plugin_better_qq_chat.main as bq_main  # type: ignore
from astrbot_plugin_better_qq_chat.service_protocol import service_contract  # type: ignore
from typing import Protocol


@service_contract("poke-responder")
class _FakePokeProto(Protocol):
    async def is_active(self) -> bool: ...


class _FakePokeImpl:
    def __init__(self, active: bool) -> None:
        self.active = active

    async def is_active(self) -> bool:
        return self.active


class BetterQQChatServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_service_provide_and_consume_poke(self) -> None:
        reg = PluginServiceRegistry()
        bq_meta = StarMetadata(author="AcceleratorYue", name="astrbot_plugin_better_qq_chat", version="0.3.0")
        poke_meta = StarMetadata(author="木有知", name="astrbot_plugin_poke_to_llm", version="2.4.0")

        class FakeCtx:
            service = reg
            def get_registered_star(self, name): return None

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(bq_main.StarTools, "get_data_dir", return_value=Path(tmp)):
                plugin = bq_main.BetterQQChatPlugin(FakeCtx(), {"poke_back_enabled": True})
        with plugin_scope(bq_meta.plugin_id), reg._lifecycle(bq_meta):
            await plugin.initialize()
        h = await reg.require("acceleratoryue/astrbot_plugin_better_qq_chat", "qq-chat", timeout=0)
        self.assertTrue(await h.is_poke_back_enabled())

        with plugin_scope(poke_meta.plugin_id), reg._lifecycle(poke_meta):
            reg.provide((_FakePokeProto, _FakePokeImpl(True)))
        await asyncio.sleep(0.02)
        self.assertTrue(await plugin._other_poke_responder_active_async())


if __name__ == "__main__":
    unittest.main()
