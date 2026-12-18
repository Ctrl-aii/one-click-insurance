"""Ask GigaChat to explain a server-confirmed answer, without user text or tools."""
from difflib import SequenceMatcher
import re

from backend.gigachat_client import GigaChatError, bounded_model_turn, _agent_answer_error, explain_confirmed_answer
from backend.product_rules import product_facts
from backend.assistant_plan import compose_answer, prepare_answer_plan


NAVIGATION = "navigation"
GUIDANCE = "guidance"
POLICY = "policy"
CALCULATION = "calculation"
WEATHER = "weather"
TOPICS = {
    NAVIGATION: "официальная навигация в приложении",
    GUIDANCE: "практические шаги по поездке",
    POLICY: "проверенные условия и цены учебных карточек",
    CALCULATION: "результат учебного калькулятора",
    WEATHER: "интерпретация показанного прогноза, не статус рейса",
}
VALUES = re.compile(r"\d+(?:[\s,.‑:+–-]*\d+)*\s*(?:₽|€|мин\w*|час\w*|\bч\b|\bм\b|UTC)?|[₽€]|«[^»\n]+»", re.I)
QUALIFIERS = re.compile(
    r"\b(?:не|нет|нельзя|без|если|только|лишь|до|после|перед|при|вместо|пока|от|"
    r"больше|меньше|свыше|включительно|строго|условн\w*|предварительн\w*|"
    r"учебн\w*|демо\w*|подтвер\w*|гарант\w*|отмен\w*|задерж\w*)\b", re.I)
TOKEN = re.compile(r"[a-zа-яё]+|\d+", re.I)
BAD_FORMAT = re.compile(r"<[^>]*>|https?://|www\.|@|[{}\[\]\x60]", re.I)


def _sentences(text):
    return [p.strip(" -•\t") for p in re.split(r"(?<=[.!?])\s+|\n+", text) if p.strip(" -•\t")]


def _key(text):
    return text.casefold().replace("ё","е")


def _items(pattern, text):
    return [re.sub(r"\s+", " ", _key(x)).strip() for x in pattern.findall(text)]


def _verified_rewrite(reference, draft):
    if not isinstance(draft, str):
        return None
    draft = draft.strip()
    if not draft or len(draft) > min(2600, int(1.27 * len(reference) + 45)) or BAD_FORMAT.search(draft):
        return None
    left, right = _sentences(reference), _sentences(draft)
    if len(left) != len(right):
        return None
    for fact, sentence in zip(left, right):
        # Preserve the order of names, values and qualifiers within each sentence:
        # swapping "50 €" and "0 €" is not a valid paraphrase.
        if _items(VALUES, fact) != _items(VALUES, sentence) or _items(QUALIFIERS, fact) != _items(QUALIFIERS, sentence):
            return None
        a, b = TOKEN.findall(_key(fact)), TOKEN.findall(_key(sentence))
        vocab = set(a)
        if any(word not in vocab and word not in {"затем","далее","сначала","также","это","так","можно","нужно","здесь","снова"}
               and not (len(word) >= 6 and any(len(term) >= 6 and word[:6] == term[:6] for term in vocab))
               for word in b):
            return None
        if SequenceMatcher(None, a, b, autojunk=False).ratio() < .78:
            return None
    return draft


@bounded_model_turn
def render_public_answer(packet, kind, *, consent, configured, admit, caller):
    """Only pass server-authored public text from explicitly allowed call sites."""
    if kind not in TOPICS or not consent or not configured():
        return packet
    if not admit(caller):
        return {**packet, "mode":"FALLBACK", "mode_reason":"budget_limit"}
    plan = prepare_answer_plan(kind,packet["answer"])
    try:
        draft = explain_confirmed_answer(TOPICS[kind], packet["answer"], plan=plan)
        formatted, problem = compose_answer(plan,draft)
        if not formatted and problem in {"syntax", "schema"} and admit(caller):
            draft = explain_confirmed_answer(TOPICS[kind], packet["answer"], plan=plan, repair=True)
            formatted, problem = compose_answer(plan,draft)
    except (GigaChatError, TimeoutError):
        return {**packet, "mode":"FALLBACK", "mode_reason":"provider_unavailable"}
    if formatted:
        return {**packet,"answer":formatted,"mode":"GIGACHAT","mode_reason":"provider_grounded_plan"}
    # Preserve valid plain explanations when they differ from the local answer.
    # Never count an echo or any malformed plan as model composition.
    if problem != "plain" or TOKEN.findall(_key(draft)) == TOKEN.findall(_key(packet["answer"])):
        return {**packet, "mode":"FALLBACK", "mode_reason":"validation"}
    verified = _verified_rewrite(packet["answer"], draft)
    calc = packet.get("calculation")
    if kind == CALCULATION and isinstance(draft, str) and calc and calc.get("product_id"):
        # The established monetary validator also permits equivalent notation
        # such as "4 часа" instead of "4 ч". No tool or model fact is substituted.
        facts = product_facts(calc["product_id"])
        summary_question = "Объясни результат учебного калькулятора."
        if 0 < len(draft.strip()) < 2600 and not BAD_FORMAT.search(draft) and not _agent_answer_error(
            summary_question, draft, [], facts, calc, calc
        ):
            verified = draft.strip()
    if not verified:
        return {**packet, "mode":"FALLBACK", "mode_reason":"validation"}
    # Amounts, citations and statuses remain the original server result.
    return {**packet,"answer":verified,"mode":"GIGACHAT","mode_reason":"provider_grounded"}
