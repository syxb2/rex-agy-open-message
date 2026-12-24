# rex-agy-open-message

在 **Rex** 终端中一键把当前聚焦标签页或分屏里运行的 **Antigravity CLI（`agy`）** 最新（或倒数第 `n` 条）助手回复，快速用系统默认的 Markdown 应用打开阅读。

## 解决的问题

- **零模型开销、零上下文污染**：不注册 `agy` 斜杠技能，不调用大模型，不会向对话历史写入多余记录。
- **多标签页与分屏绝不串线**：由 Rex 原生把当前聚焦窗格的 `ctx.block_id` 直接传给脚本，切换到哪个标签页或分屏就精准读取哪一个的回复。
- **单文件复用、关窗不弹窗**：始终原地覆盖写入 `/tmp/agy-message.md`，预览窗口开着时会原地刷新；按 `Cmd + W` 关闭不会弹窗提示保存。
- **支持回看历史回复**：默认打开最新第 1 条助手回复，也支持通过 Rex 命令面板传入参数 `n` 打开倒数第 `n` 条回复。

## 环境要求

- macOS
- [Rex](https://www.superlogical.com/rex/docs/what-is-rex)（支持 `rex` CLI 与 `~/.config/rex/init.lua`）
- Google Antigravity CLI（`agy`）
- macOS 上已关联 `.md` 文件的默认应用（例如 [Markdown Preview.app](https://github.com/pluk-inc/markdown-preview)、Typora、MarkEdit、CotEditor 等；也可在 `~/.zshrc` 中设置 `export AGY_OPEN_MESSAGE_APP="/Applications/Visual Studio Code.app"` 或 Bundle ID 来覆盖，修改后需新开或重启 `agy` 会话）

## 项目结构

```text
rex-agy-open-message/
├── plugin.json                    # agy 插件清单
├── hooks.json                     # 静默注册 SessionStart / PreInvocation / Stop 钩子
├── scripts/
│   ├── track_rex_session.py       # 静默记录 REX_BLOCK 与当前会话 ID 的映射
│   └── open_message.py            # 提取指定窗格的 agy 回复并用默认 Markdown 应用打开
├── rex/
│   └── init.lua                   # Rex 自定义动作与 Cmd+Shift+O 快捷键绑定
├── LICENSE
└── README.md
```

## 工作原理

1. **Rex 原生传入聚焦窗格**：在 Rex 中按下 `Cmd + Shift + O` 或从命令面板触发 **Antigravity: Open Message** 时，[`rex/init.lua`](rex/init.lua) 会先确认当前聚焦窗格内正在运行 `antigravity` / `agy` 进程（非 `agy` 窗格会静默跳过，避免误触发），再读取 `ctx.block_id` 并传入 [`scripts/open_message.py`](scripts/open_message.py)。
2. **三层精确解析该窗格的 `agy` 会话**：
   - 先通过 `rex block call -b <block_id> process` 确认该窗格内运行着 `antigravity` / `agy` 进程。
   - 优先使用 `lsof` 按 `presence/<UUID>.lock`、`conversations/<UUID>.db`、`brain/<UUID>` 顺序识别该进程当前占用的主会话 UUID（新窗口刚 `/resume` 完还未发消息也能立刻定位）；其次对比 `/tmp/agy-rex-map/` 映射（由静默钩子 [`scripts/track_rex_session.py`](scripts/track_rex_session.py) 维护，自动过滤子代理）和 Rex 的 `program_resume_records`。
3. **只读解析完整对话数据库并刷新预览**：直接以只读方式解析 `conversations/<UUID>.db` 中的结构化回复（确保常规会话、刚 `/resume`、`/resume` 后继续新对话以及从 Antigravity Desktop 同步的会话都能拿到完整历史消息），过滤工具调用过程旁白后倒序提取第 `n` 条，原地写入 `/tmp/agy-message.md` 并调用 `open /tmp/agy-message.md`（使用系统默认 `.md` 打开方式）。

## 安装步骤

### 1. 安装 `agy` 静默追踪插件

```bash
agy plugin install /path/to/rex-agy-open-message
agy plugin list
```

### 2. 配置 Rex 动作与快捷键

将 [`rex/init.lua`](rex/init.lua) 的内容追加到 `~/.config/rex/init.lua` 末尾（若文件不存在会自动创建，已有配置也不会被覆盖），然后校验并热重载 Rex：

```bash
mkdir -p ~/.config/rex
[ -s ~/.config/rex/init.lua ] && printf '\n' >> ~/.config/rex/init.lua
cat rex/init.lua >> ~/.config/rex/init.lua
rex config check
rex config reload
```

> `rex/init.lua` 会按顺序自动查找 `~/.gemini/config/plugins/rex-agy-open-message/scripts/open_message.py` 和 `~/Code/rex-agy-open-message/scripts/open_message.py`，不硬编码用户名或机器路径。

## 使用方法

- **一键打开当前窗格的最新回复**：在运行 `agy` CLI 的 Rex 标签页或分屏中按下 **`Cmd + Shift + O`**（在非 `agy` 窗格中按下不会生效）
- **打开倒数第 N 条回复**：按下 **`Cmd + Shift + P`** 打开 Rex 命令面板 -> 选中 **`Antigravity: Open Message`** 回车后会弹出输入框，输入 `n`（例如 `2`）再回车即可（留空直接回车默认打开最新第 1 条，按 `Esc` 取消）
- **命令行测试或直接调用**：

```bash
rex do -b "$REX_BLOCK" agy_open_message --json
rex do -b "$REX_BLOCK" agy_open_message n=2 --json
rex do -b "$REX_BLOCK" agy_open_message app="Visual Studio Code" --json
```

## 卸载与回滚

```bash
agy plugin uninstall rex-agy-open-message
# 如果 ~/.config/rex/init.lua 里还有其他个人配置，请改为只删除 rex-agy-open-message 相关段落
# 如果没有个人配置则执行 rm -f ~/.config/rex/init.lua
rex config reload
```
