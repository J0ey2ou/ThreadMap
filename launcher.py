"""Install the user-scoped ThreadMap launcher and manage its optional phrase rule."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import threading

BASE=Path(__file__).resolve().parent
APP_FILES=("bridge.py","threadmap.py","timeline.py","watch.py","semantic.py","routing.py",
           "points.py","reply.py","projectmap.py","tracking.py","launcher.py","web/index.html","web/app.css",
           "web/map.css","web/project.css","web/app.js","web/map.js","web/project.js",
           "skills/threadmap-route/SKILL.md","skills/threadmap-project/SKILL.md")
SKILL_FILES=("SKILL.md","agents/openai.yaml","scripts/launch.py")
BEGIN="<!-- ThreadMap track-project begin -->"
END="<!-- ThreadMap track-project end -->"
VERSION="0.7.0"
PREFIX="ThreadMap "+VERSION
DEFAULTS={"phrases":["追踪项目"],"view":"project","rule":False}
LOCK=threading.RLock()


def user_home():
    return Path(os.getenv("CODEX_HOME") or Path.home()/".codex").resolve()


def normalize(phrases):
    if not isinstance(phrases,list) or not all(isinstance(s,str) for s in phrases):
        raise ValueError("请填写唤起词")
    result=[]
    for value in phrases:
        text=value.strip().rstrip(":：").strip()
        if not text:
            continue
        if not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9 _-]{1,23}",text):
            raise ValueError("每个唤起词使用 2 到 24 个汉字、字母、数字、空格、短横线或下划线")
        if text.casefold() not in {s.casefold() for s in result}:
            result.append(text)
    if not 1<=len(result)<=5:
        raise ValueError("请填写 1 到 5 个不同的唤起词")
    return result


def preferences(home):
    file=home/"threadmap"/"launcher.json"
    result={**DEFAULTS,"installed":False}
    if file.exists():
        data=json.loads(file.read_text("utf8"))
        result.update({name:data[name] for name in DEFAULTS})
        result["installed"]=(home/"skills/track-project/scripts/launch.py").is_file()
    return result


def legacy_rule_text(phrases):
    """Recognize only the exact managed block produced by 0.5 and 0.6."""
    labels="、".join("「"+p+"」" for p in phrases)
    return (BEGIN+"\n# ThreadMap 项目面板\n\n"
            "本条独立于科研任务约定，仅在用户整条消息是以下任一唤起词时使用 $track-project 技能打开当前项目的右侧面板。"
            f"唤起词为{labels}。可忽略首尾空格和结尾的中英文冒号，也可用冒号指定「项目图谱」或「对话图谱」。"
            "引用、提问、讨论功能和其他句子不触发。打开面板不执行项目汇总或发送消息。\n"+END)


def examples(phrases):
    labels=list(phrases)
    if "追踪项目" in labels and "继续追踪项目" not in labels:
        labels.append("继续追踪项目")
    return "、".join("「"+p+"」" for p in labels)


def rule_text(phrases):
    return (BEGIN+"\n# ThreadMap 项目面板\n\n"
            "本条独立于科研任务约定。按用户的实际意图调用 $track-project，在当前项目右侧直接打开或重新打开 ThreadMap。"
            f"常用说法包括{examples(phrases)}。这些是示例，语义相同的请求也要执行，无需用户改写或重发口令。"
            "开始、继续跟踪本项目或直接使用唤起词时按 Skill 启动。只想看图时用 --preview，不新增自动归类授权。"
            "例如「能帮我接着跟踪这个项目吗」直接启动，「再把这条对话的路线图打开」显示对话图谱。"
            "用户指定项目或对话视图时按其要求，否则用已保存的默认视图。\n"
            "仅询问用法或进度、讨论或修改功能、引用示例、要求停止或否定追踪时不要启动。"
            "打开面板不执行项目汇总、不补历史、不发送消息。\n"+END)


def rule_bytes(raw,before,after):
    text=raw.decode("utf8")
    if text.count(BEGIN)!=text.count(END) or text.count(BEGIN)>1:
        raise ValueError("ThreadMap 规则标记异常，未修改个人约定")
    eol="\r\n" if "\r\n" in text else "\n"
    new=rule_text(after).replace("\n",eol) if after else ""
    if BEGIN not in text:
        if not after:
            return raw
        return raw+((eol*2 if raw else "")+new+eol).encode("utf8")
    start=text.index(BEGIN)
    end=text.index(END)+len(END)
    existing=text[start:end]
    if not before or existing.replace("\r\n","\n") not in (rule_text(before),legacy_rule_text(before)):
        raise ValueError("检测到唤起规则已被手动修改，未覆盖")
    if not after:
        if text[:start].endswith(eol*2):
            start-=2*len(eol)
        if text[end:].startswith(eol):
            end+=len(eol)
    return (text[:start]+new+text[end:]).encode("utf8")


def write_atomic(file,content):
    if file.is_symlink():
        raise ValueError("目标文件是链接，已停止写入")
    if file.is_file() and file.read_bytes()==content:
        return
    file.parent.mkdir(parents=True,exist_ok=True)
    tmp=file.with_name(file.name+"."+secrets.token_hex(8)+".tmp")
    with tmp.open("xb") as stream:
        stream.write(content)
    os.replace(tmp,file)


def change(home,phrases,view,rule,install=False):
    with LOCK:
        prefs=preferences(home)
        if not install and not prefs["installed"]:
            raise ValueError("请先运行完整包里的「安装追踪技能.cmd」")
        if view not in ("project","chat") or type(rule)!=bool:
            raise ValueError("无效的启动设置")
        names=normalize(phrases)
        root=home/"threadmap"
        skill=home/"skills"/"track-project"
        app=root/"app"
        for path in (root,home/"skills",skill,app):
            if path.is_symlink() or path.resolve()!=path:
                raise ValueError("安装目录是链接，请检查 Codex 用户目录")
        marker=root/"launcher.json"
        if not marker.exists() and (skill.exists() or app.exists()):
            raise ValueError("安装位置已存在其他文件，未覆盖")
        if marker.exists() and json.loads(marker.read_text("utf8")).get("owner")!="ThreadMap":
            raise ValueError("安装记录无法识别，未覆盖")
        override=home/"AGENTS.override.md"
        default=home/"AGENTS.md"
        current=override if override.exists() and override.read_bytes().strip() else default
        if marker.exists() and prefs["rule"]:
            prior=json.loads(marker.read_text("utf8")).get("document")
            if prior and prior!=current.name:
                raise ValueError("全局指令文件发生变化，请检查已有唤起规则")
        raw=current.read_bytes() if (rule or prefs["rule"]) and current.exists() else b""
        encoded=rule_bytes(raw,prefs["phrases"] if prefs["rule"] else None,names if rule else None)
        if current.is_symlink() or current.resolve().parent!=home:
            raise ValueError("不支持通过链接更新约定")
        files={}
        if install:
            for item in APP_FILES:
                files[app/item]=(BASE/item).read_bytes()
            for item in SKILL_FILES:
                files[skill/item]=(BASE/"skills"/"track-project"/item).read_bytes()
        else:
            files[skill/"SKILL.md"]=(skill/"SKILL.md").read_bytes()
        tmpl=files[skill/"SKILL.md"].decode("utf8")
        # Preserve the bundled intent and exclusions when editing user aliases.
        tmpl,n=re.subn(r"(?m)^(description: [^\n]*?常用说法包括)[^。\n]+。",
                       lambda m:m[1]+examples(names)+"。",tmpl,count=1)
        if n!=1:
            raise ValueError("启动 Skill 描述已变化，请检查版本或重新安装")
        files[skill/"SKILL.md"]=tmpl.encode("utf8")
        meta={"owner":"ThreadMap","version":PREFIX,"phrases":names,"view":view,
              "rule":rule,"document":current.name if rule else ""}
        for file in files:
            if not file.resolve().is_relative_to(home):
                raise ValueError("安装文件超出了目标目录")
        for file,content in files.items():
            write_atomic(file,content)
        if encoded!=raw:
            if (current.read_bytes() if current.exists() else b"")!=raw:
                raise ValueError("个人约定刚刚被修改，请重试")
            if raw:
                backup=root/"backups"/(current.name+"."+secrets.token_hex(6)+".bak")
                write_atomic(backup,raw)
            write_atomic(current,encoded)
        write_atomic(marker,json.dumps(meta,ensure_ascii=False,indent=2).encode("utf8"))
        return preferences(home)


def main():
    parser=argparse.ArgumentParser(description="安装或设置 ThreadMap 用户级唤起技能")
    parser.add_argument("--install",action="store_true")
    parser.add_argument("--wizard",action="store_true")
    parser.add_argument("--phrases")
    parser.add_argument("--view",choices=["project","chat"])
    parser.add_argument("--rule",choices=["on","off"])
    args=parser.parse_args()
    home=user_home()
    prefs=preferences(home)
    phrases=prefs["phrases"]
    if args.wizard:
        print("安装用户级 $track-project，复制运行文件到 Codex 用户目录。")
        args.phrases=input("唤起词，多个用逗号分隔，回车保留 "+"、".join(phrases)+" > ")
        print("可选功能会备份并在全局 AGENTS.md 或生效的 AGENTS.override.md 末尾维护一段专用规则。")
        answer=input("开启自然语言唤起？输入 y 开启，n 关闭，回车保留已有设置 > ").strip().lower()
        if answer in ("y","n"):
            args.rule="on" if answer=="y" else "off"
    if args.phrases:
        phrases=re.split("[,，、]",args.phrases)
    result=change(home,phrases,args.view or prefs["view"],
                  prefs["rule"] if not args.rule else args.rule=="on",args.install or args.wizard)
    print("已安装 $track-project。唤起词为"+"、".join(result["phrases"]))
    print("可在 ThreadMap 设置中修改唤起词。若未生效，请重开 Codex。")


if __name__=="__main__":
    main()
