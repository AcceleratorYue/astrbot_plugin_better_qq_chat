"""Read-only QQ group info, group files and account list queries (v0.5 tier-1)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

try:
    from .onebot import call_action
except ImportError:  # pragma: no cover
    from core.onebot import call_action  # type: ignore

LOG = "[better_qq_chat.group_info]"


def is_owner_qq(event: Any, owner_qq_list: list[str] | None) -> bool:
    owners = {str(x).strip() for x in (owner_qq_list or []) if str(x).strip()}
    if not owners:
        # If no owner configured, fall back to AstrBot admins only
        try:
            return bool(event.is_admin())
        except Exception:  # noqa: BLE001
            return False
    try:
        return str(event.get_sender_id() or "") in owners
    except Exception:  # noqa: BLE001
        return False


def is_cross_group_allowed(event: Any, target_gid: str, owner_qq_list: list[str] | None, cross_group_owner_only: bool = True) -> bool:
    cur_gid = str(event.get_group_id() or "")
    if not target_gid or target_gid == cur_gid:
        return True
    if is_owner_qq(event, owner_qq_list):
        return True
    if not cross_group_owner_only:
        try:
            return bool(event.is_admin())
        except Exception:  # noqa: BLE001
            return False
    return False


def _fmt_ts(ts: Any) -> str:
    try:
        t = int(float(ts or 0))
        if t <= 0:
            return ""
        return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        return ""


async def _safe_call(event: Any, action: str, **params: Any) -> tuple[Any | None, str]:
    try:
        ret = await call_action(event, action, **params)
        return ret, ""
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:80]


def _target_group(event: Any, group_id: str) -> str:
    gid = str(group_id or "").strip()
    if gid:
        return gid
    return str(event.get_group_id() or "")


async def tool_group_info_handler(
    plugin: Any,
    event: Any,
    section: str = "overview",
    group_id: str = "",
    limit: int = 10,
) -> str:
    if not plugin._bool("group_info_tool_enabled", True):
        return "群资料查询功能未开启。"
    gid = _target_group(event, group_id)
    if not gid:
        return "未找到目标群号（请在群内使用或指定 group_id）。"
    owner_list = plugin._cfg("owner_qq_list", []) or []
    cross_owner_only = plugin._bool("cross_group_query_owner_only", True)
    if not is_cross_group_allowed(event, gid, owner_list, cross_owner_only):
        return "权限不足：跨群查询仅限主人 QQ。"

    try:
        lim = max(1, min(30, int(limit or 10)))
    except Exception:  # noqa: BLE001
        lim = 10
    sec = str(section or "overview").strip().lower()
    valid = ("overview", "notices", "essence", "honor", "shut_list", "all")
    if sec not in valid:
        return f"未知 section={sec}，可选：{', '.join(valid)}"

    out: list[str] = [f"【群 {gid} 信息 · {sec}】"]

    if sec in ("overview", "all"):
        info, err1 = await _safe_call(event, "get_group_info", group_id=gid)
        if info is None:
            info, err2 = await _safe_call(event, "get_group_detail_info", group_id=gid)
        if isinstance(info, dict):
            name = info.get("group_name") or info.get("groupName") or ""
            m_cnt = info.get("member_count") or info.get("memberNum") or "?"
            mx = info.get("max_member_count") or info.get("maxMemberNum") or "?"
            shut = info.get("group_all_shut", 0)
            shut_txt = "全员禁言中" if shut == -1 or shut == 1 or shut is True else "正常发言"
            line = f"- 群资料：{name}（{gid}），人数 {m_cnt}/{mx}，状态：{shut_txt}"
            out.append(line)
        else:
            out.append(f"- 群基本资料获取失败：{err1}")

        at_all, _ = await _safe_call(event, "get_group_at_all_remain", group_id=gid)
        if isinstance(at_all, dict):
            out.append(f"- @全体剩余次数：群 {at_all.get('remain_at_all_count_for_group', '?')} / 本号 {at_all.get('remain_at_all_count_for_uin', '?')}")

    if sec in ("overview", "notices", "all"):
        notices, n_err = await _safe_call(event, "_get_group_notice", group_id=gid)
        if isinstance(notices, list) and notices:
            show = notices[-lim:] if sec == "notices" else notices[-1:]
            out.append(f"- 群公告（显示 {len(show)} / 共 {len(notices)} 条）：")
            for n in show:
                txt = str((n.get("message") or {}).get("text") or n.get("text") or "")[:500].replace("\n", " ")
                imgs = (n.get("message") or {}).get("images") or (n.get("message") or {}).get("image") or []
                ptime = _fmt_ts(n.get("publish_time") or n.get("time"))
                out.append(f"  · [{ptime}] {txt}" + (" [含图]" if imgs else "") + f"（ID {n.get('notice_id', '')}）")
        elif sec != "overview" or n_err:
            out.append(f"- 群公告：暂无或获取失败（{n_err or '空列表'}）")

    if sec in ("essence", "all"):
        ess, e_err = await _safe_call(event, "get_essence_msg_list", group_id=gid)
        if isinstance(ess, list):
            out.append(f"- 精华消息（最新 {min(lim, len(ess))} / 共 {len(ess)} 条）：")
            for m in ess[:lim]:
                sn = (m.get("sender_nick") or m.get("sender_name") or m.get("user_id") or "?")
                t = str(m.get("content") or m.get("text") or "")[:120].replace("\n", " ")
                if isinstance(m.get("message"), list):
                    t = " ".join(str(x.get("data", {}).get("text") or "[图片]") if isinstance(x, dict) else str(x) for x in m["message"])[:120]
                out.append(f"  · [{_fmt_ts(m.get('msg_time'))}] {sn}：{t}（ID {m.get('message_id', '')}）")
        else:
            out.append(f"- 精华消息获取失败：{e_err}")

    if sec in ("honor", "all"):
        hon, h_err = await _safe_call(event, "get_group_honor_info", group_id=gid, type="all")
        if isinstance(hon, dict):
            out.append("- 群荣誉：")
            labels = (
                ("current_talkative", "当前龙王"),
                ("performer_list", "群聊之火"),
                ("legend_list", "群聊炽焰"),
                ("emotion_list", "快乐源泉"),
                ("strong_newbie_list", "冒尖小春笋"),
            )
            for key, label in labels:
                v = hon.get(key)
                if isinstance(v, dict) and v.get("nickname"):
                    out.append(f"  · {label}：{v.get('nickname')}")
                elif isinstance(v, list) and v:
                    names = [str(x.get("nickname") or x.get("name") or "") for x in v[:3] if isinstance(x, dict)]
                    out.append(f"  · {label}：{'、'.join(n for n in names if n) or f'{len(v)} 人'}")
        else:
            out.append(f"- 群荣誉获取失败：{h_err}")

    if sec in ("shut_list", "all"):
        sh, s_err = await _safe_call(event, "get_group_shut_list", group_id=gid)
        if isinstance(sh, list):
            out.append(f"- 当前被禁言成员（{len(sh)} 人）：")
            for x in sh[:lim]:
                st = x.get("shut_up_time") or x.get("shut_up_timestamp") or 0
                out.append(f"  · {x.get('nickname', '?')}（{x.get('user_id')}），解禁时间 {st}（Unix 秒）")
        else:
            out.append(f"- 禁言名单获取失败：{s_err}")

    res = "\n".join(out)
    return res[:5000]


async def tool_group_files_handler(
    plugin: Any,
    event: Any,
    action: str = "root",
    folder_id: str = "",
    file_id: str = "",
    busid: int | None = None,
    group_id: str = "",
) -> str:
    if not plugin._bool("group_files_tool_enabled", True):
        return "群文件查询功能未开启。"
    gid = _target_group(event, group_id)
    if not gid:
        return "未找到目标群号。"
    owner_list = plugin._cfg("owner_qq_list", []) or []
    if not is_cross_group_allowed(event, gid, owner_list, plugin._bool("cross_group_query_owner_only", True)):
        return "权限不足：跨群查询仅限主人 QQ。"

    act = str(action or "root").strip().lower()
    out = [f"【群 {gid} 文件 · {act}】"]

    if act == "root":
        info, _ = await _safe_call(event, "get_group_file_system_info", group_id=gid)
        if isinstance(info, dict):
            used = int(info.get("used_space") or 0) / 1024 / 1024
            total = int(info.get("total_space") or 0) / 1024 / 1024
            out.append(f"- 容量：已用 {used:.1f}MB / 共 {total:.0f}MB，文件数 {info.get('file_count', '?')}")
        ret, err = await _safe_call(event, "get_group_root_files", group_id=gid)
        if ret is None and not err:
            ret, err = await _safe_call(event, "get_group_root_files", group_id=int(gid) if gid.isdigit() else gid)
        if isinstance(ret, dict):
            folders = ret.get("folders") or []
            files = ret.get("files") or []
        elif isinstance(ret, list):
            folders, files = [], ret
        else:
            return f"获取群文件根目录失败：{err or '无返回'}"

        out.append(f"- 子文件夹（{len(folders)}）：")
        for f in folders[:20]:
            out.append(f"  · {f.get('folder_name') or f.get('name')}（folder_id={f.get('folder_id') or f.get('id')}，{f.get('file_count', '?')} 项）")
        out.append(f"- 文件（显示前 20 / 共 {len(files)}）：")
        for f in files[:20]:
            size_kb = int(f.get('file_size') or f.get('size') or 0) / 1024
            out.append(
                f"  · {f.get('file_name') or f.get('name')}（{size_kb:.0f}KB，上传者 {f.get('uploader_name') or f.get('uploader') or '?'}）"
                f" [file_id={f.get('file_id') or f.get('id')}, busid={f.get('busid', '')}]"
            )
        out.append("提示：进入子文件夹用 action='folder' 传 folder_id；取下载链接用 action='url' 传 file_id。")
        return "\n".join(out)[:5000]

    if act == "folder":
        fid = str(folder_id or "").strip()
        if not fid:
            return "查询子文件夹需要传入 folder_id。"
        ret, err = await _safe_call(event, "get_group_files_by_folder", group_id=gid, folder_id=fid)
        files = ret.get("files") if isinstance(ret, dict) else ret
        if not isinstance(files, list):
            return f"获取文件夹内容失败：{err or '无返回'}"
        out.append(f"- 文件数 {len(files)}（显示前 30）：")
        for f in files[:30]:
            size_kb = int(f.get('file_size') or f.get('size') or 0) / 1024
            out.append(f"  · {f.get('file_name') or f.get('name')}（{size_kb:.0f}KB）[file_id={f.get('file_id') or f.get('id')}, busid={f.get('busid', '')}]")
        return "\n".join(out)[:5000]

    if act == "url":
        fid = str(file_id or "").strip()
        if not fid:
            return "获取下载链接需要传入 file_id。"
        params: dict[str, Any] = {"group_id": gid, "file_id": fid}
        if busid:
            params["busid"] = int(busid)
        ret, err = await _safe_call(event, "get_group_file_url", **params)
        url = ""
        if isinstance(ret, dict):
            url = str(ret.get("url") or "")
        elif isinstance(ret, str):
            url = ret
        if not url:
            return f"获取下载链接失败：{err or '返回为空'}"
        return (
            "\n".join(out)
            + f"\n- file_id={fid} 临时下载直链：\n{url}\n（链接有时效，请尽快使用；下载后如需查看文本可交给文件读取/OCR 模块。）"
        )
    return "未知 action，可选：root / folder / url。"


async def tool_account_lists_handler(
    plugin: Any,
    event: Any,
    kind: str = "groups",
    keyword: str = "",
) -> str:
    if not plugin._bool("account_lists_tool_enabled", True):
        return "账号列表查询功能未开启。"
    owner_list = plugin._cfg("owner_qq_list", []) or []
    if not is_owner_qq(event, owner_list):
        return "权限不足：好友/群列表查询仅允许主人 QQ 调用（隐私保护）。"

    k = str(kind or "groups").strip().lower()
    kw = str(keyword or "").strip().lower()
    if k == "friends":
        ret, err = await _safe_call(event, "get_friend_list")
        if not isinstance(ret, list):
            return f"获取好友列表失败：{err or '无返回'}"
        items = []
        for f in ret:
            qq = str(f.get("user_id") or "")
            nick = str(f.get("nickname") or "")
            remark = str(f.get("remark") or "")
            if kw and kw not in qq.lower() and kw not in nick.lower() and kw not in remark.lower():
                continue
            items.append(f"{nick}（{qq}）" + (f" 备注:{remark}" if remark else ""))
        head = f"【好友列表】匹配 {len(items)} / 共 {len(ret)} 人（最多显示 40）"
        return head + "\n" + "\n".join(f"- {x}" for x in items[:40]) if items else head + "\n无匹配好友。"

    ret, err = await _safe_call(event, "get_group_list")
    if not isinstance(ret, list):
        return f"获取群列表失败：{err or '无返回'}"
    items = []
    for g in ret:
        gid = str(g.get("group_id") or "")
        gname = str(g.get("group_name") or "")
        if kw and kw not in gid.lower() and kw not in gname.lower():
            continue
        items.append(f"{gname}（{gid}，{g.get('member_count', '?')}人）")
    head = f"【已加群列表】匹配 {len(items)} / 共 {len(ret)} 个群（最多显示 40）"
    return head + "\n" + "\n".join(f"- {x}" for x in items[:40]) if items else head + "\n无匹配群。"
