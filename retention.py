"""A05. One synthetic resource per installation, with a separate deletion history."""
import json
import outbox
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def journal(file):
    return Path(file).with_name("deletions.sqlite")


def derivatives(db, view):
    """Materialize a local evidence index and a synthetic result attachment."""
    uid, = db.execute("SELECT id FROM record").fetchone()
    db.execute("DELETE FROM evidence_index")
    db.executemany("INSERT INTO evidence_index VALUES(?, ?)",
                   [(uid, ref) for ref in view["evidence"]])
    db.execute("DELETE FROM attachments")
    payload = json.dumps(view["facts"], ensure_ascii=False).encode()
    db.execute("INSERT INTO attachments VALUES(?, ?)", (uid, payload))


def generation(db, file, scope, initialize=False):
    """Bind a copy to this installation. Never create the journal on restore."""
    side = journal(file)
    stamped = db.execute("SELECT 1 FROM sqlite_master WHERE name='stamp'").fetchone()
    if side.is_symlink():
        raise RuntimeError("Журнал не может быть ссылкой.")
    if not stamped and initialize and not side.exists():
        installation = str(uuid.uuid4())
        with closing(sqlite3.connect(side)) as log, log:
            log.execute("""CREATE TABLE deletions (
                generation INTEGER PRIMARY KEY, scope TEXT, installation TEXT, at TEXT)""")
            log.execute("INSERT INTO deletions VALUES (0,?,?,?)",
                        (scope, installation, datetime.now(timezone.utc).isoformat()))
        db.execute("CREATE TABLE stamp (installation TEXT, epoch INTEGER, filtered INTEGER)")
        db.execute("INSERT INTO stamp VALUES (?,0,0)", (installation,))
        db.execute("CREATE TABLE attachments (record_id TEXT PRIMARY KEY, payload BLOB)")
        db.execute("CREATE TABLE evidence_index (record_id TEXT, ref TEXT, PRIMARY KEY(record_id,ref))")
    if (not stamped and not initialize) or not side.is_file():
        raise RuntimeError("Отсутствует метка установки или журнал удаления.")
    with closing(sqlite3.connect(side.resolve().as_uri() + "?mode=ro", uri=True)) as log:
        (binding, saved), = db.execute("SELECT installation,epoch FROM stamp").fetchall()
        (count, current), = log.execute(
            "SELECT count(*),max(generation) FROM deletions").fetchall()
        if (not count or current != count - 1 or not 0 <= saved <= current or
                log.execute("""SELECT 1 FROM deletions WHERE installation IS NOT ?
                               OR scope IS NOT ? OR generation < 0""", (binding, scope)).fetchone()):
            raise RuntimeError("Копия и журнал несовместимы.")
    return binding, saved, current


def scrub(db, current, initial, filtered):
    """Caller holds the exclusive process lock and a SQLite transaction."""
    db.execute("PRAGMA secure_delete=ON")
    outbox.purge(db)
    for table in ("attachments", "evidence_index", "ledger", "audit", "record"):
        db.execute(f"DELETE FROM {table}")
    now = datetime.now(timezone.utc).isoformat()
    db.execute("UPDATE stamp SET epoch=?, filtered=?", (current, filtered))
    db.execute("INSERT INTO record VALUES (?,?,1,?,?,?,?)",
               (initial[0], str(uuid.uuid4()), json.dumps(initial[1]), "mock", now, now))


def prepare(db, file, scope, fresh):
    _, saved, current = generation(db, file, scope, initialize=True)
    if saved < current:
        scrub(db, current, (scope, fresh), True)


def erase(file, scope, fresh):
    """Commit the barrier first. A crash before cleanup is handled at next boot."""
    if not file.is_file() or file.is_symlink():
        raise RuntimeError("Нет активной базы.")
    with closing(sqlite3.connect(file)) as db, db:
        binding, saved, current = generation(db, file, scope)
        if db.execute("SELECT scope FROM record").fetchall() != [(scope,)]:
            raise RuntimeError("Чужая область.")
        if saved == current:
            current += 1
            with closing(sqlite3.connect(journal(file))) as log, log:
                log.execute("INSERT INTO deletions VALUES (?,?,?,?)", (
                    current, scope, binding, datetime.now(timezone.utc).isoformat()))
        scrub(db, current, (scope, fresh), False)


def filter_restore(candidate, file, scope, fresh):
    """Return False if an old snapshot must not replace a newer active record."""
    with closing(sqlite3.connect(candidate)) as db, db:
        _, saved, current = generation(db, file, scope)
        if file.exists():
            with closing(sqlite3.connect(file)) as active, active:
                _, live, _ = generation(active, file, scope)
                if live < current:
                    raise RuntimeError("Сначала запустите стенд для очистки.")
                if saved < current:
                    active.execute("UPDATE stamp SET filtered=1")
                    return False
        if saved < current:
            scrub(db, current, (scope, fresh), True)
        return True


def status(db):
    epoch, filtered = db.execute("SELECT epoch,filtered FROM stamp").fetchone()
    return {"generation": epoch, "filtered": bool(filtered),
            "index": db.execute("SELECT count(*) FROM evidence_index").fetchone()[0],
            "attachments": db.execute("SELECT count(*) FROM attachments").fetchone()[0]}
