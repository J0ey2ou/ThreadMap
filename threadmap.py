"""ThreadMap. Local loopback UI, scoped to one explicit Codex project."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
import webbrowser
from watch import Changes
from routing import Routing
from tracking import Tracking
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bridge import BridgeError, open_chat
from projectmap import ProjectMap
from reply import Replies
import launcher
import semantic
from timeline import Project, pathkey

ROOT = Path(__file__).resolve().parent
ASSETS = {"/": "index.html", "/app.js": "app.js", "/app.css": "app.css",
          "/map.js":"map.js", "/map.css":"map.css",
          "/project.js":"project.js","/project.css":"project.css"}


class Service:
    def __init__(self, project, initial=None, state=None):
        self.project = project
        self.initial = initial
        self.token = secrets.token_urlsafe(32)
        self.last_access = time.monotonic()
        self.replies = Replies(self)
        self.version = 0
        base = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local/share")
        project_key = hashlib.sha256((pathkey(project.root) + str(project.home)).encode()).hexdigest()[:20]
        self.key = project_key
        self.state = state or base/"ThreadMap"/(project_key+".json")
        self.labels = json.loads(self.state.read_text("utf8")) if self.state.exists() else {}
        self.routing = Routing(self)
        self.tracking = Tracking(self)
        self.projectmap = ProjectMap(self)

    def snapshot(self, key, etag):
        p = self.project
        with p.lock:
            threads = p.threads()
            key = key or (self.initial if self.initial in threads else next(iter(threads),None))
            index = [{k: v for k, v in item.items() if k != "path"} for item in threads.values()]
            for item in index:
                item.update(self.labels.get("child."+item["id"], {}))
            data = p.read(key) if key else None
            rev = hashlib.sha256(repr((key,index,self.version,data and data.mtime,
                                      self.tracking.policy(),self.tracking.error,
                                      data and data.offset)).encode()).hexdigest()[:24]
            if etag == rev:
                return {"unchanged":True}
            route = self.routing.load(key) if key else {"enabled":False,"nodes":{}}
            turns = self.routing.rows(key,data.snapshot(),route) if data else []
            status=self.routing.status(turns,route)
            if status["project"]:
                status["auto"]=None  # project worker owns dispatch, including legacy clients
            return {"rev":rev,"project":p.root.name or str(p.root),"threads":index,
                    "workspace":self.key, "location":str(p.root),
                    "routing":status,"outline":semantic.outline(turns),
                    "marker":data.reply_marker() if data else [],
                    "id":key,"turns":turns,"skipped":data.skipped if data else 0,
                    "parent":data.parent if data and data.parent in threads else None}

    def save(self, key, value):
        self.state.parent.mkdir(parents=True, exist_ok=True)
        labels = {**self.labels, key: value}
        tmp = self.state.with_suffix("."+secrets.token_hex(6)+".tmp")
        tmp.write_text(json.dumps(labels,ensure_ascii=False),encoding="utf8")
        os.replace(tmp,self.state)
        self.labels = labels
        self.version += 1

    def action(self, kind, args):
        if kind == "/launch-check":
            return {"path":str(self.project.root),"thread":self.initial,"version":launcher.VERSION}
        if kind == "/tracking":
            return self.tracking.change(args)
        if kind in ("/launcher","/configure-launcher"):
            if self.project.home!=launcher.user_home():
                raise ValueError("备用 Codex 目录不修改用户级唤起设置")
            if kind=="/launcher":
                return launcher.preferences(self.project.home)
            if args.get("confirm") is not True:
                raise ValueError("请确认修改唤起方式")
            return launcher.change(self.project.home,args["phrases"],args["view"],args["rule"])
        if kind == "/sync":
            if not args.get("rev"):
                self.project.threads(force=True)
            return self.snapshot(args.get("id"),args.get("rev"))
        if kind == "/routing":
            return self.routing.act(args)
        if kind in ("/project-map","/project-update"):
            return self.projectmap.action(args,kind=="/project-update")
        if kind == "/reply":
            return self.replies.send(args)
        if kind == "/quit":
            if self.routing.active:
                raise ValueError("正在归类或汇总，完成后再停止服务。")
            if any(s.get("busy") for s in list(self.replies.status.values())):
                raise ValueError("批注正在处理，请在回答完成后再停止服务。")
            return {"ok":True}
        if kind not in ("/mark","/open"):
            raise ValueError("无效操作")
        key = args["id"]
        p = self.project
        with p.lock:
            if key not in p.threads(force=True):
                raise KeyError("会话不在当前项目")
            if kind == "/open":
                open_chat(key)
                return {"opened":True}
            turns = self.routing.rows(key,p.read(key).snapshot(),self.routing.load(key))
            index = next((i for i,t in enumerate(turns) if t["id"] == args.get("turn")),None)
            if index is None:
                raise KeyError("找不到这一轮")
            if kind == "/mark":
                turn = turns[index]
                mode = args.get("mode","auto")
                sections={"section:"+s["title"] for s in semantic.outline(turns)}
                if mode not in ("auto","main","background") and mode not in sections and not any(t["id"] == mode for t in turns[:index]):
                    raise ValueError("请选择更早的轮次")
                prior=self.labels.get(key+"."+turn["id"],{})
                name=str(args.get("name") or "").strip()[:90] if "name" in args else prior.get("name","")
                self.save(key+"."+turn["id"],{"mode":mode,"pinned":args.get("pinned") is True,
                            "name":name})
                return {"saved":True}


class Workspaces:
    def __init__(self, service):
        self.default = service
        self.items = {service.key:service}
        self.lock = threading.Lock()

    def resolve(self, key):
        with self.lock:
            return self.items[key] if key else self.default

    def discover(self, path):
        with self.lock:
            active = None
            if path:
                path = str(path).strip().strip('"')
                if path.startswith(("\\\\","//")) or not Path(path).is_absolute():
                    raise ValueError("请填写本地项目的完整目录路径")
                root = Path(path).resolve()
                if not root.is_dir():
                    raise ValueError("目录不存在，请检查项目路径")
                found = next((s for s in self.items.values() if s.project.root == root),None)
                if not found:
                    project = Project(root,self.default.project.home)
                    if not project.threads():
                        raise ValueError("此目录没有可读的本地对话，请确认与 Codex 项目工作目录一致。")
                    found = Service(project)
                    self.items[found.key]=found
                active = found.key
            return {"active":active, "items":[{"key":s.key,"path":str(s.project.root),
                    "name":s.project.root.name or str(s.project.root)} for s in self.items.values()]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self,status,body,mime="application/json"):
        payload = body if isinstance(body,bytes) else json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("Content-Length",str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (ConnectionError,TimeoutError):
            pass

    def do_GET(self):
        if self.headers.get("Host") != self.server.authority or self.path not in ASSETS:
            return self.respond(404,{})
        file = ROOT/"web"/ASSETS[self.path]
        self.respond(200, file.read_bytes(),{".js":"text/javascript",".css":"text/css",
                                              ".html":"text/html"}[file.suffix])

    def events(self, service, args):
        key = args["id"]
        p = service.project
        path = p.threads()[key]["path"]
        marker = args.get("marker")
        service.tracking.start()
        service.routing.root.mkdir(parents=True, exist_ok=True)
        with Changes(path) as changes, Changes(service.routing.root, directory=True) as routes:
            self.send_response(200)
            self.send_header("Content-Type","application/x-ndjson")
            self.send_header("Cache-Control","no-store, no-transform")
            self.send_header("X-Content-Type-Options","nosniff")
            self.end_headers()
            def send(kind):
                self.wfile.write(json.dumps({"event":kind}).encode()+b"\n")
                self.wfile.flush()
                self.server.service.last_access = time.monotonic()
            try:
                send("ready")
                # Arm the watcher first so a reply between /sync and /events is not lost.
                deadline = time.monotonic()+25
                changed = True
                while True:
                    if changed:
                        with p.lock:
                            data = p.read(key)
                            latest = data.reply_marker()
                        if latest != marker:
                            marker = latest
                            send("reply")
                    if time.monotonic() >= deadline:
                        send("keepalive")  # no file or index reads
                        deadline = time.monotonic()+25
                    fired = Changes.wait_first([changes,routes], max(1, int((deadline-time.monotonic())*1000)))
                    changed = fired is changes
                    if fired is routes and (not routes.paths or any(f.suffix==".json" for f in routes.paths)):
                        service.tracking.start()
                        service.version+=1
                        send("reply")
            except (ConnectionError,TimeoutError):
                return
            except (OSError,KeyError,sqlite3.Error):
                try:
                    send("unavailable")
                except OSError:
                    pass

    def do_POST(self):
        service=self.server.service
        self.connection.settimeout(6)
        try:
            size=int(self.headers["Content-Length"])
            if not 1<=size<=(65536 if self.path=="/reply" else 16384):
                return self.respond(413,{})
            raw=self.rfile.read(size)
        except (TypeError,ValueError,OSError):
            return self.respond(400,{})
        if (self.headers.get("Host") != self.server.authority
            or self.headers.get("Origin") != "http://"+self.server.authority
            or not secrets.compare_digest(self.headers.get("X-ThreadMap","").encode(),service.token.encode())
            or self.headers.get_content_type()!="application/json"):
            return self.respond(403,{"error":"无权访问。请用启动器生成的地址重新打开。"})
        try:
            request=json.loads(raw)
            if not isinstance(request,dict):
                raise ValueError("请求无效")
            service.last_access=time.monotonic()
            if self.path == "/projects":
                return self.respond(200,self.server.workspaces.discover(request.get("path")))
            service = self.server.workspaces.resolve(request.get("workspace"))
            if self.path == "/events":
                return self.events(service,request)
            result=service.action(self.path,request)
            self.respond(200,result)
            if self.path == "/quit":
                for item in list(self.server.workspaces.items.values()):
                    item.tracking.close()
                threading.Thread(target=self.server.shutdown,daemon=True).start()
        except (KeyError,TypeError,ValueError,BridgeError) as e:
            self.respond(400,{"error":str(e)[:260]})
        except (OSError,sqlite3.Error) as e:
            self.respond(503,{"error":"本机会话或 Codex 暂不可用 · "+str(e)[:180]})
        except Exception:
            self.respond(500,{"error":"操作未完成，请检查本机 Codex 版本和会话状态。"})


def host(service,port=0):
    server = ThreadingHTTPServer(("127.0.0.1",port), Handler)
    server.authority = "127.0.0.1:"+str(server.server_port)
    server.service=service
    server.workspaces=Workspaces(service)
    return server


def main():
    parser=argparse.ArgumentParser(description="ThreadMap · Codex 对话路线")
    parser.add_argument("--project",type=Path,default=ROOT)
    parser.add_argument("--home",type=Path,default=Path(os.getenv("CODEX_HOME") or Path.home()/".codex"))
    parser.add_argument("--thread",default=os.getenv("CODEX_THREAD_ID"))
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--require-current",action="store_true",help="Refuse to open an unrelated chat")
    parser.add_argument("--port",type=int,default=0)
    parser.add_argument("--ready-file",type=Path,help="Write the one-time launch URL to a private temporary file")
    args=parser.parse_args()
    service=Service(Project(args.project,args.home),args.thread or None)
    if args.require_current:
        for _ in range(12):
            index=service.project.threads(force=True)
            if index and (not args.thread or args.thread in index):
                break
            time.sleep(.25)
        else:
            raise SystemExit(4)
    else:
        service.project.threads()
    with host(service,args.port) as server:
        url="http://"+server.authority+"/#"+service.token
        if args.ready_file:
            with args.ready_file.open("x",encoding="utf8") as f:
                f.write(url)
        else:
            print("ThreadMap · "+str(service.project.root)+"\n"+url+"\n按 Ctrl+C 退出。请勿分享访问链接。",flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        def stop_idle():
            while True:
                time.sleep(60)
                if time.monotonic()-service.last_access>3600:
                    server.shutdown()
                    return
        threading.Thread(target=stop_idle,daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__=="__main__":
    main()
