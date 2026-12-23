"""Codex app-server transport for structured analysis and same-thread replies."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
from launcher import VERSION


class BridgeError(Exception):
    pass


def executable():
    binary = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if binary:
        return binary
    if os.name == "nt":
        # Some Store installations only expose the bundled CLI to the app.
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        bundled = Path(os.fsdecode(result.stdout.strip())) / "app" / "resources" / "codex.exe"
        if bundled.is_absolute() and bundled.is_file():
            return str(bundled)
    raise BridgeError("未找到 Codex CLI。可先复制引用，回到原对话继续。")


def open_chat(thread_id):
    uri = "codex://threads/" + str(uuid.UUID(thread_id))
    if sys.platform == "win32":
        os.startfile(uri)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", uri])
    else:
        subprocess.Popen(["xdg-open", uri])


class Client:
    def __init__(self, project, home):
        self.process = subprocess.Popen(
            [executable(), "app-server", "--stdio"], cwd=project,
            env={**os.environ, "CODEX_HOME": str(home)},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.responses = queue.Queue()
        self.notices = queue.Queue()
        self.writer = threading.Lock()
        self.counter = 0
        self.worker = threading.Thread(target=self._read, daemon=True)
        self.worker.start()

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    frame = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(frame, dict) and "id" in frame:
                    if "method" in frame:
                        # A background reply has no approval UI. Never grant access.
                        self._send({"id":frame["id"],"error":{"code":-32601,"message":"Unsupported"}})
                    else:
                        self.responses.put(frame)
                elif isinstance(frame, dict) and frame.get("method") in (
                        "turn/completed","item/completed","error"):
                    self.notices.put(frame)
        finally:
            self.responses.put(None)
            self.notices.put(None)

    def _send(self, obj):
        with self.writer:
            self.process.stdin.write(json.dumps(obj, ensure_ascii=False).encode() + b"\n")
            self.process.stdin.flush()

    def call(self, method, params, timeout=32):
        self.counter += 1
        self._send({"id": self.counter, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                frame = self.responses.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise BridgeError("Codex 响应超时，请检查桌面端的对话状态。")
            if frame is None:
                raise BridgeError("Codex 服务提前结束，请检查 CLI 版本与登录状态。")
            if frame["id"] == self.counter:
                if "error" in frame:
                    raise BridgeError(method + " · " + frame["error"].get("message", "请求失败")[:220])
                return frame["result"]

    def __enter__(self):
        try:
            self.call("initialize", {"clientInfo": {"name": "threadmap", "title": "ThreadMap",
                      "version": VERSION}, "capabilities": {"experimentalApi": True}})
            self._send({"method": "initialized", "params": {}})
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self, *args):
        self.close()

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)
        self.worker.join(timeout=1)
        self.process.stdout.close()

