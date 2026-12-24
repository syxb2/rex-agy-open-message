# 实现原理说明（`rex-agy-open-message`）

本文档说明 `rex-agy-open-message` 如何在 **Rex** 多标签页、多窗口与分屏环境下，以**零模型消耗**、**零上下文污染**、**不串线**且**单临时文件原地刷新**的方式，将 Antigravity CLI（`agy`）的助手回复快速用 macOS 默认的 Markdown 应用打开。

---

## 1. 整体架构与数据流

整个方案由两部分配合完成：

1. **被动静默追踪侧（`agy` 插件）**：通过 [`hooks.json`](../hooks.json) 挂载 [`scripts/track_rex_session.py`](../scripts/track_rex_session.py)，在对话生命周期节点把 `REX_BLOCK` 窗格标识与当前主会话 ID 的映射实时写入 `/tmp/agy-rex-map/`。
2. **主动触发提取侧（Rex 原生动作 + Python 提取器）**：通过 [`rex/agy_open_message.lua`](../rex/agy_open_message.lua)（由 [`rex/init.lua`](../rex/init.lua) 引入并绑定快捷键）接收当前聚焦窗格的 `ctx.block_id` 与触发方式 `ctx.origin`，调用 [`scripts/open_message.py`](../scripts/open_message.py) 精确定位该窗格的会话数据库 `conversations/<UUID>.db` 并提取第 `n` 条最终回复，原地覆写 `/tmp/agy-message.md` 后交由系统默认 Markdown 应用打开。

```mermaid
flowchart TD
    subgraph Passive["被动追踪路径（agy 生命周期钩子）"]
        A["agy 事件: SessionStart / PreInvocation / Stop"] --> B["track_rex_session.py"]
        B --> C{"是否子代理会话或非首轮调用"}
        C -- "是" --> D["直接放行返回 {}"]
        C -- "否" --> E["原子写入 /tmp/agy-rex-map/block_id.json"]
    end

    subgraph Active["主动预览路径（Rex 快捷键或命令面板）"]
        F["用户按 Cmd+Shift+O 或从 Cmd+Shift+P 触发"] --> G["rex/agy_open_message.lua: agy_open_message"]
        G --> G1{"当前窗格是否运行 agy CLI"}
        G1 -- "否" --> G2["静默跳过返回"]
        G1 -- "是" --> H{"ctx.origin == palette 且未传 n"}
        H -- "是" --> I["弹出 rex.ui.input 输入框填写 n"]
        H -- "否" --> J["直接带着 ctx.block_id 调用 open_message.py"]
        I --> J
        J --> K["rex block call process 检查窗格中是否运行 agy"]
        K --> L["按 lsof(presence.lock -> .db -> brain) 或映射表/resume记录定位"]
        L --> M["只读解析 conversations/*.db 提取最终回复"]
        M --> N["原地覆写 /tmp/agy-message.md（保留 inode）"]
        N --> O["open /tmp/agy-message.md（系统默认 Markdown 应用）"]
    end
```

---

## 2. 核心设计选型：为什么采用 Rex 原生动作

在确定最终架构前，实践验证了另外两类入口的局限性，这也是本项目采用 **Rex `init.lua` 原生动作**的原因：

1. **不采用 `agy` 斜杠技能 + `PreInvocation` 拦截**：
   - 在 `agy` 中只有注册了 `SKILL.md` 的斜杠命令才能通过 `/` 入口放行；即便钩子在调用模型前以 `terminationBehavior: "terminate"` 截断了请求，`/xxx` 与技能文本仍会留在会话历史里。
   - 终端版 `agy` 在执行钩子时会显示 `Working...` 等待动画，且默认不渲染 `systemMessage`（只能借助固定为红色并带 `⚠` 图标的 `errorMessage` 通道回显）。
2. **不采用外部全局启动器（例如 Raycast）作为主入口**：
   - 当你在同一个 Rex 窗口里切换不同的垂直标签页（Tab / Session）时，Rex 客户端会把当前点选的标签页保存在应用内存中，并不会每次都即时刷新磁盘偏好设置（`Workspace.lastFocusedSession`），服务端也没有提供直接查询“当前鼠标点中哪个标签页”的外部接口。
   - 因此外部进程在刚切完标签页后读到的可能是上一个标签页的状态。
3. **采用 Rex 原生动作模块（`rex/agy_open_message.lua` + `rex/init.lua`）的优势**：
   - 当你在 Rex 内触发动作时，Rex 会直接通过 `ctx.block_id` 把**当前聚焦窗格的真实 ID** 传进来，彻底消除跨标签页与跨分屏串线。
   - 借助 `ctx.origin` 可以区分入口：按快捷键 `Cmd + Shift + O`（`"key"`）时跳过询问直接打开最新回复；从命令面板 `Cmd + Shift + P`（`"palette"`）进入时则调用 `rex.ui.input` 弹出输入框，解决命令面板选中后直接回车无法填 `n` 的问题。
   - 在执行脚本前先通过 `com.superlogical.terminal.process` 检查当前窗格的前台及祖先进程链中是否包含 `antigravity` / `agy`，仅在 `agy` CLI 窗格中生效，非 `agy` 窗格静默跳过。

---

## 3. 静默窗格追踪钩子（`scripts/track_rex_session.py`）

该脚本在 [`hooks.json`](../hooks.json) 中注册到 `SessionStart`、`PreInvocation` 和 `Stop` 三个生命周期事件：

- **零干预放行**：脚本末尾始终向 `stdout` 输出 `{}` 并以退出码 `0` 结束，整体逻辑包裹在异常处理中，绝不会阻塞或打断正常对话。
- **过滤同一回合内的工具循环**：当 `hookEventName == "PreInvocation"` 时，仅在 `invocationNum == 0` 时更新映射，避免一轮多步工具调用期间重复写盘。
- **子代理隔离（`is_subagent`）**：通过只读方式连接 `conversation_summaries.db`（带 `OSError` 与 `sqlite3.Error` 容错），查询 `parent_conversation_id` 与 `nesting_depth`。只要判定当前是子代理会话就直接跳过，防止后台子代理把主界面所在窗格的映射覆盖掉。
- **为什么不能仅靠生命周期钩子**：`agy` 在执行 `/resume` 恢复已有会话时，**不会主动触发任何生命周期钩子**（目前只有 `SessionStart`、`PreInvocation`、`Stop` 等事件，尚无 `SessionResume`）。因此，在新开的 `agy` 中刚 `/resume` 完还未发送新消息时，`/tmp/agy-rex-map/` 里还没有该窗格的映射，这一场景需要依赖下一节的“第一层实时句柄识别”立即补齐。
- **极简映射字段**：[`track_rex_session.py`](../scripts/track_rex_session.py) 只要收到 `conversationId` 即写入 `/tmp/agy-rex-map/`，仅保存 `block_id`、`conversation_id` 与 `updated_at`，提取侧再按 `conversation_id` 直接定位对应的 SQLite 会话数据库。

---

## 4. 三层精准会话定位（`scripts/open_message.py`）

当指定 `--block <block_id>` 运行时，脚本只针对这一个窗格解析会话，**绝不借用其他标签页的对话**：

- **清理继承环境变量**：在调用 `rex block call` 前，脚本会移除继承自父环境的 `REX_BLOCK`、`REX_SESSION` 和 `REX_WINDOW`，避免跨 Rex 会话（Session）查询时被当前执行上下文干扰。
1. **确认窗格前台或祖先进程**：调用 `rex block call -b <block_id> process`，检查 `foreground` 与 `ancestors` 中是否存在名为 `antigravity` 或 `agy` 的进程。若没有，直接报错 `No Antigravity CLI running in the focused Rex pane.`。
2. **获取该进程对应的对话 UUID 或记录路径**：
   - **第一层（实时打开的会话句柄）**：调用 `/usr/sbin/lsof -Fn -p <pid>`，按优先级依次匹配三类句柄：
     1. `/.gemini/antigravity-cli/presence/<UUID>.lock`：主会话锁文件。只要进入或刚 `/resume` 一个会话（含从 Antigravity Desktop 复制或同步过来的会话），`agy` 就会立刻持有该锁（子代理不会占用前台锁），能最快且零误判地定位主对话。
     2. `/.gemini/antigravity-cli/conversations/<UUID>.db`：正在读写中的会话数据库句柄。
     3. `/.gemini/antigravity-cli/brain/<UUID>`：当前会话的工作目录句柄。
   - **第二层（映射表与 Rex 恢复记录择新）**：当会话空闲且上述句柄均未被 `lsof` 捕获时，同时读取两个来源并按时间戳取最新值：
     - 来源 A：`/tmp/agy-rex-map/<safe_block_id>.json`（由追踪钩子实时写入的 `updated_at`）。
     - 来源 B：`rex block call -b <block_id> program_resume_records` 中带 `--resume <UUID>` 的命令及 `reported_at`（因此即使是在安装本插件之前就已经开着的旧窗口，只要曾经上报过恢复记录也能直接识别）。
   - **仅限脱离 Rex 运行时的兜底**：只有当未传入 `--block` 且无法连接 Rex 服务时，才退化为扫描 `~/.gemini/antigravity-cli/conversations/` 下修改时间最新的 `.db` 文件（同时计入 `-wal` 文件时间戳）。
3. **单一数据源**：拿到会话 UUID 后，统一直接只读解析 `conversations/<UUID>.db`。无论是常规对话、刚 `/resume` 恢复的对话、`/resume` 后继续发起新对话，还是从 Antigravity Desktop 同步过来的会话，SQLite 数据库中都保存着从头到尾的完整结构化记录。

---

## 5. 精准提取倒数第 `n` 条最终回复

在 `agy` 中，`conversations/<UUID>.db` 里模型一轮回复如果包含多次工具调用，都会产生多条带过程旁白的中间回复。为了保证 `n` 的计数与你在屏幕上看到的最终回复一一对应，提取逻辑会对过程旁白做统一过滤：

- **只读 SQLite + Protobuf 解析（`extract_replies_from_sqlite`）**：
  - 直接只读查询 `conversations/<UUID>.db` 中的 `steps` 表（`WHERE step_type = 15 ORDER BY idx`），完整覆盖常规对话、从 Antigravity Desktop 同步的会话，以及 `/resume` 恢复后继续对话的完整上下文历史。
  - 连接数据库时，若同目录不存在 `-wal` 文件则使用 `?mode=ro&immutable=1`（避免空闲 WAL 数据库在无 `-shm` 时报无法打开），若存在 `-wal` 或只读打开失败则回退到连接后立即执行 `PRAGMA query_only = ON`，全程不写锁、不改库。
  - 使用 Python 标准库解析 Protobuf 线缆格式：从外层提取字段 `20`（`PlannerResponse`），再从内层取字段 `8`（`modified_response`）优先、字段 `1`（`response`）兜底作为正文，并收集不存在字段 `7`（工具调用）的条目作为最终回复列表（仅当整个会话没有任何无工具调用的条目时，才回退到全部非空回复）。
- **参数校验与倒序索引**：默认 `n = 1`，仅接受正整数；非正整数返回 `Invalid argument: expected a positive integer (e.g. 2).`；超过总条数时返回 `Only <total> response(s) available.`；有效时通过 `replies[-n]` 精准取回目标 Markdown 文本。

---

## 6. 单文件原地覆写与实时刷新机制

针对 macOS 上的 Markdown 查看器与编辑器（例如 `Markdown Preview.app`、Typora、MarkEdit 等）的常见行为做了三处针对性设计：

1. **为什么保留单个 `/tmp/agy-message.md`**：
   - 大多数 macOS Markdown 预览器与编辑器直接通过文件路径或 LaunchServices 打开文件时都需要传入磁盘文件路径；而如果模拟 `Cmd + N` 新建“未命名”文档再粘贴，每次按 `Cmd + W` 关闭往往会弹出保存确认框。
   - 统一写入 `/tmp/agy-message.md` 后，既不会积累一堆历史文件，重启电脑后 `/tmp` 也会自动清理，而且按 `Cmd + W` 可以直接关闭窗口不弹窗。
2. **原地覆写（保留 inode）而不是原子重命名**：
   - 写入 `/tmp/agy-message.md` 时使用常规的 `open(OUT_FILE, "w")` 原地截断并写入，刻意不使用 `os.replace` 替换文件。
   - 这样保持了文件系统的同一个 inode：当监听文件变更的 Markdown 查看器已经开着预览窗口时，它监听的文件句柄不会失效，能够直接原地刷新成最新回复。
3. **默认走系统 `.md` 文件关联，同时支持按需覆盖**：
   - 默认调用 `/usr/bin/open /tmp/agy-message.md`，直接遵循 macOS LaunchServices 为 `.md` 设置的默认打开方式，不依赖 `~/.local/bin` 是否在 `PATH` 中，也无需绑定特定应用。
   - 如需改用特定应用而非系统默认关联，支持按优先级解析：`--app` 参数 → 当前脚本环境变量 `AGY_OPEN_MESSAGE_APP` → 当前聚焦窗格内 `agy` 进程的环境变量 `AGY_OPEN_MESSAGE_APP`（通过 macOS `sysctl` `KERN_PROCARGS2` 读取，解决后台 `Rex Server` 不加载 `~/.zshrc` 导致终端 `export` 不可见的问题）→ 系统默认 `.md` 打开方式。支持传入 Bundle ID（如 `sh.pluk.md-preview`）、应用名称或 `.app` 路径。
