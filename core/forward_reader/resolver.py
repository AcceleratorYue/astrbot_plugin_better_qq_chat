"""Resolve ForwardPayload objects from an event (direct Forward + quoted Forward via get_msg)."""

from __future__ import annotations

from typing import Any

from .fetcher import ForwardFetcher
from .parser import ForwardPayload
from .renderer import collect_forward_ids_from_event, collect_reply_forward_ids_from_event


async def resolve_event_forwards(
    fetcher: ForwardFetcher,
    event: Any,
    *,
    include_reply: bool = True,
) -> tuple[list[ForwardPayload], list[ForwardPayload]]:
    """Return (direct_payloads, quoted_payloads) for the current event."""
    direct_fids = collect_forward_ids_from_event(event)
    quoted_fids, reply_ids = collect_reply_forward_ids_from_event(event) if include_reply else ([], [])

    direct: list[ForwardPayload] = []
    outer_mid = str(getattr(getattr(event, "message_obj", None), "message_id", "") or "")
    for fid in direct_fids[: fetcher.max_network_calls]:
        p = await fetcher.fetch_forward(fid, event=event, outer_message_id=outer_mid)
        direct.append(p)

    quoted: list[ForwardPayload] = []
    seen = {p.forward_id for p in direct}
    # 1) embedded chain inside Reply
    for fid in quoted_fids:
        if fid in seen:
            continue
        seen.add(fid)
        quoted.append(await fetcher.fetch_forward(fid, event=event))

    # 2) Reply only has an id (Napcat reply without inline forward chain): use get_msg to discover embedded forwards
    already_checked_rids = set()
    for rid in reply_ids[:2]:
        if rid in already_checked_rids:
            continue
        already_checked_rids.add(rid)
        fids, payloads = await fetcher.get_msg_forward_ids(event, rid)
        for p in payloads:
            if p.forward_id and p.forward_id not in seen:
                seen.add(p.forward_id)
                quoted.append(p)
        # if get_msg returned forward ids but fetcher returned inline without ids, still fine
    return direct, quoted
