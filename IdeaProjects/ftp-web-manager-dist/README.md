# FTP Web Manager

轻量 FTP/Web 文件管理器，基于 FastAPI 单文件应用。

## 部署

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install fastapi uvicorn starlette itsdangerous python-multipart
export FTP_ROOT=/var/ftp
export LISTEN_PORT=8080
export MAX_UPLOAD_SIZE=500
export SESSION_SECRET=change-me-before-production
python3 main.py
```

## systemd

可参考 `ftp-web.service`。
