"""High-privilege QQ admin tools (Tier-3). ALL disabled by default (0 tools registered when off).

Security layers:
1) master switch admin_ops_master_enabled AND per-tool switch must be True;
2) runtime role check (owner_qq_list only for critical ops, admin/owner for group mod ops);
3) dangerous actions require confirm=True else return preview without executing;
4) protected users (owner QQ, Bot self) never targeted by ban/kick;
5) audit log every attempt (including denied ones).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

try:
    from .onebot import call_action, is_group_manager
except ImportError:  # pragma: no cover
    from core.onebot import call_action, is_group_manager  # type: ignore

try:
    from .group_info import is_owner_qq
except ImportError:  # pragma: no cover
    from core.group_info import is_owner_qq  # type: ignore


def _audit(plugin: Any, tool: str, event: Any, params: dict[str, Any], ok: bool, note: str = "") -> None:
    try:
        plugin._audit(
            "admin_ops",
            {
                "tool": tool,
                "operator": str(event.get_sender_id() or ""),
                "group": str(event.get_group_id() or ""),
                "params": {k: (str(v)[:80] if not str(k).lower() in ("key", "token") else "***") for k, v in params.items()},
                "ok": ok,
                "note": note[:200],
            },
        )
    except Exception:  # noqa: BLE001
        pass


def _check_switch(plugin: Any, sub_switch: str) -> bool:
    return bool(plugin._bool("admin_ops_master_enabled", False) and plugin._bool(sub_switch, False))


async def _auth_check(plugin: Any, event: Any, *, owner_only: bool = False, group_id: str = "") -> tuple[bool, str]:
    owners = plugin._cfg("owner_qq_list", []) or []
    if owner_only:
        if is_owner_qq(event, owners):
            return True, ""
        _audit(plugin, "auth", event, {"mode": "owner_only"}, False, "非主人调用被拒")
        return False, "权限不足：此操作仅限主人 QQ（owner_qq_list）执行。"
    if await is_group_manager(event, str(event.get_sender_id() or "")):
        # If not owner, restrict cross-group group_id to current group
        cur_g = str(event.get_group_id() or "")
        if group_id and cur_g and str(group_id) != cur_g and not is_owner_qq(event, owners):
            return False, "非主人管理员只能操作当前所在群。"
        return True, ""
    _audit(plugin, "auth", event, {}, False, "非管理员调用被拒")
    return False, "权限不足：需要管理员权限。"


def _is_protected_target(plugin: Any, event: Any, target_uid: str) -> bool:
    t = str(target_uid or "").strip()
    if not t:
        return False
    if t == str(event.get_self_id() or ""):
        return True
    owners = {str(x).strip() for x in (plugin._cfg("owner_qq_list", []) or []) if str(x).strip()}
    return t in owners


def _safe_local_path(p: str) -> str | None:
    """Only allow local files inside AstrBot data directory (same rule as packer, broadened to data/)."""
    path = Path(str(p or "").strip())
    if not path.is_absolute():
        path = Path.cwd() / path
    try:
        resolved = path.resolve()
    except Exception:  # noqa: BLE001
        return None
    if not resolved.is_file():
        return None
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_path
        base = Path(get_astrbot_path()).resolve() / "data"
    except Exception:  # noqa: BLE001
        base = (Path.cwd() / "data").resolve()
    try:
        resolved.relative_to(base)
        return str(resolved)
    except Exception:  # noqa: BLE001
        return None


async def group_admin_mod(plugin: Any, event: Any, action: str, user_id: str = "", duration: int = 60, group_id: str = "", enable: bool = False, confirm: bool = False) -> str:
    tool = "qq_group_admin_mod"
    if not _check_switch(plugin, "admin_mod_tool_enabled"):
        return f"{tool} 未开启。"
    gid = str(group_id or event.get_group_id() or "").strip()
    act = str(action or "").strip().lower()
    ok, msg = await _auth_check(plugin, event, owner_only=(act == "admin"), group_id=gid)
    if not ok:
        return msg

    if act in ("ban", "kick") and _is_protected_target(plugin, event, user_id):
        _audit(plugin, tool, event, {"action": act, "uid": user_id}, False, "保护目标拦截")
        return "安全保护：禁止对主人 QQ 或 Bot 自身执行禁言/踢人。"

    try:
        if act == "ban":
            max_ban = int(plugin._cfg("admin_ban_max_seconds", 604800) or 604800)
            d = max(0, min(max_ban, int(duration)))
            if not confirm:
                return f"【待确认】准备将用户 {user_id} 在群 {gid} 禁言 {d} 秒。如确认请再次调用并传 confirm=true。"
            await call_action(event, "set_group_ban", group_id=gid, user_id=str(user_id), duration=d)
            _audit(plugin, tool, event, {"action": act, "gid": gid, "uid": user_id, "duration": d}, True)
            return f"已对 {user_id} 执行禁言 {d} 秒。"
        if act == "whole_ban":
            if not confirm:
                return f"【待确认】准备{'开启' if enable else '关闭'}群 {gid} 的全员禁言。如确认请传 confirm=true。"
            await call_action(event, "set_group_whole_ban", group_id=gid, enable=bool(enable))
            _audit(plugin, tool, event, {"action": act, "gid": gid, "enable": enable}, True)
            return f"已{'开启' if enable else '关闭'}群 {gid} 全员禁言。"
        if act == "kick":
            if not confirm:
                return f"【待确认】准备将成员 {user_id} 移出群 {gid}。如确认请传 confirm=true。"
            await call_action(event, "set_group_kick", group_id=gid, user_id=str(user_id))
            _audit(plugin, tool, event, {"action": act, "gid": gid, "uid": user_id}, True)
            return f"已将成员 {user_id} 移出群 {gid}。"
        if act == "admin":
            await call_action(event, "set_group_admin", group_id=gid, user_id=str(user_id), enable=bool(enable))
            _audit(plugin, tool, event, {"action": act, "gid": gid, "uid": user_id, "enable": enable}, True)
            return f"已{'设置' if enable else '取消'}用户 {user_id} 的群管理员身份。"
    except Exception as exc:  # noqa: BLE001
        _audit(plugin, tool, event, {"action": act}, False, str(exc))
        return f"执行失败：{exc}"
    return "未知 action，可选：ban / whole_ban / kick / admin。"


async def group_manage(plugin: Any, event: Any, action: str, value: str = "", user_id: str = "", file: str = "", group_id: str = "") -> str:
    tool = "qq_group_manage"
    if not _check_switch(plugin, "group_manage_tool_enabled"):
        return f"{tool} 未开启。"
    gid = str(group_id or event.get_group_id() or "").strip()
    ok, msg = await _auth_check(plugin, event, group_id=gid)
    if not ok:
        return msg
    act = str(action or "").strip().lower()
    try:
        if act == "name":
            if not str(value or "").strip():
                return "新群名不能为空。"
            await call_action(event, "set_group_name", group_id=gid, group_name=str(value).strip()[:60])
            _audit(plugin, tool, event, {"action": act, "value": value}, True)
            return f"已将群 {gid} 名称修改为：{str(value)[:60]}"
        if act == "portrait":
            fp = _safe_local_path(file)
            if not fp:
                return "群头像文件必须位于 AstrBot data 目录内。"
            await call_action(event, "set_group_portrait", group_id=gid, file=fp)
            _audit(plugin, tool, event, {"action": act, "file": fp}, True)
            return "已更新群头像。"
        if act == "card":
            await call_action(event, "set_group_card", group_id=gid, user_id=str(user_id), card=str(value or "")[:40])
            _audit(plugin, tool, event, {"action": act, "uid": user_id, "card": value}, True)
            return f"已修改成员 {user_id} 的群名片为「{str(value)[:40]}」。"
        if act == "title":
            await call_action(event, "set_group_special_title", group_id=gid, user_id=str(user_id), special_title=str(value or "")[:20])
            _audit(plugin, tool, event, {"action": act, "uid": user_id, "title": value}, True)
            return f"已设置成员 {user_id} 专属头衔为「{str(value)[:20]}」。"
    except Exception as exc:  # noqa: BLE001
        _audit(plugin, tool, event, {"action": act}, False, str(exc))
        return f"执行失败：{exc}"
    return "未知 action，可选：name / portrait / card / title。"


async def notice_essence(plugin: Any, event: Any, action: str, content: str = "", notice_id: str = "", message_id: str = "", message_seq: str = "", group_id: str = "", confirm: bool = False) -> str:
    tool = "qq_group_notice_essence"
    if not _check_switch(plugin, "notice_essence_tool_enabled"):
        return f"{tool} 未开启。"
    gid = str(group_id or event.get_group_id() or "").strip()
    act = str(action or "").strip().lower()
    ok, msg = await _auth_check(plugin, event, group_id=gid)
    if not ok:
        return msg
    try:
        if act == "notice_send":
            c = str(content or "").strip()[:500]
            if not c:
                return "公告内容不能为空。"
            if not confirm:
                return f"【待确认】准备在群 {gid} 发布公告：\n{c}\n确认请传 confirm=true。"
            await call_action(event, "_send_group_notice", group_id=gid, content=c)
            _audit(plugin, tool, event, {"action": act, "content": c[:80]}, True)
            return "群公告已发布。"
        if act == "notice_del":
            if not notice_id:
                return "删除公告必须传 notice_id。"
            if not confirm:
                return f"【待确认】准备删除群 {gid} 的公告 {notice_id}。确认请传 confirm=true。"
            await call_action(event, "_del_group_notice", group_id=gid, notice_id=str(notice_id))
            _audit(plugin, tool, event, {"action": act, "notice_id": notice_id}, True)
            return "指定群公告已删除。"
        if act == "essence_set":
            if not message_id:
                return "设精华需要 message_id。"
            await call_action(event, "set_essence_msg", message_id=message_id)
            _audit(plugin, tool, event, {"action": act, "mid": message_id}, True)
            return f"已将消息 {message_id} 设为群精华。"
        if act == "essence_del":
            if not (message_id or message_seq):
                return "取消精华需要 message_id 或 message_seq。"
            params: dict[str, Any] = {"group_id": gid}
            if message_id:
                params["message_id"] = message_id
            if message_seq:
                params["msg_seq"] = str(message_seq)
            await call_action(event, "delete_essence_msg", **params)
            _audit(plugin, tool, event, {"action": act, "mid": message_id}, True)
            return "已取消该消息群精华。"
        if act == "todo":
            if not (message_id or message_seq):
                return "设置群待办需要 message_id 或 message_seq。"
            params = {"group_id": gid}
            if message_id:
                params["message_id"] = str(message_id)
            if message_seq:
                params["message_seq"] = str(message_seq)
            await call_action(event, "set_group_todo", **params)
            _audit(plugin, tool, event, {"action": act}, True)
            return "已设置群待办。"
    except Exception as exc:  # noqa: BLE001
        _audit(plugin, tool, event, {"action": act}, False, str(exc))
        return f"执行失败：{exc}"
    return "未知 action，可选：notice_send / notice_del / essence_set / essence_del / todo。"


async def group_file_manage(plugin: Any, event: Any, action: str, file: str = "", name: str = "", file_id: str = "", folder_id: str = "", busid: int | None = None, group_id: str = "", confirm: bool = False) -> str:
    tool = "qq_group_file_manage"
    if not _check_switch(plugin, "group_file_manage_tool_enabled"):
        return f"{tool} 未开启。"
    gid = str(group_id or event.get_group_id() or "").strip()
    act = str(action or "").strip().lower()
    # File upload/delete only owner QQ by default (privacy & external link safety)
    ok, msg = await _auth_check(plugin, event, owner_only=True, group_id=gid)
    if not ok:
        return msg
    try:
        if act == "upload":
            fp = _safe_local_path(file)
            if not fp:
                return "上传文件必须位于 AstrBot data 目录内。"
            fname = str(name or Path(fp).name)[:120]
            params: dict[str, Any] = {"group_id": gid, "file": fp, "name": fname}
            if folder_id:
                params["folder"] = str(folder_id)
            await call_action(event, "upload_group_file", **params)
            _audit(plugin, tool, event, {"action": act, "name": fname}, True)
            return f"群文件 {fname} 上传请求已提交。"
        if act == "folder":
            if not str(name or "").strip():
                return "文件夹名称不能为空。"
            await call_action(event, "create_group_file_folder", group_id=gid, name=str(name)[:50], folder_name=str(name)[:50])
            _audit(plugin, tool, event, {"action": act, "name": name}, True)
            return f"已创建群文件夹 {name}。"
        if act == "delete":
            if not file_id:
                return "删除群文件需要 file_id。"
            if not confirm:
                return f"【待确认】准备删除群 {gid} 中 file_id={file_id} 的文件。确认请传 confirm=true。"
            params = {"group_id": gid, "file_id": str(file_id)}
            if busid:
                params["busid"] = int(busid)
            await call_action(event, "delete_group_file", **params)
            _audit(plugin, tool, event, {"action": act, "file_id": file_id}, True)
            return "指定群文件已删除。"
    except Exception as exc:  # noqa: BLE001
        _audit(plugin, tool, event, {"action": act}, False, str(exc))
        return f"执行失败：{exc}"
    return "未知 action，可选：upload / folder / delete。"


async def profile_manage(plugin: Any, event: Any, action: str, value: str = "", user_id: str = "", file: str = "") -> str:
    tool = "qq_profile_manage"
    if not _check_switch(plugin, "profile_manage_tool_enabled"):
        return f"{tool} 未开启。"
    ok, msg = await _auth_check(plugin, event, owner_only=True)
    if not ok:
        return msg
    act = str(action or "").strip().lower()
    ts = __import__("time").time()
    last_ts = float(getattr(plugin, "_profile_manage_last", 0.0) or 0.0)
    if ts - last_ts < 3600 and act != "remark":
        return "资料修改冷却中（最少间隔 1 小时，防止账号风控）。"
    try:
        if act == "nickname":
            nick = str(value or "").strip()[:30]
            if not nick:
                return "昵称不能为空。"
            info = await call_action(event, "get_login_info")
            cur_sig = str((info or {}).get("longNick") or "")
            await call_action(event, "set_qq_profile", nickname=nick, personal_note=cur_sig)
            plugin._profile_manage_last = ts
            _audit(plugin, tool, event, {"action": act, "value": nick}, True)
            return "已修改 Bot 昵称（若旧签名未取到请核对资料卡）。"
        if act == "avatar":
            fp = _safe_local_path(file)
            if not fp:
                return "头像图片必须位于 AstrBot data 目录内。"
            await call_action(event, "set_qq_avatar", file=fp)
            plugin._profile_manage_last = ts
            _audit(plugin, tool, event, {"action": act}, True)
            return "已提交 Bot 头像更换。"
        if act == "remark":
            if not user_id:
                return "修改好友备注需要 user_id。"
            await call_action(event, "set_friend_remark", user_id=str(user_id), remark=str(value or "")[:50])
            _audit(plugin, tool, event, {"action": act, "uid": user_id}, True)
            return f"已修改好友 {user_id} 的备注。"
    except Exception as exc:  # noqa: BLE001
        _audit(plugin, tool, event, {"action": act}, False, str(exc))
        return f"执行失败：{exc}"
    return "未知 action，可选：nickname / avatar / remark。"


async def request_manage(plugin: Any, event: Any, action: str, flag: str = "", approve: bool = True, reason: str = "", confirm: bool = False) -> str:
    tool = "qq_request_manage"
    if not _check_switch(plugin, "request_manage_tool_enabled"):
        return f"{tool} 未开启。"
    ok, msg = await _auth_check(plugin, event, owner_only=True)
    if not ok:
        return msg
    act = str(action or "").strip().lower()
    store = getattr(plugin, "_passive_log_store", None)
    try:
        if act == "list":
            reqs = list(getattr(store, "requests", ()) or [])
            lines = [f"缓存申请 {len(reqs)} 条（最多近 50 条）："]
            for r in reqs[-20:]:
                lines.append(f"- [{r['request_type']}/{r['sub_type']}] 群 {r['group_id'] or '-'} 用户 {r['user_id']} 验证词: {r['comment']} flag={r['flag']}")
            return "\n".join(lines)
        if act in ("friend", "group"):
            if not flag:
                return "处理申请需要准确的 flag（先 action='list' 查看缓存）。"
            if not confirm:
                return f"【待确认】准备{'同意' if approve else '拒绝'}申请 flag={flag}" + (f"（理由：{reason}）" if reason else "") + "。确认请传 confirm=true。"
            api_action = "set_friend_add_request" if act == "friend" else "set_group_add_request"
            params: dict[str, Any] = {"flag": str(flag), "approve": bool(approve)}
            if not approve and reason:
                params["reason"] = str(reason)[:100]
            await call_action(event, api_action, **params)
            _audit(plugin, tool, event, {"action": act, "flag": flag[:30], "approve": approve}, True)
            return f"已{'同意' if approve else '拒绝'}该申请。"
    except Exception as exc:  # noqa: BLE001
        _audit(plugin, tool, event, {"action": act}, False, str(exc))
        return f"执行失败：{exc}"
    return "未知 action，可选：list / friend / group。"


async def qzone_post(plugin: Any, event: Any, content: str = "", image_paths: list[str] | str = "", ugc_right: int = 1, confirm: bool = False) -> str:
    tool = "qq_qzone_post"
    if not _check_switch(plugin, "qzone_post_tool_enabled"):
        return f"{tool} 未开启。"
    ok, msg = await _auth_check(plugin, event, owner_only=True)
    if not ok:
        return msg

    import json
    import time

    imgs_in: list[str] = []
    if isinstance(image_paths, str) and image_paths.strip():
        s = image_paths.strip()
        if s.startswith("["):
            try:
                imgs_in = [str(x) for x in json.loads(s) if str(x).strip()]
            except Exception:  # noqa: BLE001
                imgs_in = [x.strip() for x in s.split(",") if x.strip()]
        else:
            imgs_in = [s]
    elif isinstance(image_paths, list):
        imgs_in = [str(x) for x in image_paths if str(x).strip()]

    safe_imgs: list[str] = []
    for p in imgs_in[:9]:
        sp = _safe_local_path(p)
        if not sp:
            return f"图片路径 {p[:60]} 不在允许的 AstrBot data 目录内。"
        safe_imgs.append(sp)

    # daily hard cap (default max 2 posts/day)
    ts = time.time()
    day_start = ts - (ts % 86400)
    history = [t for t in getattr(plugin, "_qzone_post_times", []) if t >= day_start]
    plugin._qzone_post_times = history
    daily_max = max(1, int(plugin._cfg("qzone_daily_max_posts", 2) or 2))
    if len(history) >= daily_max:
        _audit(plugin, tool, event, {"count": len(history)}, False, "超过每日上限")
        return f"今日说说发布次数已达上限（{daily_max} 条），请明天再发。"
    if int(ugc_right) not in (1, 4, 16, 64, 128):
        return "ugc_right 只允许 1(公开)/4(好友)/16(部分好友)/64(仅自己)/128(部分好友不可见)。"
    if not content and not safe_imgs:
        return "说说文字和图片不能同时为空。"
    if not confirm:
        return f"【待确认】准备在 QQ 空间发布说说（权限 ugc_right={ugc_right}，图片 {len(safe_imgs)} 张）：\n{content[:200]}\n确认请传 confirm=true。"

    params: dict[str, Any] = {"content": str(content or "")[:1000], "ugc_right": int(ugc_right)}
    if safe_imgs:
        params["images"] = safe_imgs
    try:
        ret = await call_action(event, "send_qzone_msg", **params)
        plugin._qzone_post_times = history + [ts]
        _audit(plugin, tool, event, {"len": len(content), "imgs": len(safe_imgs)}, True)
        tid = str((ret or {}).get("tid") or "") if isinstance(ret, dict) else ""
        return "QQ 空间说说发布成功。" + (f"（tid={tid}）" if tid else "")
    except Exception as exc:  # noqa: BLE001
        _audit(plugin, tool, event, {}, False, str(exc))
        return f"发布说说失败：{exc}"
