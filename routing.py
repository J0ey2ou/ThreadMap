"""Per-conversation consent, stable semantic edges and atomic classification commits."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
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

    @staticmethod
    def arrange(rows,revisions):
        # Replay only revisions whose evidence survived edits or rollback. Do not
        # rewrite original IDs or attach an older question to a future turn.
        by_id={r["id"]:r for r in rows}
        plan=[]
        for end,change in revisions:
            sections=change["sections"]
            if any(by_id.get(s["source"],{}).get("kind")!="framework" for s in sections):
                continue
            plan=sections
            rows[end]["outline"]=plan
            names={s["title"] for s in plan}
            moved={}
            for r in rows[:end]:
                if r["mode"]!="auto" or r["kind"] in ("background","framework"):
                    continue
                prior=r["section"]
                inherited=change["carry"].get(prior,prior)
                # Follow an explicitly moved parent unless this reply has its own destination.
                parent_move=moved.get(r["parent"])
                if parent_move and prior in (None,parent_move[0]):
                    inherited=parent_move[1]
                new=change["moves"].get(r["id"],inherited)
                r["section"]=new if new in names else None
                if prior!=r["section"]:
                    moved[r["id"]]=(prior,r["section"])
        names={s["title"] for s in plan}
        for r in rows:
            parent=by_id.get(r["parent"])
            mode=r["mode"]
            if mode.startswith("section:"):
                title=mode[8:]
                for _,change in revisions:
                    if title not in names:
                        title=change["carry"].get(title,title)
                r.update(section=title,kind="branch",source="manual",parent=None,anchor=None,focus=None)
                if title in names:
                    r["mode"]="section:"+title
                parent=None
            if r["section"] not in names:
                r["section"]=None
            if parent and not r["section"]:
                r["section"]=parent["section"]
            if r["section"]:
                r["kind"]="branch"
                if parent and parent["section"]!=r["section"] and mode=="auto":
                    r.update(parent=None,anchor=None,focus=None)
            elif (plan and r["kind"]=="main" and mode=="auto") or (
                    r["kind"]=="branch" and not parent):
                r["kind"]="pending"
            elif r["kind"]=="framework" and not plan:
                r["kind"]="pending"

    def rows(self,key,turns,data):
        seen={}
        merged=[]
        revisions=[]
        for t in turns:
            tid=t["id"]
            item=data["nodes"].get(tid)
            if item and (not semantic.eligible(t) or item["signature"]!=semantic.signature(t)
                         or (item["parent"] and item["parent"] not in seen)):
                item=None
            row={**t,"source":"waiting","kind":"pending","anchor":None,"section":None}
            if item:
                row.update({k:item[k] for k in ("title","summary","kind","parent","anchor")})
                row["source"]="codex"
                row["section"]=item.get("section")
                if item.get("revision"):
                    revisions.append((len(merged),item["revision"]))
                if "section" not in item and semantic.storage_only(item["title"],semantic.qa(t)[0]):
                    row.update(kind="background",parent=None,anchor=None)
            edit=self.s.labels.get(key+"."+tid,{})
            row["mode"]=mode=edit.get("mode","auto")
            row["pinned"]=bool(edit.get("pinned"))
            if edit.get("name"):
                row["title"]=edit["name"]
                row["source"]="manual"
            if mode in ("main","background") or mode in seen:
                parent=mode if mode in seen else None
                if row["parent"]!=parent:
                    row["anchor"]=None
                row.update(parent=parent,kind="branch" if parent else mode,source="manual",section=None)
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
        self.arrange(merged,revisions)
        return merged

    @staticmethod
    def missing(rows,data):
        return [t for t in rows if semantic.eligible(t) and (
            t["id"] not in data["nodes"] or
            data["nodes"][t["id"]].get("signature")!=semantic.signature(t))]

    @staticmethod
    def revision_key(rows):
        pairs=[(r["id"],semantic.signature(r)) for r in rows if semantic.eligible(r)]
        return hashlib.sha256(json.dumps(pairs).encode()).hexdigest()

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
                "revision":self.revision_key(rows),
                "legacy":any(t["id"] in data["nodes"] and "section" not in data["nodes"][t["id"]]
                             for t in rows if semantic.eligible(t)),
                "project":project,"paused":bool(policy and not project),"muted":muted,
                "watchError":self.s.tracking.error if project else "",
                "error":"" if busy else data.get("error",""),"processed":sum(semantic.eligible(t) for t in rows)-len(missing)}

    def act(self,req):
        key=req["id"]
        op=req.get("op")
        if op not in ("enable","disable","history","auto","rebuild"):
            raise ValueError("操作无效")
        p=self.s.project
        with self.exclusive(key):
            with p.lock:
                if key not in p.threads(force=True):
                    raise ValueError("会话不在当前项目")
                data=self.load(key)
                turns=p.read(key).snapshot()
                rows=self.rows(key,turns,data)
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
                    if op=="rebuild":
                        if req.get("revision")!=self.revision_key(rows):
                            raise ValueError("要重整的对话已变化，请重新核对")
                        ids=[t["id"] for t in rows if semantic.eligible(t)]
                    else:
                        ids=[t["id"] for t in self.missing(rows,data)][:4]
                    if "targets" in req and ids!=req["targets"]:
                        raise ValueError("待整理记录已变化，请核对后再试。")
                    if not ids:
                        return {"count":0}
                    rows=rows[:next(i for i,t in enumerate(rows) if t["id"]==ids[-1])+1]
                signatures={t["id"]:semantic.signature(t) for t in rows if t["id"] in ids}
                if op!="rebuild":
                    data["attempted"].update(signatures)
                data["started"]=time.time()
                data["error"]="本次归类未完成，请手动重试。"
                self.save(key,data)
            try:
                # Rebuild in memory. A rejected batch must leave the old map intact.
                staged={} if op=="rebuild" else data["nodes"].copy()
                for start in range(0,len(ids),4):
                    batch=ids[start:start+4]
                    if op=="rebuild":
                        if start:
                            with p.lock:
                                data["started"]=time.time()
                                self.save(key,data)
                        end=next(i for i,t in enumerate(turns) if t["id"]==batch[-1])
                        rows=self.rows(key,turns[:end+1],{"nodes":staged})
                    payload=semantic.packet(rows,batch)
                    result=semantic.validate(semantic.classify(payload,p.home),payload)
                    for ident,record in result.items():
                        staged[ident]={**record,"signature":signatures[ident]}
                with p.lock:
                    current={t["id"]:semantic.signature(t) for t in p.read(key).snapshot()
                             if semantic.eligible(t)}
                    if any(current.get(k)!=sig for k,sig in signatures.items()):
                        raise ValueError("对话已发生变化")
                    data["nodes"]=staged
                    data["attempted"].update(signatures)
                    data.pop("started",None)
                    data["error"]=""
                    self.save(key,data)
                return {"count":len(ids)}
            except Exception as e:
                with p.lock:
                    data.pop("started",None)
                    data["error"]="归类失败，检查 Codex 登录和版本后可手动重试。"
                    if isinstance(e,ValueError) and not isinstance(e,json.JSONDecodeError):
                        data["error"]="无法采用此次归类，请检查内容或手动重试。"
                    self.save(key,data)
                raise ValueError(data["error"]) from e
