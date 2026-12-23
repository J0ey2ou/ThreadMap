"""Offline Codex integration check: two historical turns, then an attributed reply.
Only a disposable CODEX_HOME and a local fake Responses server are used.
"""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import threading
from unittest.mock import patch
import os
import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
import uuid

from bridge import Client
from timeline import Project


from threadmap import Service


class Fixture(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def do_POST(self):
        assert self.path.endswith("/responses"),self.path
        self.rfile.read(int(self.headers.get("Content-Length",0)))
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        events=[{"type":"response.created","response":{"id":"resp_mock"}},
                {"type":"response.output_item.done","output_index":0,"item":{
                    "id":"msg_mock","type":"message","role":"assistant","phase":"final_answer",
                    "content":[{"type":"output_text","text":self.server.fixture}]}},
                {"type":"response.completed","response":{"id":"resp_mock","status":"completed"}}]
        for event in events:
            self.wfile.write(("event: "+event["type"]+"\ndata: "+json.dumps(event)+"\n\n").encode())
        self.server.requests+=1


def verify(server):
    port=server.server_port
    with tempfile.TemporaryDirectory(prefix="tm-check-") as folder:
        root = Path(folder)
        home = root / "codex"
        now = datetime.now(timezone.utc)
        stamp = now.isoformat(timespec="milliseconds").replace("+00:00","Z")
        parent = str(uuid.uuid4())
        ids = [str(uuid.uuid4()) for _ in range(2)]
        path = home / "sessions" / now.strftime("%Y/%m/%d") / (
            "rollout-" + now.strftime("%Y-%m-%dT%H-%M-%S-") + parent + ".jsonl")
        path.parent.mkdir(parents=True)
        (home/"config.toml").write_text(f'''
model_provider = "fixture"
model = "gpt-5.4"
check_for_update_on_startup = false
[analytics]
enabled = false
[model_providers.fixture]
name = "Local test only"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
''',encoding="utf8")
        with path.open("w", encoding="utf8") as f:
            def emit(kind, **data):
                f.write(json.dumps({"timestamp": stamp, "type": kind, "payload": data}) + "\n")
            emit("session_meta", id=parent, timestamp=stamp, cwd=str(root), originator="codex_cli_rs",
                 cli_version="0.179.0", source="cli", model_provider="fixture")
            for i, key in enumerate(ids):
                q, a = "question"+str(i), "answer"+str(i)
                emit("event_msg",type="task_started",turn_id=key,started_at=int(time.time()))
                emit("response_item",type="message", role="user",content=[{"type":"input_text","text":q}])
                emit("event_msg",type="user_message",message=q,images=[],local_images=[],text_elements=[])
                emit("response_item",type="message", role="assistant",phase="final_answer",content=[{"type":"output_text","text":a}])
                emit("event_msg",type="agent_message",message=a,phase="final_answer")
                emit("event_msg",type="task_complete",turn_id=key,last_agent_message=a,completed_at=int(time.time()))
        with Client(root,home) as client:
            meta=client.call("thread/resume",{"threadId":parent,"excludeTurns":True})
            assert meta["thread"]["id"]==parent
            assert meta["modelProvider"]=="fixture"
        proj=Project(root,home)
        for _ in range(60):
            if parent in proj.threads(force=True):
                break
            time.sleep(.05)
        assert parent in proj.threads(force=True),"synthetic session not indexed"
        service=Service(proj,parent,root/"local.json")
        before=service.snapshot(parent,None)["turns"]
        assert [t["id"] for t in before]==ids
        msg=next(i for i,m in enumerate(before[0]["messages"]) if m["kind"]=="answer")
        with patch("reply.open_chat") as opened:
            result=service.action("/reply",{"id":parent,"turn":ids[0],"latest":ids[1],
                "message":msg,"quote":"answer0","question":"follow up",
                "confirm":True,"request":str(uuid.uuid4())})
            assert result["sent"],result
            opened.assert_called_once_with(parent)
            for _ in range(200):
                if not service.replies.check(parent).get("busy"):break
                time.sleep(.1)
            status=service.replies.check(parent)
            print("Finished reply:",status)
            assert not status["busy"] and not status["error"],status
        for _ in range(80):
            after=service.snapshot(parent,None)["turns"]
            if len(after)==3 and after[-1]["status"]=="completed":break
            time.sleep(.05)
        assert [t["id"] for t in after]==ids+[result["turn"]],len(after)
        assert any(m["body"]=="> answer0\n\nfollow up" for m in after[-1]["messages"]),after[-1]
        assert any(m["body"]=="fixture result" for m in after[-1]["messages"]),after[-1]
        assert list(proj.threads(force=True))==[parent]
        print("Verified: quote from turn 1 appended as turn 3, turn 2 retained. No branch.")
        server.fixture=json.dumps({"outline":[
            {"title":"Walkability","summary":"Walking distance to parks","source":2,"previous":[],"members":[]}],
            "nodes":[{"id":turn,"kind":kind,"parent":None,"anchor":None,"title":"Topic "+str(i),
                      "summary":"Synthetic transcript","points":[],"focus":None,
                      "section":"Walkability" if kind=="branch" else None}
                     for i,(turn,kind) in enumerate(zip(ids+[result["turn"]],["background","framework","branch"]))]})
        request={"op":"rebuild","id":parent,"confirm":True,
                 "revision":service.snapshot(parent,None)["routing"]["revision"]}
        assert service.action("/routing",request)["count"]==3
        arranged=service.snapshot(parent,None)
        assert arranged["outline"][0]["source"]==ids[1]
        assert arranged["turns"][0]["kind"]=="background"
        assert arranged["turns"][2]["section"]=="Walkability"
        print("Offline structured route kept background separate and resolved the outline source.")
        view,_,items,_=service.projectmap.inventory()
        ref=next(r for r,obj in items.items() if obj["number"]==3)
        server.fixture=json.dumps({"overview":"Local integration check","nodes":[
            {"kind":"done","title":"Reply inserted","detail":"History preserved",
            "excerpt":"fixture result","refs":[ref]}]})
        graph=service.action("/project-update",{"confirm":True,"revision":view["revision"]})
        assert graph["sources"][ref]["turn"]==result["turn"]
        assert graph["pending"]==0
        assert list(proj.threads(force=True))==[parent]
        print("Local structured summary points back to original reply.")
        time.sleep(.4)  # Windows can briefly retain the subprocess working directory.


if __name__=="__main__":
    with ThreadingHTTPServer(("127.0.0.1",0),Fixture) as server:
        server.requests=0
        server.fixture="fixture result"
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            with patch.dict(os.environ,{"OPENAI_API_KEY":"test-only","CODEX_API_KEY":"test-only",
                     "OPENAI_BASE_URL":"http://127.0.0.1:%d/v1"%server.server_port,"CODEX_THREAD_ID":""}):
                verify(server)
            assert server.requests==3
        finally:
            server.shutdown()
            worker.join()
