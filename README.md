# opc-state

OPC 状态层的独立真源仓：项目、任务、agent、节点、执行、心跳、验收、产物八张表，SQLite 存储，
纯 Python 3 标准库实现，只读 HTTP 接口 + 纯静态驾驶舱。

**为什么单独建仓**：状态层记录的是跨项目、跨角色的调度事实，与角色 SOUL 仓（sciai-ai-dev-team）
的职责定义解耦；也避免和 Orca/Alma 的业务状态互相污染（总主脑令 item 39 A 线，2026-12-24）。

## 结构

```
schema.sql       八表 DDL（外键 / 索引 / v_project_overview 视图）
opc-state.py     CLI：init / upsert / query / serve
seed_real.py     真实数据写入（item 35 两项目 + 5 角色 + 节点 + 架构站执行记录 + 4 条验收）
dashboard.html   只读驾驶舱（纯 HTML/CSS/JS，无框架，30s 自动刷新）
status.json      最近一次 /status 快照（供 dashboard 静态打开时回退读取）
```

## 八张表

| 表 | 主键 | 外键 | 存什么 |
|---|---|---|---|
| `projects` | `id` | — | 项目、repo、worktree、总监、阶段、验收 item |
| `tasks` | `id` | project_id → projects, assignee_agent → agents | 任务卡与状态机 |
| `agents` | `id` | — | 5 角色共享池 + 常驻角色、模型、在线状态 |
| `nodes` | `id` | — | 执行节点与在线标记 |
| `executions` | `id` | task/project/agent | 一次实际动作 + commit + 产物 + 证据 |
| `heartbeats` | 自增 | project/agent | 节拍留痕，用于判断卡壳 |
| `acceptance` | `id` | project/task | 逐条 AC 判定，绑定基线版本与 commit |
| `artifacts` | `id` | project/task/execution | 产物路径与 sha256 指纹 |

所有表都有 `created_at` / `updated_at`（UTC ISO8601）；`heartbeats` 用 `at`。

## 用法

```bash
# 建库（幂等）
python opc-state.py init

# 写一行（按主键 upsert；支持只传部分字段做增量更新）
python opc-state.py upsert projects id=sciai-pilot stage=审核站进行中
python opc-state.py upsert executions id=exec-x project_id=sciai-pilot station=编码 status=done commit_sha=abc1234

# 查
python opc-state.py query "SELECT id,stage FROM projects"
python opc-state.py query --table agents

# 只读 HTTP：GET /status → JSON
python opc-state.py serve --port 8787
curl -s http://127.0.0.1:8787/status

# 写入真实数据（幂等）
python seed_real.py
```

数据库路径默认 `./opc-state.db`，可用环境变量 `OPC_STATE_DB` 覆盖。

## 驾驶舱

浏览器直接打开 `dashboard.html`：优先拉 `http://127.0.0.1:8787/status`，不可达时回退读同目录
`status.json`。展示项目状态 / Agent / 节点在线 / 待办 / 验收 / 最近执行六块。

## 约定

- 只读接口：`serve` 只实现 `GET /status`，不提供任何写方法；写只能通过 CLI 本地落库
- 时间统一 UTC；不存凭据、token、密钥
- 证据必填：`executions.evidence` 写实测命令与回显摘要，不写「应该能跑」

## 驾驶舱 cockpit（实时只读看板）

```bash
python collector.py                              # 采一次，写 cockpit-data.json
python collector.py --serve --port 8899 --refresh 30   # 起服务并每 30s 后台刷新缓存
```

- 页面 `http://127.0.0.1:8899/cockpit.html`（30 秒轮询 `/cockpit`）
- 数据源全部实调：`orca bot list --json`、`orca bot item list --bot <每个 bot> --json`、
  `orca bot work list --bot <每个 bot> --json`、`orca worktree ps --json`、
  `gh pr list --repo <repo> --json`、sciai-ai-dev-team 的 `projects.json`、本仓 `opc-state.db`
- 三区：① 工位卡（8 个角色：在跑/等回报/空闲 + 当前任务 + 最近活动）；② 项目卡（阶段、五站进度、
  PR 与检查、验收）；③ 待业主处理与卡点
- 读不到就写「未取到」并进 `errors`，页面顶部红框列出，绝不编造
- 响应头 `X-Data-Age-Seconds` 表示当前缓存数据龄；采集本身约 30s，故用后台线程刷新、请求只读缓存
