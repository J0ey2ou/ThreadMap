"""Read only Codex's project index and completed, user-visible session events."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def pathkey(path):
    s = str(path).removeprefix("\\\\?\\")
    return os.path.normcase(os.path.abspath(s))


_CITATION = re.compile(r'[^]*|:*(?:codex-file-citation|file-citation)\s*\{[^}\r\n]*(?:\}|$)', re.I | re.M)


def without_citations(text):
    return _CITATION.sub("", text)


def plain(text):
    text = without_citations(text)
    text = re.sub(r"!?\[([^\]]*)\]\([^\n)]*\)", r"\1", text)
    return re.sub(r"[*\x60#]+", "", text).strip()


def short(s, n):
    s = re.sub(r"\s+", " ", plain(s))
    return s if len(s) <= n else s[:n].rstrip(" ，、：") + "…"




def text_of(item):
    content = item.get("content", [])
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content if isinstance(c, dict)
                     and c.get("type", "").lower() in {"text", "input_text", "output_text"}).strip()


def visible_question(s):
    if s.startswith("<send_user_message_question_reply>"):
        try:
            rows = json.loads(s.partition(">")[2].split("</send_user_message_question_reply>")[0])
            return "\n".join(str(x["answer"]) for x in rows if isinstance(x, dict) and x.get("answer"))
        except (ValueError, TypeError):
            return ""
    if s.startswith(("# AGENTS.md instructions", "<environment_context>", "<permissions instructions>",
                     "<subagent_notification>", "<turn_aborted>", "<app-context>", "<INSTRUCTIONS>")):
        return ""
    return s


class Rollout:
    def __init__(self, project):
        self.project = Path(project)
        self.offset = 0
        self.mtime = -1
        self.identity = None
        self.turns = []
        self.seen = set()
        self.current = None
        self.parent = None
        self.skipped = 0

    def feed(self, obj):
        objtype = obj.get("type")
        data = obj.get("payload") or {}
        if objtype == "session_meta":
            self.parent = data.get("forked_from_id") or self.parent
            return
        if objtype != "event_msg":
            return
        kind = data.get("type")
        stamp = obj.get("timestamp", "")
        if kind == "thread_rolled_back":
            count = int(data.get("num_turns", 0))
            if count > 0:
                del self.turns[-count:]
                self.current = None
            return
        if kind == "task_started":
            if self.current and self.current["status"] == "running":
                self.current["status"] = "interrupted"
            self.current = {
                "id": data.get("turn_id") or "local-" + str(len(self.turns)),
                "status": "running", "when": stamp, "messages": [], "files": [],
            }
            self.turns.append(self.current)
            return
        t = self.current
        if not t:
            return
        if kind in ("task_complete", "turn_aborted", "task_failed"):
            if data.get("turn_id") and data["turn_id"] != t["id"]:
                return
            t["status"] = "completed" if kind == "task_complete" else "interrupted"
            if kind == "task_complete":
                t["completed_at"] = stamp
            if kind == "task_complete" and data.get("last_agent_message") and not any(
                    m["kind"] == "answer" and m["body"] == data["last_agent_message"].strip() for m in t["messages"]):
                self.add("answer", data["last_agent_message"].strip(), stamp)
            return
        if kind == "item_completed":
            item = data.get("item", {})
            key = (t["id"], item.get("id"))
            if key[1] and key in self.seen:
                return
            if key[1]:
                self.seen.add(key)
            tp = item.get("type")
            if tp == "UserMessage":
                self.add("user", visible_question(text_of(item)), stamp)
            elif tp == "AgentMessage" and item.get("phase") in (None, "final_answer", "commentary"):
                self.add("progress" if item.get("phase") == "commentary" else "answer",
                         text_of(item), stamp)
            elif tp == "FileChange" and str(item.get("status")).lower() in ("completed", "success"):
                changes = item.get("changes", {})
                paths = changes.keys() if isinstance(changes, dict) else (c.get("path") for c in changes)
                for path in paths:
                    if not path:
                        continue
                    full = Path(pathkey(self.project / path))
                    if full.is_relative_to(Path(pathkey(self.project))):
                        rel = os.path.relpath(path, self.project) if Path(path).is_absolute() else path
                        if rel not in t["files"]:
                            t["files"].append(rel)
        elif kind in ("agent_message", "user_message"):
            msg = data.get("message", "").strip()
            if kind == "user_message":
                self.add("user", visible_question(msg), stamp)
            else:
                self.add("progress" if data.get("phase") == "commentary" else "answer", msg, stamp)

    def add(self, kind, body, stamp):
        if not body:
            return
        messages = self.current["messages"]
        if messages and messages[-1]["body"] == body and messages[-1]["kind"] == kind:
            return
        messages.append({"kind": kind, "body": body, "when": stamp})

    def update(self, path):
        stat = path.stat()
        identity = (path, stat.st_ino)
        if self.identity != identity or stat.st_size < self.offset or (
                stat.st_size == self.offset and self.mtime != stat.st_mtime_ns):
            self.__init__(self.project)
            self.identity = identity
        if stat.st_size == self.offset:
            return
        with path.open("rb") as stream:
            stream.seek(self.offset)
            for raw in stream:
                if not raw.endswith(b"\n"):
                    break
                self.offset += len(raw)
                if b'"event_msg"' not in raw and b'"session_meta"' not in raw:
                    continue
                try:
                    self.feed(json.loads(raw))
                except (ValueError, AttributeError, KeyError, TypeError, OSError):
                    self.skipped += 1
        self.mtime = stat.st_mtime_ns

    def snapshot(self):
        result = []
        for t in self.turns:
            if not t["messages"]:
                continue
            title = {"running":"等待正式回复","interrupted":"本轮已中断"}.get(t["status"],"待归类")
            result.append({**t,"title":title,"summary":"","parent":None})
        return result

    def reply_marker(self):
        """Changes for answers and turn endings only, never tool/progress writes."""
        for turn in reversed(self.turns):
            messages = turn["messages"]
            for i in range(len(messages)-1, -1, -1):
                msg = messages[i]
                if msg["kind"] == "answer":
                    return [turn["id"], turn["status"], i, msg["when"]]
            if turn["status"] != "running":
                return [turn["id"], turn["status"]]
        return []


class Project:
    def __init__(self, project, home):
        self.root = Path(project).resolve()
        self.home = Path(home).resolve()
        self.lock = threading.RLock()
        self.cache = {}
        self.index = {}
        self.last_read = 0
        candidates = [p for p in self.home.glob("state_*.sqlite") if p.stem[6:].isdigit()]
        if not candidates:
            raise RuntimeError("未发现 Codex 本地会话索引，请设置 CODEX_HOME 或 --home。")
        self.db = max(candidates, key=lambda p: int(p.stem[6:]))

    def threads(self, force=False):
        with self.lock:
            if not force and time.monotonic()-self.last_read < 2:
                return self.index
            db = sqlite3.connect(self.db.as_uri()+"?mode=ro", uri=True, timeout=2)
            try:
                db.execute("PRAGMA query_only=ON")
                cols = [r[1] for r in db.execute("pragma table_info(threads)")]
                title = "coalesce(nullif(name,''),title)" if "name" in cols else "title"
                cond = " AND coalesce(thread_source,'user')='user'" if "thread_source" in cols else ""
                cond += " AND source IN ('vscode','cli','appServer','app_server','exec')" if "source" in cols else ""
                base = str(self.root)
                paths = [base, "\\\\?\\"+base, base.replace("\\", "/")]
                sql = (f"SELECT id, rollout_path, {title}, updated_at FROM threads "
                       "WHERE archived=0 AND cwd COLLATE NOCASE IN (?,?,?)" +cond+
                       " ORDER BY updated_at DESC")
                index = {}
                for key, name, title, updated in db.execute(sql, paths):
                    if not UUID.fullmatch(key) or not name:
                        continue
                    path = Path(name.removeprefix("\\\\?\\")).resolve()
                    if not (path.is_relative_to(self.home / "sessions") and path.name.endswith(key+".jsonl")):
                        continue
                    index[key] = {"id":key,"path":path,"title":short(title or "未命名对话", 62),
                                  "updated":updated}
                self.index, self.last_read = index, time.monotonic()
                return index
            finally:
                db.close()

    def read(self, key):
        with self.lock:
            record = self.threads().get(key)
            if not record:
                raise KeyError("会话未在项目中找到")
            if key not in self.cache:
                if len(self.cache) >= 4:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[key] = Rollout(self.root)
            data = self.cache[key]
            data.update(record["path"])
            return data
