"""文件仓库的存储层：独立目录、内容去重、JSONL 索引。

行为要点：
- 同一会话同一天内容相同 → 复用已有文件（``_by_hash``）；
- 不同天/不同会话内容相同 → 复用已有 blob（``_blob_index[sha]``）并刷新 mtime，
  避免同一内容在多个日期目录重复落盘；
- 大文件流式哈希/写入（不整文件读入内存）；
- 配额与保留策略：``retention_days`` 过期清理 + ``max_store_bytes`` 超限时按
  最旧文件腾挪（先清过期，再删最旧）；
- 索引重写使用临时文件 + ``os.replace`` 原子替换。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path

import aiohttp

CHUNK = 1024 * 1024
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SESSION_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str, fallback: str = "file") -> str:
    """把任意显示名收成一个安全的 Windows 文件名。"""
    raw = str(name or "").replace("\\", "/")
    raw = raw.rsplit("/", 1)[-1]
    cleaned = _BAD_CHARS.sub("_", raw).strip(" .")
    if not cleaned:
        cleaned = fallback
    stem, ext = os.path.splitext(cleaned)
    stem = (stem or fallback)[:80].strip(" .") or fallback
    ext = ext[:16]
    if stem.upper() in _RESERVED:
        stem = f"_{stem}"
    return f"{stem}{ext}"


def safe_session(umo: str) -> str:
    """把 unified_msg_origin 收成目录名。"""
    value = _SESSION_CHARS.sub("_", str(umo or "").strip()).strip("._-")
    return value or "unknown"


def dir_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


class VaultStore:
    """长期保存聊天附件的仓库。

    目录结构::

        <root>/index.jsonl
        <root>/<session>/<YYYY-MM-DD>/<HHMMSS>_<sender>_<name>
        <root>/.incoming/  写入中的临时文件

    同一个会话同一天里内容相同的文件只落一份；跨天/跨会话的相同内容复用已有
    文件并刷新 mtime（保留期按最近一次引用重新计时），索引里仍记录每一次来源。
    """

    def __init__(
        self,
        root: Path,
        *,
        max_file_bytes: int = 0,
        max_store_bytes: int = 0,
        retention_days: int = 0,
    ) -> None:
        self.root = Path(root).expanduser()
        self.index_path = self.root / "index.jsonl"
        self.max_file_bytes = max(0, int(max_file_bytes))
        self.max_store_bytes = max(0, int(max_store_bytes))
        self.retention_days = max(0, int(retention_days))
        self._lock = asyncio.Lock()
        self._by_hash: dict[tuple[str, str, str], str] = {}
        self._blob_index: dict[str, str] = {}
        self._total = 0
        self._loaded = False

    # ------------------------------------------------------------ 初始化

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path.touch(exist_ok=True)
        self._load_index()

    def _load_index(self) -> None:
        self._by_hash.clear()
        self._blob_index.clear()
        unique_sizes: dict[str, int] = {}
        for entry in self.entries():
            sha = str(entry.get("sha256") or "")
            path = str(entry.get("path") or "")
            if not path:
                continue
            size = int(entry.get("size") or 0)
            unique_sizes[path] = max(size, unique_sizes.get(path, 0))
            key = (
                sha,
                str(entry.get("session") or ""),
                str(entry.get("day") or ""),
            )
            if sha and key not in self._by_hash:
                self._by_hash[key] = path
            if sha and sha not in self._blob_index:
                self._blob_index[sha] = path
        self._total = sum(unique_sizes.values())
        self._loaded = True

    # ------------------------------------------------------------ 写入

    def _append_index(self, entry: dict) -> None:
        line = json.dumps(entry, ensure_ascii=False)
        with self.index_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def _target_path(self, umo: str, day: str, when: datetime, name: str) -> Path:
        session = safe_session(umo)
        base = self.root / session / day
        base.mkdir(parents=True, exist_ok=True)
        stamp = when.strftime("%H%M%S")
        candidate = base / f"{stamp}_{safe_filename(name)}"
        counter = 1
        while candidate.exists():
            stem = candidate.stem
            suffix = candidate.suffix
            candidate = base / f"{stem}_{counter}{suffix}"
            counter += 1
            if counter > 999:
                candidate = base / f"{stamp}_{os.urandom(4).hex()}{suffix}"
                break
        return candidate

    def _check_size(self, size: int) -> str | None:
        if self.max_file_bytes and size > self.max_file_bytes:
            return f"文件 {size / 1048576:.1f} MB 超过上限 {self.max_file_bytes / 1048576:.0f} MB"
        return None

    @staticmethod
    def _hash_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(CHUNK), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _entry(
        self, *, name: str, umo: str, sender_id: str, sender_name: str,
        message_id: str, kind: str, note: str, size: int, sha: str,
        rel: str, dup: str, when: datetime,
    ) -> dict:
        return {
            "ts": when.isoformat(timespec="seconds"),
            "day": when.strftime("%Y-%m-%d"),
            "session": safe_session(umo),
            "umo": umo,
            "sender_id": sender_id,
            "sender_name": sender_name,
            "message_id": message_id,
            "kind": kind,
            "name": name,
            "size": size,
            "sha256": sha,
            "path": rel,
            "duplicate_of": dup,
            "note": note,
        }

    async def _commit_temp_locked(
        self,
        tmp: Path,
        *,
        sha: str,
        size: int,
        name: str,
        umo: str,
        sender_id: str,
        sender_name: str,
        message_id: str,
        kind: str,
        note: str,
        when: datetime,
    ) -> dict:
        """把已写好的临时文件提交进仓库（调用方需持有 ``self._lock``）。

        先尝试复用已有文件（同会话同日或跨天同 sha），否则按需清理腾挪后落盘。
        """
        session = safe_session(umo)
        day = when.strftime("%Y-%m-%d")
        key = (sha, session, day)
        rel = self._blob_index.get(sha) or self._by_hash.get(key)
        existing = self.absolute(rel) if rel else None
        if rel and existing is not None and existing.is_file():
            try:
                same = existing.stat().st_size == size
            except OSError:
                same = False
            if same:
                now = time.time()
                try:
                    await asyncio.to_thread(os.utime, existing, (now, now))
                except OSError:
                    pass
                try:
                    await asyncio.to_thread(tmp.unlink, missing_ok=True)
                except OSError:
                    pass
                self._by_hash[key] = rel
                self._blob_index[sha] = rel
                entry = self._entry(
                    name=name, umo=umo, sender_id=sender_id, sender_name=sender_name,
                    message_id=message_id, kind=kind, note=note, size=size,
                    sha=sha, rel=rel, dup=rel, when=when,
                )
                self._append_index(entry)
                return {"ok": True, **entry, "duplicate": True}
            self._blob_index.pop(sha, None)

        if self.max_store_bytes and self._total + size > self.max_store_bytes:
            await asyncio.to_thread(self._cleanup_sync, size)
            self._load_index()
        if self.max_store_bytes and self._total + size > self.max_store_bytes:
            try:
                await asyncio.to_thread(tmp.unlink, missing_ok=True)
            except OSError:
                pass
            return {
                "ok": False,
                "error": (
                    f"仓库已用 {self._total / 1048576:.0f} MB，"
                    f"超过上限 {self.max_store_bytes / 1073741824:.1f} GB"
                ),
            }

        target = self._target_path(umo, day, when, name)
        try:
            await asyncio.to_thread(os.replace, tmp, target)
        except OSError as exc:
            try:
                await asyncio.to_thread(tmp.unlink, missing_ok=True)
            except OSError:
                pass
            return {"ok": False, "error": f"写入失败: {exc}"}
        rel = target.relative_to(self.root).as_posix()
        self._by_hash[key] = rel
        self._blob_index[sha] = rel
        self._total += size
        entry = self._entry(
            name=name, umo=umo, sender_id=sender_id, sender_name=sender_name,
            message_id=message_id, kind=kind, note=note, size=size,
            sha=sha, rel=rel, dup="", when=when,
        )
        self._append_index(entry)
        return {"ok": True, **entry, "duplicate": False}

    async def _write_and_commit(
        self,
        *,
        sha: str,
        size: int,
        write_fn,
        name: str,
        umo: str,
        sender_id: str,
        sender_name: str,
        message_id: str,
        kind: str,
        note: str,
    ) -> dict:
        when = datetime.now()
        incoming = self.root / ".incoming"
        await asyncio.to_thread(incoming.mkdir, parents=True, exist_ok=True)
        tmp = incoming / f"{os.getpid()}_{time.time_ns()}.part"
        try:
            await asyncio.to_thread(write_fn, tmp)
        except Exception as exc:  # noqa: BLE001
            try:
                await asyncio.to_thread(tmp.unlink, missing_ok=True)
            except OSError:
                pass
            return {"ok": False, "error": f"写入失败: {exc}"}
        async with self._lock:
            return await self._commit_temp_locked(
                tmp, sha=sha, size=size, name=name, umo=umo,
                sender_id=sender_id, sender_name=sender_name,
                message_id=message_id, kind=kind, note=note, when=when,
            )

    async def save_bytes(
        self,
        data: bytes,
        *,
        name: str,
        umo: str,
        sender_id: str = "",
        sender_name: str = "",
        message_id: str = "",
        kind: str = "tool",
        note: str = "",
    ) -> dict:
        size = len(data)
        if reason := self._check_size(size):
            return {"ok": False, "error": reason}
        sha = hashlib.sha256(data).hexdigest()
        return await self._write_and_commit(
            sha=sha, size=size, write_fn=lambda tmp: tmp.write_bytes(data),
            name=name, umo=umo, sender_id=sender_id, sender_name=sender_name,
            message_id=message_id, kind=kind, note=note,
        )

    async def save_path(
        self,
        source: Path,
        *,
        name: str = "",
        umo: str,
        sender_id: str = "",
        sender_name: str = "",
        message_id: str = "",
        kind: str = "tool",
        note: str = "",
    ) -> dict:
        source = Path(source)
        try:
            size = int((await asyncio.to_thread(source.stat)).st_size)
        except OSError as exc:
            return {"ok": False, "error": f"读不到源文件: {exc}"}
        if reason := self._check_size(size):
            return {"ok": False, "error": reason}
        try:
            sha = await asyncio.to_thread(self._hash_file, source)
        except OSError as exc:
            return {"ok": False, "error": f"读不到源文件: {exc}"}
        return await self._write_and_commit(
            sha=sha, size=size,
            write_fn=lambda tmp: shutil.copyfile(source, tmp),
            name=name or source.name, umo=umo,
            sender_id=sender_id, sender_name=sender_name,
            message_id=message_id, kind=kind, note=note,
        )

    async def save_url(
        self,
        url: str,
        *,
        name: str,
        umo: str,
        sender_id: str = "",
        sender_name: str = "",
        message_id: str = "",
        kind: str = "tool",
        note: str = "",
        timeout_s: int = 600,
    ) -> dict:
        if not url.startswith(("http://", "https://")):
            return {"ok": False, "error": "只支持 http(s) 链接或本地路径"}
        incoming = self.root / ".incoming"
        try:
            await asyncio.to_thread(incoming.mkdir, parents=True, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "error": f"创建临时目录失败: {exc}"}
        fd, tmp_name = tempfile.mkstemp(prefix="dl_", suffix=".part", dir=str(incoming))
        os.close(fd)
        tmp = Path(tmp_name)
        size = 0
        digest = hashlib.sha256()
        try:
            timeout = aiohttp.ClientTimeout(total=timeout_s)
            async with aiohttp.ClientSession(trust_env=True, timeout=timeout) as session:
                async with session.get(url) as resp:
                    if resp.status >= 400:
                        return {"ok": False, "error": f"下载失败 HTTP {resp.status}"}
                    if self.max_file_bytes and resp.content_length:
                        if resp.content_length > self.max_file_bytes:
                            return {
                                "ok": False,
                                "error": (
                                    f"文件 {resp.content_length / 1048576:.1f} MB "
                                    f"超过上限 {self.max_file_bytes / 1048576:.0f} MB"
                                ),
                            }
                    with tmp.open("wb") as fh:
                        async for chunk in resp.content.iter_chunked(CHUNK):
                            if not chunk:
                                continue
                            size += len(chunk)
                            if self.max_file_bytes and size > self.max_file_bytes:
                                return {"ok": False, "error": "文件超过大小上限，已中止"}
                            digest.update(chunk)
                            fh.write(chunk)
        except asyncio.TimeoutError:
            return {"ok": False, "error": "下载超时"}
        except aiohttp.ClientError as exc:
            return {"ok": False, "error": f"下载失败: {type(exc).__name__}: {exc}"}
        except OSError as exc:
            return {"ok": False, "error": f"下载写盘失败: {exc}"}
        finally:
            if tmp.exists() and tmp.stat().st_size == 0:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
        try:
            if tmp.exists() and tmp.stat().st_size == 0 and size == 0:
                return {"ok": False, "error": "下载内容为空"}
            sha = digest.hexdigest()
            when = datetime.now()
            async with self._lock:
                return await self._commit_temp_locked(
                    tmp, sha=sha, size=size, name=name, umo=umo,
                    sender_id=sender_id, sender_name=sender_name,
                    message_id=message_id, kind=kind, note=note, when=when,
                )
        finally:
            try:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
            except OSError:
                pass

    # ------------------------------------------------------------ 清理/配额

    def _cleanup_sync(self, incoming_size: int = 0) -> dict:
        """按保留期与配额清理（同步执行，由调用方放进线程）。

        - 保留期：最近一次引用早于 ``retention_days`` 天前的唯一文件删除；
        - 配额：若 ``max_store_bytes`` 超限，按最近引用时间从旧到新删除，
          直到 ``_total + incoming_size`` 不超过上限。
        """
        entries = self.entries()
        now_ts = datetime.now().timestamp()
        cutoff = (
            now_ts - self.retention_days * 86400
            if self.retention_days > 0
            else None
        )
        blobs: dict[str, dict] = {}
        for entry in entries:
            path = str(entry.get("path") or "")
            if not path:
                continue
            ts_s = str(entry.get("ts") or "")
            try:
                ts = datetime.fromisoformat(ts_s).timestamp()
            except ValueError:
                ts = 0.0
            info = blobs.setdefault(
                path,
                {"size": int(entry.get("size") or 0), "ts": ts, "sha": str(entry.get("sha256") or "")},
            )
            if ts > info["ts"]:
                info["ts"] = ts
                info["sha"] = str(entry.get("sha256") or "")
            info["size"] = max(info["size"], int(entry.get("size") or 0))
        remove: set[str] = set()
        if cutoff is not None:
            for path, info in blobs.items():
                if info["ts"] < cutoff:
                    remove.add(path)
        total = sum(info["size"] for path, info in blobs.items() if path not in remove)
        if self.max_store_bytes and total + incoming_size > self.max_store_bytes:
            for path in sorted(
                (p for p in blobs if p not in remove), key=lambda p: blobs[p]["ts"]
            ):
                if total + incoming_size <= self.max_store_bytes:
                    break
                remove.add(path)
                total -= blobs[path]["size"]
        if not remove:
            return {"removed": 0, "bytes": 0}
        kept = [e for e in entries if str(e.get("path") or "") not in remove]
        tmp = self.index_path.with_name(self.index_path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for entry in kept:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        os.replace(tmp, self.index_path)
        freed = 0
        for path in remove:
            abs_path = self.absolute(path)
            try:
                if abs_path.is_file():
                    freed += abs_path.stat().st_size
                    abs_path.unlink()
            except OSError:
                continue
        # 清掉变空的会话/日期目录
        try:
            for directory in sorted(
                (p for p in self.root.rglob("*") if p.is_dir()),
                key=lambda p: len(p.parts),
                reverse=True,
            ):
                if directory == self.root or ".incoming" in directory.parts:
                    continue
                try:
                    if not any(directory.iterdir()):
                        directory.rmdir()
                except OSError:
                    continue
        except OSError:
            pass
        return {"removed": len(remove), "bytes": freed}

    async def cleanup(self) -> dict:
        """执行一次保留期/配额清理（启动后可后台调用）。"""
        async with self._lock:
            result = await asyncio.to_thread(self._cleanup_sync, 0)
            if result.get("removed"):
                self._load_index()
        return {"ok": True, **result}

    # ------------------------------------------------------------ 查询

    def entries(self) -> list[dict]:
        if not self.index_path.is_file():
            return []
        out: list[dict] = []
        with self.index_path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out

    def search(
        self,
        *,
        keyword: str = "",
        session: str = "",
        day: str = "",
        limit: int = 20,
    ) -> list[dict]:
        kw = keyword.strip().casefold()
        sess = session.strip().casefold()
        day_filter = day.strip()
        hits: list[dict] = []
        for entry in reversed(self.entries()):
            if day_filter and str(entry.get("day") or "") != day_filter:
                continue
            if sess and sess not in str(entry.get("session") or "").casefold():
                continue
            if kw:
                haystack = " ".join(
                    str(entry.get(k) or "")
                    for k in ("name", "path", "sender_name", "sender_id", "note")
                ).casefold()
                if kw not in haystack:
                    continue
            hits.append(entry)
            if len(hits) >= max(1, min(200, int(limit))):
                break
        return hits

    def stats(self) -> dict:
        entries = self.entries()
        sessions = {str(e.get("session") or "") for e in entries}
        return {
            "root": str(self.root),
            "files": len({e.get("path") for e in entries if e.get("path")}),
            "records": len(entries),
            "sessions": sorted(s for s in sessions if s),
            "bytes": self._total,
            "max_store_bytes": self.max_store_bytes,
            "retention_days": self.retention_days,
        }

    def absolute(self, rel: str) -> Path:
        return (self.root / rel).resolve()
