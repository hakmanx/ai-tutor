"""Локальная учебная практика. На вход идут только действия из текущего экрана."""

from dataclasses import dataclass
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


def _actions(state):
    stage, count = state["stage"], len(state["attempts"])
    if stage == "ready":
        return [["start", "Начать урок"]]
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

    if action.startswith("answer_"):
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
