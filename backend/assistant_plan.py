"""Compose an answer from a model-selected plan over immutable server facts."""
import json
import re
import unicodedata

TITLES = {
    "navigation": ("Как это сделать", "Порядок действий", "Где искать на сайте"),
    "guidance": ("Что важно знать", "Что сделать дальше", "Коротко по ситуации"),
    "policy": ("Условия учебной карточки", "Что следует из учебных правил", "Ответ по данным проекта"),
    "calculation": ("Результат учебного расчёта", "Как читать этот расчёт", "Расчёт по учебным правилам"),
    "weather": ("Что показывает прогноз", "Как читать погодную оценку", "Погода по выбранному рейсу"),
}


def prepare_answer_plan(kind, text):
    statements = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]
    if kind == "navigation":
        nav_split = r", (?=(?:затем |далее )?(?:укажите|измените|нажмите|откройте|выберите|подтвердите)\b)"
        statements = [part.strip() for item in statements for part in re.split(nav_split, item) if part.strip()]
    return {
        "headings": list(TITLES[kind]),
        "facts": [{"id": index, "text":statement} for index,statement in enumerate(statements,1)],
    }


def _plain_heading(value):
    return unicodedata.normalize("NFKC", value).strip().strip(".:").casefold()


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate fields")
    return result


def compose_answer(plan, draft):
    """Return verified text and a non-sensitive reason; no new content or IDs."""
    if not isinstance(draft, str) or not draft.strip():
        return None, "empty"
    if len(draft) > 4000:
        return None, "syntax"
    candidate = draft.strip()
    if candidate.startswith(chr(96) * 3):
        fenced = re.fullmatch(r"\x60{3}(?:json)?\s*(\{[\s\S]*\})\s*\x60{3}", candidate, re.I)
        if not fenced:
            return None, "syntax"
        candidate = fenced.group(1)
    if not candidate.startswith("{"):
        return None, "plain"
    try:
        structured = json.loads(candidate,object_pairs_hook=_unique_object)
    except (ValueError, TypeError):
        return None, "syntax"
    if type(structured) is not dict or set(structured) not in (
        {"heading", "layout", "groups"}, {"heading", "layout", "grouping"}
    ):
        return None, "schema"
    heading = structured["heading"]
    layout = structured["layout"]
    if layout not in ("steps", "paragraphs"):
        return None, "schema"
    offered = plan["headings"]
    if type(heading) is int and 1 <= heading <= len(offered):
        title = offered[heading - 1]
    elif isinstance(heading, str):
        title = next((item for item in offered if _plain_heading(item) == _plain_heading(heading)), None)
        if title is None:
            return None, "schema"
    else:
        return None, "schema"
    if "grouping" in structured:
        grouping = structured["grouping"]
        if grouping not in ("separate", "paired"):
            return None, "schema"
        ids = [item["id"] for item in plan["facts"]]
        size = 2 if grouping == "paired" and len(ids) > 2 else 1
        groups = [ids[i:i+size] for i in range(0,len(ids),size)]
    else:
        groups = structured["groups"]
    if type(groups) is not list or not groups or len(groups) > len(plan["facts"]) or any(
        type(group) is not list or not group or any(type(identifier) is not int for identifier in group)
        for group in groups
    ):
        return None, "schema"
    facts = {item["id"]:item["text"] for item in plan["facts"]}
    if [i for group in groups for i in group] != list(facts):
        return None, "facts"
    if len(groups) < 2:
        # A heading plus the original single fact is not a meaningful rewrite.
        return None, "no_composition"
    def sentence(text):
        return text[:1].upper() + text[1:] + ("" if text.endswith((".", "!", "?")) else ".")
    blocks = [" ".join(sentence(facts[identifier]) for identifier in group) for group in groups]
    if layout == "steps" and len(blocks) > 1:
        rendered = title + ":\n" + "\n".join(f"{index}. {block}" for index,block in enumerate(blocks,1))
    else:
        rendered = title + "\n\n" + "\n\n".join(blocks)
    return rendered, None
