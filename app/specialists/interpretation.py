"""Bounded user assumptions and repeatable topics. No model-generated parameters."""

import re
from decimal import Decimal
from enum import StrEnum


class Topic(StrEnum):
    SUPPORT_TARGET = "high priority support target"
    TRIAGE = "stock mismatch support triage"
    APPROVAL = "outbound updates require human approval"
    RETENTION = "ticket retention period"
    ESCALATION = "overdue ticket escalation"
    MEETINGS = "meeting minutes"
    TICKET_HISTORY = "ticket history"
    AGREEMENTS = "agreement history"
    DEMAND = "demand scenario"
    REPORT = "weekly report"
    REPORT_STATUS = "weekly report status"
    REPORT_TICKETS = "weekly report tickets"
    REPORT_VELOCITY = "weekly report velocity"
    PROJECT_VELOCITY = "project velocity"
    PROJECT_STATUS = "project status"
    PROJECT_CAPACITY = "project capacity"
    PROJECT_BLOCKERS = "project blockers"
    LEAD_CHOICE = "choose lead time"
    SUPPLIER_LEAD = "supplier lead time"
    PROJECT_LEAD = "project lead time"


def lead_topic(text: str, previous: list[str], selected: dict[str, str], *, pending: bool) -> Topic | None:
    """Only a recognized, single-subject follow-up may inherit the earlier client."""
    phrase = without_selectors(text)
    phrase = re.sub(r"^(?:and |what about |how about |please |i meant? )", "", phrase)
    phrase = re.sub(r"^(?:show(?: me)? |what is |what s |how long is )?(?:the )?", "", phrase)
    phrase = re.sub(r"(?: (?:for|at|of|in|on|please|instead|the))+$", "", phrase)
    domain = {
        "supplier": Topic.SUPPLIER_LEAD,
        "supplier delivery": Topic.SUPPLIER_LEAD,
        "inventory": Topic.SUPPLIER_LEAD,
        "vendor": Topic.SUPPLIER_LEAD,
        "project": Topic.PROJECT_LEAD,
        "project completion": Topic.PROJECT_LEAD,
        "task": Topic.PROJECT_LEAD,
        "projects": Topic.PROJECT_LEAD,
    }
    if pending and phrase in domain:
        return domain[phrase]
    if pending and not phrase and ("sku_id" in selected) != ("project_id" in selected):
        return Topic.SUPPLIER_LEAD if "sku_id" in selected else Topic.PROJECT_LEAD
    if not re.search(r"\blead times?\b", phrase):
        return None
    subject = re.sub(r"\blead times?\b(?: for (?:the )?)?", "", phrase).strip()
    if subject in domain:
        return domain[subject]
    if subject:
        raise ValueError("For lead time, specify one authorized project or one SKU and location.")
    explicit = set()
    if re.search(r"\bsku[- ]?\d+\b", text):
        explicit.add("inventory")
    if re.search(r"\bproject[- ]?\d+\b", text):
        explicit.add("projects")
    scoped = {name for name, key in (("inventory", "sku_id"), ("projects", "project_id")) if key in selected}
    choices = explicit or (
        scoped if len(scoped) == 1 else set(previous).intersection({"inventory", "projects"})
    )
    return domain[choices.pop()] if len(choices) == 1 else Topic.LEAD_CHOICE


_GENERIC_WORDS = frozenset(
    (
        "a an and any are can could do does for have has how i in is it its me my of on our please "
        "show s tell that the their them these they this those to us was we what when where which "
        "who why will would you your available current done doing enough exposure finish going "
        "left long many much now number progress ready remaining risk soon start status take "
        "taking time total update yet"
    ).split()
)


def missing_subject(text: str) -> bool:
    """Do not let a classifier choose a department from pronouns and generic measures."""
    words = set(without_selectors(text).split())
    return bool(words) and words <= _GENERIC_WORDS


def repeat_for_portfolio(text: str) -> bool:
    """Only an explicit request for the whole client may widen a project follow-up."""
    return bool(
        re.fullmatch(
            r"(?:(?:what about|how about|and|same for|show me) )?(?:all (?:the )?projects|(?:the )?whole client)",
            text.strip(),
        )
    )


def project_topic(text: str, *, scoped: bool) -> Topic | None:
    """Recognize complete project questions after removing only resolved selectors."""
    if re.search(r"\b(?:ticket|sku|location)[- ]?\d+\b", text):
        return None
    text = without_selectors(text)
    text = re.sub(r"^(?:and |what about |how about |please )", "", text)
    text = re.sub(r" (?:for|on|in|at)(?: the)?(?: project)?$", "", text)
    subject = re.sub(r"^(?:show(?: me)? |explain |list |what is |what s )", "", text)
    subject = re.sub(r"^(?:the |our |its |this |that )", "", subject)
    if re.fullmatch(r"(?:project |sprint )?(?:velocit(?:y|ies)|points per sprint)(?: by project)?", subject):
        return Topic.PROJECT_VELOCITY
    if re.fullmatch(
        r"(?:project )?(?:blockers|blocked tasks)|(?:which|how many) tasks are blocked"
        r"|which projects have (?:blockers|blocked tasks)|(?:blocking|blocked on) (?:it|this project)",
        subject,
    ):
        return Topic.PROJECT_BLOCKERS
    if re.fullmatch(
        r"project (?:status|health|rating|risks?|rag(?: rating)?)"
        r"|which projects (?:are (?:at risk|red|amber|green)|need attention)",
        subject,
    ):
        return Topic.PROJECT_STATUS
    if re.fullmatch(
        r"(?:(?:do we have|is there) (?:a )?)?project capacity(?: gaps?| shortfalls?)?"
        r"|which projects (?:have (?:capacity gaps?|a capacity shortfall)|are short (?:on|of) (?:hours|capacity))",
        subject,
    ):
        return Topic.PROJECT_CAPACITY
    if scoped:
        if re.fullmatch(
            r"(?:status|health|rating|rag(?: status| rating)?|risk score)"
            r"|why (?:is|are) (?:(?:it|this|that|they|the project|this project) )?(?:red|amber|green|at risk)",
            subject,
        ):
            return Topic.PROJECT_STATUS
        if re.fullmatch(
            r"capacity(?: gaps?| shortfalls?)?|how many hours (?:are we short|short are we|are missing|do we need)"
            r"|(?:do we|does it) have enough (?:capacity|hours)|is there enough capacity",
            subject,
        ):
            return Topic.PROJECT_CAPACITY
    return None


def report_topic(text: str, *, continuing: bool) -> Topic | None:
    """Only complete, recognized follow-ups can refer to the previous weekly report."""
    if re.search(r"\b(?:ticket|sku|location)[- ]?\d+\b", text):
        return None
    text = without_selectors(text)
    text = re.sub(r"^(?:and |what about |how about |please )", "", text)
    text = re.sub(r" (?:for|on|at)(?: the)?(?: project)?$", "", text)
    if re.fullmatch(
        r"(?:(?:show(?: me)?|prepare|create|write|generate|draft) )?(?:a |the )?(?:draft )?"
        r"(?:(?:weekly|status) report|weekly (?:client|customer) (?:update|report)|client weekly (?:update|report))",
        text,
    ):
        return Topic.REPORT
    if not continuing:
        return None
    text = re.sub(r" (?:in|from) (?:the|this|that) (?:weekly )?report$", "", text)
    if re.fullmatch(r"(?:show(?: me)? |repeat )?(?:the |that |this )?(?:draft|report)", text):
        return Topic.REPORT
    if re.fullmatch(
        r"why(?: is (?:it|this|that|the project|the status) (?:red|amber|green))?"
        r"|(?:(?:show(?: me)?|explain|what is|what s) )?(?:the )?(?:project )?"
        r"(?:rag(?: status| rating)?|status|risk score|capacity(?: gap| shortfall)?)"
        r"|(?:do we have|is there) enough (?:assigned )?(?:capacity|hours)",
        text,
    ):
        return Topic.REPORT_STATUS
    if re.fullmatch(
        r"(?:(?:show(?: me)?|list|explain) )?(?:the )?(?:overdue |support )?tickets"
        r"|which (?:tickets |ones )?are overdue"
        r"|how many(?: tickets| ones)? (?:are |were )?(?:overdue|open|due on the snapshot date)"
        r"|how many (?:tickets )?(?:were )?opened (?:in |over )?(?:the )?last (?:7|seven) days",
        text,
    ):
        return Topic.REPORT_TICKETS
    if re.fullmatch(r"(?:(?:show(?: me)?|explain|what is|what s) )?(?:the )?(?:sprint )?velocity", text):
        return Topic.REPORT_VELOCITY
    return None


def faq_topic(text: str) -> Topic | None:
    """Match complete questions after authorized names and selectors have been resolved."""
    text = without_selectors(text)
    text = re.sub(r"^(?:and |what about |how about )", "", text)
    text = re.sub(r" (?:for|at|under|in)(?: the)?(?: contract| agreement| sop)?$", "", text)
    if re.fullmatch(
        r"(?:(?:what is (?:the )?|show (?:me )?(?:the )?)?(?:support )?ticket retention (?:policy|period)"
        r"|how long (?:do|should|must) we (?:keep|retain) (?:support )?tickets)",
        text,
    ):
        return Topic.RETENTION
    if re.fullmatch(
        r"(?:(?:what is (?:the )?)?overdue ticket escalation(?: policy)?"
        r"|(?:where|to whom|how) (?:do|should) we escalate (?:an )?overdue tickets?)",
        text,
    ):
        return Topic.ESCALATION
    if re.fullmatch(
        r"(?:(?:(?:what(?: is| s)?|show me|tell me) )?(?:the )?(?:contract )?high priority "
        r"(?:support |ticket )?(?:response time|response target|support target|target|sla)(?: is recorded)?"
        r"|how (?:fast|quickly|soon) (?:must|should|do) we respond to (?:a )?high priority (?:tickets?|requests?)"
        r"|(?:what is the )?(?:response time|sla|support target) for (?:a )?high priority (?:tickets?|requests?))",
        text,
    ):
        return Topic.SUPPORT_TARGET
    if re.fullmatch(
        r"(?:how (?:do|should|can) (?:i|we) (?:handle|triage|investigate) (?:a )?stock mismatch"
        r"|(?:what is the |show me the )?(?:sop for (?:a )?stock mismatch|stock mismatch (?:triage|sop)))",
        text,
    ):
        return Topic.TRIAGE
    if re.fullmatch(
        r"(?:do (?:outbound|client|outbound client) updates (?:need|require) (?:human )?approval"
        r"|is (?:human )?approval (?:needed|required) for (?:outbound|client|outbound client) updates)",
        text,
    ):
        return Topic.APPROVAL
    return None


def without_selectors(text: str) -> str:
    return " ".join(re.sub(r"\b(?:client|project|sku|location|ticket)[- ]?\d+\b", " ", text).split())


_UP = r"increases?|rises?|grows?|jumps?|surges?|spikes?|up|higher|more|growth"
_DOWN = r"decreases?|drops?|falls?|declines?|down|lower|less|reduction"
_PERCENT = re.compile(r"(?<![\w.,+\-])([+\-]?)\s*(\d{1,3}(?:\.\d{1,4})?)\s*(?:%|percent\b)")
_CHANGE = re.compile(
    r"\bdemand\s+(?:is\s+)?%\s+(?P<relative>higher|lower)\b"
    rf"|\bdemand\s+(?:(?:is|goes|will|would)\s+)?(?:(?P<after>{_UP}|{_DOWN})\s+(?:by\s+)?)?%"
    rf"|%(?:\s+|-)(?P<before>{_UP}|{_DOWN})\s+(?:in\s+)?demand\b"
    rf"|%(?:\s+|-)demand\s+(?P<last>{_UP}|{_DOWN})\b"
    r"|%\s+demand(?:\s+change)?\b"
    r"|\bdemand\s+changes?\s+by\s+%"
    rf"|\b(?P<first>{_UP}|{_DOWN})\s+(?:in\s+)?demand\s+(?:(?:by|of)\s+)?%"
)
_HELP = (
    "Give one relative demand change between -50% and +100%, for example 'demand rises by 20%' "
    "or 'demand -10%'. The scenario covers 14 days."
)


def parse_demand(message: str, *, continuing_scenario: bool = False) -> tuple[float | None, str]:
    """Preserve signs and decimal points before entity normalization strips punctuation."""
    text = message.casefold().replace("−", "-")
    if continuing_scenario:
        repeat = re.fullmatch(
            r"\s*(?:and|what about|how about)\s+([+\-]?\d+(?:\.\d+)?\s*(?:%|percent))\s*\??\s*", text
        )
        if repeat:
            text = "demand " + repeat[1]
    percentages = re.findall(r"%|\bpercent(?:age)?\b|(?<=\d)percent\b", text)
    demand = re.search(r"\bdemand\b", text)
    hypothetical = re.search(r"\b(what if|simulate|scenario|assuming|suppose|if)\b", text)
    if not percentages:
        if demand and (hypothetical or re.search(rf"\bdemand (?:{_UP}|{_DOWN}|[+\-]?\d+)\b", text)):
            raise ValueError(_HELP)
        return None, message
    if not (demand or hypothetical):
        return None, message
    amount = _PERCENT.search(text)
    if len(percentages) != 1 or amount is None:
        raise ValueError(_HELP)
    text = text[: amount.start()] + "%" + text[amount.end() :]
    phrase = _CHANGE.search(text)
    if not phrase:
        raise ValueError(_HELP)
    sign, number = amount.groups()
    direction = next((word for word in phrase.groups() if word), None)
    decrease = bool(direction and re.fullmatch(_DOWN, direction))
    if direction and sign and (sign == "-") != decrease:
        raise ValueError(_HELP)
    if not direction and not sign and Decimal(number) != 0:
        raise ValueError(_HELP)
    change = Decimal(number) / 100
    if decrease or sign == "-":
        change = -change
    if not Decimal("-0.5") <= change <= 1:
        raise ValueError(_HELP)
    return float(change), text[: phrase.start()] + " demand " + text[phrase.end() :]


def scenario_scope(text: str) -> bool:
    """Only a recognized multi-item request can expand the simulation beyond a single SKU."""
    text = without_selectors(text)
    portfolio = bool(
        re.search(r"\b(?:(?:which|all|what|across|every) (?:the )?(?:skus|products|items)|portfolio)\b", text)
    )
    remainder = re.sub(
        r"\b(?:what|if|assuming|assume|simulate|suppose|and|how|about|show|me|please|the|a|an|for|at|on|in|of|by|"
        r"with|over|within|during|next|14 days?|two weeks|will|would|could|do|we|have|enough|which|all|every|across|this|"
        r"can|store|inventory|stock|skus?|items?|products?|portfolio|demand|scenario|forecast|stockouts?|shortfalls?|"
        r"run|out|short|risk|be|are|go|to|cover|days|last|long|our|happens|change|is|there|see|any|many|much|units|need)\b",
        " ",
        text,
    )
    if remainder.strip() or text.split().count("demand") != 1:
        raise ValueError(
            "Specify one client, one SKU and location or 'all SKUs', and one 14-day demand scenario."
        )
    return portfolio


def client_history_topic(text: str) -> Topic | None:
    text = without_selectors(re.sub(r"\bticket[- ]?\d{3}\b", "ticket", text))
    text = re.sub(r" (?:for|at|under|in)$", "", text)
    text = re.sub(
        r"^(?:show (?:me )?|list |summarize |what are )?(?:the )?(?:latest )?(?:client )?", "", text
    )
    if re.fullmatch(
        r"(?:meetings?|meeting (?:summary|summaries|notes|minutes|actions?|action items?)|action items)(?: and (?:actions?|action items))?",
        text,
    ):
        return Topic.MEETINGS
    if re.fullmatch(r"(?:ticket (?:history|events|timeline)|(?:history|timeline) (?:for|of) ticket)", text):
        return Topic.TICKET_HISTORY
    if re.fullmatch(r"(?:contract|agreement) (?:history|versions|revisions)", text):
        return Topic.AGREEMENTS
    return None
