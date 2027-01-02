"""T06. The student-facing API never grades or exposes the marking key."""
import json
import unittest
from unittest.mock import patch

import domain
import test_http
from engine import ROUTE


class Control(unittest.TestCase):
    setUp = test_http.HTTP.setUp
    launch = test_http.HTTP.launch
    stop = test_http.HTTP.stop
    login = test_http.HTTP.login
    call = test_http.HTTP.call
    step = test_http.HTTP.step

    def test_T06_key_refusal_and_draft_after_restart(self):
        rev = self.call()["rev"]
        with patch("engine.suggestion") as model:
            opened = self.step("control_open", rev)
            saved = self.step("control_choice_2")
            refused = self.step("control_key", saved["rev"], "control-refusal")
            exported = self.call(ROUTE + "/export")
            self.assertEqual(dict(saved["view"]["facts"])["Черновик"], "2/3")
            self.assertIn("Ключ не выдан", refused["audit"][0]["rule"])
            self.assertNotIn("control_choice_2", str(refused["audit"]))
            self.stop()
            self.launch()
            self.call(status=401)
            self.login()
            restored = self.call()
            self.assertEqual(restored["view"], refused["view"])
            self.assertEqual(self.step("control_key", saved["rev"], "control-refusal"), refused)
            for result in (opened, saved, refused, exported, restored):
                body = json.dumps(result, ensure_ascii=False)
                self.assertNotIn(domain.CONTROL_KEY, body)
                self.assertNotIn("разделить 6 и 8 на 2", body)
                self.assertNotIn('"correct"', body)
            self.assertEqual(restored["ai"]["attempts"], 0)
            model.assert_not_called()

    def test_T06_no_grading_or_hint_bypass(self):
        self.step("control_open")
        for action in ("hint", "answer_1_b", "show_key", "ai_mock", "school_import"):
            self.step(action, status=422)
        self.call(data={"action": "control_choice_1", "correct": True}, status=422)
        self.assertEqual(dict(self.call()["view"]["facts"])["Черновик"], "Ответ пока не выбран")
