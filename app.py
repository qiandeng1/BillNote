import json
import os
import re
import sqlite3
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request

BASE_DIR = Path(__file__).resolve().parent
# 可通过 BILLNOTE_DB 将数据库放到其他持久化位置。
DB_PATH = Path(os.environ.get("BILLNOTE_DB", str(BASE_DIR / "data" / "debug.sqlite3")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024


def connect_db():
    connection = sqlite3.connect(str(DB_PATH), timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_db():
    # 原始请求保留用于调试，规范账单单独存表以支持分类与统计。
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
        connection.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id INTEGER NOT NULL UNIQUE REFERENCES requests(id),
                amount TEXT NOT NULL,
                currency TEXT NOT NULL,
                merchant TEXT,
                transaction_type TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                note TEXT,
                category TEXT NOT NULL DEFAULT '待分类',
                description TEXT,
                created_at TEXT NOT NULL
            )
        """)
        # 服务升级时，将旧版本仅保存原始 JSON 的有效记录补入账单表。
        legacy_rows = connection.execute(
            "SELECT r.id, r.body FROM requests r LEFT JOIN transactions t ON t.request_id=r.id WHERE t.id IS NULL"
        ).fetchall()
        for legacy in legacy_rows:
            try:
                normalized = normalize_payload(json.loads(legacy["body"]))
            except (ValueError, TypeError, OverflowError, json.JSONDecodeError):
                continue
            connection.execute(
                "INSERT OR IGNORE INTO transactions (request_id, amount, currency, merchant, transaction_type, occurred_at, note, category, description, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (legacy["id"], normalized["amount"], normalized["currency"], normalized["merchant"],
                 normalized["type"], normalized["occurred_at"], normalized["note"], normalized["category"],
                 normalized["description"], datetime.now(timezone.utc).isoformat()),
            )


def parse_amount(value):
    # Decimal 避免金额经过二进制浮点运算产生精度误差。
    try:
        amount = Decimal(str(value).replace(',', '').strip())
    except (InvalidOperation, ValueError):
        raise ValueError("amount 无法解析")
    if not amount.is_finite() or amount <= 0:
        raise ValueError("amount 必须是大于 0 的数字")
    return format(amount.quantize(Decimal("0.01")), "f")


def normalize_payload(payload):
    # 把快捷指令的标准字段和通知字段统一成同一组账单字段。
    amount = parse_amount(payload.get("amount"))
    raw_currency = str(payload.get("currency") or "CNY").strip()
    currency = "CNY" if raw_currency in ("人民币", "RMB", "¥", "￥") else raw_currency.upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("currency 必须为三位币种代码")

    raw_type = str(payload.get("type") or payload.get("transaction_type") or "expense").strip().lower()
    if raw_type in ("支出", "消费", "expense", "支出"): raw_type = "expense"
    elif raw_type in ("收入", "income"): raw_type = "income"
    else: raise ValueError("type 只能是 expense/income 或 支出/收入")

    raw_time = payload.get("occurred_at") or payload.get("time")
    if not raw_time: raise ValueError("缺少 occurred_at/time")
    if isinstance(raw_time, (int, float)):
        occurred = datetime.fromtimestamp(raw_time, tz=timezone.utc)
    else:
        time_text = str(raw_time).strip()
        time_text = re.sub(r"^(\d{4})年(\d{1,2})月(\d{1,2})日\s*", r"\1-\2-\3 ", time_text)
        time_text = time_text.replace("年", "-").replace("月", "-").replace("日", "")
        try: occurred = datetime.fromisoformat(time_text)
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
                try: occurred = datetime.strptime(time_text, fmt); break
                except ValueError: occurred = None
            if occurred is None: raise ValueError("time/occurred_at 时间格式无法解析")
        # 通知文本时间通常没有时区，按中国标准时间解释，再统一保存为 UTC。
        if occurred.tzinfo is None: occurred = occurred.replace(tzinfo=timezone(timedelta(hours=8)))

    merchant = payload.get("merchant")
    note = payload.get("note")
    if not note:
        note = payload.get("description")
    if not merchant and note:
        match = re.search(r"您在(.+?)有一笔", str(note))
        if match: merchant = match.group(1)
    return {
        "amount": amount, "currency": currency, "merchant": merchant,
        "type": raw_type, "occurred_at": occurred.astimezone(timezone.utc).isoformat(),
        "note": note, "category": str(payload.get("category") or "待分类"),
        "description": str(note or merchant or ""),
    }


@app.get("/health")
def health():
    return jsonify(status="ok", service="BillNote API debug")


@app.post("/api/transactions")
def receive_transaction():
    # 校验并规范化后，在同一数据库事务中保存原始请求和结构化账单。
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="请求体必须是 JSON 对象"), 400
    try:
        normalized = normalize_payload(payload)
    except (ValueError, TypeError, OverflowError) as exc:
        return jsonify(error=str(exc)), 400
    with connect_db() as connection:
        cursor = connection.execute(
            "INSERT INTO requests (received_at, method, path, headers, body) VALUES (?, ?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), request.method, request.path,
             json.dumps(dict(request.headers), ensure_ascii=False), json.dumps(payload, ensure_ascii=False)),
        )
        request_id = cursor.lastrowid
        connection.execute(
            "INSERT INTO transactions (request_id, amount, currency, merchant, transaction_type, occurred_at, note, category, description, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (request_id, normalized["amount"], normalized["currency"], normalized["merchant"],
             normalized["type"], normalized["occurred_at"], normalized["note"], normalized["category"],
             normalized["description"], datetime.now(timezone.utc).isoformat()),
        )
    return jsonify(status="received", id=request_id, data=normalized), 201


@app.get("/")
def index():
    # 调试页同时展示规范字段和原始请求，便于核对解析结果。
    with connect_db() as connection:
        rows = connection.execute("SELECT r.*, t.amount, t.currency, t.merchant, t.transaction_type, t.occurred_at, t.note, t.category, t.description FROM requests r LEFT JOIN transactions t ON t.request_id=r.id ORDER BY r.id DESC LIMIT 100").fetchall()
    return render_template_string(PAGE, items=[dict(row) for row in rows], count=len(rows))


@app.post("/debug/clear")
def clear_debug_data():
    # requests 与 transactions 通过外键关联，删除原始记录时一并清理规范账单。
    with connect_db() as connection:
        connection.execute("DELETE FROM requests")
    return jsonify(status="cleared")


PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="5"><title>BillNote API 调试台</title><style>body{font:15px system-ui,sans-serif;max-width:1100px;margin:32px auto;padding:0 16px;background:#f5f7fa;color:#202833}h1{margin-bottom:4px}.muted{color:#657080}.card{background:white;border:1px solid #dfe4ea;border-radius:10px;padding:16px;margin:14px 0;overflow:auto}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;padding:12px;border-radius:6px}code{background:#eaf0f6;padding:2px 5px;border-radius:4px}table{width:100%;border-collapse:collapse;background:white}th,td{text-align:left;padding:9px;border-bottom:1px solid #dfe4ea}</style></head><body><h1>BillNote API 调试台</h1><div class="muted">最近 {{ count }} 条请求 · 每 5 秒自动刷新</div><p>接口：<code>POST /api/transactions</code>　健康检查：<code>GET /health</code></p><table><thead><tr><th>ID</th><th>金额</th><th>币种</th><th>商户</th><th>收/支</th><th>分类</th><th>交易说明</th><th>发生时间</th></tr></thead><tbody>{% for item in items %}<tr><td>{{ item.id }}</td><td>{{ item.amount or '未解析' }}</td><td>{{ item.currency or '' }}</td><td>{{ item.merchant or '' }}</td><td>{{ '支出' if item.transaction_type == 'expense' else ('收入' if item.transaction_type == 'income' else '') }}</td><td>{{ item.category or '' }}</td><td>{{ item.description or '' }}</td><td>{{ item.occurred_at or item.received_at }}</td></tr>{% else %}<tr><td colspan="8">还没有收到请求。</td></tr>{% endfor %}</tbody></table>{% for item in items %}<section class="card"><strong>原始请求 #{{ item.id }} · {{ item.method }} {{ item.path }}</strong><div class="muted">接收时间（UTC）：{{ item.received_at }}</div><h3>原始请求体</h3><pre>{{ item.body }}</pre><h3>请求头</h3><pre>{{ item.headers }}</pre></section>{% endfor %}</body></html>"""


initialize_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
