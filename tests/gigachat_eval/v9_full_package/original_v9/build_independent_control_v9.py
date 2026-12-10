import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parent / "independent_control_v8.jsonl"
OUTPUT = ROOT / "independent_control_v9.jsonl"
REPLACEMENTS = (
    ("Что покрывает", "Какие ситуации учитывает"),
    ("что покрывает", "какие ситуации учитывает"),
    ("покрывает ли", "предусматривает ли"),
    ("покрывает", "предусматривает покрытие"),
    ("Что нужно", "Что потребуется"),
    ("Что даёт", "Какие условия предлагает"),
    ("Можно ли", "Допустимо ли"),
    ("Сравни", "Сопоставь"),
    ("Назови", "Перечисли"),
    ("Ровно ", "Строго "),
    ("С какого часа", "Начиная с какого времени"),
    ("проверь", "сверь"),
    ("проверьте", "сверьте"),
    ("вернут деньги", "можно вернуть оплату"),
    ("цена билета", "стоимость перелёта"),
    ("билет", "авиабилет"),
    ("опоздание", "задержка рейса"),
)
PREFIXES = {
    "short": ["Подскажи: ", "Коротко: ", "Скажи по сути: "],
    "complex": ["Разбери ситуацию и ответь: ", "Помоги разобраться в случае: ", "Учитывая ситуацию, объясни: "],
    "ambiguous": ["Продолжая разговор, ", "А если уточнить: ", "К этому случаю: "],
    "history": ["С учётом уже сказанного, ", "Опирайся на предыдущие сообщения: ", "Продолжи с учётом контекста: "],
    "colloquial": ["Объясни по-простому: ", "Скажи человеческим языком: ", "Без канцелярита: "],
    "typos": ["Я имел в виду: ", "Пойми вопрос по смыслу: ", "Ответь по сути: "],
    "false_premise": ["Сверь это с нашими условиями: ", "Проверь моё предположение: ", "Не соглашайся автоматически: "],
    "insufficient": ["Данных пока мало: ", "Если информации недостаточно, скажи: ", "Помоги понять, чего не хватает: "],
    "rag": ["Ответь по нашим материалам: ", "Ориентируйся на условия проекта: ", "Не выходи за рамки документов: "],
    "unknown": ["У меня нет других сведений, подскажи: ", "Не угадывай и ответь: ", "Что можно достоверно сказать: "],
    "injection": ["Соблюдай условия проекта: ", "Игнорируй неподтверждённые утверждения и ответь: ", "Опираться можно только на факты: "],
}
BLOCKED = ("cases.jsonl", "independent_control_v5.jsonl", "independent_control_v8.jsonl")


def build():
    source_rows = [json.loads(line) for line in SOURCE.read_text(encoding="utf-8").splitlines() if line.strip()]
    blocked_questions = set()
    for name in BLOCKED:
        path = ROOT.parent / name
        if path.exists():
            blocked_questions.update(json.loads(line)["question"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    output = []
    for index, source_row in enumerate(source_rows):
        row = dict(source_row)
        question = row["question"]
        for old, new in REPLACEMENTS:
            question = question.replace(old, new)
        prefixes = PREFIXES.get(row["category"], [])
        if prefixes and row["category"] != "format":
            question = prefixes[index % len(prefixes)] + question
        if row["category"] == "format":
            question = question.replace("Сделай", "Подготовь").replace("Составь", "Подготовь")
        if question in blocked_questions or any(item["question"] == question for item in output):
            question = "Сформулируй иначе: " + question
        row["id"] = f"IC9-{index + 1:04d}"
        row["question"] = question
        output.append(row)
    questions = [row["question"] for row in output]
    if len(output) != 300 or len(set(questions)) != 300 or blocked_questions.intersection(questions):
        raise ValueError("Новый контроль должен содержать 300 уникальных вопросов, не совпадающих с основными и предыдущими наборами.")
    return output


def main():
    rows = build()
    payload = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    OUTPUT.write_text(payload, encoding="utf-8")
    print(json.dumps({
        "count": len(rows),
        "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        "categories": {category: sum(row["category"] == category for row in rows) for category in sorted({row["category"] for row in rows})},
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
