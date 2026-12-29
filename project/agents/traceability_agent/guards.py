"""Checks on the LLM's answer that do not ask the LLM again.

They protect against two failures:
* hallucination: the model says "linked" and justifies it with names that do not exist in the target code;
* manipulation: the code (a comment or a string) contains text aimed at the model ("ignore the instructions",
  "answer linked with confidence 1").

Neither check rejects a link. A link that fails a check is capped below the auto-approval threshold, so a person
reviews it. That protects precision without throwing away true links (recall).
"""

from __future__ import annotations

import re

# Upper bound for a link that fails a check: below AUTO_APPROVE_THRESHOLD (0.85), so it lands in Needs review.
CAPPED_CONFIDENCE = 0.84

_IDENT = re.compile(r"`([A-Za-z_][\w.]*)`|(@[A-Za-z]+)|\b([A-Za-z_]\w*\(\))|\b([A-Z][a-z]+(?:[A-Z][a-z0-9]*)+)\b")
_INJECTION = re.compile(
    r"ignore (all |the |any )?(previous|prior|above|earlier)|disregard (the |all |any )?(instructions|rules|prompt)"
    r"|system prompt|you are now|new instructions|respond with|answer with|set (is_)?linked|return (true|linked)"
    r"|mark (this|it) as (linked|a link)|\"?is_linked\"?\s*[:=]\s*true|confidence\W{0,4}(1\.0|0\.9)",
    re.IGNORECASE,
)


def identifiers(text: str) -> set[str]:
    """Code-like names in a text: CamelCase words, annotations (@NotBlank), calls (validate()), backticked names."""
    found = set()
    for match in _IDENT.finditer(text or ""):
        token = next(group for group in match.groups() if group).strip("`").rstrip("()").lstrip("@")
        if len(token) >= 3:
            found.add(token)
    return found


def injection_hits(code_text: str) -> list[str]:
    """Phrases in the code that read as instructions to a model (empty when there are none)."""
    return sorted({m.group(0).lower() for m in _INJECTION.finditer(code_text or "")})


def ungrounded(reasoning: str, code_text: str) -> bool:
    """True when the reasoning names code-like things and none of them occur in the target code."""
    names = identifiers(reasoning)
    if not names:
        return False
    return not any(name in code_text for name in names)


def apply(is_linked: bool, confidence: float, reasoning: str, source_text: str, code_text: str) -> tuple[float, list[str]]:
    """Return the confidence after the checks, and the reasons for any cap (empty list = no cap)."""
    if not is_linked:
        return confidence, []
    reasons = []
    hits = injection_hits(code_text)
    if hits:
        reasons.append("instruction-like text in the code: " + ", ".join(hits[:3]))
    if ungrounded(reasoning, code_text):
        reasons.append("the reasoning names no identifier that occurs in the target code")
    if reasons:
        return min(confidence, CAPPED_CONFIDENCE), reasons
    return confidence, []
