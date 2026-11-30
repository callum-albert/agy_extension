#!/usr/bin/env python3
"""Lightweight PTY wrapper for agy CLI enabling silent input injection from agy-reader.

- Pure Python 3 stdlib (pty, select, termios, socket).
- Zero focus stealing, zero clipboard usage, zero Accessibility permissions.
- Runs the real `agy` binary unchanged (1x normal quota, no ACP, no custom agent).
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import pty
import select
import shutil
import signal
import socket
import struct
import sys
import termios
import time
import tty
from pathlib import Path

STATE_DIR = Path.home() / ".gemini" / "antigravity-cli" / "plugin_data" / "agy-reader"
SOCK_PATH = STATE_DIR / "pty.sock"
META_PATH = STATE_DIR / "pty.json"


def _set_winsize(src_fd: int, dst_fd: int) -> None:
    try:
        winsize = fcntl.ioctl(src_fd, termios.TIOCGWINSZ, struct.pack("HHHH", 0, 0, 0, 0))
        fcntl.ioctl(dst_fd, termios.TIOCSWINSZ, winsize)
    except OSError:
        pass


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        try:
            n = os.write(fd, view)
            if n <= 0:
                break
            view = view[n:]
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                time.sleep(0.01)
                continue
            break


def _cleanup_socket(sock: socket.socket | None) -> None:
    if sock is not None:
        try:
            sock.close()
        except OSError:
            pass
    for p in (SOCK_PATH, META_PATH):
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


def main() -> int:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        sys.stderr.write("Error: `agy` not found in PATH.\n")
        return 127

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if SOCK_PATH.exists():
        try:
            SOCK_PATH.unlink()
        except OSError:
            pass

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCK_PATH))
    os.chmod(SOCK_PATH, 0o600)
    srv.listen(8)
    srv.setblocking(False)

    stdin_fd = sys.stdin.fileno()
    stdout_fd = sys.stdout.fileno()
    is_tty = os.isatty(stdin_fd)
    old_tty = termios.tcgetattr(stdin_fd) if is_tty else None

    pid, master_fd = pty.fork()
    if pid == 0:
        # Child process: exec the real agy CLI directly
        srv.close()
        os.execv(agy_bin, [agy_bin, *sys.argv[1:]])
        os._exit(127)

    # Parent process: relay I/O between real Terminal and PTY + accept web injections
    META_PATH.write_text(
        json.dumps({"pid": pid, "cwd": os.getcwd(), "startedAt": time.time()}, ensure_ascii=False),
        encoding="utf-8",
    )

    if is_tty:
        _set_winsize(stdin_fd, master_fd)
        tty.setraw(stdin_fd)

    def _on_winch(_signum: int, _frame: object) -> None:
        if is_tty:
            _set_winsize(stdin_fd, master_fd)

    signal.signal(signal.SIGWINCH, _on_winch)

    exit_code = 0
    try:
        while True:
            rlist = [master_fd, srv]
            if is_tty:
                rlist.append(stdin_fd)
            try:
                rfds, _, _ = select.select(rlist, [], [], 0.25)
            except (InterruptedError, OSError):
                continue

            if master_fd in rfds:
                try:
                    chunk = os.read(master_fd, 16384)
                except OSError:
                    chunk = b""
                if not chunk:
                    break
                _write_all(stdout_fd, chunk)

            if is_tty and stdin_fd in rfds:
                try:
                    user_chunk = os.read(stdin_fd, 4096)
                except OSError:
                    user_chunk = b""
                if not user_chunk:
                    break
                _write_all(master_fd, user_chunk)

            if srv in rfds:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    conn = None
                if conn is not None:
                    try:
                        conn.settimeout(1.0)
                        chunks = []
                        while True:
                            part = conn.recv(65536)
                            if not part:
                                break
                            chunks.append(part)
                        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
                        req = json.loads(raw) if raw else {}
                        text = str(req.get("text") or "")
                        submit = bool(req.get("submit", True))

                        if text:
                            normalized = text.replace("\r\n", "\n").replace("\r", "\n")
                            # Use bracketed paste so multi-line text doesn't prematurely submit
                            payload = b"\x1b[200~" + normalized.encode("utf-8") + b"\x1b[201~"
                            _write_all(master_fd, payload)
                            if submit:
                                time.sleep(0.12)
                                _write_all(master_fd, b"\r")
                        elif submit:
                            _write_all(master_fd, b"\r")

                        conn.sendall(b'{"ok":true}')
                    except Exception as exc:
                        try:
                            conn.sendall(
                                json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
                            )
                        except OSError:
                            pass
                    finally:
                        conn.close()

            # Check if child exited
            try:
                wpid, status = os.waitpid(pid, os.WNOHANG)
                if wpid == pid:
                    if os.WIFEXITED(status):
                        exit_code = os.WEXITSTATUS(status)
                    break
            except ChildProcessError:
                break
    finally:
        if is_tty and old_tty is not None:
            try:
                termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_tty)
            except OSError:
                pass
        try:
            os.close(master_fd)
        except OSError:
            pass
        _cleanup_socket(srv)

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
