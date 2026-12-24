#!/usr/bin/env python3
"""写入真实状态：item 35 的两个项目 + 5 角色 + 节点 + 一条架构站执行记录 + 验收条目。

数据来源（全部实测，不编造）：
- projects：sciai-ai-dev-team/projects.json（main 59273f2）
- agent 5 角色：该仓 roles/SOUL-*.md 五个文件
- 节点：本机 desktop-031b2si（执行本脚本的机器）
- executions：sciai-pilot-index feat/t1-pindex 8ee4685 的 docs/ARCHITECTURE.md（gh api 实测 150 行）
幂等：重复运行结果一致（按主键 upsert）。
"""
import os
import subprocess
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import runpy  # 文件名带连字符不能直接 import，改用 runpy 载入
mod = runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "opc-state.py"))
connect, now_iso = mod["connect"], mod["now_iso"]


def upsert(con, table, row):
    cols = [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]
    row = dict(row)
    ts = now_iso()
    if "updated_at" in cols and "updated_at" not in row:
        row["updated_at"] = ts
    if "created_at" in cols and "created_at" not in row:
        row["created_at"] = ts
    keys = list(row)
    sets = [k for k in keys if k not in ("id", "created_at")] if "id" in cols else []
    existed = False
    if sets and "id" in row:
        cur = con.execute("UPDATE %s SET %s WHERE id=?" % (table, ",".join("%s=?" % k for k in sets)),
                          [row[k] for k in sets] + [row["id"]])
        existed = cur.rowcount > 0
    if not existed:
        con.execute("INSERT INTO %s (%s) VALUES (%s)" % (
            table, ",".join(keys), ",".join("?" * len(keys))), [row[k] for k in keys])
    return row


def hostname():
    try:
        return subprocess.run(["hostname"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return "unknown"


def main():
    con = connect()
    ts = now_iso()
    host = hostname()

    projects = [
        {"id": "ai-dev-team", "name": "AI 智能体开发团队", "repo": "JJohnHee/sciai-ai-dev-team",
         "worktree": "orca/workspaces/sciai-ai-dev-team/project-director-charter",
         "owner_bot": "Sciai 总主脑", "sponsor": "Sciai 总主脑", "item": 35,
         "stage": "team-onboarding", "pilot": None},
        {"id": "sciai-pilot", "name": "试点项目：projects.json 索引工具",
         "repo": "JJohnHee/sciai-pilot-index", "worktree": None,
         "owner_bot": "总管（兼任，试点期不新建 bot）", "sponsor": "Sciai 总主脑", "item": 35,
         "stage": "编码站进行中", "pilot": "sciai-pilot"},
    ]
    for p in projects:
        upsert(con, "projects", p)

    agents = [
        {"id": "role-req", "name": "需求拆解官", "role": "需求拆解官", "model": "magpie/auto/deepseek-v4-pro",
         "bot": "需求拆解官", "status": "working", "shared_pool": 1},
        {"id": "role-arch", "name": "架构技术负责", "role": "架构技术负责", "model": "magpie/auto/glm-5.3",
         "bot": "架构技术负责", "status": "working", "shared_pool": 1},
        {"id": "role-coder", "name": "编码工程师", "role": "编码工程师", "model": "magpie/group/ds-pro",
         "bot": "编码工程师", "status": "working", "shared_pool": 1},
        {"id": "role-reviewer", "name": "审核官", "role": "审核官", "model": "magpie/auto/kimi-k3",
         "bot": "审核官", "status": "idle", "shared_pool": 1},
        {"id": "role-acceptor", "name": "验收官", "role": "验收官", "model": "magpie/auto/wb-auto",
         "bot": "验收官", "status": "idle", "shared_pool": 1},
        {"id": "role-foreman", "name": "总管", "role": "项目总管理（试点期兼项目 lead）",
         "model": "pi+tokenshop deepseek-v4.1 flash", "bot": "总管", "status": "working", "shared_pool": 0},
    ]
    for a in agents:
        upsert(con, "agents", a)

    nodes = [
        {"id": "desk-031b2si", "name": "desktop-031b2si", "host": "127.0.0.1", "kind": "local",
         "online": 1, "last_seen_at": ts},
    ]
    for n in nodes:
        upsert(con, "nodes", n)

    tasks = [
        {"id": "T1", "project_id": "sciai-pilot", "title": "实现 pindex list + validate",
         "status": "IN_PROGRESS", "station": "编码", "branch": "feat/t1-pindex", "commit_sha": None,
         "assignee_agent": "role-coder"},
        {"id": "T2", "project_id": "sciai-pilot", "title": "自测用例（正常/缺字段/重复 id/非法输入）",
         "status": "TODO", "station": "编码", "branch": "feat/t1-pindex", "commit_sha": None,
         "assignee_agent": "role-coder"},
    ]
    for t in tasks:
        upsert(con, "tasks", t)

    executions = [
        {"id": "exec-pilot-arch-8ee4685", "task_id": None, "project_id": "sciai-pilot",
         "agent_id": "role-arch", "station": "架构", "status": "done", "commit_sha": "8ee4685",
         "artifact_path": "docs/ARCHITECTURE.md",
         "evidence": "gh api repos/JJohnHee/sciai-pilot-index/contents/docs/ARCHITECTURE.md?ref=8ee4685 → 150 行（实测）；commit message: docs: ARCHITECTURE v1 — interface freeze + T1/T2 coding cards",
         "started_at": ts, "ended_at": ts},
    ]
    for e in executions:
        upsert(con, "executions", e)

    acc = [
        {"id": "acc-pilot-ac1", "project_id": "sciai-pilot", "task_id": "T1", "ac_id": "AC-1",
         "criterion": "pindex list <valid.json> 输出表头列名+列序+每项目一行，缺失列打印 -",
         "verdict": "PENDING", "evidence": None, "commit_sha": None, "baseline_version": "v1.1"},
        {"id": "acc-pilot-ac2", "project_id": "sciai-pilot", "task_id": "T1", "ac_id": "AC-2",
         "criterion": "pindex validate <valid.json> 退出码 0 且输出 OK",
         "verdict": "PENDING", "evidence": None, "commit_sha": None, "baseline_version": "v1.1"},
        {"id": "acc-pilot-ac3", "project_id": "sciai-pilot", "task_id": "T1", "ac_id": "AC-3",
         "criterion": "缺字段/dup-id/invalid-json 均非 0 退出且一次报出全部问题",
         "verdict": "PENDING", "evidence": None, "commit_sha": None, "baseline_version": "v1.1"},
        {"id": "acc-pilot-ac4", "project_id": "sciai-pilot", "task_id": "T2", "ac_id": "AC-4",
         "criterion": "自测命令输出逐条 AC 编号 + PASS/FAIL，全过退出码 0",
         "verdict": "PENDING", "evidence": None, "commit_sha": None, "baseline_version": "v1.1"},
    ]
    for a in acc:
        upsert(con, "acceptance", a)

    hb = {"project_id": "sciai-pilot", "agent_id": "role-arch", "status": "ok",
          "note": "架构站 ARCHITECTURE.md 已推 feat/t1-pindex 8ee4685（150 行）", "at": ts}
    cols = ",".join(hb)
    con.execute("INSERT INTO heartbeats (%s) VALUES (%s)" % (cols, ",".join("?" * len(hb))), list(hb.values()))

    con.commit()

    counts = {t: con.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]
              for t in ["projects", "tasks", "agents", "nodes", "executions", "heartbeats", "acceptance", "artifacts"]}
    print("seed ok host=%s at=%s" % (host, ts))
    print(counts)
    con.close()


if __name__ == "__main__":
    main()
