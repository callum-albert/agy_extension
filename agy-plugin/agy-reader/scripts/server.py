#!/usr/bin/env python3
"""Lightweight local web reader server for agy CLI.

Zero external dependencies (Python 3 stdlib only).
Serves a clean Markdown + KaTeX + Mermaid + Local Image reader on 127.0.0.1.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import socket
import sys
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = SCRIPT_DIR / "index.html"
BRAIN_DIR = Path.home() / ".gemini" / "antigravity-cli" / "brain"
STATE_DIR = Path.home() / ".gemini" / "antigravity-cli" / "plugin_data" / "agy-reader"
ACTIVE_FILE = STATE_DIR / "active.json"
PTY_SOCK_PATH = STATE_DIR / "pty.sock"
PTY_META_PATH = STATE_DIR / "pty.json"
UPLOADS_DIR = STATE_DIR / "uploads"

ALLOWED_IMAGE_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".bmp",
    ".ico",
    ".tif",
    ".tiff",
}

USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
UPLOADED_IMG_RE = re.compile(
    r"The user has uploaded \d+ image\(s\):\s*((?:\s*-\s+[^\n]+\n?)+)",
    re.DOTALL,
)


def _find_recent_transcripts(limit: int = 15) -> List[Dict[str, Any]]:
    items: List[Tuple[float, Path]] = []
    if BRAIN_DIR.is_dir():
        for p in BRAIN_DIR.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                st = p.stat()
                if st.st_size > 0:
                    items.append((st.st_mtime, p))
            except OSError:
                continue
    items.sort(key=lambda x: x[0], reverse=True)
    result: List[Dict[str, Any]] = []
    for mtime, p in items[:limit]:
        conv_id = p.parent.parent.parent.name
        title = _peek_title(p) or conv_id[:8]
        result.append(
            {
                "conversationId": conv_id,
                "transcriptPath": str(p),
                "title": title,
                "mtime": mtime,
            }
        )
    return result


def _peek_title(transcript_path: Path) -> str:
    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as f:
            for _ in range(10):
                line = f.readline()
                if not line:
                    break
                obj = json.loads(line)
                if obj.get("type") == "USER_INPUT":
                    content = str(obj.get("content") or "")
                    m = USER_REQ_RE.search(content)
                    text = m.group(1).strip() if m else content.strip()
                    first_line = text.splitlines()[0].strip() if text else ""
                    if first_line:
                        return first_line[:48] + ("…" if len(first_line) > 48 else "")
    except Exception:
        pass
    return ""


def _resolve_active_transcript(requested_id: str = "") -> Tuple[Optional[Path], str, str]:
    """Return (transcript_path, conversation_id, workspace)."""
    if requested_id and requested_id != "auto":
        candidate = BRAIN_DIR / requested_id / ".system_generated" / "logs" / "transcript.jsonl"
        if candidate.is_file():
            return candidate, requested_id, ""

    active_path: Optional[Path] = None
    active_conv = ""
    workspace = ""
    active_mtime = 0.0

    if ACTIVE_FILE.is_file():
        try:
            data = json.loads(ACTIVE_FILE.read_text(encoding="utf-8"))
            tp = Path(str(data.get("transcriptPath") or ""))
            if tp.is_file():
                active_path = tp
                active_conv = str(data.get("conversationId") or tp.parent.parent.parent.name)
                workspace = str(data.get("workspace") or "")
                active_mtime = tp.stat().st_mtime
        except Exception:
            pass

    # Also check if a newer transcript exists on disk (e.g., before hook fires)
    recent = _find_recent_transcripts(limit=1)
    if recent:
        top = recent[0]
        if active_path is None or float(top["mtime"]) > active_mtime + 2.0:
            return Path(top["transcriptPath"]), str(top["conversationId"]), workspace

    return active_path, active_conv, workspace


def _read_full_line(full_path: Path, line_index: int) -> Optional[dict]:
    if not full_path.is_file():
        return None
    try:
        with full_path.open("r", encoding="utf-8", errors="replace") as f:
            for idx, line in enumerate(f):
                if idx == line_index:
                    return json.loads(line)
    except Exception:
        return None
    return None


def _parse_transcript(transcript_path: Path) -> List[Dict[str, Any]]:
    turns: List[Dict[str, Any]] = []
    full_path = transcript_path.with_name("transcript_full.jsonl")

    try:
        lines = transcript_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return turns

    for idx, raw_line in enumerate(lines):
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except Exception:
            continue

        step_type = obj.get("type")
        if step_type not in ("USER_INPUT", "PLANNER_RESPONSE"):
            continue

        truncated = obj.get("truncated_fields") or []
        if isinstance(truncated, list) and "content" in truncated:
            full_obj = _read_full_line(full_path, idx)
            if full_obj and isinstance(full_obj.get("content"), str):
                obj = full_obj

        content = str(obj.get("content") or "").strip()
        created_at = str(obj.get("created_at") or "")
        step_index = obj.get("step_index", idx)

        if step_type == "USER_INPUT":
            reqs = [m.group(1).strip() for m in USER_REQ_RE.finditer(content) if m.group(1).strip()]
            text = "\n\n".join(reqs) if reqs else content
            images: List[str] = []
            for m in UPLOADED_IMG_RE.finditer(content):
                for line in m.group(1).splitlines():
                    line = line.strip()
                    if line.startswith("-"):
                        img_p = line[1:].strip()
                        if img_p and Path(img_p).suffix.lower() in ALLOWED_IMAGE_EXTS:
                            images.append(img_p)
            if text or images:
                turns.append(
                    {
                        "role": "user",
                        "stepIndex": step_index,
                        "markdown": text,
                        "images": images,
                        "createdAt": created_at,
                    }
                )
        elif step_type == "PLANNER_RESPONSE":
            if not content:
                continue
            turns.append(
                {
                    "role": "assistant",
                    "stepIndex": step_index,
                    "markdown": content,
                    "model": str(obj.get("model") or ""),
                    "createdAt": created_at,
                }
            )

    return turns


def _is_pty_connected() -> bool:
    if not PTY_SOCK_PATH.exists():
        return False
    if PTY_META_PATH.is_file():
        try:
            meta = json.loads(PTY_META_PATH.read_text(encoding="utf-8"))
            pid = int(meta.get("pid") or 0)
            if pid > 0:
                os.kill(pid, 0)
                return True
        except Exception:
            return False
    return True


def _send_to_pty(text: str, submit: bool = True) -> Tuple[bool, str]:
    if not _is_pty_connected():
        return False, "未检测到 agy-live 终端连接，请先在终端使用 `agy-live` 启动。"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(3.0)
            sock.connect(str(PTY_SOCK_PATH))
            payload = json.dumps({"text": text, "submit": submit}, ensure_ascii=False).encode("utf-8")
            sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
            resp_raw = sock.recv(4096).decode("utf-8", errors="replace").strip()
            resp = json.loads(resp_raw) if resp_raw else {}
            if resp.get("ok"):
                return True, ""
            return False, str(resp.get("error") or "PTY 注入失败")
    except Exception as exc:
        return False, f"连接 agy-live 失败: {exc}"


def _save_uploaded_image(data_url: str) -> Tuple[Optional[Path], str]:
    m = re.match(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$", data_url, re.DOTALL)
    if not m:
        return None, "无效的图片格式"
    fmt = m.group(1).lower()
    ext_map = {
        "png": ".png",
        "jpeg": ".jpg",
        "jpg": ".jpg",
        "webp": ".webp",
        "gif": ".gif",
        "bmp": ".bmp",
    }
    ext = ext_map.get(fmt, ".png")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except Exception:
        return None, "Base64 解码失败"
    if len(raw) > 20 * 1024 * 1024:
        return None, "图片超过 20MB 限制"
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"img_{int(time.time() * 1000)}_{secrets.token_hex(3)}{ext}"
    out_path = UPLOADS_DIR / filename
    out_path.write_bytes(raw)
    return out_path, ""


def _compute_version(transcript_path: Optional[Path], conv_id: str) -> str:
    if not transcript_path or not transcript_path.is_file():
        return "empty"
    try:
        st = transcript_path.stat()
        raw = f"{conv_id}:{st.st_mtime_ns}:{st.st_size}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    except OSError:
        return "empty"


class ReaderHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep terminal quiet unless AGY_READER_DEBUG=1
        if os.environ.get("AGY_READER_DEBUG") == "1":
            super().log_message(format, *args)

    def _send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            try:
                html = INDEX_HTML_PATH.read_bytes()
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND, "index.html not found")
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if path == "/api/sessions":
            self._send_json({"sessions": _find_recent_transcripts(limit=20)})
            return

        if path == "/api/state":
            requested_id = (qs.get("session") or ["auto"])[0]
            client_version = (qs.get("version") or [""])[0]
            tp, conv_id, workspace = _resolve_active_transcript(requested_id)
            version = _compute_version(tp, conv_id)
            pty_connected = _is_pty_connected()

            if client_version and client_version == version:
                self._send_json(
                    {
                        "changed": False,
                        "version": version,
                        "conversationId": conv_id,
                        "ptyConnected": pty_connected,
                    }
                )
                return

            turns = _parse_transcript(tp) if tp else []
            self._send_json(
                {
                    "changed": True,
                    "version": version,
                    "conversationId": conv_id,
                    "workspace": workspace,
                    "transcriptPath": str(tp) if tp else "",
                    "ptyConnected": pty_connected,
                    "turns": turns,
                }
            )
            return

        if path == "/local-file":
            raw_path = (qs.get("path") or [""])[0]
            if raw_path.startswith("file://"):
                raw_path = urllib.parse.unquote(raw_path[len("file://") :])
            else:
                raw_path = urllib.parse.unquote(raw_path)

            file_path = Path(raw_path).expanduser()
            if (
                not file_path.is_absolute()
                or file_path.suffix.lower() not in ALLOWED_IMAGE_EXTS
                or not file_path.is_file()
            ):
                self.send_error(HTTPStatus.NOT_FOUND, "Image not found or disallowed")
                return

            try:
                data = file_path.read_bytes()
            except OSError:
                self.send_error(HTTPStatus.FORBIDDEN, "Cannot read file")
                return

            ctype, _ = mimetypes.guess_type(str(file_path))
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Cache-Control", "public, max-age=300")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > 25 * 1024 * 1024:
            self._send_json({"ok": False, "error": "Invalid request size"}, status=400)
            return

        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            self._send_json({"ok": False, "error": "Invalid JSON"}, status=400)
            return

        if path == "/api/upload-image":
            data_url = str(body.get("dataUrl") or "")
            out_path, err = _save_uploaded_image(data_url)
            if not out_path:
                self._send_json({"ok": False, "error": err}, status=400)
                return
            self._send_json(
                {
                    "ok": True,
                    "path": str(out_path),
                    "url": f"/local-file?path={urllib.parse.quote(str(out_path))}",
                }
            )
            return

        if path == "/api/send":
            text = str(body.get("text") or "").strip()
            images = body.get("images") or []
            submit = bool(body.get("submit", True))

            img_paths = [str(p).strip() for p in images if str(p).strip()]
            parts: List[str] = []
            if img_paths:
                img_lines = "\n".join(f"- {p}" for p in img_paths)
                parts.append(f"请先使用 read_file 查看以下图片：\n{img_lines}")
            if text:
                parts.append(text)
            elif img_paths:
                parts.append("请帮我解读上面的图片内容。")

            final_text = "\n\n".join(parts).strip()
            if not final_text:
                self._send_json({"ok": False, "error": "内容为空"}, status=400)
                return

            ok, err = _send_to_pty(final_text, submit=submit)
            self._send_json({"ok": ok, "error": err}, status=200 if ok else 503)
            return

        self._send_json({"ok": False, "error": "Not found"}, status=404)


def _is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="agy-reader local companion web server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=18765, help="Bind port (default: 18765)")
    parser.add_argument("--open", action="store_true", help="Open browser automatically")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    if _is_port_open(args.host, args.port):
        print(f"agy-reader is already running at {url}")
        if args.open:
            webbrowser.open(url)
        return 0

    server = ThreadingHTTPServer((args.host, args.port), ReaderHandler)
    print(f"agy-reader running at {url} (Ctrl+C to stop)", flush=True)
    if args.open:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
