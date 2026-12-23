"""Per-conversation consent, stable semantic edges and atomic classification commits."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import secrets
import threading
import time

import semantic
import points
from tracking import after
from timeline import UUID


class Routing:
    def __init__(self, service):
        self.s = service
        self.root = service.state.parent / "routes" / service.key
        self.active = set()
        self.lock = threading.Lock()

    def path(self,key):
        if not key or not UUID.fullmatch(key):
            raise ValueError("无效会话编号")
        return self.root/(key+".json")

    def load(self,key):
        path=self.path(key)
        if not path.exists():
            return {"enabled":False,"nodes":{},"attempted":{}}
        return json.loads(path.read_text(encoding="utf8"))

    def save(self,key,data):
        path=self.path(key)
        path.parent.mkdir(parents=True,exist_ok=True)
        tmp=path.with_suffix("."+secrets.token_hex(6)+".tmp")
        tmp.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
        os.replace(tmp,path)
        self.s.version+=1

    @contextmanager
    def exclusive(self,key):
        # One model request at a time for a chat, across tabs and launchers.
        path=self.root/(key+".lock") if key in ("project","tracking") else self.path(key).with_suffix(".lock")
        with self.lock:
            if key in self.active:
                if key=="tracking":
                    raise ValueError("项目追踪设置正在更新")
                raise ValueError("该项目正在汇总" if key=="project" else "这条对话正在归类")
            self.active.add(key)
        try:
            path.parent.mkdir(parents=True,exist_ok=True)
            with path.open("a+b") as handle:
                try:
                    if os.name=="nt":
                        import msvcrt
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
                    else:
                        import fcntl
                        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except OSError as e:
                    raise ValueError("另一个窗口正在整理此对话") from e
                yield
        finally:
            with self.lock:
                self.active.discard(key)

    def rows(self,key,turns,data):
        seen={}
        merged=[]
        for t in turns:
            tid=t["id"]
            item=data["nodes"].get(tid)
            if item and (not semantic.eligible(t) or item["signature"]!=semantic.signature(t)
                         or (item["parent"] and item["parent"] not in seen)):
                item=None
            row={**t,"source":"waiting","kind":"pending","anchor":None}
            if item:
                row.update({k:item[k] for k in ("title","summary","kind","parent","anchor")})
                row["source"]="codex"
            edit=self.s.labels.get(key+"."+tid,{})
            row["mode"]=mode=edit.get("mode","auto")
            row["pinned"]=bool(edit.get("pinned"))
            if edit.get("name"):
                row["title"]=edit["name"]
                row["source"]="manual"
            if mode=="main" or mode in seen:
                parent=None if mode=="main" else mode
                if row["parent"]!=parent:
                    row["anchor"]=None
                row.update(parent=parent,kind="branch" if parent else "main",source="manual")
            question,answer=semantic.qa(t)
            row["points"]=points.derive(answer,item and item.get("points")) if t["status"]=="completed" else []
            if not item and t["status"]=="completed":
                if not edit.get("name"):
                    row["title"]=points.preview(answer,row["points"])
                if row["source"]=="waiting":
                    row["source"]="local" if question and answer else "incomplete"
            row["focus"]=None
            if row["parent"] in seen:
                parent=seen[row["parent"]]
                focus=item.get("focus") if item and item["parent"]==row["parent"] else None
                row["focus"]=points.locate(parent,row,focus)
            seen[tid]=row
            merged.append(row)
        return merged

    @staticmethod
    def missing(rows,data):
        return [t for t in rows if semantic.eligible(t) and (
            t["id"] not in data["nodes"] or
            data["nodes"][t["id"]].get("signature")!=semantic.signature(t))]

    def status(self,rows,data):
        missing=self.missing(rows,data)
        automatic=None
        policy=self.s.tracking.policy()
        project=bool(policy.get("enabled"))
        muted=bool(data.get("muted"))
        enabled=(project and not muted) if policy else data["enabled"]
        if enabled:
            if project:
                since=max(policy["since"],self.s.tracking.started,data.get("unmuted",0))
                automatic=next((t["id"] for t in missing if after(t,since)
                                and t["id"] not in data["attempted"]),None)
            else:
                # Preserve existing opt-ins for users who have not started project tracking.
                latest=next((r for r in reversed(rows) if semantic.eligible(r)),None)
                if (missing and latest is missing[-1] and latest["id"] not in data.get("existing",[])
                        and data["attempted"].get(latest["id"])!=semantic.signature(latest)):
                    automatic=latest["id"]
        busy=time.time()-data.get("started",0)<150
        return {"enabled":enabled,"missing":len(missing),"auto":automatic,
                "targets":[t["id"] for t in missing[:4]],"busy":busy,
                "project":project,"paused":bool(policy and not project),"muted":muted,
                "watchError":self.s.tracking.error if project else "",
                "error":"" if busy else data.get("error",""),"processed":sum(semantic.eligible(t) for t in rows)-len(missing)}

    def act(self,req):
        key=req["id"]
        op=req.get("op")
        if op not in ("enable","disable","history","auto"):
            raise ValueError("操作无效")
        p=self.s.project
        with self.exclusive(key):
            with p.lock:
                if key not in p.threads(force=True):
                    raise ValueError("会话不在当前项目")
                data=self.load(key)
                rows=self.rows(key,p.read(key).snapshot(),data)
                if op in ("enable","disable"):
                    if op=="enable" and req.get("confirm") is not True:
                        raise ValueError("请先确认本会话的额外模型调用")
                    data["enabled"]=(op=="enable")
                    data["muted"]=(op=="disable")
                    if op=="enable" and self.s.tracking.policy():
                        data["unmuted"]=time.time()
                    data["existing"]=[t["id"] for t in rows if semantic.eligible(t)]
                    self.save(key,data)
                    return {"enabled":data["enabled"]}
                if op=="auto":
                    if not self.status(rows,data)["enabled"]:
                        raise ValueError("本会话未开启 Codex 归类")
                    target=self.status(rows,data)["auto"]
                    if not target or target!=req.get("turn"):
                        return {"count":0}
                    ids=[target]
                    rows=rows[:next(i for i,t in enumerate(rows) if t["id"]==target)+1]
                else:
                    if req.get("confirm") is not True:
                        raise ValueError("请先确认整理历史问答")
                    ids=[t["id"] for t in self.missing(rows,data)][:4]
                    if "targets" in req and ids!=req["targets"]:
                        raise ValueError("待整理记录已变化，请核对后再试。")
                    if not ids:
                        return {"count":0}
                    rows=rows[:next(i for i,t in enumerate(rows) if t["id"]==ids[-1])+1]
                signatures={t["id"]:semantic.signature(t) for t in rows if t["id"] in ids}
                data["attempted"].update(signatures)
                data["started"]=time.time()
                data["error"]="本次归类未完成，请手动重试。"
                self.save(key,data)
            try:
                payload=semantic.packet(rows,ids)
                result=semantic.validate(semantic.classify(payload,p.home),payload)
                with p.lock:
                    current={t["id"]:semantic.signature(t) for t in p.read(key).snapshot()
                             if semantic.eligible(t)}
                    if any(current.get(k)!=sig for k,sig in signatures.items()):
                        raise ValueError("对话已发生变化")
                    for ident,record in result.items():
                        data["nodes"][ident]={**record,"signature":signatures[ident]}
                    data.pop("started",None)
                    data["error"]=""
                    self.save(key,data)
                return {"count":len(result)}
            except Exception as e:
                with p.lock:
                    data.pop("started",None)
                    data["error"]="归类失败，检查 Codex 登录和版本后可手动重试。"
                    if isinstance(e,ValueError) and not isinstance(e,json.JSONDecodeError):
                        data["error"]="无法采用此次归类，请检查内容或手动重试。"
                    self.save(key,data)
                raise ValueError(data["error"]) from e
