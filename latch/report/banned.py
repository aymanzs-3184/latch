"""Copy checks: report items must not promise a legal conclusion."""

BANNED = {
    "en": (
        r"\billegal\b",
        r"\bunlawful\b",
        r"\byour lease is (legal|valid|fine)\b",
        r"\bguarantee",
        r"\bdefinitely\b",
        r"\blegal advice\b",
    ),
}
