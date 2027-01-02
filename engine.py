"""One fixed DEMO role and resource per installation. No network adapters."""
import hashlib
import json
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import domain
import retention
import outbox

BASE = Path(__file__).resolve().parent
META = json.loads((BASE / "module.json").read_text(encoding="utf-8"))
MODULE = META["module"]
ROUTE = f"/api/v1/{MODULE}/demo"
MODES = {
    "mock": "Имитатор работает",
    "offline": "OpenAI недоступен. Доступен локальный результат.",
    "budget": "Лимит расходов исчерпан. Только локальные операции.",
    "invalid": "Неверный формат после повтора. Ответ отброшен.",
    "unknown": "Неизвестный источник после повтора. Ответ отброшен.",
}


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Problem(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


def simulation_result(mode):
    return dict(mode=mode, label=MODES[mode], attempts=0,
                adapter="mock-v1", schema=1, tools=[], cost=0, tokens=0)


def suggestion(view, mode):
    """Deterministic mock. An allowed template and references, never instructions."""
    allowed = view["evidence"]
    result = simulation_result(mode)
    if mode in {"offline", "budget"}:
        return result
    for attempt in (1, 2):
        result["attempts"] = attempt
        raw = json.dumps({"template": "verify", "evidence_ids": allowed[:1]})
        if mode == "invalid":
            raw = "{"
        elif mode == "unknown":
            raw = '{"template":"verify","evidence_ids":["not-in-this-case"]}'
        try:
            proposal = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(proposal, dict) or set(proposal) != {"template", "evidence_ids"}:
            continue
        refs = proposal["evidence_ids"]
        if (proposal["template"] == "verify" and isinstance(refs, list)
                and len(refs) == 1 and isinstance(refs[0], str) and refs[0] in allowed):
            result.update(note=META["intro"], evidence_ids=refs)
            break
    return result


ACTOR = MODULE + ":demo:" + META["role"]


def valid_scope(db):
    """Refuse a mixed installation on startup and before restoring a copy."""
    if db.execute("SELECT 1 FROM record WHERE scope IS NOT ?", (MODULE,)).fetchone():
        return False
    if db.execute("SELECT 1 FROM audit WHERE object IS NOT ?", (MODULE + "/demo",)).fetchone():
        return False
    if db.execute("SELECT 1 FROM ledger WHERE actor IS NOT ?", (ACTOR,)).fetchone():
        return False
    return outbox.valid(db, MODULE)


class Store:
    def __init__(self, file):
        self.file = file
        self.sessions = {}
        with closing(sqlite3.connect(file)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS record (
                    scope TEXT PRIMARY KEY, id TEXT, rev INTEGER,
                    body TEXT, mode TEXT, created TEXT, updated TEXT);
                CREATE TABLE IF NOT EXISTS ledger (
                    actor TEXT, key TEXT, digest TEXT, response TEXT,
                    PRIMARY KEY(actor,key));
                CREATE TABLE IF NOT EXISTS audit (
                    seq INTEGER PRIMARY KEY, at TEXT, actor TEXT, action TEXT,
                    object TEXT, outcome TEXT, rule TEXT, trace_id TEXT);
            """)
            outbox.install(db)
            if not valid_scope(db):
                raise RuntimeError("Неверная область базы DEMO")
            retention.prepare(db, file, MODULE, domain.initial())
            outbox.recover(db)
            now = utc()
            db.execute("INSERT OR IGNORE INTO record VALUES (?,?,1,?,?,?,?)",
                       (MODULE, str(uuid.uuid4()), json.dumps(domain.initial()), "mock", now, now))

    def issue(self):
        now = time.monotonic()
        self.sessions = {k: v for k, v in self.sessions.items() if v > now}
        if len(self.sessions) >= 128:
            raise Problem(429, "sessions", "Лимит сеансов. Повторите позднее.")
        sid = secrets.token_urlsafe(32)
        self.sessions[sid] = now + 3600
        return sid

    def audit(self, db, trace, action, result, actor=None):
        rule = META["rule"]
        if action.startswith("school_"):
            rule = "Т-02 / Т-04 • v1"
        elif action.startswith("control_"):
            rule = "Т-06 · Ключ не выдан" if action == "control_key" else "Т-06 · Контрольная"
        elif action == "privacy_probe":
            rule = "Т-01 · Передача заблокирована"
        db.execute("INSERT INTO audit VALUES(NULL,?,?,?,?,?,?,?)",
                   (utc(), actor or META["role"], action, MODULE + "/demo", result,
                    rule, trace))

    def dispatch(self, method, path, headers, body, trace):
        sid = headers.get("X-Session", "")
        ok = self.sessions.get(sid, 0) > time.monotonic()
        with closing(sqlite3.connect(self.file, timeout=4)) as db:
            db.row_factory = sqlite3.Row
            try:
                if method == "POST" and path == "/api/v1/session":
                    if body != {}:
                        raise Problem(403, "fixed_role", "Назначение роли запрещено.")
                    return {"session": self.issue(), "resource": ROUTE}
                if not ok:
                    raise Problem(401, "session", "Сеанс истёк. Обновите страницу.")
                if method == "POST" and path == "/api/v1/revoke" and body == {}:
                    del self.sessions[sid]
                    with db:
                        self.audit(db, trace, "revoke", "ok")
                    return {"revoked": True}
                if method == "GET" and path == ROUTE + "/export":
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        row = db.execute("SELECT body,rev,updated FROM record WHERE scope=?",
                                         (MODULE,)).fetchone()
                        view = domain.view(json.loads(row["body"]))
                        fields = ("heading", "summary", "stats", "facts", "evidence")
                        data = {field: view[field] for field in fields}
                        self.audit(db, trace, "export", "ok")
                        return dict(demo=True, module=MODULE, revision=row["rev"],
                                    updated=row["updated"], result=data)
                if method == "GET" and path == ROUTE + "/outbox":
                    return outbox.summary(db, MODULE)
                if path != ROUTE:
                    raise Problem(404, "hidden", "Объект недоступен. Проверьте права.")
                if method == "GET":
                    db.execute("BEGIN")
                    return self.snapshot(db)
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    return self.change(db, body, headers, trace)
            except Problem as error:
                with db:
                    self.audit(db, trace, "denied", error.code,
                               META["role"] if ok else "Без сеанса")
                raise

    def snapshot(self, db):
        row = db.execute("SELECT * FROM record WHERE scope=?", (MODULE,)).fetchone()
        state = json.loads(row["body"])
        view = domain.view(state)
        blocked = state.get("privacy_blocked", False)
        if state["stage"] == "control":
            ai = simulation_result("offline")
            ai["label"] = "Контрольная. Проверка и подсказки недоступны."
        elif blocked:
            ai = simulation_result("offline")
            ai["label"] = "Локальная практика. Имитатор отключён."
        else:
            ai = suggestion(view, row["mode"])
        audit = [dict(x) for x in db.execute(
            "SELECT * FROM audit WHERE object=? ORDER BY seq DESC LIMIT 25", (MODULE + "/demo",))]
        return dict(retention=retention.status(db), id=row["id"], rev=row["rev"], updated=row["updated"],
                    created=row["created"], meta=META, view=view, audit=audit,
                    school=domain.school_view(state),
                    privacy=dict(age="unconfirmed", external_allowed=False, blocked=blocked),
                    ai=ai, trace_id=audit[0]["trace_id"] if audit else None)

    def change(self, db, body, headers, trace):
        if not isinstance(body, dict) or set(body) != {"action"}:
            raise Problem(422, "fields", "Ожидается только поле action.")
        action = body["action"]
        if not isinstance(action, str) or not re.fullmatch("[a-z][a-z0-9_]{0,39}", action):
            raise Problem(422, "action", "Выберите доступное действие.")
        key = headers.get("Idempotency-Key", "")
        if not re.fullmatch("[A-Za-z0-9_-]{8,80}", key):
            raise Problem(422, "key", "Нужен корректный ключ операции.")
        expected = headers.get("If-Match", "")
        digest = hashlib.sha256(json.dumps([MODULE, action, expected]).encode()).hexdigest()
        actor = ACTOR
        replay = db.execute("SELECT * FROM ledger WHERE actor=? AND key=?", (actor, key)).fetchone()
        if replay:
            if replay["digest"] != digest:
                raise Problem(409, "conflict", "Этот ключ занят другой операцией.")
            saved = json.loads(replay["response"])
            if saved["meta"]["module"] != MODULE:
                raise Problem(409, "conflict", "Несовместимая область операции.")
            return saved
        row = db.execute("SELECT * FROM record WHERE scope=?", (MODULE,)).fetchone()
        if expected != f'"{row["rev"]}"':
            raise Problem(409, "stale", "Данные изменились. Обновите экран и сравните.")
        state, mode = json.loads(row["body"]), row["mode"]
        if state["stage"] == "control" and action != "reset" and action not in dict(domain._actions(state)):
            raise Problem(422, "step", "Действие недоступно в контрольной.")
        if action == "reset":
            state, mode = domain.initial(), "mock"
        elif action == "privacy_probe":
            # The browser discards the fixture. Never accept identity fields here.
            state["privacy_blocked"] = True
            mode = "offline"
        elif action.startswith("ai_") and action[3:] in MODES:
            if state.get("privacy_blocked") and action != "ai_offline":
                raise Problem(403, "local_only", "Доступна только локальная практика.")
            mode = action[3:]
        elif action in ("school_import", "school_deadline"):
            try:
                domain.sync_school(state, action)
            except ValueError:
                raise Problem(422, "step", "Сверьте версию школьного задания.") from None
        else:
            if action not in [item[0] for item in domain.view(state)["actions"]]:
                raise Problem(422, "step", "Этот шаг сейчас недоступен.")
            try:
                domain.apply(state, action)
            except ValueError:
                raise Problem(422, "step", "Проверьте последовательность действий.") from None
        db.execute("UPDATE record SET body=?, rev=rev+1, mode=?, updated=? WHERE scope=?",
                   (json.dumps(state, allow_nan=False), mode, utc(), MODULE))
        if action == "start":
            outbox.enqueue(db, MODULE, row["id"], row["rev"] + 1)
        # Never log submitted answers, untrusted text, session values or prompts.
        opname = "attempt" if action.startswith("answer_") else action
        if action in domain.CONTROL_ACTIONS:
            opname = "control_draft"
        self.audit(db, trace, opname, "ok")
        retention.derivatives(db, domain.view(state))
        response = self.snapshot(db)
        db.execute("INSERT INTO ledger VALUES(?,?,?,?)",
                   (actor, key, digest, json.dumps(response, ensure_ascii=False)))
        return response
