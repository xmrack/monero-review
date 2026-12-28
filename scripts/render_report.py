#!/usr/bin/env python3
"""Write review.md from the review pass's structured output.

    python3 scripts/render_report.py EXEC_LOG OUT [EARLIER_REVIEWS]
    python3 scripts/render_report.py --earlier-reviews N FILE

EXEC_LOG is the CLI's stream-json log. The report is the `structured_output`
of its last `result` record with `status: final`. A `waiting` result is the
Lead's placeholder while its fleet runs, before or after; a later result that
failed, says `none` or carries anything else withdraws the report. It is
checked against report_schema.json here, whatever the CLI enforced.

Everything the harness parses -- headings, statuses, severities, locator
lines, the table skeleton, the disclosure marker and both stamps -- is written
by this script from enum, integer and pattern-checked fields. The model's text
only ever lands mid-line: newlines are folded, HTML comments are broken, and
the one line it starts is escaped.

EARLIER_REVIEWS is the harness's count of earlier reviews of the pull
request, said under the summary; anything but a number leaves it out.
--earlier-reviews puts N in that line of a rendered FILE, or takes the line
out when N is not a number.

Exits 1, writing nothing, when there is no usable report. Prints nothing taken
from the report.
"""
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
SCHEMA = os.path.join(HERE, "report_schema.json")
EARLIER_ORDER = ("Still holds", "Fixed", "Does not hold", "Refuted now", "Not settled")
CAME_FROM = {"introduced": "Introduced by this change",
             "newly-reachable": "Newly reachable",
             "pre-existing": "Pre-existing"}
STAMP_FIELDS = ("profile", "units", "cells", "failedCells", "angles", "candidates", "confirmed",
                "published", "fixedOnMaster", "merged", "preExisting", "refuted", "unverified", "unaccounted",
                "deferred", "drift", "driftPublished", "comments", "prior", "privacy", "funds")
# Any line break a Markdown renderer or a regex could take as one.
BREAKS = re.compile(r"[ \t]*[\r\n\v\f\x1c-\x1e\x85  ]+[ \t]*")
# Control characters, lone surrogates, and the marks that reorder what a
# reader sees.
CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f\ud800-\udfff\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


class Invalid(Exception):
    pass


KEYWORDS = {"$ref", "$defs", "enum", "type", "properties", "required", "additionalProperties", "items",
            "minItems", "maxItems", "maxLength", "pattern", "minimum", "maximum"}


def check(value, schema, root, path="$"):
    """The subset of JSON Schema report_schema.json uses."""
    if set(schema) - KEYWORDS:
        raise Invalid(f"{path}: schema keyword unsupported")
    if "$ref" in schema:
        schema = root["$defs"][schema["$ref"].rsplit("/", 1)[1]]
    if "enum" in schema:
        if value not in schema["enum"] or isinstance(value, bool):
            raise Invalid(f"{path}: not one of the allowed values")
        return
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            raise Invalid(f"{path}: not an object")
        props = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                raise Invalid(f"{path}: missing {name}")
        for name, v in value.items():
            if name not in props:
                if schema.get("additionalProperties", True) is False:
                    raise Invalid(f"{path}: unexpected property")
                continue
            check(v, props[name], root, f"{path}.{name}")
    elif kind == "array":
        if not isinstance(value, list):
            raise Invalid(f"{path}: not an array")
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            raise Invalid(f"{path}: wrong number of items")
        for i, v in enumerate(value):
            check(v, schema["items"], root, f"{path}[{i}]")
    elif kind == "string":
        if not isinstance(value, str):
            raise Invalid(f"{path}: not a string")
        if len(value) > schema.get("maxLength", len(value)):
            raise Invalid(f"{path}: too long")
        # Every pattern is anchored at both ends. fullmatch, because `$` alone
        # also matches before a final newline.
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise Invalid(f"{path}: does not match its pattern")
    elif kind == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            raise Invalid(f"{path}: not an integer")
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            raise Invalid(f"{path}: out of range")
    else:
        raise Invalid(f"{path}: schema type {kind!r} unsupported")


def results(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(e, dict) and e.get("type") == "result":
                yield e


def load(path):
    out, seen = None, False
    for result in results(path):
        seen = True
        got = result.get("structured_output")
        status = got.get("status") if isinstance(got, dict) else None
        if result.get("is_error") or result.get("subtype") != "success":
            out = None
        elif status == "final":
            out = got
        elif status != "waiting":
            out = None
    if not seen:
        raise Invalid("no result record")
    if out is None:
        raise Invalid("no final report stands at the end of the log")
    with open(SCHEMA, encoding="utf-8") as fh:
        schema = json.load(fh)
    check(out, schema, schema)
    if "report" not in out:
        raise Invalid("a final result with no report")
    return out["report"]


def text(s):
    """Model prose for the middle of a line."""
    s = CONTROL.sub("", BREAKS.sub(" ", s)).strip()
    # The provenance label is the harness's: disclosure.py reads it anywhere in
    # a finding's block.
    s = re.sub(r"(?i)\*(?=[\s*_]*where\s+it\s+came\s+from)", r"\\*", s)
    # No HTML comment can open or close inside it: those carry the stamps.
    return s.replace("<!", "&lt;!").replace("-->", "--&gt;")


def lead(s):
    """Model prose that starts a line: never a heading, list, quote, table,
    fence, locator or rule."""
    s = text(s)
    m = re.match(r"(\d+)([.)])", s)
    if m:
        return m.group(1) + "\\" + s[len(m.group(1)):]
    if s.startswith("`"):
        # A backslash would break the code span; a zero-width space does not show.
        return "\u200b" + s
    if s[:1] and s[0] in "#>|*+-=~_<[!:\\":
        return "\\" + s
    return s


def title(s):
    # `(was SEVERITY)` after a title is the harness's.
    return re.sub(r"\(\s*was\b", "(formerly", text(s), flags=re.IGNORECASE)


def cell(s):
    return text(s).replace("|", "\\|")


def symbol(s):
    return text(s).replace("`", "'") or "?"


def struck(s):
    """A refuted proposal, for between `~~`."""
    # Its own `~~` goes before text(): removing anything after it can join `<`
    # to `!`. Control characters go first, so none is left to hide one.
    s = text(CONTROL.sub("", BREAKS.sub(" ", s)).replace("~~", "")) or "?"
    # A third `~` beside the harness's two would open a fence, and an address
    # at the end would run on into the closing two when neutralise.py marks it.
    end = " \u200b" if re.search(r"(?i)(?:\]\(|://|www\.|github\.com/)\S*$", s) else "\u200b" if s[-1] == "~" else ""
    return ("\u200b" if s[0] == "~" else "") + s + end


def site_line(site, angles, tail=""):
    return (f"`{site['path']}:{site['line']}` · `{symbol(site['symbol'])}` · "
            f"{site['agreed']}/{angles} angles agreed{tail}")


def earlier_count(s):
    return int(s) if isinstance(s, str) and re.fullmatch(r"[0-9]{1,6}", s) else None


def earlier_line(n):
    if n == 0:
        return "This is the first review of this pull request."
    return f"This pull request was reviewed {'once' if n == 1 else f'{n} times'} before."


EARLIER_LINE = re.compile(r"This is the first review of this pull request\.|"
                          r"This pull request was reviewed (?:once|[0-9]+ times) before\.")


def recount(body, n):
    """The count line, four below `## Summary` where render() puts it, set to
    n or taken out."""
    lines = body.split("\n")
    if "## Summary" not in lines:
        return body
    i = lines.index("## Summary") + 4
    if i >= len(lines) or not EARLIER_LINE.fullmatch(lines[i]):
        return body
    if n is None:
        del lines[i:i + 2]
    else:
        lines[i] = earlier_line(n)
    return "\n".join(lines)


def finding_lines(f, angles):
    tail = " · not introduced by this pull request" if f["provenance"] == "pre-existing" else ""
    out = [f"### [{f['severity']}] {title(f['title'])}", ""]
    out += [site_line(s, angles, tail) for s in f["sites"]]
    if len(f["sites"]) > 1 and f.get("sameDefectBecause", "").strip():
        out.append(f"Same defect because: {text(f['sameDefectBecause'])}")
    out.append("")
    if f.get("panelSplit", "").strip():
        out += [f"**Panel split.** {text(f['panelSplit'])}", ""]
    out += [f"**Defect.** {text(f['defect'])}", "",
            f"**Impact.** {text(f['impact'])}",
            f"**Needs:** {text(f['needs'])}", "",
            f"**Fix.** {text(f['fix'])}", "",
            f"**Where it came from.** {CAME_FROM[f['provenance']]}: {text(f['cameFrom'])}", ""]
    if f.get("onMaster", "").strip():
        out += [f"**On master.** {text(f['onMaster'])}", ""]
    return out


def fixed_lines(x):
    out = [f"### {title(x['title'])} (was {x['was']})", ""]
    out += [f"`{s['path']}:{s['line']}` · `{symbol(s['symbol'])}` · confirmed on the pull request's head"
            for s in x["sites"]]
    shas = ", ".join(f"`{c['sha']}`" + (f" (PR {c['pr']})" if "pr" in c else "") for c in x["fixedBy"])
    return out + ["", f"**Defect.** {text(x['defect'])}", "",
                  f"**Fixed on master.** {text(x['fixedOnMaster'])} Fixed by {shas}.", ""]


def render(r, earlier=None):
    angles = r["stamp"]["angles"]
    out = [f"# Security review of {title(r['prTitle'])}", "",
           f"**Result:** {text(r['result'])}",
           f"**Change:** {text(r['change'])}",
           f"**Head:** {text(r['head'])}", "",
           "## Summary", "", lead(r["summary"]), ""]
    if earlier is not None:
        out += [earlier_line(earlier), ""]
    out += ["## Findings", ""]
    findings = r["findings"]
    if not findings:
        out += ["None.", ""]
    if len(findings) > 1:
        out += ["| id | sev | pre-existing | what is wrong | where | the fix |",
                "| --- | --- | :---: | --- | --- | --- |"]
        for f in findings:
            pre = "✅" if f["provenance"] == "pre-existing" else ""
            out.append(f"| {f['id']} | {f['severity']} | {pre} | {cell(f['what'])} | "
                       f"{cell(f['where'])} | {cell(f['fixBrief'])} |")
        out.append("")
    for f in findings:
        out += finding_lines(f, angles)
    if r["earlier"]:
        out += ["## Earlier findings", ""]
        for status in EARLIER_ORDER:
            out += [f"- **{e['status']}** · `#{e['issue']}` · {title(e['title'])} (was {e['was']})"
                    f" · {text(e['settles'])}" for e in r["earlier"] if e["status"] == status]
        out.append("")
    out += ["## Refuted", ""]
    out += [f"- ~~{struck(x['proposal'])}~~: {text(x['reason'])}" for x in r["refuted"]] or ["- none"]
    out.append("")
    if r["fixedOnMaster"]:
        out += ["## Fixed on master", ""]
        for x in r["fixedOnMaster"]:
            out += fixed_lines(x)
    for heading, key in (("Needs human review", "needsHumanReview"),
                         ("Comment discrepancy", "commentDiscrepancy")):
        if r[key]:
            out += [f"## {heading}", ""]
            out += [f"- `{x['path']}:{x['line']}` · {text(x['text'])}" for x in r[key]]
            out.append("")
    for heading, key in (("Not covered", "notCovered"), ("Checked and clear", "checkedClear")):
        out += [f"## {heading}", ""] + ([f"- {text(x)}" for x in r[key]] or ["- none"]) + [""]
    cov = r["coverage"]
    out += ["## Coverage", "", "| area | files | read for |", "| --- | --- | --- |"]
    out += [f"| {cell(a['area'])} | {cell(a['files'])} | {cell(a['readFor'])} |" for a in cov["areas"]]
    lines = [(label, cov.get(key, "").strip()) for label, key in (
        ("Accounted for.", "accountedFor"), ("Not accounted for.", "notAccountedFor"),
        ("Not read.", "notRead"), ("Across areas.", "acrossAreas"), ("Second look.", "secondLook"),
        ("Handed on.", "handedOn"), ("Refactors.", "refactors"), ("Corrections.", "corrections"))]
    lines = [f"**{label}** {text(v)}" for label, v in lines if v]
    if lines:
        out += [""] + lines
    out.append("")
    if r["disclosure"] != "none":
        out.append(f"<!-- disclosure reason={r['disclosure']} -->")
    if r["workflowUpdates"]:
        blob = json.dumps(r["workflowUpdates"], ensure_ascii=True)
        blob = blob.replace("<", "\\u003c").replace(">", "\\u003e")
        # disclosure.py reads any comment holding the word as a marker.
        blob = re.sub(r"(?i)d(?=isclosure)", lambda m: "\\u%04x" % ord(m.group()), blob)
        out += ["<!-- workflow-updates", blob, "-->"]
    s = r["stamp"]
    out.append("<!-- deep-scan " + " ".join(f"{k}={s[k]}" for k in STAMP_FIELDS) + " -->")
    return "\n".join(out) + "\n"


def main():
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "--earlier-reviews":
        try:
            with open(args[2], encoding="utf-8") as fh:
                body = fh.read()
            with open(args[2], "w", encoding="utf-8") as fh:
                fh.write(recount(body, earlier_count(args[1])))
        except OSError as exc:
            print(f"no recount: {exc}", file=sys.stderr)
            return 1
        return 0
    if len(args) not in (2, 3):
        print("usage: render_report.py EXEC_LOG OUT [EARLIER_REVIEWS]", file=sys.stderr)
        return 2
    exec_log, dest = args[:2]
    earlier = earlier_count(args[2]) if len(args) == 3 else None
    tmp = None
    try:
        # Whatever is there is not the report, and it may be a directory or a
        # link: the workspace is writable by every sandboxed shell.
        if os.path.isdir(dest) and not os.path.islink(dest):
            shutil.rmtree(dest)
        elif os.path.lexists(dest):
            os.unlink(dest)
        body = render(load(exec_log), earlier)
        # A fresh name, created exclusively, for the same reason.
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(dest)), prefix=".render-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.replace(tmp, dest)
    except (Invalid, OSError, ValueError) as exc:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        print(f"no report: {exc}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
