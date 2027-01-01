"""Makes text from models, errors, and files safe to keep and to show."""

import re
import sys

KEPT_CHARACTERS = 500

# Color codes, also when written out, would split a key or hide where it starts.
_COLOR = re.compile(r"(?:\x1b|\\x1b|\\u001b|\\033)\[[0-9;:?]*+[ -/]*+[@-~]")

# After anything but a letter or digit, or after a newline or tab that is written out.
_START = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt]))"

_SECRET_NAME = (
    r"(?:pass(?:word|wd|phrase|code)|pwd|(?<![a-z])(?:pass|pw)(?![a-z])|secret|token(?!s\b)"
    r"|credential|(?:api|private|access)[ _.-]?key|(?-i:_KEY)(?![a-z]))"
)

# What may come before the quotes of a string in Python, such as the `b` of bytes.
_PREFIX = r"(?:[bfru]{1,2}(?=[\"']))?+"

# When unsure where something ends, a pattern masks too much rather than too little. Each one
# starts only where the character before cannot belong to it, and never gives back what it
# matched, so the time it takes grows only with the length of the text.
_MASKS = (
    (
        r"\g<1>[path]",  # Up to the quote that closes it, or without one to the end of the line.
        # Without a drive, `/users/` in small letters is part of a web address.
        r"(?i)([\"'])?(?:(?<![a-z0-9])[a-z]:|file:|(?<![\w.\\/])(?:/mnt)?/[a-z](?=[\\/])"
        r"|(?<![\\/])(?!(?-i:/++users)))"
        r"[\\/]++(?:Users|home)[\\/]++(?(1)(?:(?!\1)[^\r\n])*+|[^\r\n\"<>|]*+)",
    ),
    (
        "[key]",
        r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?"
        r"(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
    ),
    (
        r"\g<1>[key]@",  # A name and password in a URL, which can hold more than one `@`.
        r"(?<![^\s\"'<>])((?>[^\s\"'<>]*?://))(?:[^\s\"'<>@]*+@)++",
    ),
    (
        r"\g<1>[key]",
        r"(?i)((?:authorization|cookies?)(?:[\\\"']*+\s*+[:=]|[\\\"']++\s*+,)\s*+)[^\r\n]++",
    ),
    (r"\g<1>[key]", r"(?i)(bearer\s++)[^\s\"',;}]++"),
    (r"\g<1>[key]", r"(?i)([?&](?:key|sig|signature)=)[^\s\"'<>&#]++"),
    (r"\g<1>[key]", r"(?<!\S)((?:-u\s*+|-[A-Za-z]{1,9}u\s++|--user(?:\s++|=))[^\s:]++:)\S++"),
    (
        # What follows a name that says it is secret: after `:`, `=`, or `=>`, after the comma of
        # a pair in quotes, or after the space of a command's option.
        "\\g<1>[key]\0",  # Marked for the next pattern.
        r"(?i)(?<![\w.-])((?=(--)?)(?>[\w.-]*?" + _SECRET_NAME + r")[\w.-]*+"
        r"(?:[\\\"']*+\]?+\s*+[:=]++>?\s*+|[\\\"']++\s*+,\s*+|(?(2)\s++(?!--)|(?!)))"
        + _PREFIX
        + r")"
        # A type may come before the value, as in `key: str | None = "x"`.
        r"(?:(?:(?<=:)|(?<=:\s))[\w.,| \[\]]{1,80}?\s=\s++" + _PREFIX + r")?"
        # Three quotes may also end a text that holds the name, so their own end is unclear.
        r"(?:(?:\"{3}|'{3}).*+"
        r"|([\"'])(?:\\.|(?!\3)[^\\\r\n])*+\3?"
        r"|\\++([\"'])(?:(?!\4)[^\r\n])*+\4?"
        r"|(?:[^\s,;]|[,;](?!\s|\Z))++)",
    ),
    # What is joined to the closing quote. The pattern above would miss a secret name in it.
    ("[key]", r"\[key\]\x00[^\s,;]*+"),
    (
        "[key]",
        _START + r"(?:(?:sk|pk|rk)[_-]|gh[opsur]_|github_pat_|glpat-|xox[abeoprs]-"
        r"|A[KS]IA|AIza|eyJ|hf_(?=[A-Za-z0-9]{20}))[A-Za-z0-9_.-]{8,}+",
    ),
    ("[email]", r"(?<![\w.%+-])(?:[\w.+-]|%(?!40))++%40[\w-]++(?:\.[\w-]++)++"),
    ("[email]", r"(?<![\w.%+-])[\w.%+-]++@[\w-]++(?:\.[\w-]++)++"),
    ("[ip]", r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9]|\.[0-9])"),
    (
        "[ip]",  # A short form needs a digit and a longer group, unlike the slice `[::2]`.
        r"(?i)(?:(?<![0-9a-z_])|(?<=\\[nrt]))(?:(?:[0-9a-f]{1,4}+:){7}[0-9a-f]{1,4}+"
        r"|(?=[a-f:]{0,40}[0-9])(?=[0-9a-f:]{0,40}[0-9a-f]{3})"
        r"(?:[0-9a-f]{1,4}+(?::[0-9a-f]{1,4}+){0,6}+)?::"
        r"(?:[0-9a-f]{1,4}+(?::[0-9a-f]{1,4}+){0,6}+)?+)(?![g-z_])",
    ),
    ("[wallet]", _START + r"0x[0-9a-fA-F]{40}(?![A-Za-z0-9])"),
    ("[wallet]", _START + r"bc1[a-z0-9]{25,}+"),
    ("[wallet]", _START + r"[13T][1-9A-HJ-NP-Za-km-z]{25,34}(?![A-Za-z0-9])"),
    (
        "[key]",  # Long base64, before its parts. OpenRouter's model names have no capitals.
        r"(?<![A-Za-z0-9_+/-])(?=[a-z0-9_+/-]*+[A-Z])(?=[A-Z0-9_+/-]*+[a-z])"
        r"(?=[A-Za-z_+/-]*+[0-9])[A-Za-z0-9_+/-]{32,}+=*+",
    ),
    (
        "[key]",  # Anything else that is this long and mixes letters and digits.
        r"(?<![A-Za-z0-9_+-])(?=[A-Za-z_+-]*+[0-9])(?=[0-9_+-]*+[A-Za-z])[A-Za-z0-9_+-]{32,}+",
    ),
)
_COMPILED = tuple((mask, re.compile(pattern, re.DOTALL)) for mask, pattern in _MASKS)


def show(*lines: str) -> None:
    """Print lines on any terminal or file, without letting a text in them forge another one."""
    # Redirected output may use an encoding that lacks a character of a path or reason.
    # Without any output, `sys.stdout` is None and `print` does nothing.
    encoding = getattr(sys.stdout, "encoding", "utf-8")
    for line in lines:
        print(printable(line).encode(encoding, "backslashreplace").decode(encoding), flush=True)


def printable(text: str) -> str:
    """Escape what could move the cursor, or hide or forge a line."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in text)


def kept_text(text: str) -> str:
    """What a record keeps of a text: its start, without what looks secret or personal.

    Masking comes first, because a key or address that is cut off no longer looks like one.
    """
    text = _COLOR.sub("", text)
    for mask, pattern in _COMPILED:
        text = pattern.sub(mask, text)
    return printable(text[:KEPT_CHARACTERS])[:KEPT_CHARACTERS]
