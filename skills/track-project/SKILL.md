---
name: track-project
description: 在当前 Codex 项目调用 ThreadMap 右侧项目图谱或对话图谱。用户单独输入「追踪项目」、自定义的唤起词或明确提到 $track-project 时使用。不对引用、讨论唤起词、修改功能或普通项目进度问题触发。
---

# 打开当前项目的 ThreadMap

调用时绑定这次请求所在的项目目录和聊天，禁止从最近使用的项目、示例数据或 Skill 所在目录猜测。不要启动其他项目，不执行汇总、发送批注、开关归类或创建新会话。

1. 用调用者当前工作区的绝对路径作为项目目录。只处理用户直接发出的独立唤起词，可带中英文冒号。默认视图由本机设置决定。指定「项目图谱」用 `project`，指定「对话图谱」用 `chat`。显式调用 `$track-project` 也适用。
2. 使用本 Skill 目录中的 `scripts/launch.py`。在 PowerShell 用以下命令，替换尖括号内的路径。工作目录应为用户的项目，保留 CODEX_THREAD_ID 和 CODEX_HOME。无指定视图时省略 --view。启动器会核对当前会话所属目录并在本机后台运行。若当前环境规定启动后台服务需要权限，使用标准权限流程。
   
   ```powershell
   python -I -B -X utf8 "<此 SKILL.md 同目录>\scripts\launch.py" --project "<当前项目绝对路径>" --view auto
   ```
3. 在同一个工具编排调用内捕获成功输出的一行 JSON。不要把整段输出、令牌或私有链接打印到对话里。在 Codex 桌面端，查找 `mcp__codex_app__open_in_codex`，用 `placement="right"` 和 `target={type:"browser",url:结果.url}` 打开。不要指定其他 threadId。保留 URL 的完整片段。仅在无法使用面板工具时用相同参数附加 `--browser` 在本机浏览器打开。
4. 用一句话告知打开的项目和视图。若工具返回 queued，说明已请求打开。若当前对话尚未被本机索引识别，说明情况，不退回到其他聊天。不要代替用户点击「更新项目图谱」或「发送到原对话」。

设置中的唤起词按用户自定义。同一会话重复调用会复用服务。用户要求修改唤起方式时指引至「设置 → 唤起词与默认视图」。
