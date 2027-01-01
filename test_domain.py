"""Проверки G1.01 на встроенных учебных заданиях без сети и ключей."""

import json
import unittest
from fractions import Fraction

import domain


class LessonTests(unittest.TestCase):
    def setUp(self):
        self.state = domain.initial()

    def play(self, *actions):
        for action in actions:
            screen = domain.view(self.state)
            self.assertIn(action, dict(screen["actions"]))
            domain.apply(self.state, action)
            # Каждое действие должно пережить запись в хранилище и чтение.
            self.state = json.loads(json.dumps(self.state))
        return domain.view(self.state)

    def rejected(self, *actions):
        before = json.dumps(self.state)
        for action in actions:
            with self.subTest(action=action), self.assertRaises(ValueError):
                domain.apply(self.state, action)
            self.assertEqual(before, json.dumps(self.state))

    def first_three(self):
        self.play("start", "answer_1_b", "next", "answer_2_a", "next", "answer_3_c", "next")

    def test_T03_three_independent_one_helped_one_mistake(self):
        self.first_three()
        before = self.play("hint")
        self.assertEqual("Перерыв", self.play("pause")["heading"])
        self.rejected("answer_4_b", "next", "hint")
        self.assertEqual(before, self.play("resume"))
        self.assertEqual("Верно с помощью", self.play("answer_4_b")["heading"])
        self.assertEqual("Ошибка", self.play("next", "answer_5_c")["heading"])
        result = self.play("finish")
        self.assertIn("S = 0,6", result["summary"])
        self.assertIn("Новая практика", result["summary"])
        self.assertEqual("3", dict(result["stats"])["Верно без помощи"])
        self.assertEqual("4/6 — верно с помощью", dict(result["facts"])["Задание 4"])
        self.assertEqual("5/9 — ошибка", dict(result["facts"])["Задание 5"])

    def test_T04_four_successes_need_delayed_check(self):
        self.first_three()
        result = self.play("answer_4_b", "next", "answer_5_c", "finish")
        self.assertIn("S = 0,8", result["summary"])
        self.assertIn("закрепляем", result["summary"])
        self.assertIn("48 часов", result["summary"])
        self.assertNotIn("устойчиво", result["summary"])

    def test_all_correct_still_requires_follow_up(self):
        self.first_three()
        result = self.play("answer_4_b", "next", "answer_5_b", "finish")
        self.assertEqual("1", dict(result["stats"])["Доля S"])
        self.assertIn("закрепляем", result["summary"])

    def test_low_score_prompts_review(self):
        result = self.play(
            "start", "answer_1_a", "next", "answer_2_b", "next",
            "answer_3_b", "next", "answer_4_a", "next", "answer_5_a", "finish",
        )
        self.assertEqual("0", dict(result["stats"])["Доля S"])
        self.assertIn("повторить", result["summary"])

    def test_no_attempts_score_is_undefined(self):
        result = self.play("start", "hint", "finish")
        self.assertEqual("—", dict(result["stats"])["Доля S"])
        self.assertIn("не определена", result["summary"])
        self.assertEqual([], self.state["attempts"])

    def test_incomplete_is_provisional_and_skips_do_not_count(self):
        result = self.play("start", "answer_1_b", "next", "diagram", "finish")
        self.assertIn("предварительно", result["summary"])
        self.assertEqual("1", dict(result["stats"])["Доля S"])
        self.assertEqual("1 из 5", dict(result["stats"])["Ответы"])

    def test_hints_and_diagram_are_help_for_current_task_only(self):
        self.play("start", "hint", "hint", "hint")
        self.rejected("hint")
        self.assertEqual("Верно с помощью", self.play("answer_1_b")["heading"])
        step = self.play("next", "diagram")
        self.assertIn("■■□□□", dict(step["facts"])["Схема"])
        self.rejected("diagram")
        self.assertEqual("Верно с помощью", self.play("answer_2_a")["heading"])
        step = self.play("next", "answer_3_c")
        self.assertEqual("Верно самостоятельно", step["heading"])
        self.assertEqual("1", dict(step["stats"])["Верно без помощи"])

    def test_call_for_help_stops_the_exercise(self):
        before = self.play("start")
        pause = self.play("help")
        self.assertIn("никому не отправляло", pause["summary"])
        self.rejected("answer_1_b")
        self.assertEqual(before, self.play("resume"))

    def test_rejects_stale_answers_unsupported_actions_and_free_text(self):
        self.rejected("answer_1_b", "set_role", "show_key", "photo", "reset", "admin", [], None)
        self.play("start")
        self.rejected("finish now", "answer_3_b", "start", "resume", "import")
        self.play("answer_1_b")
        self.rejected("answer_1_b", "answer_1_c", "hint")
        self.play("next")
        self.rejected("answer_1_b")
        self.play("finish")
        self.rejected("next", "start", "answer_2_a", "finish")

    def test_fixtures_are_distinct_and_have_one_exact_solution_each(self):
        self.assertEqual(5, len({exercise.fraction for exercise in domain.LESSON}))
        for exercise in domain.LESSON:
            options = set(map(Fraction, exercise.choices))
            self.assertEqual(3, len(options))
            self.assertIn(Fraction(exercise.shaded, exercise.total), options)
        self.assertTrue(domain.LESSON[3].check("2/3"))

    def test_contract_no_answer_flags_or_future_question_keys(self):
        for step in ((), ("start",), ("hint",), ("pause",), ("resume",), ("answer_1_b",), ("finish",)):
            result = self.play(*step)
            self.assertEqual({"heading", "summary", "stats", "facts", "actions", "evidence"}, set(result))
            self.assertTrue(result["evidence"])
            self.assertNotIn("answer_2", json.dumps(result))
            self.assertNotIn("correct", json.dumps(result))
            for section in ("stats", "facts", "actions"):
                for key, value in result[section]:
                    self.assertIsInstance(key, str)
                    self.assertIsInstance(value, str)
                    if section == "actions":
                        self.assertRegex(key, r"^[a-z][a-z0-9_]{0,39}$")


if __name__ == "__main__":
    unittest.main()
