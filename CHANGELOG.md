# 更新日志（Changelog）

本项目的所有重要变更都会记录在此文件中。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.0.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [1.2.0] - 2026-12-25

### 新增

- 新增一键安装脚本 [`install.sh`](install.sh)：自动安装或更新 `agy` 插件，覆盖复制 `rex/` 下除 `init.lua` 外的模块脚本至 `~/.config/rex/`；当 `~/.config/rex/init.lua` 尚未包含该插件配置时自动追加引入与默认快捷键，已存在则保持原样不变；最后自动执行 `rex config check` 与 `rex config reload`。

### 变更

- 参照 `~/.config/rex` 的模块化配置风格，将 [`rex/init.lua`](rex/init.lua) 拆分为独立动作模块 [`rex/agy_open_message.lua`](rex/agy_open_message.lua) 与精简入口 [`rex/init.lua`](rex/init.lua)（仅保留 `require("agy_open_message")` 与默认快捷键绑定 `Cmd + Shift + O`），方便后续覆盖升级模块而不影响用户自定义快捷键。

### 文档

- 同步更新 [`README.md`](README.md)、[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 与 [`plugin.json`](plugin.json) 版本号。

## [1.1.3] - 2026-12-24

### 变更

- 将 [`rex/init.lua`](rex/init.lua) 中的默认快捷键由 `Cmd + Shift + M` 调整为 `Cmd + Shift + O`。
- 限制 `agy_open_message` 仅在运行 `agy` CLI（前台或祖先进程包含 `antigravity` / `agy`）的 Rex 终端窗格中生效，在非 `agy` 窗格中静默跳过，避免误触发。

### 文档

- 同步更新 [`README.md`](README.md)、[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)、[`docs/Notes.md`](docs/Notes.md) 与 [`plugin.json`](plugin.json) 版本号。

## [1.1.2] - 2026-12-15

### 修复

- 修复在 `agy` 中 `/resume` 历史对话并继续发起新一轮对话后，执行 `Antigravity: Open Message` 输入 `n >= 2` 时误报 `Only 1 response available.` 的问题：由于 `agy` 恢复对话后仅将恢复后的新增步骤写入 `transcript_full.jsonl`，完整历史保存在 `conversations/<UUID>.db` 中，现调整 [`scripts/open_message.py`](scripts/open_message.py) 统一直接只读解析 `conversations/<UUID>.db`（并在扫描最新会话时计入 `-wal` 文件时间戳）。

### 精简

- 移除 [`scripts/open_message.py`](scripts/open_message.py) 中冗余的 JSONL 日志读取与回退逻辑，并移除 [`scripts/track_rex_session.py`](scripts/track_rex_session.py) 中不再使用的 `transcript_path` 字段，保持最小化实现。

### 文档

- 同步更新 [`README.md`](README.md) 与 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 中的会话数据读取说明。

## [1.1.1] - 2026-12-14

### 修复

- 修复在 `~/.zshrc` 中设置的 `export AGY_OPEN_MESSAGE_APP="..."` 通过 Rex 快捷键触发时不生效的问题：[`scripts/open_message.py`](scripts/open_message.py) 新增 `read_proc_env()`，通过 macOS 原生 `sysctl`（`KERN_PROCARGS2`）读取当前聚焦窗格内 `agy` 进程的真实环境变量（完整保留带空格路径如 `/Applications/Visual Studio Code.app`）。

### 新增

- [`scripts/open_message.py`](scripts/open_message.py) 支持 `--app` 参数，[`rex/init.lua`](rex/init.lua) 动作 `agy_open_message` 支持可选参数 `app`（例如 `rex do -b "$REX_BLOCK" agy_open_message app="Visual Studio Code" --json`），优先级为 `--app` → 当前脚本环境 `AGY_OPEN_MESSAGE_APP` → 聚焦窗格 `agy` 进程环境 `AGY_OPEN_MESSAGE_APP` → 系统默认 `.md` 打开方式。

### 文档

- 同步更新 [`README.md`](README.md) 与 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 中的目标应用解析说明。

## [1.1.0] - 2026-12-14

### 变更

- 默认改为使用 macOS 本机 `.md` 默认打开方式（`/usr/bin/open /tmp/agy-message.md`），不再硬编码特定应用；同时支持通过环境变量 `AGY_OPEN_MESSAGE_APP` 临时指定应用名、`.app` 路径或 Bundle ID。
- 插件与项目整体更名为 `rex-agy-open-message`（入口脚本改为 [`scripts/open_message.py`](scripts/open_message.py)，Rex 动作改为 `agy_open_message`，临时文件改为 `/tmp/agy-message.md`，环境变量前缀改为 `AGY_OPEN_MESSAGE_*`）。

## [1.0.1] - 2026-12-14

### 修复

- 修复在新开的 `agy` 中通过 `/resume` 恢复已有对话（包括从 Antigravity Desktop 复制或同步过来的会话）后，在发送新消息前立刻按快捷键无法打开 Markdown Preview 的问题。
- 升级 [`scripts/preview_reply.py`](scripts/preview_reply.py) 的 `lsof` 实时句柄检测，按 `presence/<UUID>.lock` → `conversations/<UUID>.db` → `brain/<UUID>` 优先级定位当前主会话，执行 `/resume` 后可即时命中并继续隔离后台子代理。
- 为 [`scripts/preview_reply.py`](scripts/preview_reply.py) 增加只读 SQLite 与纯标准库 Protobuf 解析能力（读取 `conversations/<UUID>.db` 中 `step_type = 15` 的 `PLANNER_RESPONSE`），解决尚未生成 `.system_generated/logs/transcript_full.jsonl` 的会话无法预览的问题；空闲 WAL 数据库通过 `?mode=ro&immutable=1` 安全读取，不产生写锁或额外文件。
- 调用 `rex block call` 前同时移除继承的 `REX_BLOCK`、`REX_SESSION` 与 `REX_WINDOW` 环境变量，避免跨 Rex 会话查询窗格时受当前执行上下文干扰。
- 放宽 [`scripts/track_rex_session.py`](scripts/track_rex_session.py) 的映射写入条件：只要存在 `conversationId` 即可写入 `/tmp/agy-rex-map/`，不再强依赖 `transcriptPath` 非空。

### 文档

- 新增实现原理说明文档 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。
- 同步更新 [`README.md`](README.md) 中的会话解析与多数据源说明。

## [1.0.0] - 2026-12-14

### 新增

- 初始版本发布：通过 `agy` 静默生命周期钩子（`SessionStart`、`PreInvocation`、`Stop`）与 Rex 原生动作 `agy_markdown_preview` 协作，零模型开销、零上下文污染地在 Markdown Preview.app 中打开当前聚焦窗格的回复。
- 支持多标签页与分屏精准隔离（基于 Rex `ctx.block_id`）、`Cmd + Shift + M` 一键打开最新回复、`Cmd + Shift + P` 命令面板弹窗输入 `n` 打开倒数第 `n` 条最终回复。
- 原地覆写单一临时文件 `/tmp/agy-preview.md`（保留 inode），支持预览窗口原地刷新且关闭时无保存提示。
