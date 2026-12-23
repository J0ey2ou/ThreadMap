"""Manual cross-conversation project summaries backed by verified local turn IDs."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets

import semantic
from bridge import BridgeError

SKILL=Path(__file__).resolve().parent/"skills"/"threadmap-project"/"SKILL.md"
KINDS=("done","working","decision","open")
TEXT={"type":"string"}


def obj(fields):
    return {"type":"object","additionalProperties":False,
            "properties":fields,"required":list(fields)}


CARD=obj({"kind":{"type":"string","enum":list(KINDS)},"title":TEXT,"detail":TEXT,
          "refs":{"type":"array","items":TEXT},"excerpt":TEXT})
SCHEMA=obj({"overview":TEXT,"nodes":{"type":"array","items":CARD}})
EMPTY={"overview":"","nodes":[]}


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def checked(result,allowed):
    """Require genuine, reviewable evidence on every clickable card."""
    if not isinstance(result,dict) or set(result)!=set(EMPTY):
        raise ValueError("项目摘要格式无效")
    def line(s,limit):
        if not isinstance(s,str) or not s.strip() or len(s)>limit:
            raise ValueError("项目摘要文字缺失或过长")
        return " ".join(s.split())
    nodes=result["nodes"]
    if not isinstance(nodes,list) or len(nodes)>40:
        raise ValueError("项目节点数量有误")
    cards=[]
    titles=set()
    for node in nodes:
        if not isinstance(node,dict) or set(node)!=set(CARD["properties"]) or node["kind"] not in KINDS:
            raise ValueError("项目节点类型无效")
        title=line(node["title"],90)
        if title in titles:
            raise ValueError("存在重复项目节点")
        titles.add(title)
        refs=node["refs"]
        if (not isinstance(refs,list) or not 1<=len(refs)<=8 or
                any(not isinstance(r,str) or r not in allowed for r in refs)):
            raise ValueError("没有找到节点对应的原始问答")
        # The primary evidence is first. Never display an invented quotation.
        refs=list(dict.fromkeys(refs))
        excerpt=node["excerpt"]
        if not isinstance(excerpt,str) or not 3<=len(excerpt)<=180 or not any(
                excerpt in text for text in semantic.qa(allowed[refs[0]]["row"])):
            excerpt=""
        cards.append({"kind":node["kind"],"title":title,"detail":line(node["detail"],600),
                      "refs":refs,"excerpt":excerpt})
    return {"overview":line(result["overview"],600),"nodes":cards}


def batches(items):
    group=[]
    size=0
    for item in items:
        q,a=semantic.qa(item["row"])
        record={"ref":item["ref"],"chat":item["chat"],"number":item["number"],
                "time":item["when"],"question":semantic.limit(q,3500),"answer":semantic.limit(a,9000)}
        cost=len(json.dumps(record,ensure_ascii=False))
        if group and (size+cost>55000 or len(group)>=20):
            yield group
            group=[]
            size=0
        group.append(record)
        size+=cost
    if group:
        yield group


class ProjectMap:
    def __init__(self,service):
        self.service=service
        self.file=service.state.parent/"projects"/(service.key+".json")

    def load(self):
        if self.file.exists():
            return json.loads(self.file.read_text(encoding="utf8"))
        return {"map":EMPTY,"seen":[],"updated":None}

    def save(self,snapshot):
        self.file.parent.mkdir(exist_ok=True,parents=True)
        temp=self.file.with_suffix("."+secrets.token_hex(5)+".tmp")
        temp.write_text(json.dumps(snapshot,ensure_ascii=False),encoding="utf8")
        os.replace(temp,self.file)

    def inventory(self):
        p=self.service.project
        items={}
        chats=[]
        running=duplicates=unavailable=0
        with p.lock:
            index=p.threads(force=True).copy()
            # Prefer the original thread for identical turns inherited by a fork.
            for tid,info in sorted(index.items(),key=lambda pair:pair[0]):
                chat={"id":tid,"label":info["title"],"count":0,"last":None,"failed":False,
                      "native":info["title"],"topics":[]}
                chats.append(chat)
                try:
                    stream=p.read(tid)
                    turns=stream.snapshot()
                except (KeyError,OSError):
                    chat["failed"]=True
                    unavailable+=1
                    continue
                labels=self.service.routing.load(tid)["nodes"]
                routed=self.service.routing.rows(tid,turns,{"nodes":labels})
                plan=semantic.outline(routed)
                if plan:
                    chat["label"]=plan[0]["title"]
                for number,row in enumerate(turns,1):
                    if not semantic.eligible(row):
                        running+=int(row["status"]=="running")
                        continue
                    chat.update(count=chat["count"]+1,last=row["id"])
                    sig=semantic.signature(row)
                    identity=[row["id"],sig]
                    node=labels.get(row["id"],{})
                    edit=self.service.labels.get(tid+"."+row["id"],{})
                    title=edit.get("name") or (node.get("signature")==sig and node.get("title"))
                    if title and routed[number-1]["kind"]!="background":
                        if not chat["topics"] and not plan:
                            chat["label"]=title
                        chat["topics"].append({"id":tid,"turn":row["id"],"number":number,"title":title})
                    if row["id"].startswith("local-"):
                        identity.append(tid)
                    key=digest(identity)[:16]
                    prior=items.get(key)
                    if prior:
                        duplicates+=1
                        if not prior["inherited"] or stream.parent:
                            continue
                    items[key]={"ref":key,"id":tid,"turn":row["id"],"number":number,
                                "row":row,"when":row["when"],"chat":digest(tid)[:10],
                                "inherited":bool(stream.parent)}
        ordered=sorted(items.values(),key=lambda x:(x["when"],x["id"],x["number"]))
        saved=self.load()
        removed=not set(saved["seen"]).issubset(items)
        seen=set() if removed else set(saved["seen"])
        groups=list(batches(x for x in ordered if x["ref"] not in seen))
        graph=EMPTY if removed else saved["map"]
        refs={r for card in graph["nodes"] for r in card["refs"]}
        sources={r:{k:items[r][k] for k in ("id","turn","number","when")} for r in refs if r in items}
        manifest=digest([sorted(items),saved,sorted(index)])
        view={"graph":graph,"sources":sources,"chats":chats,"completed":len(items),
              "running":running,"duplicates":duplicates,"unavailable":unavailable,
              "pending":len(items)-len(seen),"batches":len(groups),"revision":manifest,
              "reset":removed,"updated":None if removed else saved["updated"]}
        return view,groups,items,seen

    def action(self,req,update=False):
        if not update:
            return self.inventory()[0]
        if req.get("confirm") is not True:
            raise ValueError("请点击更新项目图谱并确认模型调用范围")
        with self.service.routing.exclusive("project"):
            view,groups,items,seen=self.inventory()
            if view["revision"]!=req.get("revision"):
                raise ValueError("对话范围已变化，请查看最新数量后重新确认")
            if view["unavailable"]:
                raise ValueError("部分对话文件不可用，已保留上次结果")
            graph=view["graph"]
            saved=self.load()
            p=self.service.project
            for group in groups:
                # Only report new Q&A and previous conclusions, not the project paths,
                # thread names, tool logs or other conversation histories.
                prior={ref for card in graph["nodes"] for ref in card["refs"]}
                lookup={r:{"chat":items[r]["chat"],"time":items[r]["when"]} for r in sorted(prior)}
                payload={"previous":graph,"previousSources":lookup,"turns":group}
                permitted=prior|{r["ref"] for r in group}
                try:
                    result=semantic.infer(payload,p.home,SKILL,SCHEMA)
                    graph=checked(result,{r:items[r] for r in permitted})
                except (ValueError,BridgeError,OSError,KeyError,TypeError) as e:
                    raise ValueError("项目汇总未完成。请核对 Codex 登录和模型输出，已保存的批次不会重复处理。") from e
                seen.update(row["ref"] for row in group)
                saved={"map":graph,"seen":sorted(seen),
                       "updated":datetime.now(timezone.utc).isoformat(timespec="seconds")}
                self.save(saved)
            return self.inventory()[0] if groups else view
