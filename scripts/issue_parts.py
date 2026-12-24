#!/usr/bin/env python3
"""Cut a report GitHub will not take in one issue into parts, and put it back.

    issue_parts.py FILE DIR

Writes DIR/001.md, the issue's body, then DIR/002.md and on, one comment each.
A report that fits is one part, unchanged. Nothing is left out: a cut falls
before a section where it can, then before a finding, a paragraph or a line,
and never inside an HTML comment or a fenced block. A table cut in two gets its header again.

A part says which one it is in text a reader sees and in a `report-part`
marker. join() reads the marker, so a finding in a comment is still found by
prior_findings.py and private_findings.py.
"""
import os
import re
import shutil
import sys

# GitHub refuses a body over 65,536 characters. neutralise.py can still add to
# a part after it is cut.
LIMIT = 60000
MARK = re.compile(r"<!-- report-part ([0-9]{1,3})/([0-9]{1,3}) -->")
SAID = re.compile(r"^\*Part [0-9]+ of [0-9]+\.[^\n]*\*\n?", re.MULTILINE)
WHOLE = re.compile(r"<!--.*?-->|^```.*?^```[ \t]*$", re.DOTALL | re.MULTILINE)
TABLE_HEAD = re.compile(r"^\|[^\n]*\|\n\|(?: ?:?-{3,}:? ?\|)+\n", re.MULTILINE)
# Where to cut, best first, each with the least of the room a part must fill to
# be cut there. The last one takes any character.
BREAKS = ((re.compile(r"^(?=## )", re.MULTILINE), 0.4), (re.compile(r"^(?=### )", re.MULTILINE), 0.4),
          (re.compile(r"\n\n+"), 0.4), (re.compile(r"\n"), 0.1), (re.compile(r"\s"), 0.1))


def cut_at(text, room):
    """Where the first part of `text` ends: at most `room` characters in."""
    held = [m.span() for m in WHOLE.finditer(text)]
    for pattern, least in BREAKS:
        spots = [m.end() for m in pattern.finditer(text, 0, room)
                 if m.end() >= room * least and not any(a < m.end() < b for a, b in held)]
        if spots:
            return spots[-1]
    return room


def table_over(text, at):
    """The header of the table a cut at `at` goes through, or nothing."""
    if text[at:at + 1] != "|" or text[at - 1:at] != "\n":
        return ""
    start = at
    while start > 0 and text[text.rfind("\n", 0, start - 1) + 1:start].startswith("|"):
        start = text.rfind("\n", 0, start - 1) + 1
    head = TABLE_HEAD.match(text, start)
    return head.group(0) if head and head.end() < at else ""


def parts(text, limit=LIMIT):
    if len(text) <= limit:
        return [text]
    # Room for the lines a part gets below.
    room = limit - 200
    out, rest, again = [], text, ""
    while len(again) + len(rest) > room:
        at = cut_at(rest, room - len(again))
        out.append(again + rest[:at])
        # A header wider than a part could never be carried over.
        again = table_over(rest, at)
        again = again if len(again) < room // 4 else ""
        rest = rest[at:]
    if rest.strip():
        out.append(again + rest)
    n = len(out)
    done = [f"{out[0].rstrip()}\n\n*Part 1 of {n}. The report continues in the comments.*\n"
            f"<!-- report-part 1/{n} -->\n"]
    done += [f"<!-- report-part {i}/{n} -->\n*Part {i} of {n}.*\n\n{p.strip(chr(10))}\n"
             for i, p in enumerate(out[1:], 2)]
    return done


def continues(body):
    """True when an issue's body is the first of several parts."""
    m = MARK.search(body)
    return bool(m) and int(m.group(1)) == 1 and int(m.group(2)) > 1


def join(body, comments):
    """The whole report from an issue's body and its comments' bodies. A comment
    without a marker is a reader's and is left out."""
    found = {}
    for c in comments:
        m = MARK.match(c.lstrip())
        if m and int(m.group(1)) > 1:
            found.setdefault(int(m.group(1)), c)
    whole = [body] + [found[i] for i in sorted(found)]
    return "\n\n".join(SAID.sub("", MARK.sub("", p)).strip("\n") for p in whole) + "\n"


def main():
    src, folder = sys.argv[1:3]
    with open(src, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    for i, part in enumerate(parts(text), 1):
        with open(os.path.join(folder, f"{i:03d}.md"), "w", encoding="utf-8") as fh:
            fh.write(part)


if __name__ == "__main__":
    main()
