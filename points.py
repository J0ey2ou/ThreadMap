"""Extract short, addressable points for older maps without rerunning a model."""
import re
from timeline import plain, short, without_citations


def outline(answer):
    blocks=[]
    section=None
    fenced=False
    for raw in answer.splitlines():
        line=without_citations(raw).strip()
        if line.startswith(("\x60\x60\x60","~~~")):
            fenced=not fenced
            continue
        if not line or fenced:
            continue
        match=re.match(r"^#{1,4}\s+(.+)",line)
        if match:
            section=match[1].strip().replace("**","")
            blocks.append({"section":section,"head":line,"items":[],"intro":""})
        elif blocks:
            item=re.match(r"^(?:[-*+]\s+|\d+[.)、]\s*)(.+)",line)
            if item:
                blocks[-1]["items"].append(item[1])
            elif line.startswith("> ") and len(line)>10:
                blocks[-1]["intro"]=line[2:].strip()
            elif not blocks[-1]["intro"] and not line.startswith("|"):
                blocks[-1]["intro"]=line
    return blocks


def concise(line):
    line=re.sub(r"^[^\w\u3400-\u9fff]+","",plain(line)).strip()
    return short(re.split(r"[。；\n]",line,maxsplit=1)[0],32)


def preview(answer, points):
    """A labeled local excerpt, never a semantic decision or a guess at a parent."""
    for b in outline(answer):
        title=re.sub(r"^[一二三四五六七八九十0-9]+[.、）) ]+\s*","",plain(b["section"]))
        if 5<=len(title)<=34 and title not in ("目前实现的功能","我的建议","参考资料","几个关键结果"):
            return title
    fenced=False
    for raw in answer.splitlines():
        line=without_citations(raw).strip()
        if line.startswith(("\x60\x60\x60","~~~")):
            fenced=not fenced
        if fenced or not line or line.startswith(("#", "|", "::", "~~~", "\x60\x60\x60")):
            continue
        excerpt=concise(line)
        if len(excerpt)>=4 and not re.search(r"[A-Za-z]:[/\\]|codex-file-citation",excerpt):
            return excerpt
    return points[0]["text"] if points else ("查看本轮回复" if answer else "缺少完整回复")


def derive(answer,generated=None):
    blocks=outline(answer)
    result=[]
    used=set()
    def add(label,quote,section):
        label=without_citations(label).strip()
        if without_citations(quote)!=quote or re.search(r"[A-Za-z]:[/\\]|codex-file-citation",label,re.I):
            return
        if len(label)>1 and label not in used and quote and quote in answer:
            result.append({"text":label,"quote":quote[:110],"section":section})
            used.add(label)
    for p in generated or []:
        if not isinstance(p,dict):
            continue
        label,quote=p.get("text"),p.get("quote")
        if not isinstance(quote,str) or not isinstance(label,str) or not quote or quote not in answer:
            continue
        section=next((b["section"] for b in reversed(blocks)
                      if answer.index(b["head"])<=answer.index(quote)),None)
        add(short(label,38),quote,section)
    if result:
        return result[:6]
    # Named bullet lists carry more information than a heading such as "功能".
    for b in blocks:
        items=b["items"]
        if len(items)>=2 and sum(s.startswith("**") for s in items)>=min(len(items),3) and (
                len(items)>=3 or len(blocks)==1):
            for item in items[:6]:
                add(concise(item),item,b["section"])
            if result:
                return result
    if len(blocks)>=2:
        for b in blocks:
            title=re.sub(r"^[一二三四五六七八九十0-9]+[.、）) ]+\s*","",b["section"])
            if title in ("产品文件","下载","参考资料","参考链接","链接","我的建议"):
                continue
            if not b["items"] and not b["intro"]:
                continue
            if re.match(r"^\d+[.、]",b["section"]) and len(title)>4:
                add(concise(title),b["head"],b["section"])
            elif b["intro"] and len(plain(b["intro"]))>13 and not plain(b["intro"]).endswith(("：",":")):
                add(concise(b["intro"]),b["intro"],b["section"])
            else:
                add(concise(title),b["head"],b["section"])
    if not result:
        for m in re.finditer(r"(?m)^[-*+] (.+)",answer):
            add(concise(m[1]),m[1],None)
            if len(result)>=5:
                break
    return result[:6]


def locate(parent,child,focus):
    options=parent.get("points",[])
    exact=next((p for p in options if p["text"]==focus),None)
    if exact:
        return exact
    if not child.get("anchor"):
        return None
    options=[p for p in options if p["section"]==child["anchor"]]
    if len(options)==1:
        return options[0]
    # For legacy items only narrow down an already verified section. Never infer an edge.
    text=" ".join(m["body"] for m in child["messages"] if m["kind"]=="user")
    text+=" "+child["title"]+" "+child["summary"]
    def tokens(s):
        return set(re.findall(r"(?=([\u4e00-\u9fff]{2}))",s))
    words=tokens(text)
    ranking=sorted(((len(tokens(p["text"]) & words),i) for i,p in enumerate(options)),reverse=True)
    if ranking and ranking[0][0]>=2 and (len(ranking)==1 or ranking[0][0]>ranking[1][0]):
        return options[ranking[0][1]]
    return None
