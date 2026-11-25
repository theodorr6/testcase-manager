"""The one shared guard for attacker-influenced redirect values (iteration 24).

Both call sites accept a `next` value from a form — the theme toggle
(spec.md §7, 23a) and the bulk delete's return-to-list (iteration 24). The
check lives here rather than duplicated: a second copy will drift from the
first, and these guards are the kind of code where one missed character is
the vulnerability.
"""


def safe_next(value: str, fallback: str = "/test-cases") -> str:
    r"""A `next` value that is a same-site path, or the fallback.

    A valid redirect target is a path: it starts with / but the second
    character may be neither / nor \\. Both make a protocol-relative URL —
    //evil.example obviously, and /\evil.example too, because browsers
    normalise backslashes to forward slashes in URLs: the check that only
    rejects // is the classic bypass, and the backslash half is the part
    nobody remembers. Control characters are refused as well: a newline in
    the Location header can be split into a second, attacker-chosen header
    by a lenient consumer.
    """
    if (
        not value.startswith("/")
        or len(value) > 1
        and value[1] in "/\\"
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        return fallback
    return value
