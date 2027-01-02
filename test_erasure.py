"""G1.02 / A05. Exercise the public make targets in disposable installations."""

import http.client
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path


BASE = Path(__file__).resolve().parent
HOST = "127.0.0.1"
CONFIRM = "CONFIRM=ERASE-DEMO"


class Erasure(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("Makefile", "run.py", "engine.py", "retention.py", "outbox.py", "domain.py"):
            shutil.copyfile(BASE / name, self.root / name)
        shutil.copytree(BASE / "web", self.root / "web")
        with socket.socket() as probe:
            probe.bind((HOST, 0))
            self.port = probe.getsockname()[1]
        meta = json.loads((BASE / "module.json").read_text(encoding="utf-8"))
        meta["port"] = self.port
        (self.root / "module.json").write_text(json.dumps(meta), encoding="utf-8")
        self.route = f"/api/v1/{meta['module']}/demo"
        self.db = self.root / ".demo" / "state.sqlite"
        self.journal = self.root / ".demo" / "deletions.sqlite"
        self.key = str(uuid.uuid4())
        self.sid = ""
        self.running = False
        self.addCleanup(self.stop)
        self.initial = self.launch()
        self.saved = self.step("start", self.initial["rev"], self.key)
        self.assertNotEqual(self.initial["view"], self.saved["view"])
        self.assert_related_rows(present=True)

    def make(self, *args, succeeds=True):
        result = subprocess.run(
            ["make", *args, f"PYTHON={sys.executable}"], cwd=self.root,
            env={"PATH": os.defpath, "PYTHONUTF8": "1"},
            capture_output=True, timeout=20, check=False,
        )
        self.assertEqual(result.returncode == 0, succeeds,
                         f"make {args[0]} exited with {result.returncode}")

    def call(self, data=None, *, path=None, status=200, **headers):
        headers.update({"Content-Type": "application/json", "X-Session": self.sid})
        with closing(http.client.HTTPConnection(HOST, self.port, timeout=4)) as client:
            client.request("GET" if data is None else "POST", path or self.route,
                           None if data is None else json.dumps(data), headers)
            response = client.getresponse()
            self.assertEqual(response.status, status)
            return json.load(response)

    def launch(self):
        self.make("demo")
        self.running = True
        grant = self.call({}, path="/api/v1/session")
        self.assertEqual(grant["resource"], self.route)
        self.sid = grant["session"]
        return self.call()

    def stop(self):
        if self.running:
            self.make("stop-demo")
            self.running = False

    def step(self, action, rev, key, status=200):
        return self.call({"action": action}, status=status, **{
            "If-Match": f'"{rev}"', "Idempotency-Key": key,
        })

    def assert_related_rows(self, *, present):
        # Read only. A missing DB must fail rather than create an empty substitute.
        with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True)) as db:
            for table in ("evidence_index", "attachments"):
                row = db.execute(f"SELECT 1 FROM {table} WHERE record_id=?",
                                 (self.saved["id"],)).fetchone()
                self.assertEqual(row is not None, present, table)
            if not present:
                self.assertIsNone(db.execute("SELECT 1 FROM outbox WHERE record_id=?",
                                             (self.saved["id"],)).fetchone())
                for table in ("attempts", "mock_receipts"):
                    self.assertIsNone(db.execute(f"SELECT 1 FROM {table} WHERE event_id NOT IN "
                                                 "(SELECT id FROM outbox)").fetchone())
            owners = [json.loads(row[0])["id"] for row in db.execute("SELECT response FROM ledger")]
            self.assertEqual(self.saved["id"] in owners, present, "ledger")
            self.assertEqual(db.execute("SELECT count(*) FROM record WHERE id=?",
                                        (self.saved["id"],)).fetchone()[0], int(present))

    def test_A05_old_backup_cannot_revive_erased_data(self):
        self.stop()
        self.make("backup-demo")
        self.make("erase-demo", CONFIRM)
        self.assertTrue(self.journal.is_file())
        self.assert_related_rows(present=False)
        for attempt in (1, 2):
            with self.subTest(restore=attempt):
                self.make("restore-demo")
                self.assert_related_rows(present=False)
                fresh = self.launch()
                self.assertNotEqual(fresh["id"], self.saved["id"])
                self.assertTrue(fresh["retention"]["filtered"])
                if attempt == 1:
                    self.assertEqual(fresh["view"], self.initial["view"])
                    self.assertEqual(fresh["retention"]["attachments"], 0)
                    self.assertEqual(fresh["retention"]["index"], 0)
                    exported = self.call(path=self.route + "/export")
                    self.assertNotIn(self.saved["id"], json.dumps(exported))
                    self.assertEqual(exported["result"]["facts"], self.initial["view"]["facts"])
                    self.assertNotEqual(exported["result"]["heading"], self.saved["view"]["heading"])
                else:
                    self.assertEqual(fresh["id"], replay["id"])
                    self.assertEqual(fresh["view"], replay["view"])
                self.assertNotIn(self.saved["id"], json.dumps(fresh))
                # Reusing the former key must never return the cached old HTTP response.
                replay = self.step("start", 1, self.key)
                self.assertEqual(replay["id"], fresh["id"])
                self.stop()

    def test_A05_foreign_installation_and_generation_rollback(self):
        self.stop()
        self.make("backup-demo")
        backup = self.db.with_name("backup.sqlite")
        with closing(sqlite3.connect(backup)) as db, db:
            db.execute("UPDATE stamp SET installation='other'")
        before = self.db.read_bytes()
        self.make("restore-demo", succeeds=False)
        self.assertEqual(before, self.db.read_bytes())
        self.make("backup-demo")
        shutil.copyfile(self.journal, self.root / "stale.sqlite")
        self.make("erase-demo", CONFIRM)
        shutil.copyfile(self.root / "stale.sqlite", self.journal)
        self.make("restore-demo", succeeds=False)
        self.make("demo", succeeds=False)

    def test_A05_interrupted_cleanup_and_lost_active_copy(self):
        self.stop()
        self.make("backup-demo")
        self.make("erase-demo", CONFIRM)
        backup = self.db.with_name("backup.sqlite")
        # The journal committed, but the data file still holds the prior generation.
        shutil.copyfile(backup, self.db)
        self.make("backup-demo", succeeds=False)
        self.assertNotEqual(self.launch()["id"], self.saved["id"])
        self.assert_related_rows(present=False)
        self.stop()
        self.db.rename(self.root / "missing.sqlite")
        self.make("restore-demo")
        self.assert_related_rows(present=False)
        self.assertNotEqual(self.launch()["id"], self.saved["id"])

    def test_A05_restore_without_journal_fails_closed(self):
        self.stop()
        self.make("backup-demo")
        self.make("erase-demo", CONFIRM)
        self.journal.rename(self.root / "detached.sqlite")
        self.make("restore-demo", succeeds=False)
        self.assert_related_rows(present=False)

    def test_A05_ordinary_backup_still_recovers_record_and_replay(self):
        self.stop()
        self.make("backup-demo")
        current = self.launch()
        self.step("reset", current["rev"], str(uuid.uuid4()))
        self.stop()
        self.make("restore-demo")
        recovered = self.launch()
        for field in ("id", "rev", "view"):
            self.assertEqual(recovered[field], self.saved[field])
        self.assert_related_rows(present=True)
        self.assertEqual(self.step("start", self.initial["rev"], self.key), self.saved)

    def test_A05_erasure_requires_stopped_service_and_explicit_confirmation(self):
        self.step("erase", self.saved["rev"], str(uuid.uuid4()), status=422)
        self.make("erase-demo", CONFIRM, succeeds=False)
        self.assertEqual(self.call()["id"], self.saved["id"])
        self.stop()
        self.make("erase-demo", succeeds=False)
        self.assert_related_rows(present=True)
        unchanged = self.launch()
        for field in ("id", "rev", "view"):
            self.assertEqual(unchanged[field], self.saved[field])


if __name__ == "__main__":
    unittest.main()
