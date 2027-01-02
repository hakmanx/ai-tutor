"""A06. Dedicated local SQLite outbox. No network transports or user content."""
import sqlite3
import threading
import uuid
from contextlib import closing

MODES = ("normal", "paused", "lost", "reject")
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"


def install(db):
    db.executescript(f"""
        CREATE TABLE IF NOT EXISTS outbox(
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, record_id TEXT NOT NULL,
            revision INTEGER NOT NULL, kind TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('queued','sending','accepted','unknown','failed')),
            created TEXT NOT NULL DEFAULT ({NOW}), UNIQUE(scope,record_id,revision,kind));
        CREATE INDEX IF NOT EXISTS by_status ON outbox(status);
        CREATE VIEW IF NOT EXISTS dead_letters AS SELECT * FROM outbox WHERE status='failed';
        CREATE TABLE IF NOT EXISTS attempts(
            event_id TEXT NOT NULL, num INTEGER NOT NULL, outcome TEXT NOT NULL,
            started TEXT NOT NULL DEFAULT ({NOW}), finished TEXT, PRIMARY KEY(event_id,num));
        CREATE TABLE IF NOT EXISTS mock_receipts(
            event_id TEXT PRIMARY KEY, received TEXT NOT NULL DEFAULT ({NOW}));
    """)


def enqueue(db, scope, record_id, revision):
    # Called inside the transaction of the original operation, never on replay.
    db.execute("""INSERT INTO outbox(id,scope,record_id,revision,kind,status)
                  VALUES(?,?,?,?,'demo.started','queued')""",
               (str(uuid.uuid4()), scope, record_id, revision))


def valid(db, scope):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='outbox'").fetchone():
        return True  # Older DEMO database, migrated at startup.
    return not db.execute("""SELECT 1 FROM outbox WHERE scope IS NOT ? OR
        record_id IS NOT (SELECT id FROM record WHERE scope=?)""", (scope, scope)).fetchone()


def purge(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='outbox'").fetchone():
        for table in ("attempts", "mock_receipts", "outbox"):
            db.execute(f"DELETE FROM {table}")


def summary(db, scope):
    events = db.execute("""SELECT o.id,o.revision,o.status,o.created,
        (SELECT count(*) FROM attempts a WHERE a.event_id=o.id) AS attempts
        FROM outbox o WHERE o.scope=? AND o.record_id=(SELECT id FROM record WHERE scope=?)
        ORDER BY o.rowid DESC LIMIT 25""", (scope, scope))
    return {"events": [dict(row) for row in events]}


def recover(db, restored=False):
    """A lost lease cannot distinguish a crash before send from a lost receipt."""
    db.execute(f"""UPDATE attempts SET outcome='unknown', finished={NOW}
                   WHERE outcome='sending'""")
    db.execute("UPDATE outbox SET status='unknown' WHERE status='sending'")
    if restored:
        # This backup may predate a successful send or an operator retry.
        db.execute("UPDATE outbox SET status='unknown' WHERE status IN ('queued','failed')")


def retry(db, scope, event):
    with db:
        changed = db.execute("""UPDATE outbox SET status='queued'
            WHERE id=? AND scope=? AND status='failed'""", (event, scope)).rowcount
        if changed != 1:
            raise ValueError("Повтор доступен только для подтверждённого отказа.")


def claim(db, scope):
    with db:
        db.execute("BEGIN IMMEDIATE")
        item = db.execute("""SELECT id FROM outbox WHERE scope=? AND status='queued'
            AND record_id=(SELECT id FROM record WHERE scope=?) ORDER BY rowid LIMIT 1""",
                          (scope, scope)).fetchone()
        if not item:
            return None
        event = item[0]
        db.execute("UPDATE outbox SET status='sending' WHERE id=?", (event,))
        db.execute("""INSERT INTO attempts(event_id,num,outcome)
            SELECT ?,count(*)+1,'sending' FROM attempts WHERE event_id=?""", (event, event))
        return event


def simulate(db, event, mode):
    """Separate commit for the synthetic receiver. Never used to infer a lost ack."""
    if mode == "reject":
        return "failed"
    with db:
        db.execute("INSERT OR IGNORE INTO mock_receipts(event_id) VALUES(?)", (event,))
    return "unknown" if mode == "lost" else "accepted"


def drain(db, scope, mode):
    if mode not in MODES:
        raise ValueError("Неизвестный режим доставки")
    if mode == "paused":
        return
    while (event := claim(db, scope)) is not None:
        outcome = simulate(db, event, mode)
        with db:
            db.execute(f"""UPDATE attempts SET outcome=?,finished={NOW}
                WHERE event_id=? AND outcome='sending'""", (outcome, event))
            db.execute("UPDATE outbox SET status=? WHERE id=?", (outcome, event))


class Worker(threading.Thread):
    """One dispatcher per locked installation. Requests wake it after commit."""
    def __init__(self, file, scope, mode):
        super().__init__(daemon=True)
        self.file, self.scope, self.mode = file, scope, mode
        self.wake = threading.Event()
        self.done = threading.Event()
        self.wake.set()

    def run(self):
        with closing(sqlite3.connect(self.file, timeout=4)) as db:
            while not self.done.is_set():
                self.wake.wait()
                self.wake.clear()
                if self.done.is_set():
                    return
                try:
                    drain(db, self.scope, self.mode)
                except sqlite3.Error:
                    # Leave any interrupted claim for conservative recovery.
                    if self.done.wait(1):
                        return
                    self.wake.set()

    def stop(self):
        self.done.set()
        self.wake.set()
        self.join()
