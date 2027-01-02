"""Short A06 acceptance tests using disposable SQLite installations."""
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
import uuid
from contextlib import closing
from unittest.mock import patch

import outbox
import test_http
from engine import MODULE, ROUTE
from run import build_server


class Delivery(unittest.TestCase):
    setUp = test_http.HTTP.setUp
    stop = test_http.HTTP.stop
    login = test_http.HTTP.login
    call = test_http.HTTP.call
    step = test_http.HTTP.step
    mode = "normal"

    def launch(self):
        self.server = build_server(self.file, mode=self.mode)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.01,))
        self.thread.start()

    def reboot(self, mode="normal"):
        self.stop()
        self.mode = mode
        self.launch()
        self.login()

    def event(self, status, attempts):
        deadline = time.monotonic() + 4
        while True:
            rows = self.call(ROUTE + "/outbox")["events"]
            self.assertEqual(len(rows), 1)
            row = rows[0]
            if row["status"] == status or time.monotonic() > deadline:
                self.assertEqual((row["status"], row["attempts"]), (status, attempts))
                return row["id"]
            time.sleep(.02)

    def counts(self, attempts, receipts):
        with closing(sqlite3.connect(self.file)) as db:
            for table, expected in (("outbox", 1), ("attempts", attempts),
                                    ("mock_receipts", receipts), ("ledger", 1)):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],
                                 expected, table)

    def test_normal_and_repeat_without_ai(self):
        self.step("ai_offline")
        key = str(uuid.uuid4())
        reply = self.step("start", 2, key)
        uid = self.event("accepted", 1)
        self.assertEqual(reply["ai"]["attempts"], 0)
        self.assertEqual(self.step("start", 2, key), reply)
        self.step("reset", 2, key, status=409)
        self.assertEqual(self.event("accepted", 1), uid)
        self.call(ROUTE + "/outbox", status=401, **{"X-Session":""})
        self.call(ROUTE.replace("/demo", "/other/outbox"), status=404)

    def test_crash_after_commit_before_send_then_retry(self):
        # Terminate only this test's isolated writer, before waking a worker.
        key = str(uuid.uuid4())
        writer = """
import os, sys
from engine import Store, ROUTE
s = Store(sys.argv[1])
headers = {"X-Session":s.issue(), "If-Match":'"1"', "Idempotency-Key":sys.argv[2]}
s.dispatch("POST", ROUTE, headers, {"action":"start"}, "test-crash")
os._exit(17)
"""
        self.reboot("paused")
        result = subprocess.run([sys.executable, "-c", writer, str(self.file), key],
                                timeout=5, check=False)
        self.assertEqual(result.returncode, 17)
        uid = self.event("queued", 0)
        self.counts(0, 0)
        self.reboot()
        self.assertEqual(self.step("start", 1, key)["rev"], 2)
        self.assertEqual(self.event("accepted", 1), uid)
        self.assertEqual(self.call()["rev"], 2)
        self.counts(1, 1)

    def test_rollback_has_no_event(self):
        with patch.object(self.server.store, "snapshot", side_effect=sqlite3.OperationalError):
            self.step("start", 1, status=503)
        self.assertEqual(self.call(ROUTE + "/outbox")["events"], [])
        self.assertEqual(self.call()["rev"], 1)

    def test_lost_ack_never_blindly_retried(self):
        self.reboot("lost")
        key = str(uuid.uuid4())
        self.step("start", 1, key)
        uid = self.event("unknown", 1)
        self.reboot()
        self.step("start", 1, key)
        with closing(sqlite3.connect(self.file)) as db, self.assertRaises(ValueError):
            outbox.retry(db, MODULE, uid)
        self.assertEqual(self.event("unknown", 1), uid)
        self.counts(1, 1)

    def test_inflight_crash_is_uncertain(self):
        self.reboot("paused")
        self.step("start")
        with closing(sqlite3.connect(self.file)) as db:
            uid = outbox.claim(db, MODULE)
            self.assertEqual(outbox.simulate(db, uid, "normal"), "accepted")
        self.reboot()
        self.assertEqual(self.event("unknown", 1), uid)
        self.counts(1, 1)

    def test_confirmed_failure_can_be_requeued_only_once(self):
        self.reboot("reject")
        self.step("start")
        uid = self.event("failed", 1)
        self.reboot("paused")
        with closing(sqlite3.connect(self.file)) as db:
            self.assertEqual(db.execute("SELECT id FROM dead_letters").fetchall(), [(uid,)])
            outbox.retry(db, MODULE, uid)
            with self.assertRaises(ValueError):
                outbox.retry(db, MODULE, uid)
        self.reboot()
        self.assertEqual(self.event("accepted", 2), uid)
        self.counts(2, 1)

    def test_restored_pending_copy_does_not_resend(self):
        self.reboot("paused")
        self.step("start")
        with closing(sqlite3.connect(self.file)) as db, db:
            outbox.recover(db, restored=True)
        self.reboot()
        self.event("unknown", 0)
        self.counts(0, 0)
