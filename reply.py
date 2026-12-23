"""Send one explicit, user-reviewed quotation to the end of its own conversation."""
from __future__ import annotations

import queue
import re
import threading
import time

from bridge import Client, BridgeError, open_chat
from timeline import UUID, pathkey, without_citations


def displayed(body):
    text=without_citations(body)
    text=re.sub(r"(?m)^#{1,6} ","",text)
    text=re.sub(r"\*\*([^*]+)\*\*",r"\1",text)
    text=re.sub(r"!?\[([^\]]+)\]\([^\)\n]+\)",r"\1",text)
    text=re.sub(r"(?m)^\|[ \t]*|[ \t]*\|$","",text)
    return re.sub(r"\s*\|\s*","  ·  ",text)


def draft(turns,req):
    if req.get("confirm") is not True:
        raise ValueError("请确认发送批注")
    if not turns or turns[-1]["status"]=="running":
        raise ValueError("原对话正在回复，请等本轮结束后再发送。")
    if turns[-1]["id"]!=req.get("latest"):
        raise ValueError("原对话已有新消息，请刷新后确认。")
    turn=next((t for t in turns if t["id"]==req.get("turn")),None)
    index=req.get("message")
    if not turn or type(index)!=int or not 0<=index<len(turn["messages"]):
        raise ValueError("找不到所选原文")
    msg=turn["messages"][index]
    question=req.get("question")
    quote=req.get("quote")
    if not isinstance(question,str) or not 1<=len(question.strip())<=6000:
        raise ValueError("请填写批注内容，最多 6000 字")
    if not isinstance(quote,str) or not 1<=len(quote.strip())<=6000:
        raise ValueError("请选择不超过 6000 字的原文")
    source=msg["body"].replace("\r\n","\n")
    if quote not in source and quote not in displayed(source):
        raise ValueError("引用与原文不一致，请重新选择")
    return "\n".join("> "+line for line in quote.strip().split("\n"))+"\n\n"+question.strip()


class Replies:
    def __init__(self,service):
        self.s=service
        self.lock=threading.Lock()
        self.status={}

    def check(self,key):
        with self.lock:
            return dict(self.status.get(key,{}))

    def send(self,req):
        key=req["id"]
        nonce=req.get("request")
        if not isinstance(nonce,str) or not UUID.fullmatch(nonce):
            raise ValueError("缺少批注操作编号")
        p=self.s.project
        with self.lock:
            prior=self.status.get(key,{})
            if prior.get("request")==nonce:
                return dict(prior)
            if prior.get("busy"):
                raise ValueError("请等待上一条批注完成")
            with p.lock:
                if key not in p.threads(force=True):
                    raise ValueError("找不到本项目中的来源对话")
                text=draft(p.read(key).snapshot(),req)
            state={"request":nonce,"busy":True,"error":"","sent":False}
            self.status[key]=state
        app=None
        started=False
        try:
            app=Client(p.root,p.home).__enter__()
            response=app.call("thread/resume",{"threadId":key,"excludeTurns":True})
            thread=response["thread"]
            if thread["id"]!=key or pathkey(thread.get("cwd",""))!=pathkey(p.root):
                raise BridgeError("Codex 返回的对话或工作目录与来源不符")
            latest=app.call("thread/turns/list",{"threadId":key,"itemsView":"summary",
                             "sortDirection":"desc","limit":1})["data"]
            if ((thread.get("status") or {}).get("type")=="active" or not latest or
                latest[0]["id"]!=req["latest"] or latest[0]["status"]=="inProgress"):
                raise BridgeError("原对话已变化或正在回复，请稍后刷新确认")
            with p.lock:
                if key not in p.threads(force=True) or draft(p.read(key).snapshot(),req)!=text:
                    raise BridgeError("原对话已变化，请刷新")
            started=True
            turn=app.call("turn/start",{"threadId":key,"input":[
                {"type":"text","text":text,"text_elements":[]}]})["turn"]["id"]
            state.update(sent=True,turn=turn)
            worker=threading.Thread(target=self.finish,args=(key,state,app),daemon=True)
            worker.start()
            app=None
            try:
                open_chat(key)
            except OSError:
                pass
            return self.check(key)
        except (OSError,BridgeError,ValueError,KeyError,TypeError,AttributeError) as exc:
            msg=("发送状态不确定，请先到原对话核对，避免重复发送。" if started else
                 "未发送。请确认原对话空闲且 Codex CLI 可用，或复制批注到原对话。")
            with self.lock:
                state.update(busy=False,error=msg)
            raise ValueError(msg) from exc
        finally:
            if app:
                app.close()

    def finish(self,key,state,app):
        # Keep the app-server connection alive for the full turn after HTTP returns.
        error="已提交批注，请在原对话检查完成情况。"
        try:
            while True:
                try:
                    frame=app.notices.get(timeout=30)
                except queue.Empty:
                    self.s.last_access=time.monotonic()
                    continue
                if not frame:
                    break
                data=frame.get("params",{})
                if frame.get("method")=="turn/completed" and data.get("threadId")==key and (
                        data["turn"]["id"]==state["turn"]):
                    error="" if data["turn"]["status"]=="completed" else "批注已发出，回答未完成，请回到原对话检查。"
                    break
        finally:
            try:
                app.close()
            finally:
                with self.lock:
                    state.update(busy=False,error=error)
