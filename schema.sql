-- OPC 状态层 schema（SQLite 3，纯标准库）
-- 真源原则：本库记录「谁在哪个项目、做到哪一站、证据是什么」，不存业务代码与凭据。
-- 约定：所有时间戳为 UTC ISO8601 文本（YYYY-MM-DDTHH:MM:SSZ），由应用层写入。

PRAGMA foreign_keys = ON;

-- 1. 项目：一项目一行，与 sciai-ai-dev-team/projects.json 语义对齐
CREATE TABLE IF NOT EXISTS projects (
    id          TEXT PRIMARY KEY,              -- 项目唯一 id（小写短横线），用于隔离会话/分支/worktree
    name        TEXT NOT NULL,
    repo        TEXT,                          -- owner/name
    worktree    TEXT,                          -- 独占工作目录；NULL=该阶段尚未建独立 worktree
    owner_bot   TEXT,                          -- 项目总监（bot 名）；兼任时写明兼任原因
    sponsor     TEXT,                          -- 出资/裁决方
    item        INTEGER,                       -- 验收条目：orca bot item 编号
    stage       TEXT NOT NULL DEFAULT 'todo',   -- 需求拆解/架构/编码/审核/验收/已交付
    pilot       TEXT,                          -- 试点标记，非试点 NULL
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- 2. 任务：项目下的可执行卡
CREATE TABLE IF NOT EXISTS tasks (
    id             TEXT PRIMARY KEY,           -- 任务 id（如 T1）
    project_id     TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title          TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'TODO',  -- TODO/IN_PROGRESS/REVIEW/TEST/ACCEPT/DONE/BLOCKED/CANCELLED
    station        TEXT,                       -- 当前站：需求拆解/架构/编码/审核/验收
    branch         TEXT,
    pr_url         TEXT,
    commit_sha     TEXT,
    assignee_agent TEXT REFERENCES agents(id) ON DELETE SET NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);

-- 3. Agent：5 角色共享池 + 总管等常驻角色
CREATE TABLE IF NOT EXISTS agents (
    id          TEXT PRIMARY KEY,              -- agent id（如 role-arch）
    name        TEXT NOT NULL,
    role        TEXT,                          -- 需求拆解官/架构技术负责/…
    model       TEXT,                          -- 实际模型标识
    bot         TEXT,                          -- 对应 orca bot 名
    status      TEXT NOT NULL DEFAULT 'idle',   -- idle/working/blocked/offline
    shared_pool INTEGER NOT NULL DEFAULT 1,    -- 1=共享池角色，不按项目复制
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- 4. 节点：执行机器
CREATE TABLE IF NOT EXISTS nodes (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    host         TEXT,                         -- IP / tailscale 名
    kind         TEXT,                         -- local/hub/cloud
    online       INTEGER NOT NULL DEFAULT 0 CHECK (online IN (0,1)),
    last_seen_at TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nodes_online ON nodes(online);

-- 5. 执行记录：一次实际动作（含证据）
CREATE TABLE IF NOT EXISTS executions (
    id            TEXT PRIMARY KEY,
    task_id       TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    project_id    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    agent_id      TEXT REFERENCES agents(id) ON DELETE SET NULL,
    station       TEXT,                        -- 需求拆解/架构/编码/审核/验收
    status        TEXT NOT NULL DEFAULT 'done', -- running/done/failed
    commit_sha    TEXT,
    artifact_path TEXT,                        -- 产物路径（相对项目 repo）
    evidence      TEXT,                        -- 实测证据（命令/输出摘要/PR 链接）
    started_at    TEXT,
    ended_at      TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exec_project ON executions(project_id);
CREATE INDEX IF NOT EXISTS idx_exec_task ON executions(task_id);

-- 6. 心跳：节拍留痕（每 10 分钟一条，用于判断卡壳）
CREATE TABLE IF NOT EXISTS heartbeats (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    agent_id   TEXT REFERENCES agents(id) ON DELETE SET NULL,
    status     TEXT NOT NULL DEFAULT 'ok',      -- ok/stalled/blocked
    note       TEXT,
    at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hb_project_at ON heartbeats(project_id, at);

-- 7. 验收：逐条 AC 的判定与证据，绑定基线版本与 commit
CREATE TABLE IF NOT EXISTS acceptance (
    id               TEXT PRIMARY KEY,
    project_id       TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id          TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    ac_id            TEXT NOT NULL,             -- AC-1…
    criterion        TEXT NOT NULL,
    verdict          TEXT NOT NULL DEFAULT 'PENDING' CHECK (verdict IN ('PENDING','PASS','FAIL','PARTIAL')),
    evidence         TEXT,
    commit_sha       TEXT,
    baseline_version TEXT,                      -- ACCEPTANCE.md 基线版本，如 v1.1
    verified_at      TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    UNIQUE (project_id, ac_id, baseline_version)
);
CREATE INDEX IF NOT EXISTS idx_acc_project ON acceptance(project_id);

-- 8. 产物：可回溯的文件登记（路径 + 指纹）
CREATE TABLE IF NOT EXISTS artifacts (
    id           TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_id      TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    execution_id TEXT REFERENCES executions(id) ON DELETE SET NULL,
    path         TEXT NOT NULL,
    kind         TEXT,                          -- doc/code/figure/report
    sha256       TEXT,
    bytes        INTEGER,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_art_project ON artifacts(project_id);

-- 视图：驾驶舱用的项目总览
CREATE VIEW IF NOT EXISTS v_project_overview AS
SELECT p.id,
       p.name,
       p.stage,
       p.owner_bot,
       p.item,
       (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id)                    AS task_count,
       (SELECT COUNT(*) FROM tasks t WHERE t.project_id = p.id AND t.status NOT IN ('DONE','CANCELLED')) AS open_tasks,
       (SELECT COUNT(*) FROM acceptance a WHERE a.project_id = p.id)               AS ac_count,
       (SELECT COUNT(*) FROM acceptance a WHERE a.project_id = p.id AND a.verdict = 'PASS') AS ac_pass,
       (SELECT MAX(h.at) FROM heartbeats h WHERE h.project_id = p.id)              AS last_heartbeat,
       p.updated_at
FROM projects p;
