import json
import os
import shutil
import urllib.parse
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

app = FastAPI(title="FTP Web Manager")
SESSION_SECRET = os.environ.get("SESSION_SECRET", "change-me-before-production")
app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET)

FTP_ROOT = os.environ.get("FTP_ROOT", "/var/ftp")
ALLOWED_EXTENSIONS = (
    set(os.environ.get("ALLOWED_EXTENSIONS", "").split(","))
    if os.environ.get("ALLOWED_EXTENSIONS")
    else None
)
MAX_UPLOAD_SIZE = int(os.environ.get("MAX_UPLOAD_SIZE", 500))
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", 8080))

DATA_DIR = Path(__file__).parent / ".data"
STARS_FILE = DATA_DIR / "stars.json"
UPLOAD_LOG_FILE = DATA_DIR / "uploads.json"
ACCESS_LOG_FILE = DATA_DIR / "recent_access.json"
TRASH_INDEX_FILE = DATA_DIR / "trash_index.json"
TRASH_DIRNAME = ".trash"

NAV_ITEMS = [
    ("overview", "OV", "概览"),
    ("all", "AL", "全部文件"),
    ("recent", "RC", "最近访问"),
    ("starred", "ST", "星标目录"),
    ("uploads", "UP", "上传队列"),
    ("trash", "TR", "回收站"),
]
VALID_VIEWS = {item[0] for item in NAV_ITEMS}


def ftp_root() -> Path:
    return Path(FTP_ROOT).resolve()


def trash_root() -> Path:
    return ftp_root() / TRASH_DIRNAME


def ensure_app_state() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    trash_root().mkdir(parents=True, exist_ok=True)
    for file_path, default in [
        (STARS_FILE, []),
        (UPLOAD_LOG_FILE, []),
        (ACCESS_LOG_FILE, []),
        (TRASH_INDEX_FILE, {}),
    ]:
        if not file_path.exists():
            file_path.write_text(json.dumps(default, ensure_ascii=False, indent=2), encoding="utf-8")


ensure_app_state()


def read_json(file_path: Path, default):
    try:
        return json.loads(file_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(file_path: Path, data) -> None:
    file_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def safe_path(relative_path: str, root: Path | None = None) -> Path:
    """确保路径在指定根目录内"""
    base = (root or ftp_root()).resolve()
    clean_path = relative_path.lstrip("/")
    target = base if not clean_path else (base / clean_path).resolve()
    if not str(target).startswith(str(base)):
        raise ValueError("非法路径：不允许访问根目录之外")
    return target


def relative_path(full_path: Path, root: Path | None = None) -> str:
    """返回相对于指定根目录的路径"""
    base = (root or ftp_root()).resolve()
    try:
        rel = full_path.resolve().relative_to(base)
        return "/" + str(rel) if str(rel) != "." else "/"
    except ValueError:
        return "/"


def is_hidden_system_path(path: Path) -> bool:
    try:
        first_part = path.resolve().relative_to(ftp_root()).parts[0]
        return first_part == TRASH_DIRNAME
    except (ValueError, IndexError):
        return False


def format_size(size: int) -> str:
    value = float(size)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if value < 1024:
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} PB"


def format_time(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def format_time_short(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%m-%d %H:%M")


def get_breadcrumb(path: str, view: str = "overview") -> list[dict]:
    if view == "trash":
        crumbs = [{"name": "回收站", "path": "/"}]
    else:
        crumbs = [{"name": "根目录", "path": "/"}]
    parts = [part for part in path.split("/") if part]
    current = ""
    for part in parts:
        current += "/" + part
        crumbs.append({"name": part, "path": current})
    return crumbs


def get_file_icon(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    icon_map = {
        "pdf": "PF",
        "doc": "TX",
        "docx": "TX",
        "xls": "XL",
        "xlsx": "XL",
        "ppt": "PT",
        "pptx": "PT",
        "txt": "TX",
        "md": "MD",
        "csv": "CV",
        "jpg": "IM",
        "jpeg": "IM",
        "png": "IM",
        "gif": "IM",
        "svg": "SV",
        "webp": "IM",
        "bmp": "IM",
        "ico": "IC",
        "mp4": "VD",
        "avi": "VD",
        "mkv": "VD",
        "mov": "VD",
        "wmv": "VD",
        "mp3": "AU",
        "wav": "AU",
        "flac": "AU",
        "aac": "AU",
        "ogg": "AU",
        "zip": "ZP",
        "rar": "ZP",
        "7z": "ZP",
        "tar": "ZP",
        "gz": "ZP",
        "bz2": "ZP",
        "py": "PY",
        "js": "JS",
        "html": "HT",
        "css": "CS",
        "json": "JN",
        "xml": "XM",
        "yml": "YL",
        "yaml": "YL",
        "conf": "CF",
        "cfg": "CF",
        "sh": "SH",
        "bat": "BT",
        "sql": "DB",
        "db": "DB",
        "iso": "DS",
        "dmg": "DS",
        "exe": "EX",
        "msi": "EX",
        "log": "LG",
        "bak": "BK",
    }
    return icon_map.get(ext, "FI")


def get_stars() -> list[str]:
    stars = read_json(STARS_FILE, [])
    return [path for path in stars if isinstance(path, str)]


def set_stars(stars: list[str]) -> None:
    unique = []
    for path in stars:
        if path not in unique:
            unique.append(path)
    write_json(STARS_FILE, unique)


def is_starred(path: str) -> bool:
    return path in get_stars()


def toggle_star(path: str) -> bool:
    stars = get_stars()
    if path in stars:
        stars.remove(path)
        set_stars(stars)
        return False
    stars.append(path)
    set_stars(stars)
    return True


def append_log(file_path: Path, payload: dict, limit: int = 200) -> None:
    data = read_json(file_path, [])
    if not isinstance(data, list):
        data = []
    data.insert(0, payload)
    write_json(file_path, data[:limit])


def record_access(path: str) -> None:
    append_log(
        ACCESS_LOG_FILE,
        {
            "path": path,
            "time": datetime.now().timestamp(),
        },
    )


def record_upload(current_path: str, stored_path: str, file_name: str, size: int) -> None:
    append_log(
        UPLOAD_LOG_FILE,
        {
            "path": current_path,
            "stored_path": stored_path,
            "name": file_name,
            "size": size,
            "time": datetime.now().timestamp(),
        },
    )


def get_trash_manifest() -> dict:
    data = read_json(TRASH_INDEX_FILE, {})
    return data if isinstance(data, dict) else {}


def set_trash_manifest(data: dict) -> None:
    write_json(TRASH_INDEX_FILE, data)


def unique_destination(base_path: Path) -> Path:
    if not base_path.exists():
        return base_path
    counter = 1
    candidate = base_path
    while candidate.exists():
        candidate = base_path.with_name(f"{base_path.stem}_{counter}{base_path.suffix}")
        counter += 1
    return candidate


def summarize_directory(target: Path, root: Path | None = None, exclude_system: bool = True) -> dict:
    summary = {"dir_count": 0, "file_count": 0, "total_size": 0, "latest_items": []}
    latest_items = []
    try:
        entries = list(target.iterdir())
    except (PermissionError, FileNotFoundError):
        return summary

    for entry in entries:
        if exclude_system and root is None and is_hidden_system_path(entry):
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        if entry.is_dir():
            summary["dir_count"] += 1
        else:
            summary["file_count"] += 1
            summary["total_size"] += stat.st_size
        latest_items.append(
            {
                "name": entry.name,
                "time": stat.st_mtime,
                "time_label": format_time_short(stat.st_mtime),
                "icon": "DIR" if entry.is_dir() else get_file_icon(entry.name),
            }
        )

    latest_items.sort(key=lambda item: item["time"], reverse=True)
    summary["latest_items"] = latest_items[:5]
    return summary


def build_directory_tree(current_path: str, max_depth: int = 3, max_nodes: int = 40) -> list[dict]:
    active_target = safe_path(current_path)
    nodes: list[dict] = []
    visited = 0

    def walk(target: Path, depth: int):
        nonlocal visited
        if depth > max_depth or visited >= max_nodes:
            return
        try:
            directories = sorted(
                [entry for entry in target.iterdir() if entry.is_dir() and not is_hidden_system_path(entry)],
                key=lambda item: item.name.lower(),
            )
        except (PermissionError, FileNotFoundError):
            return

        for entry in directories:
            if visited >= max_nodes:
                return
            rel = relative_path(entry)
            is_active = entry == active_target
            is_ancestor = active_target != ftp_root() and str(active_target).startswith(str(entry))
            try:
                child_dirs = sum(1 for child in entry.iterdir() if child.is_dir() and not is_hidden_system_path(child))
            except PermissionError:
                child_dirs = 0
            nodes.append(
                {
                    "name": entry.name,
                    "path": rel,
                    "depth": depth,
                    "is_active": is_active,
                    "is_ancestor": is_ancestor,
                    "child_dirs": child_dirs,
                }
            )
            visited += 1
            if is_ancestor:
                walk(entry, depth + 1)

    walk(ftp_root(), 0)
    return nodes


def build_nav_html(current_view: str, current_path: str) -> str:
    hrefs = {
        "overview": f"/?view=overview&path={urllib.parse.quote(current_path)}",
        "all": "/?view=all&path=/",
        "recent": "/?view=recent",
        "starred": "/?view=starred",
        "uploads": "/?view=uploads",
        "trash": "/?view=trash&path=/",
    }
    blocks = []
    for key, icon, label in NAV_ITEMS:
        active = "active" if current_view == key else ""
        display_icon = "ON" if current_view == key else icon
        blocks.append(
            f'<a class="nav-item {active}" href="{hrefs[key]}"><span class="nav-dot">{display_icon}</span><span>{label}</span></a>'
        )
    return "".join(blocks)


def render_standard_items(entries: list[Path], root: Path, current_view: str) -> tuple[list[dict], int, int, int]:
    items = []
    total_size = 0
    file_count = 0
    dir_count = 0
    manifest = get_trash_manifest() if current_view == "trash" else {}

    for entry in entries:
        if current_view != "trash" and is_hidden_system_path(entry):
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        is_dir = entry.is_dir()
        size = 0 if is_dir else stat.st_size
        if is_dir:
            dir_count += 1
        else:
            file_count += 1
            total_size += size

        item_rel = relative_path(entry, root)
        item = {
            "name": entry.name,
            "path": item_rel,
            "is_dir": is_dir,
            "size": "-" if is_dir else format_size(size),
            "time": format_time(stat.st_mtime),
            "icon": "DIR" if is_dir else get_file_icon(entry.name),
            "type_label": "文件夹" if is_dir else (entry.suffix[1:].upper() if entry.suffix else "文件"),
            "origin": manifest.get(item_rel, {}).get("original_path", "") if current_view == "trash" else "",
        }
        items.append(item)
    return items, total_size, file_count, dir_count


def recent_access_items() -> list[dict]:
    data = read_json(ACCESS_LOG_FILE, [])
    unique = []
    seen = set()
    for entry in data:
        path = entry.get("path")
        timestamp = entry.get("time")
        if not isinstance(path, str) or path in seen:
            continue
        try:
            target = safe_path(path)
        except ValueError:
            continue
        if not target.exists() or is_hidden_system_path(target):
            continue
        seen.add(path)
        unique.append(
            {
                "name": target.name or "根目录",
                "path": path,
                "is_dir": True,
                "size": "-",
                "time": format_time(timestamp or datetime.now().timestamp()),
                "icon": "RC",
                "type_label": "最近访问目录",
                "link": f"/?view=overview&path={urllib.parse.quote(path)}",
                "actions": "",
            }
        )
        if len(unique) >= 30:
            break
    return unique


def starred_items() -> list[dict]:
    items = []
    for path in get_stars():
        try:
            target = safe_path(path)
        except ValueError:
            continue
        if not target.exists() or not target.is_dir() or is_hidden_system_path(target):
            continue
        items.append(
            {
                "name": target.name or "根目录",
                "path": path,
                "is_dir": True,
                "size": "-",
                "time": format_time(target.stat().st_mtime),
                "icon": "ST",
                "type_label": "星标目录",
                "link": f"/?view=overview&path={urllib.parse.quote(path)}",
                "actions": f'<button class="btn btn-outline btn-sm" onclick="toggleStar(\'{path}\')">取消星标</button>',
            }
        )
    return items


def upload_log_items() -> list[dict]:
    items = []
    for entry in read_json(UPLOAD_LOG_FILE, []):
        stored_path = entry.get("stored_path")
        path = entry.get("path", "/")
        name = entry.get("name", "未知文件")
        if not isinstance(stored_path, str):
            continue
        items.append(
            {
                "name": name,
                "path": stored_path,
                "is_dir": False,
                "size": format_size(int(entry.get("size", 0))),
                "time": format_time(float(entry.get("time", datetime.now().timestamp()))),
                "icon": "UP",
                "type_label": f"上传到 {path}",
                "link": f"/api/download?path={urllib.parse.quote(stored_path)}",
                "actions": f'<a class="btn btn-outline btn-sm" href="/?view=overview&path={urllib.parse.quote(path)}">打开目录</a>',
            }
        )
    return items[:50]


def list_rows_html(items: list[dict], current_view: str, parent_path: str | None = None) -> str:
    rows = []
    if current_view in {"overview", "all", "trash"} and parent_path is not None:
        rows.append(
            f'''<div class="file-item">
                    <div class="file-icon-wrap">UP</div>
                    <div class="file-name">
                        <a href="/?view={current_view}&path={urllib.parse.quote(parent_path)}" class="folder">返回上一级</a>
                        <div class="file-meta">目录导航</div>
                    </div>
                    <div class="file-size">-</div>
                    <div class="file-time">-</div>
                    <div class="file-actions"></div>
                </div>'''
        )

    if not items:
        return rows[0] if rows else ''

    for item in items:
        link = item.get("link")
        if not link:
            if current_view == "trash":
                link = f"/?view=trash&path={urllib.parse.quote(item['path'])}" if item["is_dir"] else "#"
            else:
                link = f"/?view=overview&path={urllib.parse.quote(item['path'])}" if item["is_dir"] else f"/api/download?path={urllib.parse.quote(item['path'])}"
        name_class = "folder" if item["is_dir"] else ""

        if current_view == "trash":
            if item["is_dir"]:
                actions = (
                    f'<button class="btn btn-outline btn-sm" onclick="restoreItem(\'{item["path"]}\')">恢复</button>'
                    f'<button class="btn btn-outline btn-sm" onclick="confirmDelete(\'{item["path"]}\', true, \'{item["name"]}\', true)">彻底删除</button>'
                )
            else:
                actions = (
                    f'<button class="btn btn-outline btn-sm" onclick="restoreItem(\'{item["path"]}\')">恢复</button>'
                    f'<button class="btn btn-outline btn-sm" onclick="confirmDelete(\'{item["path"]}\', false, \'{item["name"]}\', true)">彻底删除</button>'
                )
        elif item.get("actions"):
            actions = item["actions"]
        elif item["is_dir"]:
            actions = (
                f'<a class="btn btn-outline btn-sm" href="/?view=overview&path={urllib.parse.quote(item["path"])}">打开</a>'
                f'<button class="btn btn-outline btn-sm" onclick="confirmDelete(\'{item["path"]}\', true, \'{item["name"]}\', false)">删除</button>'
            )
        else:
            actions = (
                f'<a class="btn btn-outline btn-sm" href="/api/download?path={urllib.parse.quote(item["path"])}">下载</a>'
                f'<button class="btn btn-outline btn-sm" onclick="confirmDelete(\'{item["path"]}\', false, \'{item["name"]}\', false)">删除</button>'
            )

        extra_meta = item.get("origin") or item["type_label"]
        rows.append(
            f'''<div class="file-item">
                    <div class="file-icon-wrap">{item["icon"]}</div>
                    <div class="file-name">
                        <a href="{link}" class="{name_class}">{item["name"]}</a>
                        <div class="file-meta">{extra_meta}</div>
                    </div>
                    <div class="file-size">{item["size"]}</div>
                    <div class="file-time">{item["time"]}</div>
                    <div class="file-actions">{actions}</div>
                </div>'''
        )
    return "".join(rows)


def render_page(title: str, content: str, request: Request | None = None, flash_msg: str | None = None, flash_type: str | None = None) -> str:
    if request and not flash_msg:
        flash_msg = request.query_params.get("msg")
        flash_type = request.query_params.get("msg_type", "success")

    flash_html = ""
    if flash_msg:
        flash_class = {
            "success": "flash-success",
            "error": "flash-error",
        }.get(flash_type or "", "flash-info")
        icon = "OK" if flash_type == "success" else "ER" if flash_type == "error" else "IN"
        flash_html = f'''
        <div class="flash-msg {flash_class}">
            <span class="btn-icon">{icon}</span>
            <span>{flash_msg}</span>
            <button class="flash-close" onclick="this.parentElement.remove()">×</button>
        </div>'''

    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title} - FTP 文件管理器</title>
    <style>
        :root {{
            color-scheme: light;
            --bg: #f8fbff;
            --bg-soft: rgba(255, 255, 255, 0.84);
            --surface: rgba(255, 255, 255, 0.56);
            --surface-strong: rgba(255, 255, 255, 0.78);
            --surface-soft: rgba(255, 255, 255, 0.38);
            --line: rgba(134, 168, 217, 0.24);
            --line-strong: rgba(72, 184, 255, 0.40);
            --text: #3e536d;
            --text-strong: #081120;
            --muted: #5f728b;
            --muted-2: #8ca0ba;
            --primary: #44c7ff;
            --primary-strong: #0ea5e9;
            --accent: #8b5cf6;
            --success: #22c55e;
            --danger: #ef4444;
            --warning: #f59e0b;
            --holo-cyan: rgba(89, 213, 255, 0.34);
            --holo-violet: rgba(167, 139, 250, 0.24);
            --holo-pink: rgba(244, 114, 182, 0.18);
            --shadow-lg: 0 36px 90px rgba(154, 174, 209, 0.24);
            --shadow-md: 0 24px 60px rgba(154, 174, 209, 0.18);
            --shadow-sm: 0 14px 38px rgba(154, 174, 209, 0.14);
            --radius-xl: 28px;
            --radius-lg: 22px;
            --radius-md: 18px;
            --radius-sm: 14px;
        }}        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        html {{ scroll-behavior: smooth; }}
        body {{
            min-height: 100vh;
            background:
                radial-gradient(circle at 12% 14%, var(--holo-cyan), transparent 24%),
                radial-gradient(circle at 85% 10%, var(--holo-violet), transparent 28%),
                radial-gradient(circle at 76% 72%, var(--holo-pink), transparent 24%),
                radial-gradient(circle at 50% 120%, rgba(255, 255, 255, 0.90), transparent 42%),
                linear-gradient(145deg, #fbfdff 0%, #f2f7ff 32%, #edf4ff 68%, #f9fcff 100%);
            color: var(--text);
            font-family: Inter, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            overflow-x: hidden;
        }}
        body::before,
        body::after {{
            content: "";
            position: fixed;
            pointer-events: none;
            z-index: 0;
            filter: blur(60px);
            opacity: 0.45;
        }}
        body::before {{
            width: 340px;
            height: 340px;
            top: 5%;
            right: -50px;
            background: linear-gradient(135deg, rgba(68, 199, 255, 0.34), rgba(255, 255, 255, 0.06));
        }}
        body::after {{
            width: 390px;
            height: 390px;
            bottom: -90px;
            left: -120px;
            background: linear-gradient(135deg, rgba(167, 139, 250, 0.26), rgba(244, 114, 182, 0.14));
        }}
        a {{ color: inherit; text-decoration: none; }}
        button, input {{ font: inherit; }}
        button {{ cursor: pointer; }}
        .page-shell {{ position: relative; z-index: 1; width: 100%; min-height: 100vh; padding: 20px; }}
        .page-shell::before {{ content: ""; position: absolute; inset: 0; pointer-events: none; background: linear-gradient(transparent 0%, rgba(68, 199, 255, 0.028) 48%, transparent 100%); background-size: 100% 6px; mix-blend-mode: screen; opacity: 0.52; }}
        .app-frame {{
            width: 100%;
            min-height: calc(100vh - 40px);
            background:
                linear-gradient(135deg, rgba(255, 255, 255, 0.70), rgba(255, 255, 255, 0.42)),
                linear-gradient(120deg, rgba(68, 199, 255, 0.10), transparent 26%, rgba(167, 139, 250, 0.10) 58%, rgba(244, 114, 182, 0.08) 100%);
            border: 1px solid rgba(255, 255, 255, 0.58);
            border-radius: 32px;
            box-shadow: var(--shadow-lg);
            backdrop-filter: blur(30px) saturate(190%);
            -webkit-backdrop-filter: blur(30px) saturate(190%);
            padding: 18px;
            overflow: hidden;
            position: relative;
        }}
        .app-frame::before {{
            content: "";
            position: absolute;
            inset: 0;
            pointer-events: none;
            background: linear-gradient(115deg, rgba(255,255,255,0.34), transparent 28%, rgba(68, 199, 255, 0.08) 48%, rgba(167, 139, 250, 0.08) 70%, rgba(255,255,255,0.20) 100%);
            opacity: 0.9;
        }}
        .workspace {{ display: grid; grid-template-columns: 280px minmax(0, 1fr) 340px; gap: 18px; min-height: calc(100vh - 80px); }}
        .panel {{ border-radius: var(--radius-xl); overflow: hidden; }}
        .sidebar, .topbar, .dashboard, .rightbar, .tree-card, .storage-card, .info-card, .quick-panel, .table-card, .upload-card, .modal {{
            background:
                linear-gradient(180deg, rgba(255, 255, 255, 0.64) 0%, rgba(255, 255, 255, 0.42) 100%),
                linear-gradient(135deg, rgba(68, 199, 255, 0.06), transparent 40%, rgba(167, 139, 250, 0.06) 72%, rgba(244, 114, 182, 0.04) 100%);
            border: 1px solid rgba(255, 255, 255, 0.58);
            box-shadow: var(--shadow-sm);
            backdrop-filter: blur(24px) saturate(190%);
            -webkit-backdrop-filter: blur(24px) saturate(190%);
        }}
        .sidebar {{ padding: 24px 20px; display: flex; flex-direction: column; gap: 18px; position: relative; }}
        .sidebar::after {{ content: ""; position: absolute; inset: auto -40px 18% auto; width: 120px; height: 120px; border-radius: 999px; background: radial-gradient(circle, rgba(56, 189, 248, 0.22), transparent 72%); pointer-events: none; }}
        .brand {{ display: flex; gap: 14px; align-items: flex-start; }}
        .brand-mark {{
            width: 48px;
            height: 48px;
            border-radius: 16px;
            background: linear-gradient(135deg, rgba(56, 189, 248, 0.95) 0%, rgba(139, 92, 246, 0.9) 100%);
            display: grid;
            place-items: center;
            box-shadow: 0 18px 38px rgba(14, 165, 233, 0.28);
            color: #020617;
            font-weight: 900;
            letter-spacing: 0.08em;
        }}
        .brand-copy h1 {{ font-size: 22px; font-weight: 800; line-height: 1.15; color: var(--text-strong); }}
        .brand-copy p {{ color: var(--muted); margin-top: 6px; font-size: 13px; }}
        .workspace-pill, .tree-card, .storage-card, .info-card, .quick-panel {{ border-radius: 22px; }}
        .workspace-pill {{ background: linear-gradient(180deg, rgba(255, 255, 255, 0.78), rgba(255, 255, 255, 0.50)); padding: 18px; border: 1px solid rgba(68, 199, 255, 0.22); box-shadow: inset 0 1px 0 rgba(255,255,255,0.72); }}
        .workspace-pill strong {{ display: block; margin-top: 10px; font-size: 16px; line-height: 1.45; color: var(--text-strong); word-break: break-all; }}
        .eyebrow {{ color: var(--primary); font-size: 11px; text-transform: uppercase; letter-spacing: 0.18em; font-weight: 700; }}
        .nav-list, .tree-list, .activity-list {{ list-style: none; }}
        .nav-item {{
            display: flex;
            align-items: center;
            gap: 12px;
            padding: 13px 14px;
            border-radius: 16px;
            color: var(--text);
            font-size: 14px;
            font-weight: 600;
            margin-bottom: 6px;
            border: 1px solid transparent;
            transition: transform 180ms ease, border-color 180ms ease, background 180ms ease, box-shadow 180ms ease;
        }}
        .nav-item:hover, .tree-link:hover, .btn:hover, .file-item:hover {{ transform: translateY(-1px); }}
        .nav-item:hover {{ background: rgba(56, 189, 248, 0.08); border-color: rgba(56, 189, 248, 0.18); }}
        .nav-item.active {{
            background: linear-gradient(90deg, rgba(255, 255, 255, 0.62), rgba(224, 242, 254, 0.72));
            color: var(--text-strong);
            border-color: rgba(56, 189, 248, 0.28);
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.6);
        }}
        .nav-dot {{
            width: 28px;
            height: 28px;
            border-radius: 10px;
            display: grid;
            place-items: center;
            background: rgba(148, 163, 184, 0.08);
            color: var(--primary);
            font-size: 12px;
            font-weight: 800;
            letter-spacing: 0.08em;
            flex-shrink: 0;
        }}
        .nav-item.active .nav-dot {{ background: linear-gradient(135deg, rgba(68, 199, 255, 0.88), rgba(139, 92, 246, 0.82)); color: #ffffff; box-shadow: 0 8px 24px rgba(68, 199, 255, 0.24); }}
        .tree-card, .storage-card {{ padding: 16px; }}
        .tree-list {{ margin-top: 12px; display: grid; gap: 8px; max-height: 320px; overflow: auto; padding-right: 4px; }}
        .tree-list::-webkit-scrollbar {{ width: 8px; }}
        .tree-list::-webkit-scrollbar-thumb {{ background: rgba(148, 163, 184, 0.18); border-radius: 999px; }}
        .tree-link {{
            display: flex;
            align-items: center;
            gap: 10px;
            padding: 10px 12px;
            border-radius: 14px;
            color: var(--text);
            font-size: 13px;
            font-weight: 600;
            border: 1px solid transparent;
            transition: transform 180ms ease, border-color 180ms ease, background 180ms ease;
        }}
        .tree-link:hover {{ background: rgba(56, 189, 248, 0.06); border-color: rgba(56, 189, 248, 0.12); }}
        .tree-link.active {{ background: linear-gradient(90deg, rgba(56, 189, 248, 0.14), rgba(139, 92, 246, 0.12)); border-color: rgba(56, 189, 248, 0.24); color: var(--text-strong); }}
        .tree-chevron {{ color: var(--primary); width: 12px; text-align: center; font-size: 12px; }}
        .tree-children {{ margin-left: auto; color: var(--muted); font-size: 11px; padding: 3px 8px; border-radius: 999px; background: rgba(148, 163, 184, 0.08); }}
        .storage-card strong {{ display: block; margin-top: 8px; font-size: 24px; color: var(--text-strong); }}
        .progress-track {{ height: 10px; border-radius: 999px; background: rgba(148, 163, 184, 0.10); overflow: hidden; margin: 16px 0 10px; }}
        .progress-value {{ height: 100%; width: 50%; border-radius: inherit; background: linear-gradient(90deg, var(--primary), var(--accent), var(--success)); box-shadow: 0 0 20px rgba(56, 189, 248, 0.32); }}
        .storage-card p {{ color: var(--muted); font-size: 12px; line-height: 1.6; }}
        .main-column {{ display: flex; flex-direction: column; gap: 16px; }}
        .topbar {{ padding: 16px; display: flex; align-items: center; justify-content: space-between; gap: 16px; position: sticky; top: 0; z-index: 20; overflow: visible; }}
        .topbar::after {{ content: ""; position: absolute; left: 24px; right: 24px; bottom: -1px; height: 1px; background: linear-gradient(90deg, transparent, rgba(56, 189, 248, 0.55), transparent); }}
        .search-box {{
            flex: 1;
            min-width: 220px;
            display: flex;
            align-items: center;
            gap: 12px;
            padding: 14px 16px;
            border: 1px solid rgba(255, 255, 255, 0.62);
            background: rgba(255, 255, 255, 0.48);
            border-radius: 18px;
            color: var(--muted);
            backdrop-filter: blur(18px) saturate(180%);
            -webkit-backdrop-filter: blur(18px) saturate(180%);
        }}
        .search-box input {{ border: none; background: transparent; width: 100%; color: var(--text-strong); outline: none; font-weight: 600; }}
        .search-icon {{
            width: 30px;
            height: 30px;
            border-radius: 10px;
            display: grid;
            place-items: center;
            background: rgba(56, 189, 248, 0.14);
            color: var(--primary);
            font-size: 12px;
            font-weight: 900;
            letter-spacing: 0.08em;
        }}
        .topbar-actions {{ display: flex; gap: 10px; flex-wrap: wrap; }}
        .btn {{
            border: 1px solid transparent;
            border-radius: 16px;
            padding: 12px 16px;
            font-size: 14px;
            font-weight: 700;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            gap: 8px;
            transition: transform 180ms ease, box-shadow 180ms ease, background 180ms ease, border-color 180ms ease;
            cursor: pointer;
            min-height: 44px;
            position: relative;
            overflow: hidden;
        }}
        .btn:focus-visible, .nav-item:focus-visible, .tree-link:focus-visible, .file-name a:focus-visible {{ outline: 2px solid var(--primary); outline-offset: 2px; }}
        .btn-primary {{ background: linear-gradient(135deg, var(--primary) 0%, var(--accent) 100%); color: #020617; box-shadow: 0 16px 32px rgba(56, 189, 248, 0.24); }}
        .btn-success {{ background: linear-gradient(135deg, #22c55e 0%, #14b8a6 100%); color: #02130a; box-shadow: 0 16px 32px rgba(34, 197, 94, 0.22); }}
        .btn-danger {{ background: linear-gradient(135deg, #fb7185 0%, #ef4444 100%); color: #fff; }}
        .btn-outline {{ background: rgba(255, 255, 255, 0.46); color: var(--text-strong); border-color: rgba(255, 255, 255, 0.58); backdrop-filter: blur(18px) saturate(180%); -webkit-backdrop-filter: blur(18px) saturate(180%); }}
        .btn-outline:hover {{ border-color: rgba(56, 189, 248, 0.28); background: rgba(255, 255, 255, 0.68); }}
        .btn::after {{ content: ""; position: absolute; inset: 0; border-radius: inherit; background: linear-gradient(120deg, transparent 20%, rgba(255,255,255,0.16) 50%, transparent 80%); opacity: 0; transform: translateX(-30%); transition: opacity 180ms ease, transform 220ms ease; pointer-events: none; }}
        .btn:hover::after {{ opacity: 1; transform: translateX(30%); }}
        .btn-sm {{ padding: 10px 12px; font-size: 12px; border-radius: 14px; min-height: 38px; }}
        .btn-icon {{
            width: 18px;
            height: 18px;
            border-radius: 6px;
            display: inline-grid;
            place-items: center;
            font-size: 10px;
            font-weight: 900;
            letter-spacing: 0.06em;
            background: rgba(255,255,255,0.12);
        }}
        .dashboard {{ padding: 24px; min-height: 0; }}
        .hero {{ display: flex; justify-content: space-between; gap: 18px; align-items: flex-start; flex-wrap: wrap; }}
        .hero-copy h2 {{ font-size: clamp(28px, 3vw, 42px); line-height: 1.08; color: var(--text-strong); letter-spacing: -0.03em; }}
        .hero-copy p {{ color: var(--muted); margin-top: 12px; font-size: 15px; max-width: 680px; line-height: 1.75; }}
        .path-chip {{
            align-self: flex-start;
            background: linear-gradient(90deg, rgba(56, 189, 248, 0.16), rgba(139, 92, 246, 0.18));
            color: var(--text-strong);
            border: 1px solid rgba(56, 189, 248, 0.16);
            border-radius: 999px;
            padding: 10px 16px;
            font-size: 12px;
            font-weight: 700;
        }}
        .stats-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; margin-top: 24px; }}
        .stat-card {{
            border: 1px solid rgba(255, 255, 255, 0.58);
            border-radius: 22px;
            padding: 20px;
            background: linear-gradient(180deg, rgba(255, 255, 255, 0.62) 0%, rgba(255, 255, 255, 0.42) 100%);
            position: relative;
            overflow: hidden;
            backdrop-filter: blur(18px) saturate(180%);
            -webkit-backdrop-filter: blur(18px) saturate(180%);
        }}
        .stat-card::before {{
            content: "";
            position: absolute;
            inset: auto -20% 50% auto;
            width: 140px;
            height: 140px;
            border-radius: 999px;
            background: radial-gradient(circle, rgba(56, 189, 248, 0.14), transparent 68%);
        }}
        .stat-top {{ display: flex; align-items: center; gap: 12px; }}
        .stat-icon {{
            width: 46px;
            height: 46px;
            border-radius: 16px;
            display: grid;
            place-items: center;
            font-size: 12px;
            font-weight: 900;
            letter-spacing: 0.08em;
            border: 1px solid rgba(255,255,255,0.08);
        }}
        .stat-label {{ color: var(--muted); font-size: 13px; font-weight: 600; }}
        .stat-value {{ margin-top: 12px; font-size: 30px; font-weight: 800; color: var(--text-strong); letter-spacing: -0.03em; }}
        .content-grid {{ display: grid; grid-template-columns: minmax(0, 1fr) 240px; gap: 16px; margin-top: 18px; }}
        .upload-card {{ border-radius: 24px; padding: 28px; position: relative; overflow: hidden; }}
        .upload-card::before {{
            content: "";
            position: absolute;
            inset: -20% 45% auto auto;
            width: 180px;
            height: 180px;
            border-radius: 999px;
            background: radial-gradient(circle, rgba(56, 189, 248, 0.18), transparent 65%);
            pointer-events: none;
        }}
        .upload-area {{
            position: relative;
            text-align: center;
            cursor: pointer;
            transition: transform 180ms ease, border-color 180ms ease, background 180ms ease;
            border: 1px dashed rgba(56, 189, 248, 0.28);
            background: linear-gradient(180deg, rgba(255, 255, 255, 0.50) 0%, rgba(255, 255, 255, 0.34) 100%);
            padding: 28px 20px;
            border-radius: 22px;
            backdrop-filter: blur(20px) saturate(180%);
            -webkit-backdrop-filter: blur(20px) saturate(180%);
        }}
        .upload-area.dragover {{ transform: translateY(-2px); border-color: rgba(68, 199, 255, 0.56); background: linear-gradient(180deg, rgba(255, 255, 255, 0.72), rgba(224, 242, 254, 0.52)); }}
        .upload-icon {{
            width: 70px;
            height: 70px;
            margin: 0 auto 16px;
            border-radius: 24px;
            background: linear-gradient(135deg, rgba(56, 189, 248, 0.16), rgba(139, 92, 246, 0.2));
            display: grid;
            place-items: center;
            color: var(--text-strong);
            font-size: 16px;
            font-weight: 900;
            letter-spacing: 0.08em;
            border: 1px solid rgba(56, 189, 248, 0.22);
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.06);
        }}
        .upload-area strong {{ color: var(--text-strong); font-size: 18px; }}
        .upload-area p {{ margin-top: 8px; color: var(--muted); font-size: 14px; line-height: 1.6; }}
        .upload-actions {{ display: flex; gap: 10px; margin-top: 18px; flex-wrap: wrap; }}
        .upload-progress {{ display: none; margin-top: 18px; }}
        .progress-bar {{ height: 10px; background: rgba(148, 163, 184, 0.10); border-radius: 999px; overflow: hidden; }}
        .progress-fill {{ height: 100%; background: linear-gradient(90deg, var(--primary), var(--accent)); width: 0%; transition: width 0.2s ease; box-shadow: 0 0 18px rgba(56, 189, 248, 0.3); }}
        .quick-panel {{ padding: 20px; color: var(--text); position: relative; overflow: hidden; }}
        .quick-panel::before {{ content: ""; position: absolute; inset: auto -20% -35% auto; width: 180px; height: 180px; border-radius: 999px; background: radial-gradient(circle, rgba(139, 92, 246, 0.22), transparent 68%); pointer-events: none; }}
        .quick-panel h3 {{ font-size: 15px; margin-bottom: 16px; color: var(--text-strong); }}
        .quick-panel ul {{ list-style: none; display: grid; gap: 12px; color: var(--text); font-size: 14px; line-height: 1.55; position: relative; z-index: 1; }}
        .quick-panel li {{ padding: 10px 12px; border-radius: 14px; background: rgba(148, 163, 184, 0.06); border: 1px solid rgba(148, 163, 184, 0.08); }}
        .hero-band {{ display: grid; grid-template-columns: 1.35fr .95fr; gap: 16px; margin-top: 22px; }}
        .hero-panel, .signal-card {{ border-radius: 22px; padding: 18px; border: 1px solid rgba(255, 255, 255, 0.58); background: linear-gradient(180deg, rgba(255, 255, 255, 0.60), rgba(255, 255, 255, 0.40)); position: relative; overflow: hidden; box-shadow: inset 0 1px 0 rgba(255,255,255,0.68); }}
        .hero-panel::before, .signal-card::before {{ content: ""; position: absolute; inset: 0; background: linear-gradient(120deg, rgba(68, 199, 255, 0.12), transparent 30%, rgba(167, 139, 250, 0.10) 64%, rgba(244, 114, 182, 0.08) 100%); pointer-events: none; }}
        .hero-panel > *, .signal-card > * {{ position: relative; z-index: 1; }}
        .hero-panel-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; margin-top: 16px; }}
        .hero-metric {{ padding: 14px; border-radius: 18px; background: rgba(255, 255, 255, 0.36); border: 1px solid rgba(255, 255, 255, 0.44); box-shadow: inset 0 1px 0 rgba(255,255,255,0.62); }}
        .hero-metric strong {{ display: block; font-size: 22px; color: var(--text-strong); letter-spacing: -0.03em; }}
        .hero-metric span {{ display: block; margin-top: 6px; color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: 0.10em; }}
        .signal-stack {{ display: grid; gap: 12px; }}
        .signal-row {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; }}
        .signal-label {{ color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: 0.12em; }}
        .signal-value {{ color: var(--text-strong); font-size: 14px; font-weight: 700; }}
        .signal-track {{ height: 8px; border-radius: 999px; background: rgba(148, 163, 184, 0.08); overflow: hidden; }}
        .signal-fill {{ height: 100%; border-radius: inherit; background: linear-gradient(90deg, var(--primary), var(--accent)); box-shadow: 0 0 16px rgba(56, 189, 248, 0.28); }}
        .table-toolbar {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; }}
        .table-pill {{ display: inline-flex; align-items: center; gap: 8px; padding: 10px 12px; border-radius: 999px; background: rgba(148, 163, 184, 0.06); border: 1px solid rgba(148, 163, 184, 0.10); color: var(--text); font-size: 12px; font-weight: 700; }}
        .table-pill strong {{ color: var(--text-strong); }}
        .breadcrumb {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 22px; color: var(--muted); font-size: 13px; }}
        .breadcrumb a {{ color: var(--primary); font-weight: 700; }}
        .table-card {{ margin-top: 18px; border-radius: 24px; overflow: hidden; position: relative; }}
        .table-card::before {{ content: ""; position: absolute; inset: 0; pointer-events: none; background: linear-gradient(180deg, rgba(56, 189, 248, 0.04), transparent 18%, transparent 82%, rgba(139, 92, 246, 0.04)); }}
        .table-head {{ display: flex; justify-content: space-between; gap: 12px; padding: 18px 20px; border-bottom: 1px solid var(--line); align-items: center; }}
        .table-head h3 {{ font-size: 18px; color: var(--text-strong); }}
        .table-head p {{ color: var(--muted); font-size: 13px; }}
        .file-list-header, .file-item {{ display: grid; grid-template-columns: 54px minmax(0, 1.4fr) 120px 170px 200px; gap: 12px; align-items: center; padding: 16px 20px; }}
        .file-list-header {{ background: rgba(255, 255, 255, 0.42); color: var(--muted); font-size: 11px; font-weight: 800; letter-spacing: 0.14em; text-transform: uppercase; backdrop-filter: blur(16px) saturate(180%); -webkit-backdrop-filter: blur(16px) saturate(180%); }}
        .file-item {{ border-top: 1px solid rgba(148, 163, 184, 0.08); transition: transform 150ms ease, background 150ms ease, border-color 150ms ease; position: relative; }}
        .file-item::after {{ content: ""; position: absolute; left: 20px; right: 20px; bottom: 0; height: 1px; background: linear-gradient(90deg, transparent, rgba(56, 189, 248, 0.12), transparent); opacity: 0; transition: opacity 150ms ease; }}
        .file-item:hover {{ background: rgba(255, 255, 255, 0.52); border-color: rgba(56, 189, 248, 0.12); }}
        .file-item:hover::after {{ opacity: 1; }}
        .file-icon-wrap {{
            width: 42px;
            height: 42px;
            border-radius: 16px;
            display: grid;
            place-items: center;
            background: linear-gradient(180deg, rgba(56, 189, 248, 0.16), rgba(139, 92, 246, 0.10));
            border: 1px solid rgba(56, 189, 248, 0.14);
            color: var(--text-strong);
            font-size: 11px;
            font-weight: 900;
            letter-spacing: 0.08em;
        }}
        .file-name {{ display: flex; flex-direction: column; gap: 4px; min-width: 0; }}
        .file-name a {{ font-weight: 700; color: var(--text-strong); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
        .file-name a.folder {{ color: #0ea5e9; }}
        .file-meta {{ color: var(--muted); font-size: 12px; }}
        .file-size, .file-time {{ color: var(--text); font-size: 13px; font-weight: 600; }}
        .file-actions {{ display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }}
        .empty-state {{ padding: 72px 20px; text-align: center; color: var(--muted); }}
        .empty-state .icon {{
            width: 72px;
            height: 72px;
            border-radius: 24px;
            margin: 0 auto 14px;
            display: grid;
            place-items: center;
            background: linear-gradient(135deg, rgba(56, 189, 248, 0.16), rgba(139, 92, 246, 0.12));
            border: 1px solid rgba(56, 189, 248, 0.16);
            color: var(--text-strong);
            font-size: 16px;
            font-weight: 900;
            letter-spacing: 0.08em;
        }}
        .rightbar {{ padding: 24px; display: flex; flex-direction: column; gap: 18px; position: relative; }}
        .rightbar::before {{ content: ""; position: absolute; inset: 24px 24px auto 24px; height: 1px; background: linear-gradient(90deg, rgba(56, 189, 248, 0), rgba(56, 189, 248, 0.5), rgba(56, 189, 248, 0)); }}
        .rightbar h2 {{ font-size: 24px; color: var(--text-strong); }}
        .rightbar-subtitle {{ color: var(--muted); font-size: 13px; margin-top: -10px; }}
        .info-card {{ padding: 18px; }}
        .info-card h3 {{ font-size: 15px; margin-bottom: 14px; color: var(--text-strong); }}
        .preview-box {{
            min-height: 104px;
            border-radius: 18px;
            background: linear-gradient(135deg, rgba(56, 189, 248, 0.16) 0%, rgba(139, 92, 246, 0.18) 100%);
            border: 1px solid rgba(56, 189, 248, 0.18);
            display: grid;
            place-items: center;
            color: var(--text-strong);
            font-size: 20px;
            font-weight: 800;
            margin-bottom: 12px;
            text-align: center;
            padding: 14px;
            letter-spacing: -0.02em;
        }}
        .kv-row {{ display: flex; justify-content: space-between; gap: 12px; padding: 10px 0; border-top: 1px solid rgba(148, 163, 184, 0.08); font-size: 13px; }}
        .kv-row:first-of-type {{ border-top: none; padding-top: 0; }}
        .kv-key {{ color: var(--muted); font-weight: 600; }}
        .kv-value {{ color: var(--text-strong); font-weight: 700; text-align: right; word-break: break-all; }}
        .badge {{ display: inline-flex; align-items: center; gap: 8px; padding: 7px 12px; border-radius: 999px; background: rgba(34, 197, 94, 0.14); color: #15803d; font-size: 12px; font-weight: 800; border: 1px solid rgba(34, 197, 94, 0.22); box-shadow: inset 0 1px 0 rgba(255,255,255,0.5); }}
        .badge-dot {{ width: 8px; height: 8px; border-radius: 999px; background: currentColor; box-shadow: 0 0 10px currentColor; }}
        .activity-list {{ display: grid; gap: 12px; }}
        .activity-item {{ display: grid; grid-template-columns: 60px 1fr; gap: 10px; align-items: start; padding: 12px; border-radius: 16px; background: rgba(255, 255, 255, 0.42); border: 1px solid rgba(255, 255, 255, 0.54); backdrop-filter: blur(16px) saturate(180%); -webkit-backdrop-filter: blur(16px) saturate(180%); }}
        .activity-time {{ color: var(--primary); font-size: 12px; font-weight: 800; letter-spacing: 0.04em; }}
        .activity-text {{ color: var(--text); font-size: 13px; font-weight: 600; line-height: 1.55; }}
        .tips-card p {{ color: var(--text); font-size: 13px; margin-top: 12px; line-height: 1.7; }}
        .tips-card .btn {{ margin-top: 16px; width: 100%; }}
        .insight-grid {{ display: grid; gap: 12px; margin-top: 14px; }}
        .insight-card {{ padding: 14px; border-radius: 16px; background: rgba(148, 163, 184, 0.05); border: 1px solid rgba(148, 163, 184, 0.08); }}
        .insight-label {{ color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: 0.10em; }}
        .insight-value {{ margin-top: 6px; color: var(--text-strong); font-size: 18px; font-weight: 800; }}
        .status-matrix {{ display: grid; gap: 12px; margin-top: 14px; }}
        .status-module {{ padding: 14px; border-radius: 16px; background: linear-gradient(180deg, rgba(255, 255, 255, 0.56), rgba(255, 255, 255, 0.36)); border: 1px solid rgba(255, 255, 255, 0.58); backdrop-filter: blur(18px) saturate(180%); -webkit-backdrop-filter: blur(18px) saturate(180%); }}
        .status-module-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; }}
        .status-module strong {{ color: var(--text-strong); font-size: 14px; }}
        .status-module small {{ color: var(--muted); display: block; margin-top: 4px; }}
        .new-folder-form {{ display: none; gap: 10px; margin-top: 16px; flex-wrap: wrap; }}
        .new-folder-form input {{ flex: 1; min-width: 220px; border: 1px solid rgba(68, 199, 255, 0.18); border-radius: 16px; padding: 12px 14px; outline: none; background: rgba(255, 255, 255, 0.64); color: var(--text-strong); box-shadow: inset 0 1px 0 rgba(255,255,255,0.68); }}
        .new-folder-form input::placeholder {{ color: var(--muted-2); }}
        .flash-msg {{ display: flex; align-items: center; gap: 10px; margin-bottom: 18px; padding: 14px 16px; border-radius: 18px; border: 1px solid; font-size: 14px; font-weight: 700; backdrop-filter: blur(14px); }}
        .flash-success {{ background: rgba(34, 197, 94, 0.12); color: #86efac; border-color: rgba(34, 197, 94, 0.2); }}
        .flash-error {{ background: rgba(248, 113, 113, 0.12); color: #fecaca; border-color: rgba(248, 113, 113, 0.2); }}
        .flash-info {{ background: rgba(56, 189, 248, 0.12); color: #bae6fd; border-color: rgba(56, 189, 248, 0.2); }}
        .flash-close {{ margin-left: auto; border: none; background: transparent; cursor: pointer; color: inherit; font-size: 20px; }}
        .modal-overlay {{ display: none; position: fixed; inset: 0; z-index: 300; background: rgba(2, 6, 23, 0.72); align-items: center; justify-content: center; padding: 20px; backdrop-filter: blur(10px); }}
        .modal-overlay.active {{ display: flex; }}
        .modal {{ width: min(460px, 100%); border-radius: 28px; padding: 28px; }}
        .modal h3 {{ font-size: 20px; margin-bottom: 10px; color: var(--text-strong); }}
        .modal p {{ color: var(--muted); line-height: 1.7; margin-bottom: 20px; }}
        .modal-actions {{ display: flex; justify-content: flex-end; gap: 10px; }}
        @media (max-width: 1320px) {{ .workspace {{ grid-template-columns: 250px minmax(0, 1fr); }} .rightbar {{ grid-column: 1 / -1; }} .hero-band {{ grid-template-columns: 1fr; }} }}
        @media (max-width: 980px) {{ .workspace {{ grid-template-columns: 1fr; }} .content-grid, .stats-grid, .hero-panel-grid {{ grid-template-columns: 1fr; }} .hero-band {{ grid-template-columns: 1fr; }} .file-list-header, .file-item {{ grid-template-columns: 44px minmax(0,1fr) 100px 140px 150px; }} .app-frame {{ min-height: auto; }} }}
        @media (max-width: 720px) {{ .page-shell {{ padding: 0; }} .app-frame {{ padding: 12px; min-height: 100vh; border-radius: 0; }} .topbar, .table-head {{ flex-direction: column; align-items: stretch; }} .file-list-header {{ display: none; }} .file-item {{ grid-template-columns: 44px minmax(0,1fr); }} .file-size, .file-time, .file-actions {{ grid-column: 2; justify-content: flex-start; }} .file-size::before {{ content: '大小 / '; color: var(--muted); margin-right: 6px; }} .file-time::before {{ content: '修改 / '; color: var(--muted); margin-right: 6px; }} .upload-actions, .topbar-actions {{ width: 100%; }} .topbar-actions > * {{ flex: 1; }} }}
        @keyframes pulseGlow {{ 0%, 100% {{ opacity: 0.55; transform: scale(1); }} 50% {{ opacity: 0.95; transform: scale(1.04); }} }}
        @keyframes floatDrift {{ 0%, 100% {{ transform: translateY(0); }} 50% {{ transform: translateY(-4px); }} }}
        .brand-mark, .upload-icon, .badge-dot {{ animation: pulseGlow 4.2s ease-in-out infinite; }}
        .stat-card, .hero-panel, .signal-card, .status-module {{ animation: floatDrift 6s ease-in-out infinite; }}
        @media (prefers-reduced-motion: reduce) {{ *, *::before, *::after {{ animation: none !important; transition: none !important; scroll-behavior: auto !important; }} }}
    </style>
</head>
<body>
    <div class="page-shell">
        <div class="app-frame">
            {flash_html}
            {content}
        </div>
    </div>

    <div class="modal-overlay" id="deleteModal">
        <div class="modal">
            <h3>DEL 确认删除</h3>
            <p id="deleteMsg">确定要删除此文件或文件夹吗？此操作不可恢复。</p>
            <div class="modal-actions">
                <button class="btn btn-outline" onclick="closeDeleteModal()"><span class="btn-icon">NO</span><span>取消</span></button>
                <button class="btn btn-danger" id="confirmDeleteBtn"><span class="btn-icon">OK</span><span>确认删除</span></button>
            </div>
        </div>
    </div>

    <script>
        const uploadArea = document.getElementById('uploadArea');
        const fileInput = document.getElementById('fileInput');
        let selectedFiles = [];
        let deleteTarget = '';
        let deleteIsDir = false;
        let deleteFromTrash = false;

        function triggerUpload() {{
            if (fileInput) fileInput.click();
        }}

        if (fileInput) {{
            fileInput.addEventListener('change', function() {{
                selectedFiles = Array.from(this.files || []);
                updateFileList();
            }});
        }}

        if (uploadArea) {{
            uploadArea.addEventListener('dragover', function(event) {{
                event.preventDefault();
                this.classList.add('dragover');
            }});

            uploadArea.addEventListener('dragleave', function() {{
                this.classList.remove('dragover');
            }});

            uploadArea.addEventListener('drop', function(event) {{
                event.preventDefault();
                this.classList.remove('dragover');
                selectedFiles = Array.from(event.dataTransfer.files || []);
                updateFileList();
            }});
        }}

        function updateFileList() {{
            if (!uploadArea) return;
            if (selectedFiles.length === 0) {{
                uploadArea.innerHTML = '<div class="upload-icon">UP</div>' +
                    '<div><strong>拖拽文件到这里，或点击选择上传</strong></div>' +
                    '<p>支持多文件上传，单文件最大 {MAX_UPLOAD_SIZE}MB</p>';
                return;
            }}
            const preview = selectedFiles.slice(0, 4).map(function(file) {{
                return file.name + ' (' + formatSizeJS(file.size) + ')';
            }}).join(' · ');
            uploadArea.innerHTML = '<div class="upload-icon">OK</div>' +
                '<div><strong>已选择 ' + selectedFiles.length + ' 个文件</strong></div>' +
                '<p>' + preview + (selectedFiles.length > 4 ? ' ...' : '') + '</p>' +
                '<p>点击可重新选择文件</p>';
        }}

        function formatSizeJS(bytes) {{
            if (bytes === 0) return '0 B';
            const units = ['B', 'KB', 'MB', 'GB'];
            const base = 1024;
            const index = Math.floor(Math.log(bytes) / Math.log(base));
            return parseFloat((bytes / Math.pow(base, index)).toFixed(1)) + ' ' + units[index];
        }}

        async function doUpload() {{
            if (selectedFiles.length === 0) {{
                alert('请先选择文件');
                return;
            }}
            const progressDiv = document.querySelector('.upload-progress');
            const progressFill = document.querySelector('.progress-fill');
            progressDiv.style.display = 'block';
            for (let index = 0; index < selectedFiles.length; index += 1) {{
                const file = selectedFiles[index];
                const formData = new FormData();
                formData.append('file', file);
                try {{
                    const response = await fetch('/api/upload?path=' + encodeURIComponent(document.getElementById('currentPath').value), {{
                        method: 'POST',
                        body: formData,
                    }});
                    const result = await response.json();
                    if (!result.success) {{
                        alert('上传失败: ' + result.message);
                    }}
                }} catch (error) {{
                    alert('上传出错: ' + error.message);
                }}
                progressFill.style.width = (((index + 1) / selectedFiles.length) * 100) + '%';
            }}
            window.location.reload();
        }}

        function toggleNewFolder() {{
            const form = document.getElementById('newFolderForm');
            if (!form) return;
            const shouldShow = form.style.display !== 'flex';
            form.style.display = shouldShow ? 'flex' : 'none';
            if (shouldShow) {{
                document.getElementById('folderNameInput').focus();
            }}
        }}

        async function createFolder() {{
            const input = document.getElementById('folderNameInput');
            if (!input) return;
            const name = input.value.trim();
            if (!name) {{
                alert('请输入文件夹名称');
                return;
            }}
            try {{
                const response = await fetch('/api/mkdir?path=' + encodeURIComponent(document.getElementById('currentPath').value) + '&name=' + encodeURIComponent(name), {{
                    method: 'POST',
                }});
                const result = await response.json();
                if (result.success) {{
                    window.location.reload();
                }} else {{
                    alert('创建失败: ' + result.message);
                }}
            }} catch (error) {{
                alert('创建出错: ' + error.message);
            }}
        }}

        const folderInput = document.getElementById('folderNameInput');
        if (folderInput) {{
            folderInput.addEventListener('keypress', function(event) {{
                if (event.key === 'Enter') createFolder();
            }});
        }}

        function confirmDelete(path, isDir, name, fromTrash) {{
            deleteTarget = path;
            deleteIsDir = isDir;
            deleteFromTrash = !!fromTrash;
            document.getElementById('deleteMsg').textContent = fromTrash
                ? ('确定要彻底删除“' + name + '”吗？删除后将无法恢复。')
                : (isDir
                    ? ('确定要将文件夹“' + name + '”移入回收站吗？')
                    : ('确定要将文件“' + name + '”移入回收站吗？'));
            document.getElementById('deleteModal').classList.add('active');
        }}

        function closeDeleteModal() {{
            document.getElementById('deleteModal').classList.remove('active');
        }}

        const confirmDeleteButton = document.getElementById('confirmDeleteBtn');
        if (confirmDeleteButton) {{
            confirmDeleteButton.addEventListener('click', async function() {{
                try {{
                    const response = await fetch('/api/delete?path=' + encodeURIComponent(deleteTarget) + '&is_dir=' + deleteIsDir + '&from_trash=' + deleteFromTrash, {{
                        method: 'DELETE',
                    }});
                    const result = await response.json();
                    closeDeleteModal();
                    if (result.success) {{
                        window.location.reload();
                    }} else {{
                        alert('删除失败: ' + result.message);
                    }}
                }} catch (error) {{
                    closeDeleteModal();
                    alert('删除出错: ' + error.message);
                }}
            }});
        }}

        async function restoreItem(path) {{
            try {{
                const response = await fetch('/api/restore?path=' + encodeURIComponent(path), {{ method: 'POST' }});
                const result = await response.json();
                if (result.success) {{
                    window.location.reload();
                }} else {{
                    alert('恢复失败: ' + result.message);
                }}
            }} catch (error) {{
                alert('恢复出错: ' + error.message);
            }}
        }}

        async function toggleStar(path) {{
            try {{
                const response = await fetch('/api/star?path=' + encodeURIComponent(path), {{ method: 'POST' }});
                const result = await response.json();
                if (result.success) {{
                    window.location.reload();
                }} else {{
                    alert('操作失败: ' + result.message);
                }}
            }} catch (error) {{
                alert('操作出错: ' + error.message);
            }}
        }}
    </script>
</body>
</html>'''


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, path: str = "/", view: str = "overview"):
    view = view if view in VALID_VIEWS else "overview"
    path = path or "/"

    current_root = trash_root() if view == "trash" else ftp_root()
    current_path = "/" if view in {"recent", "starred", "uploads"} else path

    try:
        target = safe_path(current_path, current_root)
    except ValueError as exc:
        return RedirectResponse(f"/?msg={str(exc)}&msg_type=error", status_code=302)

    if view in {"overview", "all", "trash"}:
        if not target.exists() or not target.is_dir():
            return RedirectResponse("/?msg=目录不存在&msg_type=error", status_code=302)

    if view in {"overview", "all"}:
        record_access(current_path)

    nav_html = build_nav_html(view, current_path)
    tree_nodes = build_directory_tree(current_path if view in {"overview", "all"} else "/")
    tree_html = [
        '<a class="tree-link {}" href="/?view=all&path=/"><span class="tree-chevron">⌂</span><span>根目录</span></a>'.format(
            'active' if view in {'overview', 'all'} and current_path == '/' else ''
        )
    ]
    for node in tree_nodes:
        indent = 14 + node["depth"] * 18
        active = "active" if node["is_active"] and view in {"overview", "all"} else ""
        chevron = "▾" if node["is_ancestor"] or node["is_active"] else "•"
        child_hint = f'<span class="tree-children">{node["child_dirs"]}</span>' if node["child_dirs"] else ''
        tree_html.append(
            f'<a class="tree-link {active}" style="padding-left:{indent}px" href="/?view=overview&path={urllib.parse.quote(node["path"])}">'
            f'<span class="tree-chevron">{chevron}</span><span>{node["name"]}</span>{child_hint}</a>'
        )

    items: list[dict]
    total_size = 0
    file_count = 0
    dir_count = 0
    parent_path = None

    if view in {"overview", "all", "trash"}:
        entries = sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
        items, total_size, file_count, dir_count = render_standard_items(entries, current_root, view)
        parent_path = str(Path(current_path).parent) if current_path != "/" else None
    elif view == "recent":
        items = recent_access_items()
        dir_count = len(items)
        file_count = 0
    elif view == "starred":
        items = starred_items()
        dir_count = len(items)
        file_count = 0
    else:
        items = upload_log_items()
        file_count = len(items)

    current_name_map = {
        "overview": target.name or "根目录",
        "all": "全部文件",
        "recent": "最近访问",
        "starred": "星标目录",
        "uploads": "上传队列",
        "trash": target.name or "回收站",
    }
    current_name = current_name_map[view]
    current_display_path = relative_path(target, current_root) if view in {"overview", "all", "trash"} else "/"
    summary = summarize_directory(target, current_root, exclude_system=(view != "trash")) if view in {"overview", "all", "trash"} else {
        "dir_count": dir_count,
        "file_count": file_count,
        "total_size": total_size,
        "latest_items": [],
    }

    stats = [
        ("DIR", "文件夹", str(dir_count), "background:linear-gradient(135deg, rgba(56,189,248,0.22), rgba(14,165,233,0.14));color:#7dd3fc;"),
        ("FIL", "文件", str(file_count), "background:linear-gradient(135deg, rgba(34,197,94,0.22), rgba(20,184,166,0.14));color:#86efac;"),
        ("VOL", "总大小", format_size(total_size), "background:linear-gradient(135deg, rgba(245,158,11,0.22), rgba(249,115,22,0.14));color:#fcd34d;"),
    ]
    stats_html = "".join(
        f'''<div class="stat-card">
                <div class="stat-top">
                    <div class="stat-icon" style="{style}">{icon}</div>
                    <div class="stat-label">{label}</div>
                </div>
                <div class="stat-value">{value}</div>
            </div>'''
        for icon, label, value, style in stats
    )

    breadcrumb_html = []
    if view in {"overview", "all", "trash"}:
        for index, crumb in enumerate(get_breadcrumb(current_path, view)):
            if index > 0:
                breadcrumb_html.append("<span>›</span>")
            breadcrumb_html.append(
                f'<a href="/?view={view}&path={urllib.parse.quote(crumb["path"])}">{crumb["name"]}</a>'
            )
    else:
        breadcrumb_html.append(f"<a href=\"/?view={view}\">{current_name}</a>")

    if items:
        selected = items[0]
        selected_name = selected["name"]
        selected_type = selected.get("type_label", "文件")
        selected_size = selected.get("size", "-")
        selected_time = selected.get("time", "-")
    else:
        selected_name = current_name
        selected_type = "目录" if view in {"overview", "all", "trash"} else "视图"
        selected_size = format_size(total_size)
        selected_time = "-"

    latest_activity = "".join(
        f'''<div class="activity-item"><div class="activity-time">{item["time_label"]}</div><div class="activity-text"><span class="btn-icon">{item["icon"]}</span> {item["name"]}</div></div>'''
        for item in summary.get("latest_items", [])
    ) or '<div class="activity-text">当前视图暂无最近活动</div>'

    hero_title_map = {
        "overview": f"文件浏览 / {current_name}",
        "all": "全部文件",
        "recent": "最近访问",
        "starred": "星标目录",
        "uploads": "上传队列",
        "trash": f"回收站 / {current_name}",
    }
    hero_desc_map = {
        "overview": "把上传、整理、预览与批量操作集中在一个更清晰的三栏工作区内。",
        "all": "查看 FTP 根目录下的完整文件结构，快速进入任意业务目录。",
        "recent": "这里收纳最近打开过的目录，方便回到上一次的工作现场。",
        "starred": "把常用目录固定在这里，日常访问更快。",
        "uploads": "查看最近上传记录，并快速回到对应目录继续整理。",
        "trash": "删除的文件和目录先进入回收站，支持恢复或彻底清理。",
    }

    star_button = ""
    if view in {"overview", "all"}:
        star_label = "取消星标" if is_starred(current_path) else "加入星标"
        star_code = "ON" if is_starred(current_path) else "ST"
        star_button = f'<button class="btn btn-outline" onclick="toggleStar(\'{current_path}\')"><span class="btn-icon">{star_code}</span><span>{star_label}</span></button>'

    upload_panel = ""
    if view in {"overview", "all"}:
        upload_panel = f'''
        <div class="content-grid">
            <div class="upload-card">
                <div class="upload-area" id="uploadArea" onclick="triggerUpload()">
                    <div class="upload-icon">UP</div>
                    <div><strong>拖拽文件到这里，或点击选择上传</strong></div>
                    <p>支持多文件上传，单文件最大 {MAX_UPLOAD_SIZE}MB</p>
                </div>
                <input type="file" id="fileInput" multiple style="display:none">
                <input type="hidden" id="currentPath" value="{current_path}">
                <div class="upload-actions">
                    <button class="btn btn-success" onclick="doUpload()"><span class="btn-icon">GO</span><span>开始上传</span></button>
                    <button class="btn btn-outline" onclick="toggleNewFolder()"><span class="btn-icon">MK</span><span>新建文件夹</span></button>
                </div>
                <div class="new-folder-form" id="newFolderForm">
                    <input type="text" id="folderNameInput" placeholder="输入文件夹名称...">
                    <button class="btn btn-success btn-sm" onclick="createFolder()"><span class="btn-icon">OK</span><span>创建</span></button>
                    <button class="btn btn-outline btn-sm" onclick="toggleNewFolder()"><span class="btn-icon">NO</span><span>取消</span></button>
                </div>
                <div class="upload-progress">
                    <div class="progress-bar"><div class="progress-fill"></div></div>
                </div>
            </div>
            <aside class="quick-panel">
                <h3>快捷操作</h3>
                <ul>
                    <li>批量上传文件并保持进度可见</li>
                    <li>快速创建新的业务目录分区</li>
                    <li>单击下载目标文件到本地</li>
                    <li>将高频目录加入星标导航</li>
                </ul>
            </aside>
        </div>'''
    else:
        upload_panel = '''
        <div class="content-grid">
            <div class="upload-card">
                <div class="upload-area" id="uploadArea">
                    <div class="upload-icon">FX</div>
                    <div><strong>当前是功能视图</strong></div>
                    <p>最近访问、星标目录、上传队列、回收站都可以直接切换与管理。</p>
                </div>
            </div>
            <aside class="quick-panel">
                <h3>功能说明</h3>
                <ul>
                    <li>最近访问会记录最近浏览过的目录</li>
                    <li>星标目录支持收藏和快速回跳</li>
                    <li>上传队列保存上传历史轨迹</li>
                    <li>回收站支持恢复与彻底删除</li>
                </ul>
            </aside>
        </div>'''

    content = f'''
    <div class="workspace">
        <aside class="sidebar panel">
            <div class="brand">
                <div class="brand-mark">FX</div>
                <div class="brand-copy">
                    <h1>FTP 文件管理器</h1>
                    <p>Neo glass 文件工作台</p>
                </div>
            </div>
            <div class="workspace-pill">
                <div class="eyebrow">当前工作区</div>
                <strong>{FTP_ROOT}</strong>
            </div>
            <div>
                <div class="eyebrow" style="margin-bottom:10px;">导航矩阵</div>
                <div class="nav-list">{nav_html}</div>
            </div>
            <div class="tree-card">
                <div class="eyebrow">文件结构</div>
                <div class="tree-list">{"".join(tree_html)}</div>
            </div>
            <div class="storage-card">
                <div class="eyebrow">容量状态</div>
                <strong>128 GB / 256 GB</strong>
                <div class="progress-track"><div class="progress-value"></div></div>
                <p>容量监控保持在线，建议定期清理旧备份与历史日志。</p>
            </div>
        </aside>

        <main class="main-column">
            <div class="topbar panel">
                <label class="search-box">
                    <span class="search-icon">VI</span>
                    <input type="text" value="{current_name}" aria-label="当前视图" readonly>
                </label>
                <div class="topbar-actions">
                    <button class="btn btn-outline" onclick="window.location.reload()"><span class="btn-icon">RF</span><span>刷新</span></button>
                    {star_button}
                    <a class="btn btn-primary" href="/?view=all&path=/"><span class="btn-icon">AL</span><span>打开全部文件</span></a>
                </div>
            </div>

            <section class="dashboard panel">
                <div class="hero">
                    <div class="hero-copy">
                        <div class="eyebrow">Future File Control</div>
                        <h2>{hero_title_map[view]}</h2>
                        <p>{hero_desc_map[view]}</p>
                    </div>
                    <div class="path-chip">PATH / {current_display_path}</div>
                </div>
                <div class="stats-grid">{stats_html}</div>
                <div class="hero-band">
                    <section class="hero-panel">
                        <div class="eyebrow">Future Lab Pulse</div>
                        <div class="hero-panel-grid">
                            <div class="hero-metric"><strong>{len(items)}</strong><span>Visible Items</span></div>
                            <div class="hero-metric"><strong>{dir_count}</strong><span>Folders Online</span></div>
                            <div class="hero-metric"><strong>{file_count}</strong><span>Files Indexed</span></div>
                        </div>
                    </section>
                    <section class="signal-card">
                        <div class="eyebrow">Holographic Signals</div>
                        <div class="signal-stack">
                            <div>
                                <div class="signal-row"><span class="signal-label">Storage Load</span><span class="signal-value">50%</span></div>
                                <div class="signal-track"><div class="signal-fill" style="width:50%"></div></div>
                            </div>
                            <div>
                                <div class="signal-row"><span class="signal-label">View Density</span><span class="signal-value">{min(len(items) * 10, 100)}%</span></div>
                                <div class="signal-track"><div class="signal-fill" style="width:{min(len(items) * 10, 100)}%"></div></div>
                            </div>
                            <div>
                                <div class="signal-row"><span class="signal-label">Live Sync</span><span class="signal-value">Active</span></div>
                                <div class="signal-track"><div class="signal-fill" style="width:92%"></div></div>
                            </div>
                        </div>
                    </section>
                </div>
                {upload_panel}
                <div class="breadcrumb">{"".join(breadcrumb_html)}</div>
                <section class="table-card">
                    <div class="table-head">
                        <div>
                            <h3>当前内容</h3>
                            <p>{len(items)} 项 · 目录支持打开与星标，删除项会先进入回收站</p>
                            <div class="table-toolbar">
                                <div class="table-pill"><span class="btn-icon">VW</span><span>当前视图 <strong>{current_name}</strong></span></div>
                                <div class="table-pill"><span class="btn-icon">SZ</span><span>总容量 <strong>{format_size(total_size)}</strong></span></div>
                                <div class="table-pill"><span class="btn-icon">AC</span><span>最近状态 <strong>{selected_type}</strong></span></div>
                            </div>
                        </div>
                    </div>
                    <div class="file-list-header">
                        <span></span>
                        <span>名称</span>
                        <span>大小</span>
                        <span>修改时间</span>
                        <span style="text-align:right;">操作</span>
                    </div>
                    {list_rows_html(items, view, parent_path)}
                    {'' if items else '<div class="empty-state"><div class="icon">EM</div><div>当前视图暂无内容。</div></div>'}
                </section>
            </section>
        </main>

        <aside class="rightbar panel">
            <h2>目录信息</h2>
            <div class="rightbar-subtitle">当前选择与目录结构概览</div>
            <section class="info-card">
                <h3>预览</h3>
                <div class="preview-box">{current_name}</div>
                <div class="kv-row"><span class="kv-key">当前目录</span><span class="kv-value">{current_display_path}</span></div>
                <div class="kv-row"><span class="kv-key">子目录</span><span class="kv-value">{dir_count}</span></div>
                <div class="kv-row"><span class="kv-key">文件</span><span class="kv-value">{file_count}</span></div>
            </section>
            <section class="info-card">
                <h3>属性</h3>
                <div class="kv-row"><span class="kv-key">选中项</span><span class="kv-value">{selected_name}</span></div>
                <div class="kv-row"><span class="kv-key">类型</span><span class="kv-value">{selected_type}</span></div>
                <div class="kv-row"><span class="kv-key">大小</span><span class="kv-value">{selected_size}</span></div>
                <div class="kv-row"><span class="kv-key">最近修改</span><span class="kv-value">{selected_time}</span></div>
                <div style="margin-top:14px;"><span class="badge"><span class="badge-dot"></span>已同步</span></div>
                <div class="insight-grid">
                    <div class="insight-card"><div class="insight-label">Current Mode</div><div class="insight-value">{view.upper()}</div></div>
                    <div class="insight-card"><div class="insight-label">Visible Path</div><div class="insight-value">{current_display_path}</div></div>
                </div>
            </section>
            <section class="info-card">
                <h3>最近活动</h3>
                <div class="activity-list">{latest_activity}</div>
            </section>
            <section class="info-card tips-card">
                <h3>功能摘要</h3>
                <p>1. 最近访问会记录你浏览过的目录。</p>
                <p>2. 星标目录支持收藏与取消收藏。</p>
                <p>3. 上传队列会保留上传历史。</p>
                <p>4. 删除先进入回收站，可恢复或彻底删除。</p>
                <button class="btn btn-primary" onclick="window.scrollTo({{top: 0, behavior: 'smooth'}})">回到顶部</button>
            </section>
        </aside>
    </div>
    '''
    return render_page("文件浏览", content, request)


@app.post("/api/upload")
async def upload_file(file: UploadFile = File(...), path: str = "/"):
    try:
        target_dir = safe_path(path)
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)})

    if not target_dir.is_dir():
        return JSONResponse({"success": False, "message": "目标目录不存在"})

    max_bytes = MAX_UPLOAD_SIZE * 1024 * 1024
    contents = await file.read()
    if len(contents) > max_bytes:
        return JSONResponse({"success": False, "message": f"文件超过 {MAX_UPLOAD_SIZE}MB 限制"})

    if ALLOWED_EXTENSIONS:
        ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        if ext not in ALLOWED_EXTENSIONS:
            return JSONResponse({"success": False, "message": f"不允许上传 .{ext} 文件"})

    safe_name = os.path.basename(file.filename) or "unnamed_file"
    dest = unique_destination(target_dir / safe_name)

    try:
        dest.write_bytes(contents)
        record_upload(path, relative_path(dest), dest.name, len(contents))
        return JSONResponse({"success": True, "message": f"文件 {dest.name} 上传成功"})
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"上传失败: {str(exc)}"})


@app.get("/api/download")
async def download_file(path: str = "/"):
    try:
        target = safe_path(path)
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)})

    if not target.exists() or not target.is_file():
        return JSONResponse({"success": False, "message": "文件不存在"})

    return FileResponse(path=str(target), filename=target.name, media_type="application/octet-stream")


@app.delete("/api/delete")
async def delete_item(path: str = "/", is_dir: bool = False, from_trash: bool = False):
    current_root = trash_root() if from_trash else ftp_root()
    try:
        target = safe_path(path, current_root)
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)})

    if not target.exists():
        return JSONResponse({"success": False, "message": "文件/文件夹不存在"})

    try:
        if from_trash:
            manifest = get_trash_manifest()
            manifest.pop(relative_path(target, trash_root()), None)
            set_trash_manifest(manifest)
            if target.is_dir():
                shutil.rmtree(str(target))
            else:
                target.unlink()
            return JSONResponse({"success": True, "message": "已彻底删除"})

        source_rel = relative_path(target)
        trash_target = unique_destination(trash_root() / source_rel.lstrip("/"))
        trash_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), str(trash_target))
        manifest = get_trash_manifest()
        manifest[relative_path(trash_target, trash_root())] = {
            "original_path": source_rel,
            "deleted_at": datetime.now().timestamp(),
            "is_dir": is_dir,
        }
        set_trash_manifest(manifest)
        return JSONResponse({"success": True, "message": "已移入回收站"})
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"删除失败: {str(exc)}"})


@app.post("/api/restore")
async def restore_item(path: str = Query("/")):
    try:
        trash_target = safe_path(path, trash_root())
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)})

    if not trash_target.exists():
        return JSONResponse({"success": False, "message": "回收站中不存在该项目"})

    manifest = get_trash_manifest()
    item_key = relative_path(trash_target, trash_root())
    original_path = manifest.get(item_key, {}).get("original_path", path)

    try:
        restore_target = unique_destination(safe_path(original_path))
        restore_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(trash_target), str(restore_target))
        manifest.pop(item_key, None)
        set_trash_manifest(manifest)
        return JSONResponse({"success": True, "message": "恢复成功"})
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"恢复失败: {str(exc)}"})


@app.post("/api/star")
async def star_directory(path: str = Query("/")):
    try:
        target = safe_path(path)
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)})

    if not target.exists() or not target.is_dir():
        return JSONResponse({"success": False, "message": "只能收藏已存在的目录"})

    starred = toggle_star(path)
    return JSONResponse({"success": True, "starred": starred, "message": "已更新星标状态"})


@app.post("/api/mkdir")
async def make_directory(path: str = Query("/"), name: str = Query("")):
    try:
        target_dir = safe_path(path)
    except ValueError as exc:
        return JSONResponse({"success": False, "message": str(exc)})

    safe_name = name.strip().replace("/", "").replace("\\", "").replace("..", "")
    if not safe_name:
        return JSONResponse({"success": False, "message": "文件夹名称无效"})

    new_dir = target_dir / safe_name
    if new_dir.exists():
        return JSONResponse({"success": False, "message": "文件夹已存在"})

    try:
        new_dir.mkdir(mode=0o755)
        return JSONResponse({"success": True, "message": f"文件夹 {safe_name} 创建成功"})
    except Exception as exc:
        return JSONResponse({"success": False, "message": f"创建失败: {str(exc)}"})


if __name__ == "__main__":
    import uvicorn

    print("🚀 FTP Web Manager 启动中...")
    print(f"   根目录: {FTP_ROOT}")
    print(f"   访问地址: http://0.0.0.0:{LISTEN_PORT}")
    uvicorn.run(app, host="0.0.0.0", port=LISTEN_PORT)
