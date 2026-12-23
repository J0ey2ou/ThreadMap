import json
import os
import sqlite3
import tempfile
import threading
from pathlib import Path
import http.client
from unittest import TestCase, main, mock, skipUnless
import uuid

from timeline import Project,Rollout
from threadmap import Service,host,Workspaces
from watch import Changes
import semantic


def uid():
    return str(uuid.uuid4())


def event(kind,**fields):
    return (json.dumps({"type":"event_msg","timestamp":"2026-01-01T00:00:00Z",
                        "payload":{"type":kind,**fields}},ensure_ascii=False)+"\n").encode()


def message(kind,s,phase=None):
    return event("item_completed",item={"type":kind,"id":uid(),"phase":phase,
                                      "content":[{"type":"Text","text":s}]})


class Tests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home=Path(self.tmp.name)
        self.source=uid()
        self.root=self.home/"test"
        self.root.mkdir()
        sessions=self.home/"sessions"
        sessions.mkdir()
        self.file=sessions/(self.source+".jsonl")
        self.first=uid()
        self.second=uid()
        self.file.write_bytes(
            event("task_started",turn_id=self.first)+
            message("UserMessage","先做项目原型")+
            message("Reasoning","private-thought")+
            message("McpToolCall","hidden-output")+
            message("AgentMessage","已完成第一版","final_answer")+
            event("task_complete",turn_id=self.first,last_agent_message="已完成第一版")+
            event("task_started",turn_id=self.second)+
            message("UserMessage","为什么这样设计？"))
        c=sqlite3.connect(self.home/"state_5.sqlite")
        c.execute("CREATE TABLE threads (id,rollout_path,cwd,title,archived,updated_at,thread_source,source)")
        for key,path,cwd,kind,archived in [
                (self.source,self.file,self.root,"user",0),
                (uid(),self.file,self.root,"guardian_review",0),
                (uid(),self.file,self.home,"user",0),
                (uid(),self.file,self.root,"user",1),
                (uid(),self.home/"outside.jsonl",self.root,"user",0)]:
            c.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)",
                      (key,str(path),str(cwd),"test",archived,1,kind,"vscode"))
        c.commit()
        c.close()
        self.project=Project(self.root,self.home)
        self.api=Service(self.project,self.source,self.home/"labels.json")
        self.read=lambda:self.api.snapshot(None,None)

    def test_scoped(self):
        d=self.read()
        self.assertEqual([x["id"] for x in d["threads"]],[self.source])
        self.assertNotIn("private-thought",str(d))
        self.assertNotIn("hidden-output",str(d))
        self.assertNotIn(str(self.home),str(d))
        self.assertEqual(d["turns"][1]["parent"],None)
        self.assertTrue(all(t["kind"]=="pending" for t in d["turns"]))
        self.assertNotIn("为什么",d["turns"][1]["title"])
        self.assertEqual(len(d["turns"][0]["messages"]),2)
        self.assertEqual(d["turns"][0]["status"],"completed")
        self.assertEqual(d["turns"][1]["status"],"running")
        self.assertRaises(KeyError,self.api.snapshot,uid(),None)
        self.assertEqual(self.api.snapshot(None,d["rev"]),{"unchanged":True})

    def test_switch(self):
        spaces=Workspaces(self.api)
        other=self.home/"Other"
        other.mkdir()
        key=uid()
        other_file=self.home/"sessions"/(key+".jsonl")
        other_file.write_bytes(self.file.read_bytes())
        db=sqlite3.connect(self.home/"state_5.sqlite")
        db.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)",
                  (key,str(other_file),str(other),"Other",0,1,"user","vscode"))
        db.commit()
        db.close()
        self.assertEqual(len(spaces.discover(None)["items"]),1)
        dest=spaces.discover(str(other))
        self.assertEqual(len(dest["items"]),2)
        branch=spaces.resolve(dest["active"])
        self.assertEqual(branch.snapshot(None,None)["id"],key)
        self.assertRaises(KeyError,branch.snapshot,self.source,None)
        self.assertEqual(spaces.resolve(None),self.api)
        self.assertRaises(ValueError,spaces.discover,"../Other")
        self.assertRaises(ValueError,spaces.discover,r"\\server\name")

    @skipUnless(os.name=="nt","Windows file notifications")
    def test_notifications_ignore_other_sessions_and_idle(self):
        with Changes(self.file) as watcher:
            other=self.file.with_name("other.jsonl")
            other.write_bytes(b"not a chat\n")
            # Drain notifications for a different file in the same directory.
            self.assertIs(watcher.wait(2500),False)
            for _ in range(8):
                result=watcher.wait(2200)
                self.assertIsNot(result,True)
                if result is None:
                    break
            self.assertIsNone(result)
            with self.file.open("ab") as f:
                f.write(message("AgentMessage","更新","final_answer"))
            self.assertIs(watcher.wait(2000),True)

    @skipUnless(os.name=="nt","Windows file notifications")
    def test_push(self):
        d=self.read()
        with host(self.api) as server:
            th=threading.Thread(target=server.serve_forever,daemon=True)
            th.start()
            conn=http.client.HTTPConnection(server.authority,timeout=5)
            try:
                conn.request("POST","/events",json.dumps({"id":self.source,"marker":d["marker"]}),
                    {"Content-Type":"application/json","Origin":"http://"+server.authority,
                     "X-ThreadMap":self.api.token})
                r=conn.getresponse()
                self.assertEqual(r.status,200)
                self.assertEqual(json.loads(r.readline())["event"],"ready")
                with self.file.open("ab") as f:
                    f.write(message("AgentMessage","进度更新","commentary"))
                self.assertEqual(self.read()["marker"],d["marker"])
                with self.file.open("ab") as f:
                    f.write(message("AgentMessage","答复完成","final_answer"))
                self.assertEqual(json.loads(r.readline())["event"],"reply")
                self.assertNotEqual(self.read()["marker"],d["marker"])
                with self.file.open("ab") as f:
                    f.write(event("task_complete",turn_id=self.second))
                self.assertEqual(json.loads(r.readline())["event"],"reply")
                self.assertEqual(self.read()["turns"][-1]["status"],"completed")
                r.close()
            finally:
                conn.close()
                server.shutdown()
                th.join()

    def test_live(self):
        d=self.read()
        msg=message("AgentMessage","新增同步功能","commentary")
        with self.file.open("ab") as f:f.write(msg[:-3])
        self.assertEqual(len(self.read()["turns"][-1]["messages"]),1)
        with self.file.open("ab") as f:
            f.write(msg[-3:]+message("AgentMessage","实现完成","final_answer")+
                    event("task_complete",turn_id=self.second))
        new=self.api.snapshot(None,d["rev"])
        self.assertEqual(len(new["turns"][1]["messages"]),3)
        self.assertEqual(new["turns"][1]["status"],"completed")
        with self.file.open("ab") as f:f.write(event("thread_rolled_back",num_turns=1))
        self.assertEqual(len(self.read()["turns"]),1)
        self.file.write_bytes(b"")
        self.assertFalse(self.read()["turns"])

    def test_legacy(self):
        self.file.write_bytes(event("task_started",turn_id=self.first)+
                              event("user_message",message="hello")+
                              event("agent_message",message="world")+
                              event("turn_aborted",turn_id=self.first))
        t=self.read()["turns"][0]
        self.assertEqual(len(t["messages"]),2)
        self.assertEqual(t["status"],"interrupted")

    def enable(self):
        return self.api.action("/routing",{"op":"enable","confirm":True,"id":self.source})

    def done(self):
        with self.file.open("ab") as f:
            f.write(message("AgentMessage","中间测试不应发往归类器","commentary"))
            f.write(message("AgentMessage","因为要保留用户的阅读位置。","final_answer"))
            f.write(event("task_complete",turn_id=self.second))

    @mock.patch("semantic.classify")
    def test_auto_once_only_after_completion(self,model):
        request={"id":self.source,"op":"auto","turn":self.second}
        self.assertRaises(ValueError,self.api.action,"/routing",request)
        self.enable()
        self.assertEqual(self.api.action("/routing",request),{"count":0})
        model.assert_not_called()
        self.done()
        self.assertEqual(self.read()["routing"]["auto"],self.second)
        model.return_value={"nodes":[dict(id=self.second,title="保留原文阅读位置",
             summary="设计采用原文定位以便追问后恢复阅读。",parent=None,anchor=None,kind="main")]}
        self.assertEqual(self.api.action("/routing",request),{"count":1})
        self.assertEqual(self.api.action("/routing",request),{"count":0})
        self.assertIsNone(self.read()["routing"]["auto"])
        model.assert_called_once()
        txt=str(model.call_args.args[0])
        for private in ("private-thought","hidden-output","中间测试","先做项目原型"):
            self.assertNotIn(private,txt)
        self.assertIn("为什么这样设计",txt)
        self.assertIn("因为要保留",txt)
        reopened=Service(self.project,self.source,self.api.state)
        state=reopened.snapshot(None,None)
        self.assertEqual(state["turns"][1]["title"],"保留原文阅读位置")
        self.assertIsNone(state["routing"]["auto"])

    @mock.patch("semantic.classify")
    def test_failed_no_retry(self,model):
        self.enable()
        self.done()
        model.side_effect=OSError()
        request={"id":self.source,"op":"auto","turn":self.second}
        self.assertRaises(ValueError,self.api.action,"/routing",request)
        self.assertEqual(self.api.action("/routing",request),{"count":0})
        self.assertTrue(self.read()["routing"]["error"])
        self.assertEqual(self.read()["turns"][1]["kind"],"pending")
        self.assertEqual(model.call_count,1)

    @mock.patch("semantic.classify")
    def test_cross_turn_graph_and_manual_precedence(self,model):
        self.done()
        third,fourth=uid(),uid()
        with self.file.open("ab") as f:
            for key in (third,fourth):
                f.write(event("task_started",turn_id=key))
                f.write(message("UserMessage","再说说之前那部分"))
                f.write(message("AgentMessage","我们可以分步骤处理。","final_answer"))
                f.write(event("task_complete",turn_id=key))
        self.enable()
        reply=[dict(id=k,kind="branch" if p else "main",title="任务结果"+str(i),
                    parent=p,anchor=None,summary="项目讨论结果保留。")
               for i,(k,p) in enumerate([(self.first,None),(self.second,None),(third,self.first),(fourth,third)])]
        model.return_value={"nodes":reply}
        self.api.action("/routing",{"id":self.source,"op":"history","confirm":True})
        self.assertEqual([r["parent"] for r in self.read()["turns"]],[None,None,self.first,third])
        self.api.action("/mark",{"id":self.source,"turn":third,"mode":"main","name":"手工归纳"})
        row=self.read()["turns"][2]
        self.assertEqual(row["source"],"manual")
        self.assertEqual(row["kind"],"main")
        self.assertEqual(row["title"],"手工归纳")
        data=model.call_args.args[0]
        for bad in (fourth,third,uid()):
            reply[2]["parent"]=bad
            self.assertRaises(ValueError,semantic.validate,{"nodes":reply},data)
        reply[2]["parent"]=self.first
        reply[2]["title"]="再说说之前那部分"
        self.assertRaises(ValueError,semantic.validate,{"nodes":reply},data)
        reply[2]["title"]="新标题"
        reply[2]["id"]=self.first
        self.assertRaises(ValueError,semantic.validate,{"nodes":reply},data)

    @mock.patch("semantic.classify")
    def test_next_question_does_not_hide_completed_reply(self,model):
        self.enable()
        self.done()
        with self.file.open("ab") as f:
            f.write(event("task_started",turn_id=uid()))
            f.write(message("UserMessage","接着说下一步"))
        self.assertEqual(self.read()["routing"]["auto"],self.second)
        model.return_value={"nodes":[dict(id=self.second,kind="main",parent=None,anchor=None,
            title="恢复文档阅读位置",summary="解释了如何保留阅读位置。")]}
        self.api.action("/routing",{"op":"auto","id":self.source,"turn":self.second})
        self.assertNotIn("接着说下一步",str(model.call_args.args[0]))
        self.assertIsNone(self.read()["routing"]["auto"])

    def test_chapter_anchor_and_long_history(self):
        item={**self.read()["turns"][0],"kind":"main","source":"codex",
              "title":"导入时保留空日期","summary":"建立数据导入规则。"*20,
              "messages":[{"kind":"user","body":"导入数据"},
                          {"kind":"answer","body":"## 空日期\n日期为空时保留空值。"}]}
        rows=[{**item,"id":uid()} for _ in range(2)]
        target=rows[-1]["id"]
        payload=semantic.packet(rows,[target])
        node=dict(id=target,kind="branch",parent=rows[0]["id"],title="空值规则的适用范围",
                  summary="解释导入规则。",anchor="空日期")
        self.assertEqual(semantic.validate({"nodes":[node]},payload)[target]["anchor"],"空日期")
        node["anchor"]="无此章节"
        self.assertIsNone(semantic.validate({"nodes":[node]},payload)[target]["anchor"])
        rows[1:1]=[{**item,"id":uid()} for _ in range(800)]
        data=semantic.packet(rows,[target])
        self.assertLessEqual(len(json.dumps(data,ensure_ascii=False)),120000)
        self.assertEqual(data["history"][0]["id"],rows[0]["id"])
        self.assertEqual(data["history"][-1]["id"],rows[-2]["id"])
        self.assertEqual(data["turns"][0]["id"],target)

    def test_edit(self):
        before=self.file.read_bytes()
        a={"id":self.source,"turn":self.second,"name":"跟踪","mode":"main","pinned":True}
        self.api.action("/mark",a)
        t=self.read()["turns"][1]
        self.assertEqual(t["title"],"跟踪")
        self.assertTrue(t["pinned"])
        self.assertIsNone(t["parent"])
        self.assertEqual(self.file.read_bytes(),before)
        self.assertRaises(ValueError,self.api.action,"/mark",{**a,"mode":self.second})

    @mock.patch("reply.open_chat")
    @mock.patch("reply.Client")
    def test_send_reviewed_reply_only_to_original(self,client,opener):
        a={"id":self.source,"turn":self.first,"request":uid(),"message":1,
           "latest":self.second,"quote":"第一版","question":"请解释这项改动"}
        self.assertRaises(ValueError,self.api.action,"/fork",a)
        self.assertRaises(ValueError,self.api.action,"/reply",{**a,"confirm":True})
        self.done()
        for extra in ({"confirm":False},{"quote":"无关文字"},{"latest":self.first},{"id":uid()}):
            self.assertRaises(ValueError,self.api.action,"/reply",{**a,"confirm":True,**extra})
        client.assert_not_called()
        app=client.return_value.__enter__.return_value
        app.call.side_effect=[{"thread":{"id":self.source,"cwd":str(self.root)}},
                              {"data":[{"id":self.second,"status":"completed"}]},
                              {"turn":{"id":"added"}}]
        app.notices.get.return_value={"method":"turn/completed","params":{
            "threadId":self.source,"turn":{"id":"added","status":"completed"}}}
        for _ in range(2):
            self.assertTrue(self.api.action("/reply",{**a,"confirm":True})["sent"])
        self.assertEqual([c.args[0] for c in app.call.call_args_list],
                         ["thread/resume","thread/turns/list","turn/start"])
        params=app.call.call_args.args[1]
        self.assertEqual(params["threadId"],self.source)
        self.assertEqual(params["input"][0]["text"],"> 第一版\n\n请解释这项改动")
        opener.assert_called_once_with(self.source)

    @mock.patch("semantic.infer")
    def test_update_only_on_confirm_cross_chat_and_increment(self,model):
        self.done()
        other=uid()
        path=self.file.with_name(other+".jsonl")
        other_turn=uid()
        path.write_bytes(self.file.read_bytes()+event("task_started",turn_id=other_turn)+
                         message("UserMessage","修复空日期")+
                         message("AgentMessage","已实现空日期保留并通过测试","final_answer")+
                         event("task_complete",turn_id=other_turn))
        db=sqlite3.connect(self.home/"state_5.sqlite")
        db.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)",
                   (other,str(path),str(self.root),"另一个会话",0,2,"user","vscode"))
        db.commit()
        db.close()
        view=self.api.action("/project-map",{})
        self.assertEqual(len(view["chats"]),2)
        self.assertEqual((view["pending"],view["duplicates"]),(3,2))
        self.assertRaises(ValueError,self.api.action,"/project-update",{})
        self.assertRaises(ValueError,self.api.action,"/project-update",{"confirm":True,"revision":"stale"})
        model.assert_not_called()
        def run(payload,*args):
            rows=payload["turns"]
            for private in ("private-thought","hidden-output","中间测试",str(self.root)):
                self.assertNotIn(private,str(payload))
            if payload["previousSources"]:
                self.assertEqual(len(rows),1)
                self.assertEqual(rows[0]["question"],"核验项目")
                return payload["previous"]
            by_name={r["question"]:r["ref"] for r in rows}
            return {"overview":"日期导入已完成，等待验收","nodes":[
                {"kind":"done","title":"空日期已验证","detail":"保留空日期并通过测试。",
                 "refs":[by_name["修复空日期"],by_name["先做项目原型"]],"excerpt":"空日期保留"},
                {"kind":"decision","title":"选择保留空值","detail":"避免改变含义。",
                 "refs":[by_name["修复空日期"]],"excerpt":"伪造摘录"},
                {"kind":"open","title":"需组织验收","detail":"需要最终检查。",
                 "refs":[by_name["先做项目原型"]],"excerpt":""}]}
        model.side_effect=run
        def update(v):
            return self.api.action("/project-update",{"confirm":True,"revision":v["revision"]})
        d=update(view)
        card=d["graph"]["nodes"][0]
        self.assertEqual(d["graph"]["nodes"][1]["excerpt"],"")
        src=d["sources"][card["refs"][0]]
        self.assertEqual((src["id"],src["turn"]),(other,other_turn))
        self.assertIn(src["turn"],[t["id"] for t in self.api.snapshot(other,None)["turns"]])
        update(d)
        model.assert_called_once()
        with self.file.open("ab") as f:
            f.write(event("task_started",turn_id=uid())+message("UserMessage","核验项目")+
                    message("AgentMessage","验收仍未开始","final_answer")+event("task_complete"))
        self.assertRaises(ValueError,update,d)
        updated=update(self.api.action("/project-map",{}))
        self.assertEqual(updated["pending"],0)
        self.assertEqual(model.call_count,2)
        with self.file.open("ab") as f:
            f.write(event("thread_rolled_back",num_turns=1))
        self.assertTrue(self.api.action("/project-map",{})["reset"])

    @mock.patch("semantic.infer")
    def test_project_rejects_invented_evidence(self,model):
        model.return_value={"overview":"状态未知","nodes":[dict(
            title="测试",detail="未知结果",kind="open",refs=["madeup"],excerpt="")]}
        d=self.api.action("/project-map",{})
        self.assertRaises(ValueError,self.api.action,"/project-update",{"confirm":True,"revision":d["revision"]})
        self.assertFalse(self.api.projectmap.file.exists())

    def test_points(self):
        import points
        text="## 目前实现的功能\n- **追踪**：事件驱动更新。\n- **搜索**：按文件名检索。"
        pts=points.derive(text)
        self.assertEqual(len(pts),2)
        self.assertIn("按文件名",pts[1]["text"])
        self.assertIn(pts[0]["quote"],text)
        match=points.locate({"points":pts},{"anchor":"目前实现的功能","messages":[],
                            "title":"文件名检索问题","summary":"按文件名搜索"},None)
        self.assertEqual(match,pts[1])
        self.assertEqual(points.derive(text,[{"text":"坏要点","quote":"虚假引用"}]),pts)

    def test_preview_and_citation_cleanup(self):
        import points
        import reply
        text='## 验证结果\n导入流程已通过验证。\n\n## 附件\n::codex-file-citation{path="D:/Example/demo.txt" line=2}'
        first=self.read()["turns"][0]
        self.assertEqual(first["source"],"local")
        self.assertNotIn("待归类",first["title"])
        self.assertNotIn("先做",first["title"])
        self.assertNotIn("citation",str(points.derive(text)))
        self.assertNotIn("Example",reply.displayed(text))
        self.assertNotIn("Example",semantic.for_model(text))
        self.assertEqual(semantic.for_model('核对 C:/Example/demo.xlsx 的数据'),"核对 [本地路径] 的数据")
        self.assertEqual(points.preview('::codex-file-citation{path="D:/test"}',[]),"查看本轮回复")
        t={**first,"messages":[{"kind":"answer","body":text}]}
        self.assertEqual(self.api.routing.rows(self.source,[t],{"nodes":{}})[0]["source"],"incomplete")
        self.assertFalse(semantic.eligible(t))

    @staticmethod
    def fake_route(payload,home):
        return {"nodes":[dict(id=t["id"],kind="main",parent=None,anchor=None,
            title="离线验证新回复",summary="已核对模拟回复和本地配置。") for t in payload["turns"]]}

    @mock.patch("semantic.classify")
    def test_history_without_project_consent(self,model):
        model.side_effect=self.fake_route
        req={"op":"history","id":self.source}
        self.assertRaises(ValueError,self.api.action,"/routing",req)
        self.assertRaises(ValueError,self.api.action,"/routing",{**req,"confirm":True,"targets":[uid()]})
        model.assert_not_called()
        self.api.action("/routing",{**req,"confirm":True,"targets":[self.first]})
        self.assertEqual(model.call_count,1)
        self.assertFalse(self.read()["routing"]["enabled"])
        self.assertFalse(self.api.tracking.policy())

    def track(self,op="start"):
        return self.api.action("/tracking",{"op":op,"id":self.source,"confirm":True})

    @mock.patch("semantic.classify")
    def test_project_scope_resume_and_mute(self,model):
        from datetime import datetime, timezone
        model.side_effect=self.fake_route
        tracker=self.api.tracking
        self.assertRaises(ValueError,self.api.action,"/tracking",{"op":"start","id":self.source})
        self.assertRaises(ValueError,self.api.action,"/tracking",{"op":"start","id":uid(),"confirm":True})
        self.assertFalse(tracker.file.exists())
        def append_pair():
            tk=uid()
            with self.file.open('ab') as f:
                f.write(event("task_started",turn_id=tk)+message("UserMessage","生成一份结果")+
                        message("AgentMessage","已核对结果","final_answer")+
                        event("task_complete",turn_id=tk).replace(b"2026-01-01T00:00:00Z",
                              datetime.now(timezone.utc).isoformat().encode()))
            return tk
        with mock.patch.object(tracker,"start"):
            self.assertTrue(self.track()["enabled"])
            saved=tracker.policy()
            self.assertTrue(self.track()["enabled"])
            self.assertEqual(tracker.policy(),saved)
            self.assertIsNone(self.read()["routing"]["auto"])
            self.assertEqual(self.read()["routing"]["missing"],1)
            self.track("pause")
            append_pair()
            self.assertFalse(self.track()["enabled"])
            self.track("resume")
            self.assertIsNone(self.read()["routing"]["auto"])
            self.api.action("/routing",{"op":"disable","id":self.source})
            append_pair()
            self.assertIsNone(self.read()["routing"]["auto"])
            self.api.action("/routing",{"op":"enable","id":self.source,"confirm":True})
            self.assertIsNone(self.read()["routing"]["auto"])
            a,b=append_pair(),append_pair()
            self.assertEqual(self.api.routing.status(self.project.read(self.source).snapshot(),self.api.routing.load(self.source))["auto"],a)
            self.assertIsNone(self.read()["routing"]["auto"])
            tracker.drain(self.source)
            tracker.drain(self.source)
            self.assertEqual([args.args[0]["turns"][0]["id"] for args in model.call_args_list],[a,b])
            self.assertFalse(self.api.projectmap.file.exists())
            self.assertEqual(self.read()["routing"]["processed"],2)
            self.assertFalse(Service(Project(self.home,self.home),None,self.api.state).tracking.policy())

    @skipUnless(os.name=="nt","Windows project directory notifications")
    @mock.patch("semantic.classify")
    def test_live_project_other_thread_once_across_windows(self,model):
        import time
        from datetime import datetime, timezone
        model.side_effect=self.fake_route
        other=Service(Project(self.root,self.home),self.source,self.api.state)
        a,b=self.api.tracking,other.tracking
        # The launcher POST finishes before the next answer. Its request thread
        # must be free to exit without cancelling the project's first notification.
        starter=threading.Thread(target=self.track)
        starter.start()
        starter.join(timeout=8)
        self.assertFalse(starter.is_alive())
        b.start()
        try:
            self.assertTrue(a.watcher.is_alive() and b.watcher.is_alive())
            day=self.home/"sessions"/"2030"/"01"/"05"
            day.mkdir(parents=True)
            for cwd in (self.home,self.root):
                tid=uid()
                file=day/("rollout-"+tid+".jsonl")
                with sqlite3.connect(self.home/"state_5.sqlite") as db:
                    db.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)",
                        (tid,str(file),str(cwd),"新对话",0,5,"user","cli"))
                db.close()
                target=uid()
                file.write_bytes(event("task_started",turn_id=target)+
                    message("UserMessage","处理 "+("当前项目" if cwd==self.root else "其他项目"))+
                    message("AgentMessage","处理中","commentary"))
                time.sleep(.15)
                self.assertEqual(model.call_count,0)
                with file.open("ab") as stream:
                    stream.write(message("AgentMessage","已完成处理","final_answer")+
                        event("task_complete",turn_id=target).replace(b"2026-01-01T00:00:00Z",
                            datetime.now(timezone.utc).isoformat().encode()))
            deadline=time.monotonic()+6
            while time.monotonic()<deadline and (tid not in a.observed or tid not in b.observed
                                                   or not self.api.routing.load(tid)["nodes"]):
                time.sleep(.03)
            self.assertIn(target,self.api.routing.load(tid)["nodes"])
            self.assertIn(tid,a.observed)
            self.assertIn(tid,b.observed)
            self.assertFalse(a.error)
            self.assertIn("当前项目",str(model.call_args.args[0]))
            self.assertNotIn("其他项目",str(model.call_args.args[0]))
            self.assertEqual(model.call_count,1)
            self.assertFalse(self.api.routing.load(self.source)["nodes"])
        finally:
            self.track("pause")
            a.close()
            b.close()

    @mock.patch("semantic.classify")
    def test_index_contention_recovers_without_reissuing_inference(self,model):
        tracker=self.api.tracking
        with mock.patch.object(tracker,"start"):
            self.track()
        paths={Path(self.file.name)}
        with mock.patch.object(tracker.stop,"wait",return_value=False):
            with mock.patch.object(self.project,"threads",side_effect=sqlite3.OperationalError("busy")) as read:
                tracker.notice(paths)
                self.assertEqual(read.call_count,3)
                self.assertTrue(tracker.error)
            tracker.notice({Path("unrelated.tmp")})
            self.assertTrue(tracker.error)
            with mock.patch.object(tracker,"dispatch",side_effect=[PermissionError(),True]) as retry:
                tracker.notice(paths)
                self.assertEqual(retry.call_count,2)
            self.assertFalse(tracker.error)
            tracker.error="old index error"
            tracker.notice(paths)
            self.assertFalse(tracker.error)
        model.assert_not_called()

    def paper(self):
        pairs=[
            ("文件统一放在E盘，原来的不动","好，之后保留原件。"),
            ("先核对公园边界","两处边界重复。"),
            ("文章先谈空间分布再谈出行时间","按这两个问题组织全文。"),
            ("核算步行时间","按步行路网完成了核对。"),
            ("第4轮为什么排除封闭道路","行人不能通行。"),
            ("把出行时间改为出行障碍并移至第一节","已经调整论证顺序。"),
            ("从空间分布拆出边界核对一节","边界调整独立成节。")]
        keys=[uid() for _ in pairs]
        with self.file.open("wb") as f:
            for k,(q,a) in zip(keys,pairs):
                f.write(event("task_started",turn_id=k)+message("UserMessage",q)+
                        message("AgentMessage",a,"final_answer")+event("task_complete",turn_id=k))
        def item(i,kind,title,section=None,parent=None):
            return dict(id=keys[i-1],kind=kind,title=title,summary="本轮已核对相关内容。",
                        section=section,parent=parent,anchor=None,focus=None,points=[])
        def part(title,source,previous=(),members=()):
            return dict(title=title,source=source,summary="回答该部分的研究问题。",
                        previous=list(previous),members=list(members))
        a=part("空间分布",3)
        b=part("出行时间",3)
        c=part("出行障碍",6,["出行时间"])
        d=part("边界核对",7,members=[2])
        first={"outline":[a,b],"nodes":[item(1,"main","统一文件保存目录"),
            item(2,"branch","识别重复边界","空间分布"),item(3,"framework","确定文章的两个论题"),
            item(4,"branch","按路网复核时长","出行时间")]}
        last={"outline":[c,a,d],"nodes":[item(5,"branch","明确步行范围","出行障碍",keys[3]),
            item(6,"framework","将出行障碍前置"),item(7,"framework","单列边界检查")]}
        return keys,first,last

    @mock.patch("semantic.classify")
    def test_outline_rebuild_order_split_rollback_and_override(self,model):
        keys,first,last=self.paper()
        model.side_effect=[first,last]
        req={"op":"rebuild","id":self.source,"confirm":True,"revision":self.read()["routing"]["revision"]}
        self.assertEqual(self.api.action("/routing",req),{"count":7})
        data=self.read()
        self.assertFalse(data["routing"]["legacy"])
        self.assertEqual([s["title"] for s in data["outline"]],["出行障碍","空间分布","边界核对"])
        self.assertEqual([s["source"] for s in data["outline"]],[keys[5],keys[2],keys[6]])
        self.assertEqual([t["kind"] for t in data["turns"]],
                         ["background","branch","framework","branch","branch","framework","framework"])
        self.assertEqual([t["section"] for t in data["turns"]],
                         [None,"边界核对",None,"出行障碍","出行障碍",None,None])
        self.assertEqual(data["turns"][4]["parent"],keys[3])
        packet=model.call_args.args[0]
        self.assertEqual(packet["outline"][1]["title"],"出行时间")
        self.assertEqual(packet["outline"][0]["source"],3)
        self.assertNotIn("两处边界重复",str(packet["turns"]))
        self.assertEqual(self.api.action("/project-map",{})["chats"][0]["label"],"出行障碍")
        mark={"id":self.source,"turn":keys[1],"mode":"section:空间分布","pinned":True}
        self.api.action("/mark",mark)
        self.assertEqual(self.read()["turns"][1]["section"],"空间分布")
        self.assertRaises(ValueError,self.api.action,"/mark",{**mark,"mode":"section:未讨论的章节"})
        self.api.action("/mark",{**mark,"mode":"background"})
        self.assertEqual(self.read()["turns"][1]["kind"],"background")
        with self.file.open("ab") as f:
            f.write(event("thread_rolled_back",num_turns=3))
        self.assertEqual([s["title"] for s in self.read()["outline"]],["空间分布","出行时间"])
        self.assertEqual(self.read()["turns"][3]["section"],"出行时间")
        self.assertRaises(ValueError,self.api.action,"/routing",req)
        self.assertEqual(model.call_count,2)

    @mock.patch("semantic.classify")
    def test_rebuild_requires_confirmation_and_is_atomic(self,model):
        keys,first,last=self.paper()
        model.side_effect=[first,first,ValueError("bad batch")]
        req={"op":"rebuild","id":self.source,"revision":self.read()["routing"]["revision"]}
        self.assertRaises(ValueError,self.api.action,"/routing",req)
        model.assert_not_called()
        self.api.action("/routing",{"op":"history","id":self.source,"confirm":True})
        previous=self.api.routing.load(self.source)["nodes"]
        self.assertRaises(ValueError,self.api.action,"/routing",{**req,"confirm":True})
        self.assertEqual(previous,self.api.routing.load(self.source)["nodes"])
        self.assertEqual(self.read()["routing"]["missing"],3)
        self.assertFalse(self.read()["routing"]["enabled"])

    def test_legacy_storage_rule_and_real_framework_sources(self):
        keys,first,last=self.paper()
        rows=self.read()["turns"][:4]
        payload=semantic.packet(rows,keys[:4])
        record=first["nodes"][0].copy()
        record.pop("section")
        record["signature"]=semantic.signature(rows[0])
        self.api.routing.save(self.source,{"enabled":False,"nodes":{keys[0]:record},"attempted":{}})
        self.assertTrue(self.read()["routing"]["legacy"])
        self.assertEqual(self.read()["turns"][0]["kind"],"background")
        self.api.action("/mark",{"id":self.source,"turn":keys[0],"mode":"main"})
        self.assertEqual(self.read()["turns"][0]["kind"],"main")
        self.assertFalse(semantic.storage_only("实现保存目录设置","请开发一个选择文件夹的功能"))
        self.assertFalse(semantic.storage_only("设置图表输出路径","请计算面积并把图表放在E盘"))
        for bad in ({"source":1},{"source":2},{"source":90},{"members":[1]},
                    {"members":[8]},{"previous":["未提过"]},{"title":"出行时间"}):
            plan=[{**first["outline"][0],**bad},first["outline"][1]]
            self.assertRaises(ValueError,semantic.validate,{**first,"outline":plan},payload)
        self.assertRaises(ValueError,semantic.validate,{**first,"outline":[]},payload)

    @mock.patch("semantic.classify")
    def test_incremental_outline_controls_main_and_previous_work(self,model):
        keys,first,last=self.paper()
        model.return_value=first
        self.api.action("/routing",{"op":"history","id":self.source,"confirm":True})
        rows=self.read()["turns"]
        packet=semantic.packet(rows[:5],keys[4:5])
        self.assertEqual(len(packet["outline"]),2)
        self.assertEqual(len(packet["turns"]),1)
        node={**last["nodes"][0],"section":"出行时间"}
        self.assertEqual(semantic.validate({"nodes":[node],"outline":[]},packet)[keys[4]]["kind"],"branch")
        wrong={**node,"parent":None,"kind":"main","section":None}
        self.assertEqual(semantic.validate({"nodes":[wrong],"outline":[]},packet)[keys[4]]["kind"],"pending")
        self.assertRaises(ValueError,semantic.validate,{"nodes":[last["nodes"][0]],"outline":[]},packet)

    def test_loopback(self):
        with host(self.api) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                origin="http://"+server.authority
                for source,token,code in [(origin,"",403),("https://example.org",self.api.token,403),
                                          (origin,self.api.token,200)]:
                    conn=http.client.HTTPConnection(server.authority,timeout=4)
                    conn.request("POST","/sync","{}",{"Content-Type":"application/json",
                                 "Origin":source,"X-ThreadMap":token})
                    r=conn.getresponse()
                    self.assertEqual(r.status,code)
                    r.read()
                    conn.close()
            finally:
                server.shutdown()
                thread.join()


if __name__=="__main__":
    main()
