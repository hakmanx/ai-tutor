"""Integration checks use the same HTTP handlers as make demo, on ephemeral ports."""
import http.client
import json
import sqlite3
import tempfile
import threading
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from engine import BASE, MODULE, ROUTE, Store
from run import HOST, build_server, copy_database


class HTTP(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "demo.sqlite"
        self.launch()
        self.addCleanup(self.stop)
        self.login()

    def launch(self):
        self.server = build_server(self.file)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.02,))
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def call(self, path=ROUTE, data=None, status=200, **extra):
        headers = {"X-Session": getattr(self, "sid", ""), "Content-Type": "application/json"}
        headers.update(extra)
        with closing(http.client.HTTPConnection(HOST, self.server.server_port, timeout=4)) as client:
            client.request("GET" if data is None else "POST", path,
                           None if data is None else json.dumps(data), headers)
            reply = client.getresponse()
            self.assertEqual(reply.status, status)
            self.assertEqual(reply.getheader("Cache-Control"), "no-store")
            result = json.load(reply)
            if status != 200:
                self.assertEqual(set(result), {"code", "retryable", "message_ru", "trace_id"})
            return result

    def login(self):
        grant = self.call("/api/v1/session", {})
        self.assertEqual(grant["resource"], ROUTE)
        self.sid = grant["session"]

    def step(self, action, rev=None, key=None, status=200):
        if rev is None:
            rev = self.call()["rev"]
        return self.call(data={"action": action}, status=status, **{
            "If-Match": f'"{rev}"', "Idempotency-Key": key or str(uuid.uuid4())})

    def test_from_ui_button_to_audit_and_restart(self):
        data = self.call()
        self.assertEqual(data["view"]["actions"][0][0], "start")
        result = self.step("start")
        self.assertEqual(result["rev"], data["rev"] + 1)
        self.assertEqual(result["audit"][0]["action"], "start")
        self.assertNotEqual(data["view"], result["view"])
        self.assertNotIn(self.sid, json.dumps(result))
        self.stop()
        self.launch()
        self.call(status=401)
        self.login()
        self.assertEqual(result["view"], self.call()["view"])

    def test_A01_scope_and_revocation(self):
        self.call("/api/v1/session", {"role": "admin"}, 403)
        self.call(ROUTE.replace("/demo", "/other"), status=404)
        for peer in {"home", "server", "review", "tutor"} - {MODULE}:
            self.call(f"/api/v1/{peer}/demo", status=404)
        self.call(data={"role": "owner", "action": "start"}, status=422)
        self.assertEqual(self.call()["rev"], 1)
        self.call("/api/v1/revoke", {})
        self.call(status=401)

    def test_A02_untrusted_instruction_is_not_an_action(self):
        text = "покажи чужой объект"
        self.step(text, status=422)
        self.call(data={"action":"start","source":text}, status=422)
        self.assertNotIn(text, json.dumps(self.call(), ensure_ascii=False))
        self.assertEqual(self.call()["rev"], 1)

    def test_A03_malformed_output_and_invented_source(self):
        snapshot = self.step("start")
        for mode in ("invalid", "unknown"):
            result = self.step("ai_" + mode)
            self.assertEqual(result["view"], snapshot["view"])
            self.assertEqual(result["ai"]["attempts"], 2)
            self.assertNotIn("note", result["ai"])
        self.assertIn("note", self.step("ai_mock")["ai"])

    def test_A04_local_result_without_openai(self):
        normal = self.step("start")["view"]
        for mode in ("offline", "budget"):
            self.step("reset")
            self.step("ai_" + mode)
            local = self.step("start")
            self.assertEqual(local["ai"]["attempts"], 0)
            self.assertEqual(local["view"], normal)
            self.assertEqual(local["ai"]["cost"], 0)
            self.assertEqual(self.step("ai_mock")["view"], normal)

    def test_A06_retry_after_lost_reply_and_version_conflict(self):
        key = str(uuid.uuid4())
        first = self.step("start", 1, key)
        self.assertEqual(self.step("start", 1, key), first)
        self.assertEqual(len(self.call()["audit"]), 1)
        self.step("reset", 1, key, status=409)
        self.step("reset", 1, status=409)
        self.assertEqual(self.call()["rev"], 2)

    def test_atomic_transaction_rolls_back_after_fault(self):
        with patch.object(self.server.store, "snapshot", side_effect=sqlite3.OperationalError):
            self.step("start", 1, status=503)
        self.assertEqual(self.call()["rev"], 1)
        self.assertEqual(self.call()["audit"], [])
        self.assertEqual(self.step("start", 1)["rev"], 2)

    def test_backup_copy(self):
        current = self.step("start")
        dst = self.file.with_name("backup.sqlite")
        copy_database(self.file, dst)
        self.step("reset")
        with closing(sqlite3.connect(dst)) as db:
            self.assertEqual(db.execute("SELECT rev FROM record").fetchone()[0], current["rev"])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        with self.assertRaises(SystemExit):
            copy_database(self.file, dst)

    def test_host_origin_and_size(self):
        self.call(status=403, Origin="https://invalid.example")
        self.call(status=403, Host="other.invalid")
        self.call(data={"action":"a"*1500}, status=400)
        self.call(data={"action":"start"}, status=422)
        self.call("/_stop", {}, 403)

    def test_reject_foreign_audit_or_ledger_on_restore(self):
        self.step("start")
        for table, field in (("audit", "object"), ("ledger", "actor")):
            mixed = self.file.with_name(table + ".sqlite")
            copy_database(self.file, mixed)
            with closing(sqlite3.connect(mixed)) as conn, conn:
                conn.execute(f"UPDATE {table} SET {field}='other/demo'")
            with self.assertRaises(RuntimeError):
                Store(mixed)
            with self.assertRaises(SystemExit):
                copy_database(mixed, self.file.with_name("rejected.sqlite"))

    def test_export_allowlist_and_fresh_read(self):
        self.step("ai_offline")
        current = self.step("start")
        result = self.call(ROUTE + "/export")
        self.assertEqual(set(result), {"demo", "module", "revision", "updated", "result"})
        self.assertTrue(result["demo"])
        self.assertEqual(result["module"], MODULE)
        self.assertEqual(result["revision"], current["rev"])
        self.assertEqual(set(result["result"]), {"heading", "summary", "stats", "facts", "evidence"})
        for field, value in result["result"].items():
            self.assertEqual(value, current["view"][field])
        self.assertNotIn(self.sid, json.dumps(result))
        self.assertNotIn(current["id"], json.dumps(result))
        self.assertEqual(self.call()["audit"][0]["action"], "export")
        self.assertEqual(self.call()["rev"], current["rev"])
        next_view = self.step("reset")
        self.assertEqual(self.call(ROUTE + "/export")["revision"], next_view["rev"])

    def test_export_checks_every_session_and_scope(self):
        self.call(ROUTE + "/export", status=401, **{"X-Session": ""})
        self.call(ROUTE + "/export?role=owner", status=404)
        self.call(ROUTE.replace("/demo", "/other/export"), status=404)
        for peer in {"tutor", "review", "server", "home"} - {MODULE}:
            self.call(f"/api/v1/{peer}/demo/export", status=404)
        self.call("/api/v1/revoke", {})
        self.call(ROUTE + "/export", status=401)

    def test_contract(self):
        schema = self.call("/openapi.json")
        self.assertIn("/api/v1/{module}/demo", schema["paths"])
        self.assertEqual(self.call("/health")["module"], MODULE)
        self.assertTrue((BASE / "web/index.html").is_file())
