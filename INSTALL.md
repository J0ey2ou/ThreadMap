# 安装 ThreadMap 0.7.0

适用于 Windows 本机 Codex 桌面端、Python 3.10 以上和已登录的 Codex CLI。整个应用只使用 Python 标准库。网页版与云端独占会话没有本地会话文件。安装到用户目录后，原下载目录可以移动。每个用户独立登录并使用自己的额度。

## 给 Codex 的安装步骤

用户要求安装时，在原始项目中记录工作目录，保持当前会话的 CODEX_THREAD_ID 和 CODEX_HOME。以下操作不要求用户在每个项目复制文件。只请求下载时保留下载副本，勿擅自安装。安装或仅预览不授予项目追踪权限。用户在对应项目说「追踪项目」「继续追踪项目」、使用自定义唤起词或以近义表达要求开始或继续跟踪时，启用该目录下已有和新建对话的新回复归类，每轮完成后额外调用一次 Codex。暂停设置会保留。历史归类、项目汇总与发送批注需分别确认。

1. 确认是 Windows 本机环境。确认可运行 Python 3.10+，可用 `py -3` 代替 `python`。检查 Codex CLI 和当前会话的本地索引。缺少依赖时说明原因。不要索取 API 密钥。
2. 从 `https://github.com/J0ey2ou/ThreadMap` 下载完整仓库到新的空目录，避免覆盖用户文件。可以使用 Git 克隆，也可以解压 GitHub 的 [main 分支 ZIP](https://github.com/J0ey2ou/ThreadMap/archive/refs/heads/main.zip)。先查看 README.md、launcher.py 和启动 Skill，确认安装内容。请勿仅下载 skills 子目录。
3. 在仓库根目录运行以下命令。仅在用户要求启用短语呼出、允许修改全局约定时使用 `--rule on`。如只安装 Skill，使用 `--rule off`。

```powershell
python -I -B -X utf8 launcher.py --install --rule on
```

4. 用户主目录取 `CODEX_HOME`，未设置时为 `$HOME/.codex`。确认其下存在 `skills/track-project/SKILL.md`、`skills/track-project/scripts/launch.py` 和 `threadmap/app/threadmap.py`。首次请求还包括打开面板时，读取安装后的启动 Skill，在调用者原始项目目录执行其中的启动步骤，使用调用方的实际项目目录与会话。安装后预览请给 `scripts/launch.py` 增加 `--preview`，不新增项目追踪授权。在桌面端通过 `open_in_codex` 打开右侧浏览器面板。不要把私有启动链接打印在公开回复中。验证面板的项目与原始项目相同。若未刷新 Skill 列表，可重开 Codex。
5. 安装的运行文件在用户主目录下的 `threadmap/app`，启动配置位于 `threadmap/launcher.json`，服务的本机访问链接保存在 `threadmap/panels`，请勿公开。唤起规则仅修改生效的用户级 AGENTS.md 或 AGENTS.override.md 中独立标记的段落，首次修改已有文件前备份至 `threadmap/backups`。不会改动目标项目里的个人约定。出现同名第三方 Skill、规则被手动修改或目录冲突时，先核对情况，勿覆盖。

## 手动安装与自定义

解压完整目录，双击「安装追踪技能.cmd」按提示设置。也可在仓库根目录运行下面的命令，设置两个短语并优先打开对话图谱。

```powershell
python -I -B -X utf8 launcher.py --install --rule on --phrases "追踪项目,项目地图" --view chat
```

短语保存后可在面板「设置 → 唤起词与默认视图」修改。还可使用 `$track-project` 显式唤起。没有右侧浏览器工具时可使用独立本机浏览器。桌面端可能要求批准本机服务启动。

## 更新与移除

更新时先在面板停止本地服务，再从新版本根目录执行 `python -I -B -X utf8 launcher.py --install`，保留已有唤起词和视图偏好。启用了唤起规则的旧版会先备份全局约定，再将 ThreadMap 自己生成的固定口令规则更新为自然语言规则。手动改写的规则不会被覆盖。若现有对话仍使用旧规则，重开 Codex 以重新加载。

旧版对话可在「对话图谱 → 重整主线」核对范围和次数后重新归类。升级本身不重发历史问答，也不触发项目汇总。

只想停用短语时，在面板中选择「只使用 Skill」并保存。或者在仓库根目录执行 `python -I -B -X utf8 launcher.py --rule off`，确认全局唤起段落已经移除。完全卸载时，停止服务，将本次安装的 `skills/track-project` 与 `threadmap/app` 移出 Codex 用户目录。备份、设置、服务链接及 `%LOCALAPPDATA%/ThreadMap` 下的个人摘要单独保留，可自行决定是否清理。请勿删除 Codex 目录或其他 Skill。
