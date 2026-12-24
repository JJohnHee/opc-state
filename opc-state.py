#!/usr/bin/env python3
"""OPC 状态层 CLI：init / upsert / query / serve（纯标准库）。

用法:
  python opc-state.py init                       # 建库建表（幂等）
  python opc-state.py upsert projects k=v ...    # 按主键 upsert 一行
  python opc-state.py query [sql]                # 执行查询，输出 JSON
  python opc-state.py query --table projects     # 快捷查整表
  python opc-state.py serve --port 8787          # 只读 HTTP 接口 GET /status
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("OPC_STATE_DB", os.path.join(ROOT, "opc-state.db"))
SCHEMA_PATH = os.path.join(ROOT, "schema.sql")

TABLES = ["projects", "tasks", "agents", "nodes", "executions", "heartbeats", "acceptance", "artifacts"]


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path=DB_PATH):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def cmd_init(args):
    con = connect(args.db)
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        con.executescript(f.read())
    con.commit()
    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    print(json.dumps({"db": args.db, "tables": tables}, ensure_ascii=False))
    con.close()


def parse_kv(pairs):
    out = {}
    for p in pairs:
        if "=" not in p:
            sys.exit("bad kv (need k=v): " + p)
        k, v = p.split("=", 1)
        if v.lower() in ("null", ""):
            out[k] = None
        elif v.lstrip("-").isdigit():
            out[k] = int(v)
        else:
            out[k] = v
    return out


def cmd_upsert(args):
    table = args.table
    if table not in TABLES:
        sys.exit("unknown table: %s (allowed: %s)" % (table, ", ".join(TABLES)))
    row = parse_kv(args.kv)
    con = connect(args.db)
    cols = [r[1] for r in con.execute("PRAGMA table_info(%s)" % table)]
    ts = now_iso()
    if "updated_at" in cols and "updated_at" not in row:
        row["updated_at"] = ts
    if "created_at" in cols and "created_at" not in row:
        row["created_at"] = ts
    unknown = [k for k in row if k not in cols]
    if unknown:
        sys.exit("unknown columns for %s: %s" % (table, ", ".join(unknown)))
    keys = list(row)
    placeholders = ",".join("?" * len(keys))
    # 先 UPDATE 已有行：允许只传部分字段做增量更新，不触发 NOT NULL
    existed = False
    if "id" in cols and "id" in row:
        sets = [k for k in keys if k not in ("id", "created_at")]
        if sets:
            upd = "UPDATE %s SET %s WHERE id=?" % (table, ",".join("%s=?" % k for k in sets))
            cur = con.execute(upd, [row[k] for k in sets] + [row["id"]])
            existed = cur.rowcount > 0
        else:
            existed = con.execute("SELECT 1 FROM %s WHERE id=?" % table, [row["id"]]).fetchone() is not None
    sql = "INSERT INTO %s (%s) VALUES (%s)" % (table, ",".join(keys), placeholders)
    try:
        cur = None if existed else con.execute(sql, [row[k] for k in keys])
    except sqlite3.IntegrityError as e:
        sys.exit("integrity error: %s" % e)
    con.commit()
    res = {"table": table, "action": "update" if existed else "insert",
           "rowid": cur.lastrowid if cur else None, "row": row}
    print(json.dumps(res, ensure_ascii=False))
    con.close()


def cmd_query(args):
    con = connect(args.db)
    if args.table:
        if args.table not in TABLES:
            sys.exit("unknown table: " + args.table)
        sql = "SELECT * FROM %s" % args.table
    elif args.sql:
        sql = args.sql
    else:
        sys.exit("need sql or --table")
    try:
        rows = [dict(r) for r in con.execute(sql)]
    except sqlite3.Error as e:
        sys.exit("sql error: %s" % e)
    print(json.dumps({"sql": sql, "count": len(rows), "rows": rows}, ensure_ascii=False))
    con.close()


def build_status(db=DB_PATH):
    con = connect(db)
    out = {"generated_at": now_iso(), "db": db}

    out["projects"] = [dict(r) for r in con.execute(
        "SELECT id,name,repo,owner_bot,sponsor,item,stage,pilot,updated_at FROM projects ORDER BY id")]
    out["project_overview"] = [dict(r) for r in con.execute("SELECT * FROM v_project_overview ORDER BY id")]
    out["agents"] = [dict(r) for r in con.execute(
        "SELECT id,name,role,model,bot,status,shared_pool FROM agents ORDER BY id")]
    out["nodes"] = [dict(r) for r in con.execute(
        "SELECT id,name,host,kind,online,last_seen_at FROM nodes ORDER BY id")]
    out["nodes_online"] = con.execute("SELECT COUNT(*) FROM nodes WHERE online=1").fetchone()[0]
    out["nodes_total"] = con.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
    out["open_tasks"] = [dict(r) for r in con.execute(
        "SELECT id,project_id,title,status,station,commit_sha FROM tasks "
        "WHERE status NOT IN ('DONE','CANCELLED') ORDER BY project_id, id")]
    out["acceptance"] = [dict(r) for r in con.execute(
        "SELECT project_id,ac_id,criterion,verdict,baseline_version,commit_sha,verified_at "
        "FROM acceptance ORDER BY project_id, ac_id")]
    out["recent_executions"] = [dict(r) for r in con.execute(
        "SELECT id,project_id,task_id,agent_id,station,status,commit_sha,artifact_path,evidence "
        "FROM executions ORDER BY created_at DESC LIMIT 20")]
    out["ac_summary"] = {
        "total": con.execute("SELECT COUNT(*) FROM acceptance").fetchone()[0],
        "pass": con.execute("SELECT COUNT(*) FROM acceptance WHERE verdict='PASS'").fetchone()[0],
        "fail": con.execute("SELECT COUNT(*) FROM acceptance WHERE verdict='FAIL'").fetchone()[0],
        "pending": con.execute("SELECT COUNT(*) FROM acceptance WHERE verdict='PENDING'").fetchone()[0],
    }
    con.close()
    return out


def cmd_serve(args):
    db = args.db

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] not in ("/status", "/", "/status.json"):
                self.send_error(404, "only GET /status")
                return
            try:
                payload = json.dumps(build_status(db), ensure_ascii=False).encode("utf-8")
            except Exception as e:  # 读库失败也要给出可诊断的响应
                self.send_error(500, "status build failed: %s" % e)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *a):
            sys.stderr.write("[opc-state] %s\n" % (fmt % a))

    srv = HTTPServer((args.host, args.port), Handler)
    print("serving %s on http://%s:%d/status" % (db, args.host, args.port), flush=True)
    srv.serve_forever()


def main():
    p = argparse.ArgumentParser(prog="opc-state.py")
    p.add_argument("--db", default=DB_PATH)
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("init")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("upsert")
    sp.add_argument("table")
    sp.add_argument("kv", nargs="+")
    sp.set_defaults(func=cmd_upsert)

    sp = sub.add_parser("query")
    sp.add_argument("sql", nargs="?")
    sp.add_argument("--table")
    sp.set_defaults(func=cmd_query)

    sp = sub.add_parser("serve")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8787)
    sp.set_defaults(func=cmd_serve)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
