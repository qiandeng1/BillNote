# BillNote 局域网 API 调试服务

Python 3.9 + Flask + SQLite。接收 JSON 请求并在网页调试台展示，适合局域网测速与联调。

## 启动

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

打开 `http://127.0.0.1:5000/`。其他设备使用运行服务电脑的局域网 IP，例如 `http://192.168.1.20:5000/`。首次访问需允许 Windows 防火墙的专用网络入站连接。

## 接口测试

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5000/api/transactions -ContentType 'application/json' -Body '{"amount":12.5,"currency":"CNY","merchant":"测试商户"}'
```

`POST /api/transactions` 接受 JSON 并同时保存原始请求与规范账单；`GET /health` 检查服务状态。规范账单字段对应 Excel 明细：分类（默认待分类）、交易说明、收/支、金额、时间。网页每 5 秒刷新并展示最近 100 条，表格列标题固定可见，下面完整展开请求头和原始请求体。数据位于 `data/debug.sqlite3`。调用 `POST /debug/clear` 清空调试请求。

此版本仅用于可信局域网联调，不含登录或 API 鉴权，不要暴露到公网，也不要发送真实凭据。
