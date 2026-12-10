from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.engine.fact_calculator import BUILTIN_FACT_NAMES, FEATURE_SPECS
from app.models.requests import RuleDefault, RulesetInput


class CompileError(Exception):
    """Raised when a ruleset's spoken rule text cannot be structurally compiled."""


@dataclass(frozen=True)
class RuleThen:
    decision: str
    reason: str
    freeze: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"decision": self.decision, "reason": self.reason}
        if self.freeze:
            out["freeze"] = True
        return out


@dataclass(frozen=True)
class CompiledRule:
    id: str
    priority: int
    when: dict[str, Any]
    then: RuleThen
    stop: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "when": self.when,
            "then": self.then.to_dict(),
            "stop": self.stop,
        }


@dataclass(frozen=True)
class CompiledRuleset:
    version: str
    default: RuleDefault
    rules: tuple[CompiledRule, ...]
    fact_names: tuple[str, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# Literal protection (strings & numbers)
# ---------------------------------------------------------------------------

_QUOTED_RE = re.compile(r'"((?:\\.|[^"\\])*)"')
_AGE_BAND_RE = re.compile(r"\b(18-25|26-35|36-45|46-59|60\+)\b")
_NUM_RE = re.compile(r"(?<![A-Za-z0-9_])(-?\d+)(?![A-Za-z0-9_+])")


@dataclass
class _LiteralTable:
    strings: list[str]
    numbers: list[int]

    def protect(self, text: str) -> str:
        def repl_str(m: re.Match[str]) -> str:
            raw = m.group(1).replace('\\"', '"').replace("\\\\", "\\")
            idx = len(self.strings)
            self.strings.append(raw)
            return f" __STR_{idx}__ "

        # Protect quoted strings first so digits inside quotes are untouched
        s = _QUOTED_RE.sub(repl_str, text)

        # Protect age band literals like 60+ or 26-35 so numbers inside aren't tokenized as plain ints
        def repl_age(m: re.Match[str]) -> str:
            val = m.group(1)
            idx = len(self.strings)
            self.strings.append(val)
            return f" __AGE_{idx}__ "

        s = _AGE_BAND_RE.sub(repl_age, s)

        def repl_num(m: re.Match[str]) -> str:
            val = int(m.group(1))
            idx = len(self.numbers)
            self.numbers.append(val)
            return f" __NUM_{idx}__ "

        s = _NUM_RE.sub(repl_num, s)
        # Collapse whitespace while keeping single spaces
        return re.sub(r"\s+", " ", s).strip()


_STR_TOK_RE = re.compile(r"^__STR_(\d+)__$")
_AGE_TOK_RE = re.compile(r"^__AGE_(\d+)__$")
_NUM_TOK_RE = re.compile(r"^__NUM_(\d+)__$")


# ---------------------------------------------------------------------------
# Outcome extraction & Condition/Outcome split
# ---------------------------------------------------------------------------

_STOP_TRUE_PATTERNS = (
    r"(?:once (?:that|this|it) matches,?\s*)?(?:and\s+)?(?:don'?t|do not) check any further rules\.?",
    r"(?:once (?:that|this|it) matches,?\s*)?(?:and\s+)?(?:don'?t|do not) check further rules\.?",
    r"(?:once (?:that|this|it) matches,?\s*)?(?:and\s+)?stop checking(?: further| any further)? rules\.?",
)
_STOP_FALSE_PATTERNS = (
    r"(?:and\s+)?keep checking the rest(?: of the rules)?\.?",
    r"(?:and\s+)?keep checking further rules\.?",
)
_FREEZE_PATTERN = r"(?:,\s*|\s+and\s+|\s+)freeze the account\b"

_DECISION_PATTERN = re.compile(r"\b(approve|hold|decline)\s+it(?:\s+for\s+(?:the\s+)?analysts)?\b", re.IGNORECASE)

_REASON_MAP: list[tuple[str, str]] = [
    (r"\bas\s+(?:an?\s+)?account\s+takeover\b", "ACCOUNT_TAKEOVER"),
    (r"\bas\s+(?:a\s+)?mule\s+activity\b", "MULE_ACTIVITY"),
    (r"\bas\s+(?:a\s+)?social\s+engineering\s+scam\b", "SOCIAL_ENGINEERING_SCAM"),
    (r"\bas\s+(?:a\s+)?card\s+testing\b", "CARD_TESTING"),
    (r"\bas\s+(?:a\s+)?dormant\s+reactivation\b", "DORMANT_REACTIVATION"),
    (r"\bwith\s+no\s+(?:fraud\s+)?reason\b", "NONE"),
]


def _extract_outcome_fields(outcome_text: str) -> RuleThen:
    lower = outcome_text.lower()
    m_dec = _DECISION_PATTERN.search(lower)
    if not m_dec:
        raise CompileError(f"No recognized decision in outcome: {outcome_text!r}")
    decision = m_dec.group(1).upper()

    reason: str | None = None
    for pat, code in _REASON_MAP:
        if re.search(pat, lower):
            reason = code
            break
    if reason is None:
        raise CompileError(f"No recognized reason in outcome: {outcome_text!r}")

    freeze = bool(re.search(_FREEZE_PATTERN, lower))
    if freeze and decision != "DECLINE":
        raise CompileError("Freeze is only valid on DECLINE rules")

    return RuleThen(decision=decision, reason=reason, freeze=freeze)


def _split_condition_and_outcome(protected: str) -> tuple[str, RuleThen, bool]:
    """Separate condition text, RuleThen, and stop flag regardless of clause order."""
    work = protected.strip()
    lower = work.lower()

    stop: bool | None = None
    for pat in _STOP_TRUE_PATTERNS:
        m = re.search(pat, lower)
        if m:
            stop = True
            work = (work[: m.start()] + " " + work[m.end() :]).strip()
            lower = work.lower()
            break
    if stop is None:
        for pat in _STOP_FALSE_PATTERNS:
            m = re.search(pat, lower)
            if m:
                stop = False
                work = (work[: m.start()] + " " + work[m.end() :]).strip()
                lower = work.lower()
                break
    if stop is None:
        raise CompileError(f"Missing stop/continue phrase in rule: {protected!r}")

    # Clean trailing punctuation left by stop removal
    work = re.sub(r"[\s,;]+$", "", work).strip()
    work = re.sub(r"\.\s*$", "", work).strip()
    lower = work.lower()

    m_dec = _DECISION_PATTERN.search(lower)
    if not m_dec:
        raise CompileError(f"Missing decision in rule: {protected!r}")

    # Determine if outcome comes first or condition comes first:
    # In outcome-first, the decision phrase starts right at the beginning of the sentence.
    prefix_before_dec = lower[: m_dec.start()].strip()
    outcome_first = prefix_before_dec == ""

    if outcome_first:
        # Outcome is at the front; find the separator "when" / "if" / "whenever" AFTER the decision (+ reason/freeze)
        after_dec = work[m_dec.start() :]
        # Find where the outcome part ends: right after decision + reason + optional freeze
        sep_match = re.search(
            r"\b(?:when|if|whenever)\b",
            after_dec,
            re.IGNORECASE,
        )
        if not sep_match:
            raise CompileError(f"Missing condition separator in outcome-first rule: {protected!r}")
        outcome_part = after_dec[: sep_match.start()].strip()
        cond_part = after_dec[sep_match.end() :].strip()
    else:
        # Condition first; outcome starts at ", then <dec>" or ". then <dec>" or ", <dec>" or "then <dec>" or right at m_dec
        cond_raw = work[: m_dec.start()].strip()
        outcome_part = work[m_dec.start() :].strip()
        # Strip leading "if" / "when" / "whenever"
        cond_raw = re.sub(r"^(?:if|when|whenever)\b[\s,]*", "", cond_raw, flags=re.IGNORECASE).strip()
        # Strip trailing ", then" / ". then" / "then" / "," / "."
        cond_raw = re.sub(r"(?:[.,]?\s*\bthen\b|[.,;])\s*$", "", cond_raw, flags=re.IGNORECASE).strip()
        cond_part = cond_raw

    # Clean trailing/leading punctuation in cond_part
    cond_part = re.sub(r"^[,\s]+|[.,;\s]+$", "", cond_part)
    if not cond_part:
        raise CompileError(f"Empty condition in rule: {protected!r}")

    then = _extract_outcome_fields(outcome_part)
    return cond_part, then, stop


# ---------------------------------------------------------------------------
# Recursive-descent condition parser
# ---------------------------------------------------------------------------

_WORD_COUNT_PREFIX_RE = re.compile(
    r"^(?:the following\s+)?(?:two|three|four|five|six|seven|eight|nine|ten|__NUM_\d+__)\s+(?:things|conditions)(?:\s+come\s+together)?\s*:\s*(.+)$",
    re.IGNORECASE,
)
_ALL_OF_RE = re.compile(r"^(?:all\s+of\s+(?:these|the\s+following)|all\s+of\s+these\s+hold)\s*:\s*(.+)$", re.IGNORECASE)
_ANY_OF_RE = re.compile(r"^(?:any\s+(?:one\s+)?of\s+(?:these|the\s+following)|at\s+least\s+one\s+of\s+these)\s*:\s*(.+)$", re.IGNORECASE)
_NOT_PREFIX_RE = re.compile(r"^it\s+is\s+not\s+the\s+case\s+that\s+(.+)$", re.IGNORECASE)

_EMPTY_ALL_RE = re.compile(
    r"^(?:all\s+of\s+an\s+empty\s+list\s+of\s+conditions(?:\s+are\s+met)?(?:,\s*which\s+is\s+always\s+true)?)$",
    re.IGNORECASE,
)
_EMPTY_ANY_RE = re.compile(
    r"^(?:any(?:\s+one)?\s+of\s+an\s+empty\s+list\s+of\s+conditions(?:\s+is\s+met)?(?:,\s*which\s+is\s+always\s+false|,\s*which\s+is\s+never\s+true)?)$",
    re.IGNORECASE,
)


def _strip_outer_parens(s: str) -> str:
    s = s.strip()
    while s.startswith("(") and s.endswith(")"):
        depth = 0
        matched = True
        for i, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i < len(s) - 1:
                    matched = False
                    break
        if matched and depth == 0:
            s = s[1:-1].strip()
        else:
            break
    return s


def _is_boundary_or(text: str, pos: int) -> bool:
    """Return True if 'or' at pos is part of 'or more', 'or less', 'missing or null', etc."""
    after = text[pos + 2 :].lstrip().lower()
    if re.match(r"^(?:more|less|fewer|greater|higher|lower|null)\b", after):
        return True
    before = text[:pos].rstrip().lower()
    if re.search(r"\bmissing$", before):
        return True
    # Inside "transfers, MFS cash-outs, card payments or bill payments" or "transfers or MFS cash-outs" or "logins or transfers"
    if re.search(r"\bcard payments?$", before) and re.match(r"^bill payments?\b", after):
        return True
    if re.search(r"\bMFS cash-outs?$", before) and re.match(r"^(?:card|bill) payments?\b", after):
        return True
    if re.search(r"\btransfers?$", before) and re.match(r"^(?:mfs\s+cash-?outs?|logins?)\b", after):
        return True
    if re.search(r"\b(?:mfs\s+cash-?outs?|logins?)$", before) and re.match(r"^transfers?\b", after):
        return True
    return False


def _is_in_value_list_connector(text: str, pos: int) -> bool:
    """Heuristic: check if ',' / 'and' / 'or' at pos lies inside an 'is one of' / 'contains any' value list."""
    # Look backward to the most recent leaf opener / separator
    before = text[:pos].lower()
    # Find last occurrence of list operator in recent chunk (after any 'both'/'either'/','/';')
    m_list = None
    for m in re.finditer(r"\b(?:is\s+one\s+of|is\s+none\s+of|contains\s+any\s+of(?:\s+these)?(?:,\s*ignoring\s+case)?)\b", before):
        m_list = m
    if m_list is None:
        return False
    tail_after_op = text[m_list.end() : pos].strip()
    # If tail_after_op only consists of literals, ':', ',', 'and', 'or', 'the string', 'the number', etc.,
    # check what immediately follows pos: if it's another literal token, this separator is inside the value list!
    after = text[pos:].lstrip()
    after_sep = re.sub(r"^(?:,\s*(?:and|or)\b|,|\band\b|\bor\b)\s*", "", after, flags=re.IGNORECASE)
    if re.match(r"^(?:__STR_\d+__|__NUM_\d+__|__AGE_\d+__|true\b|false\b|null\b|the\s+(?:string|number)\b|(?:NPSB|BEFTN|RTGS|INTERNAL|ONLINE|POS|FRAUD|LEGIT|STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL)\b)", after_sep, re.IGNORECASE):
        # Also verify tail_after_op does NOT already contain a full clause verb outside the value list
        if not re.search(r"\b(?:is|are|was|has|have|equals|exceeds)\b", tail_after_op, re.IGNORECASE):
            return True
    return False


def _scan_top_level_splits(
    text: str,
    *,
    split_and: bool = False,
    split_or: bool = False,
    split_comma: bool = False,
    stop_on_first_and: bool = False,
    stop_on_first_or: bool = False,
) -> list[str]:
    """Split text at depth-0 connectors, respecting parens, nested both/either, and value lists."""
    parts: list[str] = []
    n = len(text)
    i = 0
    last = 0
    paren_depth = 0
    pending_both = 0
    pending_either = 0
    lower = text.lower()

    while i < n:
        ch = text[i]
        if ch == "(":
            paren_depth += 1
            i += 1
            continue
        if ch == ")":
            paren_depth -= 1
            if paren_depth < 0:
                raise CompileError(f"Unbalanced ')' in condition: {text!r}")
            i += 1
            continue

        if paren_depth > 0:
            i += 1
            continue

        # Check word boundaries
        at_word_start = i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")

        if at_word_start:
            # Check "on top of both of those" -> treat as top-level AND connector, NOT a new 'both'!
            m_ontop = re.match(r"(?:,\s*)?(?:and\s+)?on\s+top\s+of\s+both\s+of\s+those\b", lower[i:])
            if m_ontop:
                if split_and and pending_both == 0 and pending_either == 0:
                    parts.append(text[last:i].strip())
                    i += m_ontop.end()
                    last = i
                    continue
                i += m_ontop.end()
                continue

            if re.match(r"both\b", lower[i:]):
                # Ignore "both ends" or "both of those"
                after_both = lower[i + 4 :].lstrip()
                if not re.match(r"^(?:ends|of\s+those)\b", after_both):
                    pending_both += 1
                    i += 4
                    continue

            if re.match(r"either\b", lower[i:]):
                pending_either += 1
                i += 6
                continue

            # Check ", and " or " and "
            m_comma_and = re.match(r",\s+and\b", lower[i:])
            if m_comma_and and not _is_in_value_list_connector(text, i):
                if pending_both > 0:
                    pending_both -= 1
                    if stop_on_first_and and pending_both == 0 and pending_either == 0:
                        return [text[:i].strip(), text[i + m_comma_and.end() :].strip()]
                elif (split_and or split_comma) and pending_either == 0:
                    parts.append(text[last:i].strip())
                    i += m_comma_and.end()
                    last = i
                    continue
                i += m_comma_and.end()
                continue

            m_comma_or = re.match(r",\s+or\b", lower[i:])
            if m_comma_or and not _is_boundary_or(text, i + m_comma_or.end() - 2) and not _is_in_value_list_connector(text, i):
                if pending_either > 0:
                    pending_either -= 1
                    if stop_on_first_or and pending_either == 0 and pending_both == 0:
                        return [text[:i].strip(), text[i + m_comma_or.end() :].strip()]
                elif (split_or or split_comma) and pending_both == 0:
                    parts.append(text[last:i].strip())
                    i += m_comma_or.end()
                    last = i
                    continue
                i += m_comma_or.end()
                continue

            if re.match(r"and\b", lower[i:]) and not _is_in_value_list_connector(text, i):
                # Ignore "and" inside "at least X and ..." or "on top of"
                if pending_both > 0:
                    pending_both -= 1
                    if stop_on_first_and and pending_both == 0 and pending_either == 0:
                        return [text[:i].strip(), text[i + 3 :].strip()]
                elif split_and and pending_either == 0:
                    parts.append(text[last:i].strip())
                    i += 3
                    last = i
                    continue
                i += 3
                continue

            if re.match(r"or\b", lower[i:]) and not _is_boundary_or(text, i) and not _is_in_value_list_connector(text, i):
                if pending_either > 0:
                    pending_either -= 1
                    if stop_on_first_or and pending_either == 0 and pending_both == 0:
                        return [text[:i].strip(), text[i + 2 :].strip()]
                elif split_or and pending_both == 0:
                    parts.append(text[last:i].strip())
                    i += 2
                    last = i
                    continue
                i += 2
                continue

        if ch in (",", ";") and split_comma and pending_both == 0 and pending_either == 0:
            # Make sure comma is not inside ", ignoring case:" or ", which is ..." or value list
            after_c = lower[i + 1 :].lstrip()
            before_c = lower[:i].rstrip()
            if (
                not after_c.startswith("ignoring case")
                and not after_c.startswith("which is")
                and not after_c.startswith("including this")
                and not after_c.startswith("current event")
                and not re.search(r",\s*(?:including this (?:one|event|payment|transfer|cash-?out|transaction)|current event(?: also)? counts)$", before_c)
                and not _is_in_value_list_connector(text, i)
            ):
                parts.append(text[last:i].strip())
                i += 1
                last = i
                continue

        i += 1

    if paren_depth != 0:
        raise CompileError(f"Unbalanced '(' in condition: {text!r}")

    tail = text[last:].strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def _parse_condition(text: str, lits: _LiteralTable, depth: int = 0) -> dict[str, Any]:
    if depth > 12:
        raise CompileError("Condition nesting too deep")

    s = _strip_outer_parens(text)
    s = re.sub(r"^[,\s]+|[,\s;]+$", "", s)
    if not s:
        raise CompileError("Empty condition node")

    # Check empty list phrasings
    if _EMPTY_ALL_RE.match(s):
        return {"all": []}
    if _EMPTY_ANY_RE.match(s):
        return {"any": []}

    # Check "it is not the case that <expr>"
    m_not = _NOT_PREFIX_RE.match(s)
    if m_not:
        inner = m_not.group(1).strip()
        return {"not": _parse_condition(inner, lits, depth + 1)}

    # Check "both A and B" (only if the matching 'and' reaches the end of this node!)
    if re.match(r"^both\b", s, re.IGNORECASE) and not re.match(r"^both\s+(?:ends|of\s+those)\b", s, re.IGNORECASE):
        rest = s[4:].strip()
        split_pair = _split_matching_both_or_either(rest, "both")
        if split_pair is not None:
            left, right = split_pair
            return {
                "all": [
                    _parse_condition(left, lits, depth + 1),
                    _parse_condition(right, lits, depth + 1),
                ]
            }

    # Check "either A or B"
    if re.match(r"^either\b", s, re.IGNORECASE):
        rest = s[6:].strip()
        split_pair = _split_matching_both_or_either(rest, "either")
        if split_pair is not None:
            left, right = split_pair
            return {
                "any": [
                    _parse_condition(left, lits, depth + 1),
                    _parse_condition(right, lits, depth + 1),
                ]
            }

    # Check "all of these: ..." / "three things come together: ..."
    m_all = _ALL_OF_RE.match(s) or _WORD_COUNT_PREFIX_RE.match(s)
    if m_all:
        body = m_all.group(1).strip()
        items = _scan_top_level_splits(body, split_and=True, split_comma=True)
        if not items:
            raise CompileError(f"Empty list in all-group: {s!r}")
        return {"all": [_parse_condition(it, lits, depth + 1) for it in items]}

    # Check "any one of these: ..."
    m_any = _ANY_OF_RE.match(s)
    if m_any:
        body = m_any.group(1).strip()
        items = _scan_top_level_splits(body, split_or=True, split_comma=True)
        if not items:
            raise CompileError(f"Empty list in any-group: {s!r}")
        return {"any": [_parse_condition(it, lits, depth + 1) for it in items]}

    # Check top-level flat AND / OR (e.g. Night 0 R-1: "A, and B, and on top of both of those either C or D")
    and_parts = _scan_top_level_splits(s, split_and=True)
    if len(and_parts) > 1:
        return {"all": [_parse_condition(p, lits, depth + 1) for p in and_parts]}

    or_parts = _scan_top_level_splits(s, split_or=True)
    if len(or_parts) > 1:
        return {"any": [_parse_condition(p, lits, depth + 1) for p in or_parts]}

    # Check if 'both' or 'either' was unbalanced
    if re.match(r"^both\b", s, re.IGNORECASE) and not re.match(r"^both\s+(?:ends|of\s+those)\b", s, re.IGNORECASE):
        raise CompileError(f"Unbalanced 'both' without matching 'and': {s!r}")
    if re.match(r"^either\b", s, re.IGNORECASE):
        raise CompileError(f"Unbalanced 'either' without matching 'or': {s!r}")

    return _parse_leaf(s, lits)


def _split_matching_both_or_either(rest: str, kind: str) -> tuple[str, str] | None:
    """Given the substring right after 'both'/'either', find its matching 'and'/'or' at depth 0."""
    n = len(rest)
    i = 0
    paren_depth = 0
    pending_both = 1 if kind == "both" else 0
    pending_either = 1 if kind == "either" else 0
    lower = rest.lower()

    while i < n:
        ch = rest[i]
        if ch == "(":
            paren_depth += 1
            i += 1
            continue
        if ch == ")":
            paren_depth -= 1
            if paren_depth < 0:
                raise CompileError(f"Unbalanced ')' in: {rest!r}")
            i += 1
            continue
        if paren_depth > 0:
            i += 1
            continue

        at_word_start = i == 0 or not (rest[i - 1].isalnum() or rest[i - 1] == "_")
        if at_word_start:
            if re.match(r"both\b", lower[i:]):
                after_both = lower[i + 4 :].lstrip()
                if not re.match(r"^(?:ends|of\s+those)\b", after_both):
                    pending_both += 1
                    i += 4
                    continue
            if re.match(r"either\b", lower[i:]):
                pending_either += 1
                i += 6
                continue
            m_ca = re.match(r",\s+and\b", lower[i:])
            if m_ca and not _is_in_value_list_connector(rest, i):
                if pending_both > 0:
                    pending_both -= 1
                    if kind == "both" and pending_both == 0 and pending_either == 0:
                        left = rest[:i].strip()
                        right = rest[i + m_ca.end() :].strip()
                        # Make sure there isn't another outer 'and'/'or' after right
                        return (left, right) if not _has_outer_combinator(right) else None
                i += m_ca.end()
                continue
            if re.match(r"and\b", lower[i:]) and not _is_in_value_list_connector(rest, i):
                if pending_both > 0:
                    pending_both -= 1
                    if kind == "both" and pending_both == 0 and pending_either == 0:
                        left = rest[:i].strip()
                        right = rest[i + 3 :].strip()
                        return (left, right) if not _has_outer_combinator(right) else None
                i += 3
                continue
            m_co = re.match(r",\s+or\b", lower[i:])
            if m_co and not _is_boundary_or(rest, i + m_co.end() - 2) and not _is_in_value_list_connector(rest, i):
                if pending_either > 0:
                    pending_either -= 1
                    if kind == "either" and pending_either == 0 and pending_both == 0:
                        left = rest[:i].strip()
                        right = rest[i + m_co.end() :].strip()
                        return (left, right) if not _has_outer_combinator(right) else None
                i += m_co.end()
                continue
            if re.match(r"or\b", lower[i:]) and not _is_boundary_or(rest, i) and not _is_in_value_list_connector(rest, i):
                if pending_either > 0:
                    pending_either -= 1
                    if kind == "either" and pending_either == 0 and pending_both == 0:
                        left = rest[:i].strip()
                        right = rest[i + 2 :].strip()
                        return (left, right) if not _has_outer_combinator(right) else None
                i += 2
                continue
        i += 1
    return None


def _has_outer_combinator(text: str) -> bool:
    """True if text itself has unconsumed outer 'and'/'or' at depth 0 (e.g. 'both A and B and C')."""
    # If text starts with 'both'/'either' or 'all of' that owns its internal connectors, scan cleanly
    return len(_scan_top_level_splits(text, split_and=True, split_or=True)) > 1


# ---------------------------------------------------------------------------
# Value & Leaf parsing
# ---------------------------------------------------------------------------

def _parse_single_value(tok: str, lits: _LiteralTable) -> Any:
    t = tok.strip()
    t = re.sub(r"\s+(?:taka|minutes?|mins?|days?|times?)$", "", t, flags=re.IGNORECASE).strip()

    m_typed_num = re.match(r"^the\s+number\s+(__NUM_(\d+)__)$", t, re.IGNORECASE)
    if m_typed_num:
        return lits.numbers[int(m_typed_num.group(2))]

    m_typed_str = re.match(r"^the\s+string\s+(__STR_(\d+)__)$", t, re.IGNORECASE)
    if m_typed_str:
        return lits.strings[int(m_typed_str.group(2))]

    m_str = _STR_TOK_RE.match(t)
    if m_str:
        return lits.strings[int(m_str.group(1))]

    m_age = _AGE_TOK_RE.match(t)
    if m_age:
        return lits.strings[int(m_age.group(1))]

    m_num = _NUM_TOK_RE.match(t)
    if m_num:
        return lits.numbers[int(m_num.group(1))]

    tl = t.lower()
    if tl == "true":
        return True
    if tl == "false":
        return False
    if tl == "null":
        return None

    # Plain enum words when quoted/unquoted
    enum_plain = _try_plain_enum_value(t)
    if enum_plain is not None:
        return enum_plain

    raise CompileError(f"Unrecognized value token: {tok!r}")


def _try_plain_enum_value(t: str) -> str | None:
    tl = re.sub(r"^(?:an?|the)\s+", "", t.lower().strip())
    mapping = {
        "npsb": "NPSB",
        "beftn": "BEFTN",
        "rtgs": "RTGS",
        "internal": "INTERNAL",
        "online": "ONLINE",
        "pos": "POS",
        "point of sale": "POS",
        "fraud": "FRAUD",
        "legit": "LEGIT",
        "student": "STUDENT",
        "students": "STUDENT",
        "salaried": "SALARIED",
        "business": "BUSINESS",
        "elderly": "ELDERLY",
        "expat_family": "EXPAT_FAMILY",
        "expat family": "EXPAT_FAMILY",
        "expat families": "EXPAT_FAMILY",
        "general": "GENERAL",
        "login": "LOGIN",
        "device change": "DEVICE_CHANGE",
        "sim swap": "SIM_SWAP",
        "password reset": "PASSWORD_RESET",
        "beneficiary add": "BENEFICIARY_ADD",
        "transfer": "TRANSFER",
        "mfs cash-out": "MFS_CASHOUT",
        "card payment": "CARD_TXN",
        "bill payment": "BILL_PAY",
        "salary credit": "SALARY_CREDIT",
        "incoming remittance": "REMITTANCE_IN",
        "analyst verdict": "ANALYST_VERDICT",
    }
    if tl in mapping:
        return mapping[tl]
    if t.upper() in {
        "NPSB", "BEFTN", "RTGS", "INTERNAL", "ONLINE", "POS", "FRAUD", "LEGIT",
        "STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL",
        "LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD",
        "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT",
        "REMITTANCE_IN", "ANALYST_VERDICT",
    }:
        return t.upper()
    return None


def _parse_value_list(text: str, lits: _LiteralTable) -> list[Any]:
    s = text.strip()
    s = re.sub(r"^:\s*", "", s).strip()
    if re.match(r"^an?\s+empty\s+list\b", s, re.IGNORECASE):
        return []
    # Split on ',', ', and', ', or', ' and ', ' or '
    raw_items = re.split(r"\s*(?:,\s*(?:and|or)\s+|,\s*|\s+(?:and|or)\s+)\s*", s, flags=re.IGNORECASE)
    items = [it for it in raw_items if it.strip()]
    return [_parse_single_value(it, lits) for it in items]


# ---------------------------------------------------------------------------
# Subject phrase -> keyword mapping (RL §2)
# ---------------------------------------------------------------------------

def _extract_window_num(phrase: str, lits: _LiteralTable) -> int | None:
    """Find window minutes number in phrases like 'in the __NUM_0__ minutes before'."""
    for pat in (
        r"(?:in|over|during)\s+(?:the\s+)?(?:last|past)?\s*(__NUM_(\d+)__)\s+minutes?",
        r"(__NUM_(\d+)__)\s+minutes?\s+(?:before|prior)",
    ):
        m = re.search(pat, phrase, re.IGNORECASE)
        if m:
            return lits.numbers[int(m.group(2))]
    return None


def _map_subject_to_keyword(subject: str, lits: _LiteralTable) -> str:
    s = subject.lower().strip()
    s_clean = re.sub(r"\s+", " ", s)
    win = _extract_window_num(s_clean, lits)
    inc_current = bool(
        re.search(r"including\s+this\s+(?:one|event|payment|transfer|cash-?out|transaction)|current\s+event\s+(?:also\s+)?counts", s_clean)
    )

    # 1. Built-in facts (RL §2 p.11)
    if re.search(r"never paid before|payee is new|whether the payee is new|transfer to a payee (?:they|this customer|the customer) ha(?:s|ve) never paid", s_clean):
        return "counterparty.is_new"
    if re.search(r"confirmed (?:this payee as a )?fraud|confirmed fraudster", s_clean):
        return "counterparty.confirmed_fraud"
    if re.search(r"first paid this payee", s_clean) and re.search(r"days?", s_clean):
        return "counterparty.first_seen_days"
    if re.search(r"added (?:this payee )?as a beneficiary|beneficiary add", s_clean) and re.search(r"minutes?", s_clean):
        return "counterparty.mins_since_beneficiary_add"
    if re.search(r"available balance|could still spend|balance (?:just )?before this", s_clean) or s_clean in ("the balance", "account balance", "balance"):
        return "account.balance"
    if re.search(r"dhaka.*hour|hour.*dhaka|hour of (?:the )?(?:event|transaction)|the hour", s_clean):
        return "txn.hour"
    if re.search(r"whether (?:the )?(?:event|transaction|geo|location) is (?:at |from )?home|geo is home|location matches home|from (?:the )?customer'?s home|at (?:their|the) home city", s_clean):
        return "txn.geo_is_home"
    if re.search(r"home city|home geo|usual city|usual district", s_clean):
        return "event.customer.home_geo"
    if re.search(r"percent(?:age)? of (?:the )?(?:customer'?s )?(?:average )?monthly", s_clean):
        return "txn.amount_pct_of_monthly_avg"

    # 2. mins_since_* features
    if re.search(r"minutes?\s+(?:since|ago|that had passed)|latest sim swap|sim was swapped|password was reset|device was changed|latest (?:earlier )?(?:failed )?login", s_clean) and win is None:
        if "sim" in s_clean:
            return "f.mins_since_sim_swap"
        if "device change" in s_clean or "device was changed" in s_clean:
            return "f.mins_since_device_change"
        if "password" in s_clean or "reset" in s_clean:
            return "f.mins_since_reset"
        if "fail" in s_clean or "unsuccessful" in s_clean:
            return "f.mins_since_fail"
        if "login" in s_clean or "logged in" in s_clean:
            return "f.mins_since_login"
        if "outgoing" in s_clean or ("transfer" in s_clean and "bill" in s_clean):
            return "f.mins_since_out"

    # 3. latest field features (f.last_*, f.new_device)
    if re.search(r"\bmemo\b", s_clean) and re.search(r"latest|last|previous|earlier", s_clean):
        if "cash-out" in s_clean or "cashout" in s_clean or "outgoing" in s_clean:
            return "f.last_out_memo"
        return "f.last_memo"
    if re.search(r"method", s_clean) and re.search(r"latest|last|previous|earlier", s_clean) and "reset" in s_clean:
        return "f.last_reset_method"
    if re.search(r"new device", s_clean) and re.search(r"latest|last|previous|earlier", s_clean) and "device change" in s_clean:
        return "f.new_device"

    # 4. Windowed f.* features
    if win is not None:
        # Distinct counts
        if re.search(r"different|distinct", s_clean):
            if re.search(r"(?:different|distinct)\s+(?:values\s+of\s+)?(?:mfs\s+)?agents?", s_clean) or ("agent" in s_clean and ("mfs" in s_clean or "cash" in s_clean)):
                if win == 90:
                    return "f.agents_90m"
                return f"unknown:{subject}"
            if re.search(r"(?:different|distinct)\s+(?:values\s+of\s+)?(?:accounts?|senders?|payers?)", s_clean) and "transfer" in s_clean:
                if win == 15:
                    return "f.senders_15m"
                if win == 30:
                    return "f.cp_senders_30m"
                if win == 60:
                    return "f.senders_to_cp_60m" if inc_current else "f.payers_60m"
                return f"unknown:{subject}"
            if re.search(r"(?:different|distinct)\s+(?:values\s+of\s+)?(?:customers?|people|persons?|users?)", s_clean) and "device" in s_clean:
                if win == 60:
                    return "f.dev_people_60m"
                return f"unknown:{subject}"
            if re.search(r"(?:different|distinct)\s+(?:values\s+of\s+)?devices?", s_clean) and "login" in s_clean:
                if win == 60:
                    return "f.devices_60m"
                return f"unknown:{subject}"

        # Sums
        if re.search(r"\bsum\b|total amount|total value|total spent|combined amount", s_clean):
            if ("transfer" in s_clean and "login" in s_clean) or ("same customer" in s_clean and "outgoing" not in s_clean and "new" not in s_clean):
                if win == 60:
                    return "f.cust_amt_60m"
                return f"unknown:{subject}"
            if re.search(r"never (?:been )?paid|first_seen|new payee", s_clean) and "transfer" in s_clean:
                if win == 90:
                    return "f.out_new_sum_90m"
                return f"unknown:{subject}"
            if "outgoing" in s_clean or ("transfer" in s_clean and "bill" in s_clean):
                if win == 30 and inc_current:
                    return "f.out_sum_30m_inc"
                if win in (15, 30, 60, 90) and not inc_current:
                    return f"f.out_sum_{win}m"
                return f"unknown:{subject}"

        # Maxes
        if re.search(r"largest|maximum|\bmax\b|biggest|highest", s_clean):
            if "card" in s_clean:
                if win == 120:
                    return "f.card_max_120m"
                if win == 30:
                    return "f.card_max_30m"
                return f"unknown:{subject}"
            if "mfs" in s_clean or "cash-out" in s_clean or "cashout" in s_clean:
                if win == 45:
                    return "f.cash_max_45m"
                return f"unknown:{subject}"
            if "transfer" in s_clean:
                if win == 60:
                    return "f.tr_max_60m"
                return f"unknown:{subject}"

        # Counts (check outgoing payments FIRST because its description includes transfer/MFS/card/bill)
        if "outgoing" in s_clean or ("transfer" in s_clean and "bill" in s_clean):
            if win == 60:
                return "f.out_cnt_60m"
            if win in (10, 15, 20, 25, 30):
                return f"f.out_count_{win}m"
            return f"unknown:{subject}"

        if "bill" in s_clean:
            return "f.bills_20m" if win == 20 else f"unknown:{subject}"

        if "card" in s_clean:
            # Check small card filter (<= 100)
            if re.search(r"at most|__num_\d+__ or less|no more than", s_clean) and win == 10:
                nums = [lits.numbers[int(m)] for m in re.findall(r"__num_(\d+)__", s_clean)]
                if 100 in nums:
                    return "f.small_card_10m"
                return f"unknown:{subject}"
            card_map = {5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m", 30: "f.card_30m"}
            return card_map.get(win, f"unknown:{subject}")

        if ("mfs" in s_clean or "cash-out" in s_clean or "cashout" in s_clean) and "device" not in s_clean:
            if "customer" in s_clean:
                return "f.cash_count_60m" if win == 60 else f"unknown:{subject}"
            if "account" in s_clean:
                return "f.cashouts_10m" if win == 10 else f"unknown:{subject}"

        if "device" in s_clean and ("transfer" in s_clean or "mfs" in s_clean or "cash-out" in s_clean) and re.search(r"at least|__num_\d+__ or more", s_clean):
            nums = [lits.numbers[int(m)] for m in re.findall(r"__num_(\d+)__", s_clean)]
            if win == 60 and 10000 in nums:
                return "f.dev_big_60m"
            return f"unknown:{subject}"

        if ("fail" in s_clean or "unsuccessful" in s_clean) and "log" in s_clean:
            if "device" in s_clean:
                return "f.dev_fail_30m" if win == 30 else f"unknown:{subject}"
            if win == 25:
                return "f.failed_25m"
            if win in (20, 30, 45, 60):
                return f"f.failed_logins_{win}m"
            return f"unknown:{subject}"

        # Unknown windowed feature
        return f"unknown:{subject}"

    # 5. Event fields (RL §2 p.10)
    event_field_patterns: list[tuple[str, str]] = [
        (r"counterparty'?s? account|payee'?s? account", "event.counterparty.account_id"),
        (r"counterparty'?s? bank|payee'?s? bank", "event.counterparty.bank"),
        (r"counterparty'?s? name|payee'?s? name", "event.counterparty.name"),
        (r"first paid this payee|counterparty first seen|first seen date", "event.counterparty.first_seen"),
        (r"beneficiary'?s? account|saved beneficiary account|account saved as a payee", "event.beneficiary.account_id"),
        (r"beneficiary'?s? bank|saved payee'?s? bank", "event.beneficiary.bank"),
        (r"beneficiary'?s? name|saved payee'?s? name", "event.beneficiary.name"),
        (r"merchant'?s? category|what the merchant sells", "event.merchant.category"),
        (r"merchant'?s? country", "event.merchant.country"),
        (r"the merchant|merchant id", "event.merchant.id"),
        (r"entry mode|how the card was used", "event.entry_mode"),
        (r"card used|card id|the card", "event.card_id"),
        (r"biller category|what kind of bill|kind of bill", "event.biller_category"),
        (r"mfs agent|agent id|the agent", "event.agent_id"),
        (r"source country|where the remittance came from|remittance country", "event.source_country"),
        (r"who paid the salary|salary source", "event.source"),
        (r"old device|device before the change", "event.old_device_id"),
        (r"new device|device after the change", "event.new_device_id"),
        (r"password reset method|how the password was reset|reset method", "event.method"),
        (r"whether the login worked|login succeeded|login success", "event.success"),
        (r"customer'?s? segment|segment", "event.customer.segment"),
        (r"customer'?s? age band|age band", "event.customer.age_band"),
        (r"days since (?:the )?account was opened|account age", "event.customer.account_age_days"),
        (r"days since (?:the )?(?:customer'?s? )?last active|last active days", "event.customer.last_active_days"),
        (r"average monthly outgoing|monthly outgoing", "event.customer.avg_monthly_out"),
        (r"home city|home geo|usual city", "event.customer.home_geo"),
        (r"\bcustomer\s+id\b|^(?:the\s+)?customer$", "event.customer.id"),
        (r"transfer rail|\brail\b", "event.rail"),
        (r"\bmemo\b|free text", "event.memo"),
        (r"device used|device id|^(?:the\s+)?device$", "event.device_id"),
        (r"where this event was made|\bcity\b|\bdistrict\b|\bgeo\b", "event.geo"),
        (r"event type|type of event", "event.type"),
        (r"\bamount\b", "event.amount"),
        (r"\baccount\s+id\b|^(?:the\s+)?account$", "event.account_id"),
        (r"referenced seq|ref seq", "event.ref_seq"),
        (r"\bverdict\b", "event.verdict"),
    ]
    for pat, kw in event_field_patterns:
        if re.search(pat, s_clean):
            return kw

    # Fallback: unknown phrase -> missing fact (NOT 422)
    return f"unknown:{subject}"


def _parse_leaf(leaf_text: str, lits: _LiteralTable) -> dict[str, Any]:
    s = _strip_outer_parens(leaf_text)
    s_lower = s.lower()

    # --- Idiomatic shortcuts from RL §1.7 / Night 0 ---
    # 1. "it's a transfer to a payee they have never paid before" / standalone "the payee is new"
    if re.search(
        r"transfer to a payee (?:they|this customer|the customer) ha(?:s|ve) never paid before|^(?:the\s+)?(?:payee|counterparty)\s+is\s+new$",
        s_lower,
    ):
        return {"fact": "counterparty.is_new", "op": "eq", "value": True}

    # 2. "confirmed fraudster"
    if re.search(r"(?:payee|counterparty) is (?:a )?confirmed fraudster|confirmed this payee as a fraudster", s_lower):
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}

    # 3. "customer's SIM was swapped X minutes ago or less" (or more/etc.)
    m_sim = re.match(
        r"^(.+?(?:sim was swapped|sim swap|password was reset|device was changed).*?)\s+((?:__NUM_\d+__)\s+minutes?\s+ago\s+or\s+(?:less|more)|(?:at\s+least|at\s+most|more\s+than|less\s+than|no\s+more\s+than)\s+__NUM_\d+__\s+minutes?\s+ago)$",
        s,
        re.IGNORECASE,
    )
    if m_sim:
        subj, rhs = m_sim.group(1), m_sim.group(2)
        fact = _map_subject_to_keyword(subj, lits)
        op, val = _parse_boundary_rhs(rhs, lits)
        return {"fact": fact, "op": op, "value": val}

    # 4. Verb-count idioms: "the customer has failed to log in 2 or more times in the 45 minutes before this event"
    #    or "the account has already sent 1 or more outgoing payments (...) in the 10 minutes before this one"
    m_cnt_idiom = re.search(
        r"\b((?:at\s+least|at\s+most|more\s+than|less\s+than|no\s+more\s+than)\s+__NUM_\d+__|__NUM_\d+__\s+or\s+(?:more|less))\s+(?:times?|outgoing\s+payments?|payments?|transfers?|card\s+payments?|bill\s+payments?|MFS\s+cash-outs?|cash-outs?|logins?)\b",
        s,
        re.IGNORECASE,
    )
    if m_cnt_idiom and not re.search(r"\b(?:is|equals)\s+(?:at\s+least|at\s+most|more\s+than|less\s+than|no\s+more\s+than|__NUM_\d+__)\b", s_lower[m_cnt_idiom.end() :]):
        op, val = _parse_boundary_rhs(m_cnt_idiom.group(1), lits)
        subj_phrase = (s[: m_cnt_idiom.start()] + " " + s[m_cnt_idiom.end() :]).strip()
        fact = _map_subject_to_keyword(subj_phrase, lits)
        return {"fact": fact, "op": op, "value": val}

    # 5. Plain enum shortcuts ("sent by RTGS", "elderly customers", "aged 60+", "card used online", etc.)
    m_rail = re.search(r"\b(?:sent\s+(?:by|via|over)|on|using)\s+(NPSB|BEFTN|RTGS|INTERNAL)\b", s, re.IGNORECASE)
    if m_rail and "rail" not in s_lower:
        return {"fact": "event.rail", "op": "eq", "value": m_rail.group(1).upper()}
    if re.search(r"\ban?\s+internal\s+transfer\b", s_lower) and "to a payee" not in s_lower:
        return {"fact": "event.rail", "op": "eq", "value": "INTERNAL"}
    if re.search(r"\b(?:elderly\s+customers?|customer\s+is\s+(?:an\s+)?elderly)\b", s_lower):
        return {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"}
    if re.search(r"\b(?:expat\s+famil(?:y|ies)|customer\s+is\s+(?:an?\s+)?expat\s+family)\b", s_lower):
        return {"fact": "event.customer.segment", "op": "eq", "value": "EXPAT_FAMILY"}
    if re.search(r"\b(?:student\s+customers?|customer\s+is\s+(?:a\s+)?student)\b", s_lower):
        return {"fact": "event.customer.segment", "op": "eq", "value": "STUDENT"}
    if re.search(r"\b(?:salaried\s+customers?|customer\s+is\s+salaried)\b", s_lower):
        return {"fact": "event.customer.segment", "op": "eq", "value": "SALARIED"}
    if re.search(r"\b(?:business\s+customers?|customer\s+is\s+(?:a\s+)?business)\b", s_lower):
        return {"fact": "event.customer.segment", "op": "eq", "value": "BUSINESS"}
    m_aged = re.search(r"\baged\s+(__AGE_(\d+)__)\b", s, re.IGNORECASE)
    if m_aged:
        return {"fact": "event.customer.age_band", "op": "eq", "value": lits.strings[int(m_aged.group(2))]}
    m_aged_more = re.search(r"\baged\s+__NUM_(\d+)__\s+or\s+more\b", s, re.IGNORECASE)
    if m_aged_more and lits.numbers[int(m_aged_more.group(1))] == 60:
        return {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}
    if re.search(r"\bcard\s+(?:was\s+)?used\s+online\b|\bonline\s+card\s+payment\b", s_lower):
        return {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"}
    if re.search(r"\b(?:at\s+(?:a\s+)?point\s+of\s+sale|used\s+(?:at\s+)?POS)\b", s_lower):
        return {"fact": "event.entry_mode", "op": "eq", "value": "POS"}
    if re.search(r"\b(?:the\s+login\s+failed|login\s+did\s+not\s+work)\b", s_lower):
        return {"fact": "event.success", "op": "eq", "value": False}
    if re.search(r"\b(?:the\s+login\s+(?:worked|succeeded))\b", s_lower):
        return {"fact": "event.success", "op": "eq", "value": True}
    if re.search(r"\b(?:is|was)\s+(?:made\s+)?(?:in|from)\s+(?:the\s+)?customer'?s?\s+home\s+(?:city|district|geo)\b", s_lower):
        return {"fact": "txn.geo_is_home", "op": "eq", "value": True}
    m_etype = re.match(
        r"^(?:it(?:'s|\s+is)|(?:this|the)\s+(?:event|transaction)\s+is)\s+(?:an?\s+)?(login|device change|sim swap|password reset|beneficiary add|transfer|mfs cash-out|card payment|bill payment|salary credit|incoming remittance|analyst verdict)$",
        s_lower,
    )
    if m_etype:
        return {"fact": "event.type", "op": "eq", "value": _try_plain_enum_value(m_etype.group(1))}

    # --- Standard <subject> <operator> <rhs> patterns ---
    # 1. is_missing
    m_miss = re.match(r"^(.+?)\s+is\s+missing(?:\s+or\s+null)?$", s, re.IGNORECASE)
    if m_miss:
        return {"fact": _map_subject_to_keyword(m_miss.group(1), lits), "op": "is_missing", "value": None}

    # 2. contains_any
    m_ca = re.match(
        r"^(.+?)\s+contains\s+any\s+of(?:\s+these)?(?:,\s*ignoring\s+case)?\s*:?\s*(.+)$",
        s,
        re.IGNORECASE,
    )
    if m_ca:
        vals = _parse_value_list(m_ca.group(2), lits)
        return {"fact": _map_subject_to_keyword(m_ca.group(1), lits), "op": "contains_any", "value": vals}

    # 3. in / not_in (including empty list phrasing)
    m_in_empty = re.match(
        r"^(.+?)\s+is\s+(one|none)\s+of\s+an\s+empty\s+list\s+of\s+values(?:,\s*which\s+is\s+(?:never|always)\s+true)?$",
        s,
        re.IGNORECASE,
    )
    if m_in_empty:
        op = "in" if m_in_empty.group(2).lower() == "one" else "not_in"
        return {"fact": _map_subject_to_keyword(m_in_empty.group(1), lits), "op": op, "value": []}

    m_in = re.match(r"^(.+?)\s+is\s+(one|none)\s+of(?:\s+these)?\s*:?\s*(.+)$", s, re.IGNORECASE)
    if m_in:
        op = "in" if m_in.group(2).lower() == "one" else "not_in"
        vals = _parse_value_list(m_in.group(3), lits)
        return {"fact": _map_subject_to_keyword(m_in.group(1), lits), "op": op, "value": vals}

    # 4. neq ("is not equal to", "is something other than")
    m_neq = re.match(
        r"^(.+?)\s+(?:is\s+not\s+equal\s+to|is\s+something\s+other\s+than|does\s+not\s+equal)\s+(.+)$",
        s,
        re.IGNORECASE,
    )
    if m_neq:
        val = _parse_single_value(m_neq.group(2), lits)
        return {"fact": _map_subject_to_keyword(m_neq.group(1), lits), "op": "neq", "value": val}

    # 5. Numeric boundary & eq comparisons at the rightmost main verb ("is", "was", "equals")
    # Also support trailing window after boundary when no later outer verb exists:
    m_trail_win = re.match(
        r"^(.+?)\s+(?:is|was|equals)\s+(.+?)\s+((?:in|over|during)\s+(?:the\s+)?(?:last|past)?\s*__NUM_\d+__\s+minutes?.*)$",
        s,
        re.IGNORECASE,
    )
    if m_trail_win and not re.search(r"\b(?:is|was|equals)\b", m_trail_win.group(3), re.IGNORECASE):
        subj = m_trail_win.group(1) + " " + m_trail_win.group(3)
        op, val = _parse_comparison_rhs(m_trail_win.group(2), lits)
        return {"fact": _map_subject_to_keyword(subj, lits), "op": op, "value": val}

    # Use rightmost " is " / " was " / " equals " outside "whose ..."
    # Note: find all matches of \b(is|was|equals)\b that are NOT inside "whose ... in the ... minutes"
    matches = list(re.finditer(r"\b(?:is|was|equals)\b", s, re.IGNORECASE))
    if matches:
        # Try from rightmost match backwards until one parses cleanly as a comparison RHS
        for m_op in reversed(matches):
            subj = s[: m_op.start()].strip()
            rhs = s[m_op.end() :].strip()
            try:
                op, val = _parse_comparison_rhs(rhs, lits)
                return {"fact": _map_subject_to_keyword(subj, lits), "op": op, "value": val}
            except CompileError:
                continue

    raise CompileError(f"Cannot parse leaf condition: {leaf_text!r}")


def _parse_boundary_rhs(rhs: str, lits: _LiteralTable) -> tuple[str, int]:
    r = re.sub(r"\s+(?:taka|minutes?|mins?|days?|times?|ago)\b", "", rhs.strip(), flags=re.IGNORECASE).strip()
    m = re.match(r"^__NUM_(\d+)__\s+or\s+more$", r, re.IGNORECASE)
    if m:
        return "gte", lits.numbers[int(m.group(1))]
    m = re.match(r"^__NUM_(\d+)__\s+or\s+less$", r, re.IGNORECASE)
    if m:
        return "lte", lits.numbers[int(m.group(1))]
    m = re.match(r"^at\s+least\s+__NUM_(\d+)__$", r, re.IGNORECASE)
    if m:
        return "gte", lits.numbers[int(m.group(1))]
    m = re.match(r"^(?:no\s+more\s+than|at\s+most)\s+__NUM_(\d+)__$", r, re.IGNORECASE)
    if m:
        return "lte", lits.numbers[int(m.group(1))]
    m = re.match(r"^more\s+than\s+__NUM_(\d+)__$", r, re.IGNORECASE)
    if m:
        return "gt", lits.numbers[int(m.group(1))]
    m = re.match(r"^less\s+than\s+__NUM_(\d+)__$", r, re.IGNORECASE)
    if m:
        return "lt", lits.numbers[int(m.group(1))]
    raise CompileError(f"Unrecognized boundary: {rhs!r}")


def _parse_comparison_rhs(rhs: str, lits: _LiteralTable) -> tuple[str, Any]:
    r = rhs.strip()
    try:
        return _parse_boundary_rhs(r, lits)
    except CompileError:
        pass
    # Plain equality value (number, string, bool, null, plain enum)
    val = _parse_single_value(r, lits)
    return "eq", val


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _collect_facts(cond: dict[str, Any], out: list[str], seen: set[str]) -> None:
    if "fact" in cond:
        fname = cond["fact"]
        if (fname in BUILTIN_FACT_NAMES or fname in FEATURE_SPECS) and fname not in seen:
            seen.add(fname)
            out.append(fname)
    elif "all" in cond:
        for child in cond["all"]:
            _collect_facts(child, out, seen)
    elif "any" in cond:
        for child in cond["any"]:
            _collect_facts(child, out, seen)
    elif "not" in cond:
        _collect_facts(cond["not"], out, seen)


def compile_rule_text(rule_id: str, priority: int, text: str) -> CompiledRule:
    lits = _LiteralTable(strings=[], numbers=[])
    protected = lits.protect(text)
    cond_text, then, stop = _split_condition_and_outcome(protected)
    when = _parse_condition(cond_text, lits)
    return CompiledRule(id=rule_id, priority=priority, when=when, then=then, stop=stop)


def compile_ruleset(ruleset_json: RulesetInput | dict[str, Any]) -> CompiledRuleset:
    """Compile a spoken English ruleset into a CompiledRuleset. Raises CompileError on failure."""
    rs = ruleset_json if isinstance(ruleset_json, RulesetInput) else RulesetInput.model_validate(ruleset_json)

    enabled_sorted = sorted(
        (r for r in rs.rules if r.enabled),
        key=lambda r: (r.priority, r.id),
    )

    compiled_rules: list[CompiledRule] = []
    for r in enabled_sorted:
        compiled_rules.append(compile_rule_text(r.id, r.priority, r.text))

    # Disabled rules: try to compile, skip on failure (never fail the ruleset on disabled rules)
    for r in rs.rules:
        if not r.enabled:
            try:
                compile_rule_text(r.id, r.priority, r.text)
            except CompileError:
                pass

    fact_names: list[str] = []
    seen_facts: set[str] = set()
    for cr in compiled_rules:
        _collect_facts(cr.when, fact_names, seen_facts)

    return CompiledRuleset(
        version=rs.version,
        default=rs.default,
        rules=tuple(compiled_rules),
        fact_names=tuple(fact_names),
    )
