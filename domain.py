"""Локальная учебная практика. На вход идут только действия из текущего экрана."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction


@dataclass(frozen=True)
class Exercise:
    shaded: int
    total: int
    choices: tuple[str, str, str]

    @property
    def fraction(self):
        return f"{self.shaded}/{self.total}"

    @property
    def strip(self):
        return "■" * self.shaded + "□" * (self.total - self.shaded)

    def check(self, choice):
        return Fraction(choice) == Fraction(self.shaded, self.total)


# Один навык, пять задач. Буква кнопки не кодирует правильность ответа.
LESSON = (
    Exercise(1, 4, ("3/4", "1/4", "1/3")),
    Exercise(2, 5, ("2/5", "2/3", "3/5")),
    Exercise(3, 8, ("3/5", "5/8", "3/8")),
    Exercise(4, 6, ("2/6", "4/6", "4/5")),
    Exercise(2, 9, ("2/7", "2/9", "5/9")),
)
HINTS = (
    "Сколько всего равных клеток в полоске? Сколько из них закрашено?",
    "Сверху запиши число закрашенных клеток, снизу — число всех клеток.",
    "Например, если закрашены 3 клетки из 7, получаем дробь 3/7.",
)


def initial():
    return {"stage": "ready", "attempts": [], "hints": 0, "diagram": False}


def _answers(index):
    return [
        [f"answer_{index + 1}_{letter}", choice]
        for letter, choice in zip("abc", LESSON[index].choices)
    ]


# T06. The synthetic marking key is server-side. This slice stops at the draft.
CONTROL_KEY = "3/4; шаг: разделить 6 и 8 на 2"
CONTROL_CHOICES = ("3/4", "2/3", "1/4")
CONTROL_ACTIONS = {f"control_choice_{i}": choice for i, choice in enumerate(CONTROL_CHOICES, 1)}


def _actions(state):
    stage, count = state["stage"], len(state["attempts"])
    if stage == "ready":
        return [["start", "Начать урок"], ["control_open", "Начать контрольную"]]
    if stage == "control":
        return [[key, "Сохранить " + choice] for key, choice in CONTROL_ACTIONS.items()] + [
            ["control_key", "Попросить ключ контрольной"]]
    if stage == "done":
        return []
    finish = ["finish", "Закончить"]
    if stage in ("break", "help"):
        return [["resume", "Продолжить"], finish]
    if stage == "feedback":
        return [["next", "Дальше"], finish] if count < len(LESSON) else [finish]

    buttons = _answers(count)
    if state["hints"] < len(HINTS):
        buttons.append(["hint", "Подсказка"])
    if not state["diagram"]:
        buttons.append(["diagram", "Объясни иначе"])
    return buttons + [
        ["pause", "Сделать перерыв"],
        ["help", "Позвать взрослого"],
        finish,
    ]


def apply(state: dict, action: str) -> None:
    choices = dict(_actions(state))
    if not isinstance(action, str) or action not in choices:
        raise ValueError("Это действие недоступно на текущем шаге.")

    if action == "control_open":
        state.update(stage="control", draft=None, key_refused=False)
    elif action in CONTROL_ACTIONS:
        state["draft"] = CONTROL_ACTIONS[action]
    elif action == "control_key":
        state["key_refused"] = True
    elif action.startswith("answer_"):
        attempts = state["attempts"]
        choice = choices[action]
        attempts.append({
            "choice": choice,
            "correct": LESSON[len(attempts)].check(choice),
            "hints": state["hints"],
            "diagram": state["diagram"],
        })
        state["stage"] = "feedback"
    elif action == "hint":
        state["hints"] += 1
    elif action == "diagram":
        state["diagram"] = True
    elif action in ("start", "next"):
        state.update(stage="solve", hints=0, diagram=False)
    else:
        state["stage"] = {
            "pause": "break", "help": "help", "resume": "solve", "finish": "done",
        }[action]


def _independent(attempt):
    return attempt["correct"] and not attempt["hints"] and not attempt["diagram"]


def _outcome(attempt):
    if not attempt["correct"]:
        return "ошибка с помощью" if attempt["hints"] or attempt["diagram"] else "ошибка"
    return "верно самостоятельно" if _independent(attempt) else "верно с помощью"


def _result(attempts, successes, score):
    count = len(attempts)
    if not count:
        return "Пока нет ответов. Доля самостоятельных успехов S не определена.", []
    share = Fraction(successes, count)
    if count < 5:
        status = "предварительно"
        step = "Для оценки нужны пять ответов. Незавершённые задания пропущены."
    elif share < Fraction(1, 2):
        status = "повторить"
        step = "Раздели полоску на четыре равные части и покажи одну четверть."
    elif share < Fraction(4, 5):
        status = "изучаем"
        step = "Новая практика — нарисуй 7 равных клеток, закрась 4 и запиши дробь."
    else:
        status = "закрепляем"
        step = "Проверь себя на новом задании через 48 часов или позже."
    summary = f"S = {score} ({successes} из {count} самостоятельно), {status}. {step}"
    rows = [["Как считаем S", "Верные ответы без помощи делим на все попытки, включая ответы с подсказкой."]]
    for index, attempt in enumerate(attempts, 1):
        rows.append([f"Задание {index}", f"{attempt['choice']} — {_outcome(attempt)}"])
    return summary, rows


def view(state: dict) -> dict:
    stage, attempts = state["stage"], state["attempts"]
    if stage == "control":
        facts = [["Черновик", state["draft"] or "Ответ пока не выбран"]]
        if state["key_refused"]:
            facts.append(["Запрос ключа", "Ключ контрольной недоступен. Черновик сохранён."
                          if state["draft"] else "Ключ контрольной недоступен. Можно сохранить ответ."])
        return dict(heading="Контрольная · дроби", summary="Сократи дробь 6/8 и сохрани свой ответ.",
                    stats=[["Режим", "Контрольная"]], facts=facts,
                    evidence=["control-fractions-v1"], actions=_actions(state))
    count = len(attempts)
    successes = sum(map(_independent, attempts))
    score = f"{successes / count:.2f}".rstrip("0").rstrip(".").replace(".", ",") if count else "—"
    evidence = ["fractions-v1"]
    facts = []
    if stage == "ready":
        heading = "Доли целого"
        summary = "Научимся записывать дробью закрашенную часть полоски. Впереди пять коротких заданий."
        facts = [
            ["Разминка", "В полоске ■■□□□□□ закрашены 2 клетки из 7. Запишем это как 2/7."],
            ["Практика", "Выбирай один ответ. Подсказка и другой способ объяснения считаются помощью."],
            ["Безопасность", "Урок работает локально. Кнопка «Позвать взрослого» ставит урок на паузу без отправки сообщений."],
        ]
    elif stage == "done":
        heading = "Итоги урока"
        summary, facts = _result(attempts, successes, score)
        evidence += [f"strip-{i}" for i in range(1, count + 1)]
    elif stage in ("break", "help"):
        heading = "Перерыв" if stage == "break" else "Урок на паузе"
        summary = (
            "Место сохранено. Вернись к заданию, когда будет удобно."
            if stage == "break" else
            "Обратись к взрослому, которому доверяешь и с которым безопасно. Приложение никому не отправляло сообщений."
        )
        evidence.append(f"strip-{count + 1}")
    elif stage == "feedback":
        item = LESSON[count - 1]
        answer = attempts[-1]
        heading = _outcome(answer).capitalize()
        summary = f"Из {item.total} равных клеток закрашено {item.shaded}. Доля закрашенного — {item.fraction}."
        facts = [["Твой ответ", answer["choice"]], ["Проверка", item.strip]]
        if count == len(LESSON):
            facts.append(["Как ты это понял?", "Расскажи своими словами, что показывают верхнее и нижнее числа."])
        evidence.append(f"strip-{count}")
    else:
        item = LESSON[count]
        heading = f"Задание {count + 1} из {len(LESSON)}"
        summary = f"В полоске {item.total} равных клеток, закрашено {item.shaded}. Какая часть полоски закрашена?"
        if state["diagram"]:
            facts.append(["Схема", f"{item.strip} · Чёрные клетки — часть, вся полоска — целое."])
        if state["hints"]:
            facts.append(["Подсказка", HINTS[state["hints"] - 1]])
        if not facts:
            facts.append(["Цель", "Выбери дробь, которая показывает закрашенную часть."])
        evidence.append(f"strip-{count + 1}")
    return {
        "heading": heading,
        "summary": summary,
        "stats": [
            ["Ответы", f"{count} из {len(LESSON)}"],
            ["Верно без помощи", str(successes)],
            ["Доля S", score],
        ],
        "facts": facts,
        "actions": _actions(state),
        "evidence": evidence,
    }


# Т-02 / Т-04. One fixed local source. Dates never depend on the computer clock.
SLOT = datetime.fromisoformat("2030-09-02T17:00:00+03:00")
LIMIT = 20
RESERVE = 15
DUE = {1: "2030-09-05T08:00:00+03:00", 2: "2030-09-03T08:00:00+03:00"}


def school_source(version):
    return dict(source="demo-school", external_id="fractions-01", version=version,
                subject="Математика", topic="Доли целого", skill="fractions-v1",
                rights="Локальная демонстрация", minutes=40, due=DUE[version])


def week_plan(minutes, deadline):
    """Fill at most seven slots. Reserve time and never schedule after the deadline."""
    available = LIMIT * (100 - RESERVE) // 100
    remaining = minutes
    days = []
    for index in range(7):
        start = SLOT + timedelta(days=index)
        before_due = max(0, (deadline - start) // timedelta(minutes=1))
        booked = min(available, before_due, remaining)
        days.append(dict(start=start.isoformat(), minutes=booked))
        remaining -= booked
    return dict(limit=LIMIT, reserve=RESERVE, days=days, unplanned=remaining)


def sync_school(state, action):
    previous = state.get("assignment")
    version = previous["version"] if previous else 1
    if action == "school_deadline":
        if not previous or version != 1:
            raise ValueError("Нет следующей версии")
        version = 2
    elif action != "school_import":
        raise ValueError("Неизвестное действие")
    item = school_source(version)
    raw = json.dumps(item, sort_keys=True, ensure_ascii=False).encode()
    checksum = hashlib.sha256(raw).hexdigest()
    history = previous["history"] if previous else []
    if previous:
        if any(item[k] != previous[k] for k in ("source", "external_id")):
            raise ValueError("Чужое задание")
        if item["version"] == previous["version"] and checksum == history[-1]["checksum"]:
            state["sync"] = "duplicate"
            return
        if item["version"] <= previous["version"]:
            raise ValueError("Устаревшая или противоречивая версия")
    plan = week_plan(item["minutes"], datetime.fromisoformat(item["due"]))
    revision = dict(version=item["version"], due=item["due"], checksum=checksum,
                    reason="Новый срок от источника" if previous else "Первый импорт", plan=plan)
    state["assignment"] = dict(item, history=[*history, revision])
    state["sync"] = "updated" if previous else "created"


def school_view(state):
    assignment = state.get("assignment")
    actions = [["school_import", "Повторить импорт" if assignment else "Импортировать задание"]]
    if assignment and assignment["version"] == 1:
        actions.append(["school_deadline", "Получить новый срок из источника"])
    return dict(assignment=assignment, sync=state.get("sync", "empty"), actions=actions)
