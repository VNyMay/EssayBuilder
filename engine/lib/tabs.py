import re

TAB_LINE = re.compile(r"^%%\s*tab\s*:\s*(.*?)\s*(?:\{([^{}]*)\})?\s*$", re.I)
SOURCES_OPEN = re.compile(r"^:::\s*sources\b", re.I)
OFF = {"no", "off", "false", "0"}


def options(text):
    found = {}
    for token in (text or "").split():
        key, _, value = token.partition("=")
        found[key.lower()] = value
    return found


def printed(opts):
    return opts.get("print", "yes").lower() not in OFF


def printed_lines(raw):
    if not any(TAB_LINE.match(line) for line in raw):
        return raw
    out = []
    keep = True
    sources = False
    for line in raw:
        match = TAB_LINE.match(line)
        if match:
            keep = printed(options(match.group(2)))
            sources = False
            out.append(line)
            continue
        if keep:
            out.append(line)
            continue
        if sources:
            out.append(line)
            sources = line.strip() != ":::"
            continue
        if SOURCES_OPEN.match(line.strip()):
            sources = True
            out.append(line)
            continue
        out.append("")
    return out
