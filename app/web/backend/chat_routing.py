"""Is a sentence one quick edit command, a reply, or something longer? And what to ask when it is unclear."""
from __future__ import annotations

import re
from typing import Optional

import understand

_FILLER = r"(?:(?:please|kindly|can you|could you|would you|will you|just|now|then)\s+)*"
_CONTINUE = re.compile(
    r"^(?:yes|yep|yeah|yup|ok|okay|sure|please|thanks|thank you|go on|go ahead|continue|proceed|next|do it|carry on|keep going|"
    r"sounds good|perfect|great|fine|no|nope|why|how come|what about|how about|and what|step \d+|stop|wait|hold on|however|but)\b")


def key(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def is_continuation(text: str) -> bool:
    """A short reply or follow-up ("ok", "why?"), not a self-contained edit command."""
    k = key(text)
    return bool(k) and (bool(_CONTINUE.match(k)) or k.endswith("?"))


_EDIT_WORDS = re.compile(r"\b(?:make|paint|colou?r|turn|change|set|add|remove|undo|revert|longer|shorter|wider|narrower|taller|bigger|"
                         r"smaller|studs?|more|fewer|less)\b|\b(?:\d+\s*(?:x|studs?))")
_EXTRA = re.compile(r"\b(?:go on|however|but|this time|let'?s|consider|agnostic|step \d+|and then|also)\b")


def whole_edit_command(text: str) -> bool:
    """The whole message is one short edit command ("please make the roof blue", "walls dark grey", "2 studs longer"),
    not an edit buried in a longer instruction with other clauses."""
    k = re.sub(rf"^{_FILLER}", "", key(text)).rstrip(" .!,")
    if not k or len(k.split()) > 9 or re.search(r"[.;!?]\s*\S", k) or "," in k or _EXTRA.search(k):
        return False
    return bool(_EDIT_WORDS.search(k)) or bool(re.search(rf"\b(?:{understand._ROLE_RE})\b.*\b(?:{understand._COLOUR_RE})\b", k))


def role_chips(entry: Optional[dict], params: dict) -> tuple[list[str], list[str]]:
    """(things the person can change, example commands) from the generator's own parameters."""
    if not entry:
        return [], []
    props = entry["params"]["properties"]
    things, chips = [], []
    for name, spec in props.items():
        if spec.get("x-colour"):
            role = re.sub(r"[_ ]?(?:colou?r)$", "", name).replace("_", " ")
            if role not in things and (role in understand.ROLES):
                things.append(role)
                have = str(params.get(name, "")).lower()
                shade = next(c for c in ("blue", "red", "green", "yellow") if c != have)
                chips.append(f"make the {role if role != 'wall' else 'walls'} {shade}")
    sizes = [n for n in ("width", "length", "height", "depth", "wingspan") if n in props]
    things += [f"{sizes[0]}" if sizes else "size"] + [n for n in ("windows", "chimney", "porch", "engines") if n in props]
    return [f"{t} colour" if t in understand.ROLES else t for t in things], chips[:2]


def contextual_clarify(*, title: str, entry: Optional[dict], params: Optional[dict], empty: bool,
                       reason: str = "") -> dict:
    """A question about THIS build (never "what would you like to build?" on an existing one)."""
    if empty and not entry:
        out = {"question": f"{title} is empty. What would you like to build?",
               "choices": ["a small house", "a small red car", "a tree"]}
    else:
        things, chips = role_chips(entry, params or {})
        what = f" ({', '.join(things[:4])}, …)" if things else ""
        name = (entry or {}).get("title") or title
        out = {"question": f"What would you like to change on {'the ' + name if entry else name}?{what}", "choices": chips}
    if reason:
        out["question"] = f"{reason} {out['question']}"
    return {"route": "clarify", **out}
