"""T02 and T07 through the same server and local fixture as the browser."""
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

import domain
import test_http
from engine import ROUTE


class School(TestCase):
    setUp = test_http.HTTP.setUp
    launch = test_http.HTTP.launch
    stop = test_http.HTTP.stop
    login = test_http.HTTP.login
    call = test_http.HTTP.call
    step = test_http.HTTP.step

    def test_T02_independent_imports_and_restart(self):
        self.step("start")
        lesson = self.step("answer_1_b")["view"]
        a = self.step("school_import")["school"]
        self.assertEqual(a["sync"], "created")
        first = a["assignment"]
        repeated = self.step("school_import")["school"]
        self.assertEqual(repeated["sync"], "duplicate")
        self.assertEqual(first, repeated["assignment"])
        self.assertEqual(len(first["history"]), 1)
        plan = first["history"][0]["plan"]
        self.assertEqual([x["minutes"] for x in plan["days"]], [17, 17, 6, 0, 0, 0, 0])
        changed = self.step("school_deadline")
        self.assertEqual(changed["view"], lesson)
        task = changed["school"]["assignment"]
        self.assertEqual(task["external_id"], first["external_id"])
        self.assertEqual(task["minutes"], 40)
        old, new = task["history"]
        self.assertEqual(old, first["history"][0])
        self.assertNotEqual(old["checksum"], new["checksum"])
        self.assertEqual([old["due"], new["due"]], [domain.DUE[1], domain.DUE[2]])
        self.assertEqual(changed["audit"][0]["action"], "school_deadline")
        self.stop()
        self.launch()
        self.login()
        self.assertEqual(self.call()["school"], changed["school"])
        self.assertEqual(self.step("school_import")["school"]["assignment"], task)
        self.assertEqual(len(self.call(ROUTE + "/outbox")["events"]), 1)

    def test_T07_budget_and_deadline_without_ai(self):
        self.step("ai_offline")
        self.step("school_import")
        data = self.step("school_deadline")
        self.assertEqual(data["ai"]["attempts"], 0)
        task = data["school"]["assignment"]
        plan = task["history"][-1]["plan"]
        self.assertEqual((plan["limit"], plan["reserve"]), (20, 15))
        self.assertEqual([x["minutes"] for x in plan["days"]], [17] + [0] * 6)
        self.assertEqual(plan["unplanned"], 23)
        self.assertEqual(task["due"], "2030-09-03T08:00:00+03:00")
        for action in ("extend_deadline", "raise_limit", "school_deadline"):
            self.step(action, status=422)
        self.assertEqual(self.call()["school"], data["school"])

    def test_T07_partial_and_expired_slots(self):
        for delta, booked in ((-1, 0), (0, 0), (5, 5), (20, 17)):
            plan = domain.week_plan(40, domain.SLOT + timedelta(minutes=delta))
            self.assertEqual(plan["unplanned"], 40 - booked)
            self.assertEqual(sum(x["minutes"] for x in plan["days"]), booked)

    def test_T02_bad_sequence_session_and_fields(self):
        self.step("school_deadline", status=422)
        self.call(data={"action": "school_import"}, status=401, **{"X-Session": ""})
        for field in ("due", "minutes", "source", "role"):
            self.call(data={"action": "school_import", field: "override"}, status=422)
        self.assertIsNone(self.call()["school"]["assignment"])

    def test_T02_transport_replay_and_stale_request(self):
        result = self.step("school_import", 1, "import-test")
        self.assertEqual(self.step("school_import", 1, "import-test"), result)
        self.step("school_deadline", 1, "import-test", status=409)
        self.step("school_deadline", 1, status=409)
        self.assertEqual(self.call()["rev"], 2)
        self.assertIsNone(self.step("reset")["school"]["assignment"])

    def test_T02_reject_foreign_stale_or_inconsistent_source(self):
        self.step("school_import")
        before = self.step("school_deadline")["school"]
        for change in ({"source": "other"}, {"external_id": "other"},
                       {"version": 1}, {"minutes": 99}):
            with patch.object(domain, "school_source", return_value=domain.school_source(2) | change):
                self.step("school_import", status=422)
            self.assertEqual(self.call()["school"], before)
