#!/usr/bin/env python3
"""驾驶舱采集器：把 Orca / GitHub / projects.json 的真实状态聚合成 cockpit-data.json。

真源（全部实调，读不到就写「未取到」，绝不编造）：
  orca bot list --json
  orca bot item list --bot <每个 bot> --json
  orca bot work list --bot <每个 bot> --json
  orca worktree ps --json
  gh pr list --repo <repo> --json ...
  projects.json（sciai-ai-dev-team main）

用法:
  python collector.py                       # 采一次，写 cockpit-data.json
  python collector.py --serve --port 8899   # 采集 + 起只读 HTTP（GET /cockpit, GET /cockpit.html）
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "cockpit-data.json")
PROJECTS_RAW = "https://raw.githubusercontent.com/JJohnHee/sciai-ai-dev-team/main/projects.json"

# 工位：角色 -> 期望的 orca bot 名（对不上就标「未取到」）
SEATS = [
    ("需求拆解官", "需求拆解官"),
    ("架构技术负责", "架构技术负责"),
    ("编码工程师", "编码工程师"),
    ("审核官", "审核官"),
    ("验收官", "验收官"),
    ("开发项目总监", "开发项目总监"),
    ("总管", "总管"),
    ("总主脑", "Sciai 总主脑"),
]


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_json(cmd, timeout=60):
    """跑命令取 JSON；失败返回 (None, 错误串)。"""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace", shell=False)
    except FileNotFoundError:
        return None, "命令不存在: " + cmd[0]
    except subprocess.TimeoutExpired:
        return None, "超时 %ss: %s" % (timeout, " ".join(cmd))
    if p.returncode != 0:
        return None, "exit=%s %s" % (p.returncode, (p.stderr or p.stdout or "")[:200])
    try:
        return json.loads(p.stdout), None
    except json.JSONDecodeError as e:
        return None, "JSON 解析失败: %s" % e


def ms_to_iso(ms):
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def collect_bots():
    data, err = run_json(["orca", "bot", "list", "--json"])
    if not data:
        return [], ["bot list: " + err]
    bots = data.get("result", {}).get("bots", [])
    return bots, []


def collect_bot_detail(name):
    """一个 bot 的 items + works。"""
    out = {"items": [], "works": [], "errors": []}
    d, err = run_json(["orca", "bot", "item", "list", "--bot", name, "--json"])
    if d and d.get("ok"):
        out["items"] = d.get("result", {}).get("items", [])
    else:
        out["errors"].append("item %s: %s" % (name, err or "ok=false"))
    d, err = run_json(["orca", "bot", "work", "list", "--bot", name, "--json"])
    if d and d.get("ok"):
        out["works"] = d.get("result", {}).get("items", [])
    else:
        out["errors"].append("work %s: %s" % (name, err or "ok=false"))
    return out


def collect_worktrees():
    d, err = run_json(["orca", "worktree", "ps", "--json"], timeout=90)
    if not d or not d.get("ok"):
        return [], ["worktree ps: " + (err or "ok=false")]
    return d.get("result", {}).get("worktrees", []), []


def collect_projects_json():
    # 优先本地 clone，退回 raw.githubusercontent
    for p in [os.path.join(ROOT, "projects.json"),
              r"C:\Users\idmin.DESKTOP-031B2SI\orca\workspaces\sciai-ai-dev-team\project-director-charter\projects.json"]:
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    return json.load(f).get("projects", []), None, p
            except Exception as e:
                last = str(e)
                continue
    try:
        import urllib.request
        with urllib.request.urlopen(PROJECTS_RAW, timeout=20) as r:
            return json.loads(r.read().decode("utf-8")).get("projects", []), None, PROJECTS_RAW
    except Exception as e:
        return [], "projects.json: " + str(e), None


def collect_prs(repo):
    if not repo:
        return [], None
    d, err = run_json(["gh", "pr", "list", "--repo", repo, "--state", "open", "--json",
                       "number,title,url,isDraft,reviewDecision,mergeable,statusCheckRollup,headRefName"], timeout=60)
    if d is None:
        return [], "gh pr list %s: %s" % (repo, err)
    return d, None


STATION_ORDER = ["需求拆解", "架构", "编码", "审核", "验收"]


def collect_db_state():
    """从 opc-state.db 取真实五站进度与验收统计。库不在就返回空 dict（页面显示未取到）。"""
    db = os.environ.get("OPC_STATE_DB", os.path.join(ROOT, "opc-state.db"))
    if not os.path.isfile(db):
        return {}
    import sqlite3
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"), uri=True)
        con.row_factory = sqlite3.Row
    except sqlite3.Error:
        return {}
    out = {}
    try:
        for pr in con.execute("SELECT id FROM projects"):
            pid = pr["id"]
            stations = {}
            for s in STATION_ORDER:
                rows = con.execute(
                    "SELECT status FROM tasks WHERE project_id=? AND station=?", (pid, s)).fetchall()
                if not rows:
                    done = con.execute(
                        "SELECT COUNT(*) FROM executions WHERE project_id=? AND station=? AND status='done'",
                        (pid, s)).fetchone()[0]
                    stations[s] = "已完成（执行记录）" if done else "未开始"
                else:
                    done = sum(1 for r in rows if r["status"] in ("DONE", "ACCEPT"))
                    stations[s] = "%d/%d 完成" % (done, len(rows))
            tasks = [dict(r) for r in con.execute(
                "SELECT id,title,status,station,commit_sha FROM tasks WHERE project_id=? ORDER BY id", (pid,))]
            tot = con.execute("SELECT COUNT(*) FROM acceptance WHERE project_id=?", (pid,)).fetchone()[0]
            ok = con.execute("SELECT COUNT(*) FROM acceptance WHERE project_id=? AND verdict='PASS'", (pid,)).fetchone()[0]
            out[pid] = {"stations": stations, "tasks": tasks,
                        "acceptance": ("%d/%d PASS" % (ok, tot)) if tot else "无验收条目"}
    except sqlite3.Error:
        return {}
    finally:
        con.close()
    return out


def build():
    errors = []
    bots, e = collect_bots()
    errors += e
    bot_names = [b["name"] for b in bots]

    works_by_bot = {}
    items_all = []
    for name in bot_names:
        det = collect_bot_detail(name)
        errors += det["errors"]
        works_by_bot[name] = det["works"]
        for it in det["items"]:
            it = dict(it)
            it["_bot"] = name
            items_all.append(it)

    worktrees, e = collect_worktrees()
    errors += e

    projects, e2, src = collect_projects_json()
    if e2:
        errors.append(e2)

    # —— 工位卡 ——
    seats = []
    for seat, bot_name in SEATS:
        works = works_by_bot.get(bot_name)
        bot_exists = bot_name in bot_names
        working = [w for w in (works or []) if w.get("state") in ("working", "running")]
        # 该 bot 名下 in_progress 的条目 = 等回报
        open_items = [i for i in items_all
                      if i.get("_bot") == bot_name and i.get("status") in ("in_progress", "planned", "waiting")]
        if not bot_exists:
            state, task, activity, summary = "未取到", "未取到", None, "Orca 里没有名为「%s」的 bot" % bot_name
        elif working:
            state = "在跑"
            w = working[0]
            task = w.get("title") or "未取到"
            activity = ms_to_iso(w.get("startedAt"))
            summary = "worker %s · %s" % (w.get("state"), w.get("workspace") or "—")
        elif open_items:
            state = "等回报"
            it = open_items[0]
            task = it.get("title") or "未取到"
            activity = ms_to_iso(it.get("updatedAt") or it.get("lastActivityAt"))
            summary = "item #%s %s" % (it.get("number"), it.get("status"))
        else:
            state = "空闲"
            task = "—"
            recent = [w for w in (works or []) if w.get("startedAt")]
            activity = ms_to_iso(max((w["startedAt"] for w in recent), default=None))
            summary = "最近无在跑 worker"
        seats.append({"seat": seat, "bot": bot_name, "state": state,
                      "task": task, "last_activity": activity, "summary": summary})

    # —— 项目卡 ——
    db_rows = collect_db_state()
    cards = []
    for p in projects:
        pid = p.get("id")
        repo = p.get("repo")
        prs, perr = collect_prs(repo)
        if perr:
            errors.append(perr)
        checks_state = "未取到"
        if prs:
            states = []
            for pr in prs:
                rollup = pr.get("statusCheckRollup") or []
                if not rollup:
                    states.append("无检查")
                else:
                    concl = {c.get("conclusion") for c in rollup}
                    if "FAILURE" in concl or "ERROR" in concl:
                        states.append("失败")
                    elif all(c.get("status") == "COMPLETED" for c in rollup):
                        states.append("通过")
                    else:
                        states.append("进行中")
            checks_state = ",".join(sorted(set(states)))
        st = db_rows.get(pid)
        cards.append({
            "id": pid, "name": p.get("name"), "repo": repo, "stage": p.get("stage"),
            "owner_bot": p.get("owner_bot"), "owner_bot_id": p.get("owner_bot_id"),
            "item": p.get("item"),
            "stations": st["stations"] if st else "未取到（opc-state.db 无该项目）",
            "tasks": st["tasks"] if st else [],
            "acceptance": st["acceptance"] if st else "未取到",
            "prs": [{"number": pr.get("number"), "title": pr.get("title"), "url": pr.get("url"),
                     "mergeable": pr.get("mergeable"), "review": pr.get("reviewDecision")} for pr in (prs or [])],
            "checks": checks_state if prs else ("无 open PR" if prs == [] else "未取到"),
        })

    # —— 待业主 / 卡点 ——
    needs_you = []
    for it in items_all:
        st = (it.get("status") or "").lower()
        if st in ("needs_you", "needs-you", "blocked"):
            needs_you.append({"bot": it.get("_bot"), "number": it.get("number"),
                              "title": it.get("title"), "status": st,
                              "wait": (it.get("wait") or {}).get("text") if isinstance(it.get("wait"), dict) else None})
    blocked_workers = []
    for bot, ws in works_by_bot.items():
        for w in ws:
            if w.get("state") in ("failed", "blocked", "error"):
                blocked_workers.append({"bot": bot, "title": w.get("title"), "state": w.get("state")})

    # worktree 概览
    wt_summary = {
        "total": len(worktrees),
        "active": sum(1 for w in worktrees if w.get("isActive")),
        "live_terminals": sum(int(w.get("liveTerminalCount") or 0) for w in worktrees),
    }

    return {
        "generated_at": now(),
        "seats": seats,
        "projects": cards,
        "needs_you": needs_you,
        "blocked_workers": blocked_workers,
        "worktrees": wt_summary,
        "counts": {"bots": len(bots), "items": len(items_all)},
        "projects_source": src,
        "errors": errors,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--refresh", type=int, default=30, help="后台刷新间隔秒（与页面 30s 轮询对齐）")
    a = ap.parse_args()

    data = build()
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("wrote %s  seats=%d projects=%d needs_you=%d errors=%d"
          % (OUT, len(data["seats"]), len(data["projects"]), len(data["needs_you"]), len(data["errors"])))
    for e in data["errors"][:8]:
        print("  ! " + e)

    if not a.serve:
        return

    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading
    import time

    # 采集耗时 30s 左右，不能每个请求都跑：后台线程定时刷新，请求只读缓存
    cache = {"body": json.dumps(data, ensure_ascii=False).encode("utf-8"), "at": time.time()}
    lock = threading.Lock()

    def refresher():
        while True:
            time.sleep(a.refresh)
            try:
                fresh = build()
                with open(OUT, "w", encoding="utf-8") as f:
                    json.dump(fresh, f, ensure_ascii=False, indent=1)
                blob = json.dumps(fresh, ensure_ascii=False).encode("utf-8")
                with lock:
                    cache["body"] = blob
                    cache["at"] = time.time()
                print("[cockpit] refreshed %s" % fresh["generated_at"], flush=True)
            except Exception as e:
                print("[cockpit] refresh failed: %s" % e, flush=True)

    threading.Thread(target=refresher, daemon=True).start()

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/cockpit", "/cockpit-data.json", "/"):
                with lock:
                    body = cache["body"]
                    age = int(time.time() - cache["at"])
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Data-Age-Seconds", str(age))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)
                return
            if path in ("/cockpit.html", "/index.html"):
                fp = os.path.join(ROOT, "cockpit.html")
                fp = os.path.join(ROOT, "cockpit.html")
                if not os.path.isfile(fp):
                    self.send_error(404, "cockpit.html missing")
                    return
                with open(fp, "rb") as f:
                    body = f.read()
                ctype = "text/html; charset=utf-8"
            else:
                self.send_error(404, "GET /cockpit or /cockpit.html")
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            sys.stderr.write("[cockpit] %s\n" % (fmt % args))

    print("serving http://%s:%d/cockpit  and  /cockpit.html" % (a.host, a.port), flush=True)
    HTTPServer((a.host, a.port), H).serve_forever()


if __name__ == "__main__":
    main()
