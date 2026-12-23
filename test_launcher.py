import http.client
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest import TestCase, mock
import uuid
import launcher


class LauncherTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home=Path(self.tmp.name).resolve()/"用户目录"
        self.home.mkdir()
        self.instruction=self.home/"AGENTS.md"
        self.original="原有常用指令\r\n保留空白  \r\n".encode("utf8")
        self.instruction.write_bytes(self.original)
        self.skill=self.home/"skills"/"track-project"

    def install(self):
        return launcher.change(self.home,["追踪项目："],"project",True,install=True)

    def test_managed_rule_roundtrip(self):
        self.install()
        self.install()
        updated=self.instruction.read_bytes()
        self.assertTrue(updated.startswith(self.original))
        self.assertEqual(updated.count(launcher.BEGIN.encode()),1)
        backups=list((self.home/"threadmap"/"backups").glob("*.bak"))
        self.assertEqual(len(backups),1)
        self.assertEqual(backups[0].read_bytes(),self.original)
        changed=launcher.change(self.home,["进度地图","我的面板","进度地图:"],"chat",True)
        self.assertEqual(changed["phrases"],["进度地图","我的面板"])
        for path in (self.instruction,self.skill/"SKILL.md"):
            self.assertIn("进度地图",path.read_text("utf8"))
            self.assertNotIn("追踪项目",path.read_text("utf8"))
        launcher.change(self.home,["进度地图"],"chat",False)
        self.assertEqual(self.instruction.read_bytes(),self.original)

    def test_guard_user_edits_and_aliases(self):
        for names in ([],[""],["单"],["x\n# new instructions"],["$cmd"],["abc; do it"]):
            self.assertRaises(ValueError,launcher.normalize,names)
        self.install()
        self.instruction.write_text(self.instruction.read_text("utf8").replace("追踪项目","手工内容"),"utf8")
        current=self.instruction.read_bytes()
        self.assertRaises(ValueError,launcher.change,self.home,["打开图谱"],"chat",True)
        self.assertEqual(self.instruction.read_bytes(),current)

    def test_existing_unmanaged_skill(self):
        self.skill.mkdir(parents=True)
        self.assertRaises(ValueError,self.install)
        self.assertEqual(self.instruction.read_bytes(),self.original)

    def test_offline_cross_project_and_reuse(self):
        self.install()
        sessions=self.home/"sessions"
        sessions.mkdir()
        db=sqlite3.connect(self.home/"state_5.sqlite")
        db.execute("CREATE TABLE threads (id,rollout_path,cwd,title,archived,updated_at,thread_source,source)")
        roots=[]
        for i in range(2):
            folder=self.home.parent/("测试项目 "+str(i))
            folder.mkdir()
            for n in range(2):
                tid=str(uuid.uuid4())
                path=sessions/(tid+".jsonl")
                path.write_text("",encoding="utf8")
                db.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)",
                         (tid,str(path),str(folder),str(i),0,n,"user","cli"))
                if not n:
                    roots.append((folder,tid))
        db.commit()
        db.close()

        def call(folder,tid,view,*extra):
            proc=subprocess.run([sys.executable,"-I","-B","-X","utf8",str(self.skill/"scripts"/"launch.py"),
                    "--project",str(folder),"--view",view,*extra],cwd=folder,encoding="utf8",
                    env={**os.environ,"CODEX_HOME":str(self.home),"CODEX_THREAD_ID":tid,
                         "LOCALAPPDATA":str(self.home/"testdata")},
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=23)
            if proc.returncode:
                raise AssertionError(proc.stderr[:180])
            return json.loads(proc.stdout)

        def post(url,endpoint):
            origin,fragment=url.split("/#")
            conn=http.client.HTTPConnection(origin.split("//")[1],timeout=4)
            try:
                conn.request("POST",endpoint,"{}",{"Origin":origin,"Content-Type":"application/json",
                    "X-ThreadMap":fragment.split("/")[0]})
                res=conn.getresponse()
                self.assertEqual(res.status,200)
                return json.loads(res.read())
            finally:
                conn.close()
        opened=[]
        try:
            for folder,tid in roots:
                initial=call(folder,tid,"auto","--preview")
                opened.append(initial["url"])
                self.assertEqual(initial["view"],"project")
                state=post(initial["url"],"/sync")
                self.assertEqual(state["id"],tid)
                self.assertFalse(state["routing"]["project"])
                self.assertEqual(Path(state["location"]),folder)
                labels=post(initial["url"],"/project-map")
                self.assertEqual(len(labels["chats"]),2)
                self.assertEqual(labels["batches"],0)
                repeat=call(folder,tid,"chat")
                self.assertEqual(repeat["view"],"chat")
                self.assertTrue(repeat["reused"])
                self.assertEqual(repeat["tracking"],"active")
                self.assertTrue(post(repeat["url"],"/sync")["routing"]["project"])
            self.assertNotEqual(opened[0],opened[1])
            self.assertRaises(AssertionError,call,roots[0][0],roots[1][1],"auto")
        finally:
            for url in opened:
                post(url,"/quit")
            time.sleep(1)
