"""Fetch forward content via OneBot actions with LRU/TTL cache and single-flight deduplication."""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable

from astrbot import logger

from .parser import ForwardPayload, parse_get_forward_response, parse_message_response_forward_ids

LOG = "[ForwardReader]"


class ForwardFetcher:
    def __init__(
        self,
        *,
        cache_size: int = 300,
        cache_ttl: float = 7200.0,
        timeout_seconds: float = 4.0,
        max_network_calls: int = 6,
        now_func: Callable[[], float] | None = None,
    ) -> None:
        self.cache_size = max(10, int(cache_size))
        self.cache_ttl = max(30.0, float(cache_ttl))
        self.timeout_seconds = max(1.0, float(timeout_seconds))
        self.max_network_calls = max(1, int(max_network_calls))
        self._now = now_func or time.time
        self._cache: OrderedDict[str, tuple[float, ForwardPayload]] = OrderedDict()
        self._inflight: dict[str, asyncio.Task[ForwardPayload]] = {}
        self._lock = asyncio.Lock()

        # stats (for diagnostics)
        self.stats = {
            "fetch_calls": 0,
            "fetch_success": 0,
            "fetch_failed": 0,
            "cache_hits": 0,
            "inflight_joined": 0,
        }

    @staticmethod
    def resolve_call_action(event: Any) -> Callable[..., Awaitable[Any]] | None:
        if event is None:
            return None
        bot = getattr(event, "bot", None)
        # Primary: AstrBot aiocqhttp event.bot is CQHttp instance with .api.call_action
        api = getattr(bot, "api", None)
        ca = getattr(api, "call_action", None)
        if callable(ca):
            return ca
        # Fallback: direct bot.call_action (used by some wrappers/tests)
        ca2 = getattr(bot, "call_action", None)
        if callable(ca2):
            return ca2
        return None

    async def _call_action_safe(self, call_action: Callable[..., Awaitable[Any]], action: str, **params: Any) -> dict[str, Any] | None:
        """Call OneBot action with timeout; tolerate ActionFailed/exception shapes."""
        try:
            ret = await asyncio.wait_for(call_action(action, **params), timeout=self.timeout_seconds)
            if isinstance(ret, dict):
                return ret
            return None
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{LOG} {action} failed params={ {k: str(v)[:40] for k, v in params.items()} } err={type(exc).__name__}: {exc}")
            return None

    async def fetch_forward(self, forward_id: str, event: Any = None, *, outer_message_id: str = "") -> ForwardPayload:
        fid = str(forward_id or "").strip()
        if not fid:
            return ForwardPayload(ok=False, error="missing_forward_id")
        now = self._now()

        async with self._lock:
            entry = self._cache.get(fid)
            if entry:
                ts, payload = entry
                if now - ts <= self.cache_ttl:
                    self._cache.move_to_end(fid)
                    self.stats["cache_hits"] += 1
                    return payload
                self._cache.pop(fid, None)
            infl = self._inflight.get(fid)
            if infl is None:
                task = asyncio.create_task(self._do_fetch(fid, event, outer_message_id))
                self._inflight[fid] = task
                infl = task
                created = True
            else:
                created = False
                self.stats["inflight_joined"] += 1

        try:
            return await asyncio.shield(infl)
        finally:
            if created:
                async with self._lock:
                    self._inflight.pop(fid, None)

    async def _do_fetch(self, fid: str, event: Any, outer_message_id: str) -> ForwardPayload:
        self.stats["fetch_calls"] += 1
        call_action = self.resolve_call_action(event)
        payload: ForwardPayload | None = None

        if call_action is not None:
            # 1) Direct get_forward_msg with id and message_id (NapCat accepts message_id || id)
            for params in ({"id": fid, "message_id": fid}, {"id": fid}):
                ret = await self._call_action_safe(call_action, "get_forward_msg", **params)
                p = parse_get_forward_response(ret, fid)
                if p.ok:
                    payload = p
                    break

            # 2) Fallback: get_msg on outer message to inspect inline forward content
            if payload is None and outer_message_id:
                ret_msg = await self._call_action_safe(call_action, "get_msg", message_id=outer_message_id)
                _ids, inline_nodes = parse_message_response_forward_ids(ret_msg)
                if inline_nodes:
                    payload = ForwardPayload(forward_id=fid, ok=True, nodes=inline_nodes)

        result = payload or ForwardPayload(forward_id=fid, ok=False, error="unavailable_or_expired")

        async with self._lock:
            self._cache[fid] = (self._now(), result)
            self._cache.move_to_end(fid)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        if result.ok:
            self.stats["fetch_success"] += 1
        else:
            self.stats["fetch_failed"] += 1
        return result

    async def get_msg_forward_ids(self, event: Any, message_id: str) -> tuple[list[str], list[ForwardPayload]]:
        """Fetch a referenced message via get_msg and collect its embedded forward ids / inline content."""
        call_action = self.resolve_call_action(event)
        if call_action is None or not message_id:
            return [], []
        ret = await self._call_action_safe(call_action, "get_msg", message_id=message_id)
        fids, inline_nodes = parse_message_response_forward_ids(ret)
        payloads: list[ForwardPayload] = []
        if inline_nodes and fids:
            # inline nodes were fully parsed by NapCat for the outer message
            payloads.append(ForwardPayload(forward_id=fids[0], ok=True, nodes=inline_nodes))
            remaining_fids = fids[1:]
        else:
            remaining_fids = fids
        for fid in remaining_fids[:self.max_network_calls]:
            payloads.append(await self.fetch_forward(fid, event=event))
        return fids, payloads

    def clear_cache(self) -> None:
        self._cache.clear()
        self._inflight.clear()
