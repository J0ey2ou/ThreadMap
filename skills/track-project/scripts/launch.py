"""Start or reuse a ThreadMap panel, bound to the invoking project and thread."""
from __future__ import annotations
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import webbrowser

BASE=Path(__file__).resolve().parents[3]


def probe(url,project,thread):
    match=re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})/#([\w-]{43})",url)
    if not match:
        return False
    conn=http.client.HTTPConnection("127.0.0.1",int(match[1]),timeout=1)
    try:
        conn.request("POST","/launch-check","{}",{"Origin":url.split("/#")[0],
                     "X-ThreadMap":match[2],"Content-Type":"application/json"})
        response=conn.getresponse()
        if response.status!=200:
            return False
        data=json.loads(response.read(8192))
        return (data.get("thread")==thread and Path(data["path"])==project
                and data.get("version")=="0.7.0")
    except (OSError,ValueError,http.client.HTTPException,KeyError):
        return False
    finally:
        conn.close()


def track(url,thread):
    origin,token=url.split("/#")
    conn=http.client.HTTPConnection(origin.split("//")[1],timeout=10)
    try:
        body=json.dumps({"op":"start","confirm":True,"id":thread})
        conn.request("POST","/tracking",body,{"Origin":origin,"X-ThreadMap":token,
                     "Content-Type":"application/json"})
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError("项目追踪未启用，请在面板核对当前会话。")
        result=json.loads(response.read(4096))
        return "error" if result.get("error") else "active" if result["enabled"] else "paused"
    finally:
        conn.close()


def run(project,view="auto",preview=False):
    home=Path(os.getenv("CODEX_HOME") or Path.home()/".codex").resolve()
    if str(project).startswith(("\\\\","//")) or not project.is_absolute():
        raise ValueError("请指定当前项目的本地绝对路径。")
    project=project.resolve()
    if not project.is_dir():
        raise ValueError("找不到当前项目目录。")
    app=BASE/"threadmap"/"app"
    if not (app/"threadmap.py").is_file() and (BASE/"threadmap.py").is_file():
        app=BASE
    if not (app/"threadmap.py").is_file():
        raise ValueError("ThreadMap 运行文件缺失，请重新运行安装追踪技能.cmd。")
    config=home/"threadmap"/"launcher.json"
    if view=="auto":
        prefs=json.loads(config.read_text("utf8")) if config.exists() else {}
        view=prefs.get("view","project")
    if view not in ("project","chat"):
        raise ValueError("无效的图谱视图")
    thread=os.environ.get("CODEX_THREAD_ID") or None
    if thread and not re.fullmatch(r"[0-9a-f-]{36}",thread):
        raise ValueError("当前会话编号不正确。")
    if not preview and not thread:
        raise ValueError("未识别当前会话，未开启项目追踪。仅查看可使用 --preview。")
    scope=json.dumps([os.path.normcase(str(project)),thread,str(app)],ensure_ascii=False)
    registry=home/"threadmap"/"panels"
    registry.mkdir(parents=True,exist_ok=True)
    link=registry/(hashlib.sha256(scope.encode()).hexdigest()[:24]+".url")
    url=link.read_text("utf8").strip() if link.is_file() else ""
    reused=bool(url and probe(url,project,thread))
    if not reused:
        with tempfile.TemporaryDirectory(prefix="open-",dir=registry) as tmp:
            ready=Path(tmp)/"ready.txt"
            command=[sys.executable,"-B","-X","utf8",str(app/"threadmap.py"),
                     "--project",str(project),"--home",str(home),"--no-browser",
                     "--ready-file",str(ready),"--require-current"]
            flags=0
            if os.name=="nt":
                flags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            process=subprocess.Popen(command,cwd=app,stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags,
                    start_new_session=os.name!="nt")
            deadline=time.monotonic()+16
            while time.monotonic()<deadline:
                if process.poll() is not None:
                    if process.returncode==4:
                        raise ValueError("当前项目或会话未出现在本机 Codex 索引，请确认工作目录与本次聊天一致。")
                    raise ValueError("本地服务未启动，请检查 Python 和 Codex 本地记录。")
                if ready.exists():
                    url=ready.read_text("utf8").strip()
                    if url and probe(url,project,thread):
                        os.replace(ready,link)
                        break
                time.sleep(.12)
            else:
                process.terminate()
                raise ValueError("面板启动超时。")
    status="preview" if preview else track(url,thread)
    return {"url":url+"/"+view,"view":view,"project":project.name or str(project),
            "reused":reused,"tracking":status}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--project",type=Path,required=True)
    parser.add_argument("--view",choices=["chat","project","auto"],default="auto")
    parser.add_argument("--browser",action="store_true")
    parser.add_argument("--preview",action="store_true",help="Open without enabling project tracking")
    args=parser.parse_args()
    try:
        result=run(args.project,args.view,args.preview)
        if args.browser:
            webbrowser.open(result.pop("url"))
        print(json.dumps(result,ensure_ascii=False))
    except (OSError,ValueError) as err:
        print(str(err),file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
