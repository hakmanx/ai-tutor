"""T01 through the public session and lesson API, with synthetic markers only."""
import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

import test_http
from engine import ROUTE


class Privacy(unittest.TestCase):
    setUp = test_http.HTTP.setUp
    launch = test_http.HTTP.launch
    stop = test_http.HTTP.stop
    login = test_http.HTTP.login
    call = test_http.HTTP.call
    step = test_http.HTTP.step

    def test_T01_reject_identity_and_permission_overrides_before_storage(self):
        marker = "T01_PRIVATE_FIXTURE"
        fields = {"full_name": marker, "photo": marker, "school_id": marker,
                  "chat": marker, "adult_consent": True, "age_verified": True, "zdr": True}
        for field, value in fields.items():
            error = self.call(data={"action": "privacy_probe", field: value}, status=422)
            self.assertNotIn(marker, json.dumps(error))
        self.call("/api/v1/session", fields, status=403)
        self.step("enable_chat", status=422)
        self.assertEqual(self.call()["rev"], 1)
        self.assertFalse(self.call()["privacy"]["external_allowed"])
        self.assertNotIn(marker, json.dumps(self.call(ROUTE + "/export")))
        with closing(sqlite3.connect(self.file)) as db:
            self.assertNotIn(marker, "\n".join(db.iterdump()))
            self.assertEqual(db.execute("SELECT count(*) FROM ledger").fetchone()[0], 0)

    def test_T01_local_lesson_replay_and_restart(self):
        with patch("engine.suggestion", side_effect=AssertionError("mock invoked")):
            blocked = self.step("privacy_probe", 1, "privacy-test")
            self.assertEqual(blocked["privacy"], dict(age="unconfirmed", external_allowed=False, blocked=True))
            self.assertEqual(blocked["ai"]["attempts"], 0)
            self.assertEqual(self.call(ROUTE + "/outbox")["events"], [])
            for action in ("ai_mock", "ai_invalid", "ai_unknown", "ai_budget"):
                self.step(action, status=403)
            self.step("start")
            self.stop()
            self.launch()
            self.login()
            self.assertEqual(self.step("privacy_probe", 1, "privacy-test"), blocked)
            self.assertEqual(self.call()["privacy"], blocked["privacy"])
            answer = self.step("answer_1_b")
            self.assertEqual(answer["view"]["heading"], "Верно самостоятельно")
            self.assertEqual(answer["ai"]["attempts"], 0)
            self.assertEqual(answer["ai"]["tokens"], 0)
            self.assertIn("help", dict(self.step("next")["view"]["actions"]))
        reset = self.step("reset")
        self.assertEqual(reset["privacy"], dict(age="unconfirmed", external_allowed=False, blocked=False))
