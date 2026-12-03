import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("BILLNOTE_DB", str(BASE_DIR / "data" / "debug.sqlite3")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024


def connect_db():
    connection = sqlite3.connect(str(DB_PATH), timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_db():
    with connect_db() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                received_at TEXT NOT NULL,
                method TEXT NOT NULL,
                path TEXT NOT NULL,
                headers TEXT NOT NULL,
                body TEXT NOT NULL
            )
        """)


@app.get("/health")
def health():
    return jsonify(status="ok", service="BillNote API debug")


@app.post("/api/transactions")
def receive_transaction():
    payload = request.get_json(silent=True)
    print(payload)
    if not isinstance(payload, dict):
        return jsonify(error="请求体必须是 JSON 对象"), 400
    with connect_db() as connection:
        cursor = connection.execute(
            "INSERT INTO requests (received_at, method, path, headers, body) VALUES (?, ?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), request.method, request.path,
             json.dumps(dict(request.headers), ensure_ascii=False), json.dumps(payload, ensure_ascii=False)),
        )
        request_id = cursor.lastrowid
    return jsonify(status="received", id=request_id, data=payload), 201


@app.get("/")
def index():
    with connect_db() as connection:
        rows = connection.execute("SELECT * FROM requests ORDER BY id DESC LIMIT 100").fetchall()
    return render_template_string(PAGE, items=[dict(row) for row in rows], count=len(rows))


@app.post("/debug/clear")
def clear_debug_data():
    with connect_db() as connection:
        connection.execute("DELETE FROM requests")
    return jsonify(status="cleared")


PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="5"><title>BillNote API 调试台</title><style>body{font:15px system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 16px;background:#f5f7fa;color:#202833}h1{margin-bottom:4px}.muted{color:#657080}.card{background:white;border:1px solid #dfe4ea;border-radius:10px;padding:16px;margin:14px 0;overflow:auto}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;padding:12px;border-radius:6px}code{background:#eaf0f6;padding:2px 5px;border-radius:4px}</style></head><body><h1>BillNote API 调试台</h1><div class="muted">最近 {{ count }} 条请求 · 每 5 秒自动刷新</div><p>接口：<code>POST /api/transactions</code>　健康检查：<code>GET /health</code></p>{% for item in items %}<section class="card"><strong>#{{ item.id }} · {{ item.method }} {{ item.path }}</strong><div class="muted">接收时间（UTC）：{{ item.received_at }}</div><h3>请求体</h3><pre>{{ item.body }}</pre><details><summary>请求头</summary><pre>{{ item.headers }}</pre></details></section>{% else %}<section class="card">还没有收到请求。向接口发送一条 JSON 测试数据即可。</section>{% endfor %}</body></html>"""


initialize_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
