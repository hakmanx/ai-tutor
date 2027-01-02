"""Loopback-only DEMO. No runtime package installation or external I/O."""
import fcntl
import hmac
import http.client
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import retention
import outbox
import domain
from engine import BASE, META, MODULE, Problem, Store, valid_scope

ROOT = BASE / ".demo"
FILE = ROOT / "state.sqlite"
HOST = "127.0.0.1"
STATIC = {"/": ("index.html", "text/html"), "/ui.js": ("ui.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/openapi.json": ("openapi.json", "application/json")}


class Handler(BaseHTTPRequestHandler):
    server_version = "DEMO"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def log_message(self, *args):
        pass

    def send(self, status, data, mime="application/json"):
        if isinstance(data, dict):
            payload = json.dumps(data, ensure_ascii=False).encode()
        else:
            payload = data
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; "
                         "frame-ancestors 'none'; form-action 'none'; object-src 'none'")
        if isinstance(data, dict) and "rev" in data:
            self.send_header("ETag", f'"{data["rev"]}"')
        if status == 429:
            self.send_header("Retry-After", "3600")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        trace = str(uuid.uuid4())
        try:
            self.process(trace)
        except Problem as exc:
            self.send(exc.status, dict(code=exc.code, message_ru=str(exc),
                      retryable=exc.status in {429, 503}, trace_id=trace))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            self.send(503, dict(code="unavailable", message_ru="Стенд недоступен. Проверьте запуск.",
                                retryable=True, trace_id=trace))

    do_POST = do_GET

    def process(self, trace):
        host = f"{HOST}:{self.server.server_port}"
        if (self.headers.get_all("Host") != [host] or
                self.headers.get("Origin", "http://" + host) != "http://" + host or
                self.headers.get("Sec-Fetch-Site") not in {None, "same-origin", "none"}):
            raise Problem(403, "origin", "Нужен локальный вход.")
        if self.command == "GET" and self.path in STATIC:
            file, mime = STATIC[self.path]
            return self.send(200, (BASE / "web" / file).read_bytes(), mime)
        if self.command == "GET" and self.path == "/health":
            return self.send(200, {"module": MODULE, "build": META["build"]})
        if self.path == "/_stop" and self.command == "POST":
            supplied = self.headers.get("X-Stop", "").encode()
            if not hmac.compare_digest(supplied, self.server.stop_key.encode()):
                raise Problem(403, "local", "Остановка только через make stop-demo.")
            self.send(200, {"stopping": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        body = None
        if self.command == "POST":
            length = self.headers.get("Content-Length", "")
            if (self.headers.get("Transfer-Encoding") or
                    len(self.headers.get_all("Content-Length", [])) != 1
                    or not length.isascii() or not length.isdigit() or len(length) > 4
                    or not 1 <= int(length) <= 1024
                    or self.headers.get_content_type() != "application/json"):
                raise Problem(400, "size", "Нужен объект JSON до 1024 байт.")
            try:
                body = json.loads(self.rfile.read(int(length)).decode("utf-8"))
            except (ValueError, RecursionError):
                raise Problem(400, "json", "Проверьте JSON.") from None
        with self.server.guard:
            result = self.server.store.dispatch(self.command, self.path, self.headers, body, trace)
        if self.command == "POST":
            self.server.worker.wake.set()
        self.send(200, result)


class DemoServer(ThreadingHTTPServer):
    def server_close(self):
        super().server_close()
        if hasattr(self, "worker") and self.worker.is_alive():
            self.worker.stop()


def build_server(file, port=0, mode="normal"):
    if mode not in outbox.MODES:
        raise ValueError("Неизвестный режим доставки")
    store = Store(file)
    server = DemoServer((HOST, port), Handler)
    server.daemon_threads = False
    server.store = store
    server.guard = threading.Lock()
    server.stop_key = secrets.token_hex(32)
    server.worker = outbox.Worker(file, MODULE, mode)
    server.worker.start()
    return server


@contextmanager
def exclusive():
    with (ROOT / "lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Стенд уже работает. Используйте make stop-demo.") from None
        yield


def copy_database(src, dst):
    if not src.is_file() or src.is_symlink() or dst.exists():
        raise SystemExit("Нужна существующая база и новый путь назначения.")
    with closing(sqlite3.connect(src)) as db:
        if (not valid_scope(db) or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or
                db.execute("SELECT scope FROM record").fetchall() != [(MODULE,)]):
            raise SystemExit("База повреждена или от другого модуля.")
        with closing(sqlite3.connect(dst)) as output:
            db.backup(output)


def main(action):
    os.umask(0o077)
    ROOT.mkdir(exist_ok=True, mode=0o700)
    if ROOT.is_symlink():
        raise SystemExit("Каталог .demo не может быть ссылкой.")
    control = ROOT / "control"
    port = META["port"]
    url = f"http://{HOST}:{port}/"
    mode = os.environ.get("DELIVERY", "normal")
    if action in {"start", "serve"} and mode not in outbox.MODES:
        raise SystemExit("DELIVERY=normal|paused|lost|reject")
    if action == "serve":
        with exclusive(), build_server(FILE, port, mode) as server:
            control.write_text(server.stop_key)
            try:
                server.serve_forever(poll_interval=0.1)
            finally:
                control.unlink(missing_ok=True)
        return
    if action == "start":
        with exclusive():
            control.unlink(missing_ok=True)
        with (ROOT / "process.log").open("wb") as log:
            proc = subprocess.Popen([sys.executable, str(BASE / "run.py"), "serve"],
                                    cwd=BASE, env={"PATH": os.defpath, "PYTHONUTF8": "1", "DELIVERY": mode},
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                    start_new_session=True)
        for _ in range(100):
            if proc.poll() is not None:
                break
            if control.is_file():
                print(f"{META['title']} · DEMO · {url}")
                return
            time.sleep(.05)
        raise SystemExit("Проверьте занятость порта и локальный файл .demo/process.log.")
    if action == "stop":
        try:
            with exclusive():
                print("Стенд уже остановлен.")
                return
        except SystemExit:
            pass
        with closing(http.client.HTTPConnection(HOST, port, timeout=3)) as client:
            client.request("POST", "/_stop", headers={"X-Stop": control.read_text()})
            if client.getresponse().status != 200:
                raise SystemExit("Команда остановки не подтверждена.")
        for _ in range(120):
            try:
                with exclusive():
                    print("DEMO остановлена.")
                    return
            except SystemExit:
                time.sleep(.05)
        raise SystemExit("Остановка не подтверждена.")
    if action == "retry":
        with exclusive():
            if not FILE.is_file() or FILE.is_symlink():
                raise SystemExit("Нет базы DEMO.")
            with closing(sqlite3.connect(FILE)) as db:
                _, saved, current = retention.generation(db, FILE, MODULE)
                if saved != current or not valid_scope(db):
                    raise SystemExit("Несовместимая очередь.")
                try:
                    outbox.retry(db, MODULE, os.environ.get("EVENT", ""))
                except ValueError as error:
                    raise SystemExit(str(error)) from None
                print("Отказ возвращён в очередь. Запустите make demo.")
        return
    if action == "erase":
        if os.environ.get("CONFIRM") != "ERASE-DEMO":
            raise SystemExit("Для удаления примера укажите CONFIRM=ERASE-DEMO.")
        with exclusive():
            retention.erase(FILE, MODULE, domain.initial())
            print("Пример удалён. Сеансы завершены. Журнал удаления сохранён.")
        return
    if action not in {"backup", "restore"}:
        raise SystemExit("python3 run.py start|stop|backup|restore")
    with exclusive(), tempfile.TemporaryDirectory(dir=ROOT) as temp:
        backup = ROOT / "backup.sqlite"
        tmp = Path(temp) / "ready"
        if action == "backup":
            if not FILE.is_file() or FILE.is_symlink():
                raise SystemExit("Нет базы DEMO.")
            with closing(sqlite3.connect(FILE)) as db:
                _, saved, current = retention.generation(db, FILE, MODULE)
                if saved != current:
                    raise SystemExit("Сначала запустите стенд для очистки.")
            copy_database(FILE, tmp)
            os.replace(tmp, backup)
            print("Локальная копия обновлена.")
        else:
            if FILE.is_symlink():
                raise SystemExit("Активная база не может быть ссылкой.")
            copy_database(backup, tmp)
            if not retention.filter_restore(tmp, FILE, MODULE, domain.initial()):
                print("Старая копия отклонена по журналу удаления. Текущий пример сохранён.")
                return
            if FILE.exists():
                previous = ROOT / f"previous-{time.time_ns()}.sqlite"
                copy_database(FILE, previous)
                print("Предыдущая БД сохранена в", previous.name)
            with closing(sqlite3.connect(tmp)) as staged, staged:
                outbox.install(staged)
                outbox.recover(staged, restored=True)
            os.replace(tmp, FILE)
            print("Копия DEMO восстановлена.")


if __name__ == "__main__":
    try:
        main(sys.argv[1] if len(sys.argv) == 2 else "")
    except (RuntimeError, sqlite3.DatabaseError, ValueError):
        raise SystemExit("Проверьте совместимость БД и журнала удаления этой установки.") from None
