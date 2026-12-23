"""Project-scoped permission and event-driven dispatch of newly completed answers."""
from datetime import datetime
import json
import os
import queue
import secrets
import sqlite3
import threading
import time

from timeline import UUID
from watch import Changes


def after(turn, since):
    try:
        stamp = datetime.fromisoformat(turn["completed_at"].replace("Z", "+00:00"))
        return stamp.timestamp() > since
    except (KeyError, ValueError, AttributeError, OSError, OverflowError):
        return False


class Tracking:
    def __init__(self, service):
        self.service = service
        self.file = service.routing.root / "tracking.json"
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.watcher = None
        self.error = ""
        self.pending = set()
        self.observed = {}
        self.jobs = queue.Queue()
        self.started = 0

    def policy(self):
        try:
            return json.loads(self.file.read_text("utf8"))
        except FileNotFoundError:
            return {}

    def change(self, req):
        op = req.get("op")
        if op not in ("start", "resume", "pause") or req.get("confirm") is not True:
            raise ValueError("请确认此项目的新回复归类设置")
        s = self.service
        with s.routing.exclusive("tracking"):
            if not req.get("id") or req["id"] not in s.project.threads(force=True):
                raise ValueError("请从当前项目的对话开启追踪")
            old = self.policy()
            # Reopening a panel must not undo an explicit pause, or move the cutoff.
            if not (op == "start" and old) and (not old or old["enabled"] != (op != "pause")):
                data = {"enabled":op != "pause", "since":time.time()}
                tmp = self.file.with_suffix("." + secrets.token_hex(6) + ".tmp")
                tmp.write_text(json.dumps(data), encoding="utf8")
                os.replace(tmp, self.file)
                s.version += 1
        self.start()
        enabled=bool(self.policy().get("enabled"))
        return {"enabled":enabled, "error":self.error if enabled else ""}

    def start(self):
        if not self.policy().get("enabled"):
            return
        with self.lock:
            if self.watcher and self.watcher.is_alive():
                return
            self.started = time.time()
            ready = threading.Event()
            if not self.watcher:
                threading.Thread(target=self._work, daemon=True).start()
            self.watcher = threading.Thread(target=self._watch, args=(ready,), daemon=True)
            self.watcher.start()
            if not ready.wait(5):
                self.error = "项目文件通知启动超时，请重新打开面板。"

    def close(self):
        self.stop.set()
        self.jobs.put(None)

    def _watch(self, ready):
        # Windows cancels outstanding directory I/O when the issuing thread
        # exits. Arm the first read here, never on the short-lived HTTP thread.
        try:
            with Changes(self.service.project.home / "sessions", directory=True, recursive=True) as watcher:
                self.error = ""
                ready.set()
                while not self.stop.is_set():
                    if not watcher.wait(25000):
                        continue
                    self.notice(watcher.paths)
        except OSError:
            self.error = ("项目文件通知已中断，请重新连接。" if ready.is_set()
                          else "项目文件通知不可用，请重新打开面板或手动整理。")
        finally:
            ready.set()

    def notice(self, paths):
        # SQLite may be busy when the completion event and the index commit
        # arrive together. Retry only the local read for that event, never a model call.
        for delay in (0, .1, .4):
            if self.stop.wait(delay):
                return
            try:
                if self.dispatch(paths):
                    self.error = ""
                return
            except (OSError, sqlite3.Error, ValueError):
                continue
        self.error = "项目索引暂时不可用，下一次会话通知时会重新检查。"

    def dispatch(self, paths):
        # A directory notification carries only names. Resolve to the exact project
        # index and the registered rollout path BEFORE reading any session content.
        p = self.service.project
        targets = {p.home / "sessions" / path for path in paths
                   if path.suffix == ".jsonl" and UUID.fullmatch(path.stem[-36:])}
        if (paths and not targets) or not self.policy().get("enabled"):
            return False
        known = p.threads()
        if targets and any(path.stem[-36:] not in known for path in targets):
            known = p.threads(force=True)
        for key, info in list(known.items()):
            if targets and info["path"] not in targets:
                continue
            try:
                with p.lock:
                    stream = p.read(key)
                    completed = next((t for t in reversed(stream.turns) if t["status"] == "completed"), None)
                    if not completed or not after(completed, self.started):
                        continue
                    marker = (completed["id"], completed["completed_at"])
                    if self.observed.get(key) == marker:
                        continue
                    self.observed[key] = marker
            except (KeyError, FileNotFoundError):
                continue
            with self.lock:
                if key not in self.pending:
                    self.pending.add(key)
                    self.jobs.put(key)
        return True

    def _work(self):
        while not self.stop.is_set():
            key = self.jobs.get()
            if not key:
                return
            with self.lock:
                self.pending.discard(key)
            try:
                self.drain(key)
            except (KeyError, OSError, sqlite3.Error, ValueError):
                # A competing panel may hold the conversation lock. The persisted
                # attempt marker is the authority, including after a failure.
                continue

    def drain(self, key):
        s = self.service
        while not self.stop.is_set() and self.policy().get("enabled"):
            with s.project.lock:
                data = s.routing.load(key)
                turns = s.project.read(key).snapshot()
                target = s.routing.status(turns, data)["auto"]
            if not target:
                return
            try:
                result = s.routing.act({"op":"auto", "id":key, "turn":target})
            except ValueError:
                # A failed call is already marked. Don't lose the next completion
                # when more than one reply was delivered in a single notification.
                if target in s.routing.load(key).get("attempted", {}):
                    continue
                raise
            if not result["count"]:
                return
