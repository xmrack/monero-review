#!/usr/bin/env python3
"""Make the public copy of a review that is private only for findings in live code.

    public_copy.py prepare --log EXEC_LOG --rendered rendered.md --verdict verdict.json
                           [--earlier N] --out DIR
    public_copy.py apply   --answer answer.txt  (and the same options)

`prepare` exits 0 when the report can be split and DIR/prompt.txt is ready for
the check, 1 when it cannot. `apply` reads the check's answer. It exits 0 when
the copy is cleared, 3 when the copy changed and DIR/prompt.txt must be asked
again, and 1 to give up. Every exit of 1 removes DIR, so the whole report goes
private.

DIR then holds public.md (the copy), withheld.md (the body of the private
issue) and state.json, which disclosure.py --split reads.

The copy is built from the structured report, never by editing review.md. The
withheld findings are left out, the rest are numbered again from F1, and the
count line and the stamp are worked out again from what is left. What remains
could still point at a withheld finding, so scripts/public_copy.md asks a model
with no tools to name every passage that does. A named passage is cut whole. A
named finding is withheld too. The summary, and the clause after the count in
`Result`, are written again by that model. The new copy is then asked about
again, and only an answer that names nothing clears it.

A copy says nothing about being one: every public report ends on the same line
about live CRITICAL and HIGH findings, whether or not it had any.

NEVER print anything taken from the report: the log is public.
"""
import argparse
import copy
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import disclosure  # noqa: E402
import render_report as rr  # noqa: E402

PROMPT = os.path.join(HERE, "public_copy.md")
# Times the check is asked before the report goes private whole.
MAX_ROUNDS = 4
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
FINDING_ID = re.compile(r"\bF[0-9]{1,3}\b")
# Stands in for a withheld finding's id. No copy that holds it is cleared.
GONE = "[withheld]"
LISTS = {"earlier": "earlier finding", "refuted": "refuted", "needsHumanReview": "needs human review",
         "commentDiscrepancy": "comment discrepancy", "notCovered": "not covered",
         "checkedClear": "checked and clear"}
LINES = ("accountedFor", "notAccountedFor", "notRead", "acrossAreas", "secondLook", "handedOn",
         "refactors", "corrections")
# Counts in `Result` that the copy works out again.
COUNTED = re.compile(r"introduced here|pre-?existing|newly reachable|fixed on master", re.IGNORECASE)


class GiveUp(Exception):
    pass


def finding_key(f):
    return disclosure.same_finding(f"### [{f['severity']}] {rr.title(f['title'])}")


def fixed_key(x):
    return disclosure.same_finding(f"### {rr.title(x['title'])} (was {x['was']})")


def strings(value):
    """Every text in a finding or a list entry."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k, v in value.items() if k != "id" for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []


def shown(name, v):
    """A list entry as its reader sees it, line numbers included."""
    if isinstance(v, str):
        return v
    if name == "earlier":
        return f"{v['status']} · #{v['issue']} · {v['title']} (was {v['was']}) · {v['settles']}"
    if "line" in v:
        return f"`{v['path']}:{v['line']}` · {v['text']}"
    return " | ".join(strings(v))


def sentences(s):
    return [p for p in re.split(r"(?<=[.!?])\s+", s.strip()) if p]


def reach_of(result):
    parts = [p.strip() for p in result.split("·")[1:]]
    return " · ".join(p for p in parts if p and not COUNTED.search(p))


def count_line(findings, fixed, reach):
    if findings:
        by = [(s, sum(f["severity"] == s for f in findings)) for s in SEVERITIES]
        line = (f"{len(findings)} finding{'s' if len(findings) != 1 else ''}: "
                + ", ".join(f"{n} {s}" for s, n in by if n))
        old = sum(f["provenance"] == "pre-existing" for f in findings)
        if old:
            line += f" · {len(findings) - old} introduced here, {old} pre-existing"
    else:
        line = "No findings"
    if fixed:
        line += f" · {len(fixed)} fixed on master since"
    return line + (f" · {reach}" if reach else "")


def relabel(value, names):
    """`value` with every finding id written as the copy numbers it."""
    if isinstance(value, str):
        return FINDING_ID.sub(lambda m: names.get(m.group(0), m.group(0)), value)
    if isinstance(value, dict):
        return {k: relabel(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [relabel(v, names) for v in value]
    return value


def build(report, state):
    """The copy as a report, and its units: [(key, label, text)], each one thing
    the check can name."""
    r = copy.deepcopy(report)
    withheld, dropped = set(state["withheld"]), set(state["dropped"])
    # A finding that names a withheld one goes with it.
    while True:
        gone = {f["id"] for f in r["findings"] if finding_key(f) in withheld}
        more = {finding_key(f) for f in r["findings"] if f["id"] not in gone
                and any(i in gone for s in strings(f) for i in FINDING_ID.findall(s))}
        if not more:
            break
        withheld |= more
    state["withheld"] = sorted(withheld)
    out_f = [f for f in r["findings"] if finding_key(f) in withheld]
    out_x = [x for x in r["fixedOnMaster"] if fixed_key(x) in withheld]
    r["findings"] = [f for f in r["findings"] if finding_key(f) not in withheld]
    r["fixedOnMaster"] = [x for x in r["fixedOnMaster"] if fixed_key(x) not in withheld]
    names = {f["id"]: GONE for f in out_f}
    names.update({f["id"]: f"F{i}" for i, f in enumerate(r["findings"], 1)})

    lost = dict.fromkeys(LISTS, 0)
    units = []

    def keep(key, label, value):
        """The value as the copy shows it, or None once it is cut."""
        value = relabel(value, names)
        said = shown(key.partition(":")[0], value)
        if key not in dropped and GONE in said:
            dropped.add(key)
            state["cut"].append({"what": label, "text": said, "why": "It names a withheld finding."})
        if key in dropped:
            return None
        units.append((key, label, said))
        return value

    summary = relabel(state["summary"] or r["summary"], names)
    reach = relabel(state["reach"] if state["reach"] is not None else reach_of(r["result"]), names)
    for key, label, value in (("prTitle", "title", r["prTitle"]), ("change", "change", r["change"]),
                              ("head", "head", r["head"]), ("reach", "result, after the count", reach),
                              ("summary", "summary", summary)):
        if value.strip():
            units.append((key, label, value))
    r["findings"] = [dict(relabel(f, names), id=names[f["id"]]) for f in r["findings"]]
    for f in r["findings"]:
        row = " | ".join((f["what"], f["where"], f["fixBrief"]))
        units.append((f"finding:{finding_key(f)}", f"finding {f['id']}",
                      " ".join(rr.finding_lines(f, r["stamp"]["angles"]) + [row])))
    for x in r["fixedOnMaster"]:
        units.append((f"fixed:{fixed_key(x)}", "fixed on master", " ".join(rr.fixed_lines(x))))
    for name, label in LISTS.items():
        kept = [keep(f"{name}:{i}", label, v) for i, v in enumerate(r[name])]
        lost[name] = sum(v is None for v in kept)
        r[name] = [v for v in kept if v is not None]
    cov = r["coverage"]
    cov["areas"] = [a for a in (keep(f"areas:{i}", "coverage area", a) for i, a in enumerate(cov["areas"]))
                    if a is not None]
    for name in LINES:
        if cov.get(name, "").strip():
            kept = [keep(f"{name}:{i}", "coverage", s) for i, s in enumerate(sentences(cov[name]))]
            cov[name] = " ".join(s for s in kept if s is not None)
    state["dropped"] = sorted(dropped)

    r["summary"] = summary
    r["result"] = count_line(r["findings"], r["fixedOnMaster"], reach)
    r["disclosure"] = "none"
    r["workflowUpdates"] = []
    s = r["stamp"]
    folded = sum(len(e["sites"]) - 1 for e in out_f + out_x)
    s["merged"] = max(0, s["merged"] - folded)
    s["published"] = len(r["findings"])
    s["fixedOnMaster"] = len(r["fixedOnMaster"])
    s["confirmed"] = s["published"] + s["fixedOnMaster"] + s["merged"] + s["preExisting"]
    s["refuted"] = max(0, s["refuted"] - lost["refuted"])
    s["candidates"] = s["confirmed"] + s["refuted"] + s["unverified"]
    s["prior"] = len(r["earlier"])
    s["comments"] = len(r["commentDiscrepancy"])
    s["driftPublished"] = len(r["needsHumanReview"])
    s["drift"] = max(s["driftPublished"], s["drift"] - lost["needsHumanReview"])
    return r, units, out_f, out_x


def private_body(report, state, out_f, out_x):
    """The withheld findings in full, and what else the copy leaves out."""
    r = report
    out = [f"# Withheld from the public review of {rr.title(r['prTitle'])}", "",
           "Only what is below was withheld. The rest of the review is public, under the usual title.", "",
           f"**Result before the split:** {rr.text(r['result'])}",
           f"**Change:** {rr.text(r['change'])}",
           f"**Head:** {rr.text(r['head'])}",
           f"**Summary before the split:** {rr.text(r['summary'])}", ""]
    if out_f:
        out += ["## Findings", ""]
        for f in out_f:
            out += rr.finding_lines(f, r["stamp"]["angles"])
    if out_x:
        out += ["## Fixed on master", ""]
        for x in out_x:
            out += rr.fixed_lines(x)
    if state["cut"]:
        out += ["## Also left out of the public review", ""]
        out += [f"- {c['what']}: {rr.text(c['text'])} ({rr.text(c['why'])})" for c in state["cut"]]
        out.append("")
    return "\n".join(out)


def write(path, body):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)


def stage(report, state, earlier, folder):
    """Write the copy, the private body, the prompt and the state."""
    r, units, out_f, out_x = build(report, state)
    if not out_f and not out_x:
        raise GiveUp
    public = rr.render(r, earlier)
    state["units"] = [[key, label, said] for key, label, said in units]
    write(os.path.join(folder, "public.md"), public)
    write(os.path.join(folder, "withheld.md"), private_body(report, state, out_f, out_x))
    with open(PROMPT, encoding="utf-8") as fh:
        prompt = [fh.read().rstrip(), ""]
    for lines in [rr.finding_lines(f, r["stamp"]["angles"]) for f in out_f] + [rr.fixed_lines(x) for x in out_x]:
        prompt += lines
    prompt += ["## The public copy", "", f"Its first line reads: {rr.text(r['result'])}", ""]
    prompt += [f"[U{i}] {label}: {rr.text(said)}" for i, (_, label, said) in enumerate(units, 1)]
    prompt += ["", f"There are {len(units)} passages, U1 to U{len(units)}.", ""]
    write(os.path.join(folder, "prompt.txt"), "\n".join(prompt))
    write(os.path.join(folder, "state.json"), json.dumps(state))
    return public


def replacement(answer, name, limit):
    got = answer.get(name)
    if not isinstance(got, str) or not got.strip() or len(got) > limit:
        raise GiveUp
    return " ".join(rr.text(got).split())


def settle(answer, state):
    """Record what the answer names. True when it names nothing."""
    units = state["units"]
    if not isinstance(answer, dict) or answer.get("checked") != len(units) \
            or isinstance(answer.get("checked"), bool) or not isinstance(answer.get("reveals"), list):
        raise GiveUp
    named = {}
    for entry in answer["reveals"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("why"), str):
            raise GiveUp
        m = re.fullmatch(r"U([0-9]{1,4})", str(entry.get("unit")))
        if not m or not 1 <= int(m.group(1)) <= len(units):
            raise GiveUp
        named[int(m.group(1)) - 1] = entry["why"]
    for i, why in sorted(named.items()):
        key, label, said = units[i]
        kind, _, rest = key.partition(":")
        if kind in ("prTitle", "change", "head"):
            raise GiveUp
        if kind == "summary":
            state["summary"] = replacement(answer, "summary", 900)
        elif kind == "reach":
            state["reach"] = replacement(answer, "reach", 200)
        elif kind in ("finding", "fixed"):
            state["withheld"].append(rest)
        else:
            state["dropped"].append(key)
        # A withheld finding is given in full above the list.
        if kind not in ("finding", "fixed"):
            state["cut"].append({"what": label, "text": said, "why": why})
    return not named


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("prepare", "apply"))
    for name in ("log", "rendered", "verdict", "out"):
        ap.add_argument(f"--{name}", required=True)
    ap.add_argument("--earlier", default="")
    ap.add_argument("--answer")
    a = ap.parse_args()
    try:
        report = rr.load(a.log)
        earlier = rr.earlier_count(a.earlier)
        whole = rr.render(report, earlier)
        with open(a.rendered, encoding="utf-8") as fh:
            if fh.read() != whole:
                raise GiveUp
        if a.mode == "prepare":
            shutil.rmtree(a.out, ignore_errors=True)
            heads = disclosure.withholdable(whole, disclosure.read_verdict(a.verdict), True)
            if not heads:
                raise GiveUp
            os.makedirs(a.out, mode=0o700)
            stage(report, {"withheld": sorted(heads), "dropped": [], "cut": [], "summary": None,
                           "reach": None, "rounds": 0, "cleared": False}, earlier, a.out)
            return 0
        with open(os.path.join(a.out, "state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        state["rounds"] += 1
        clear = settle(disclosure.read_verdict(a.answer), state)
        if not clear and state["rounds"] >= MAX_ROUNDS:
            raise GiveUp
        public = stage(report, state, earlier, a.out)
        if not clear:
            return 3
        if GONE in public:
            raise GiveUp
        state["cleared"] = True
        write(os.path.join(a.out, "state.json"), json.dumps(state))
        return 0
    except Exception:  # noqa: BLE001 -- anything at all leaves the whole report private
        shutil.rmtree(a.out, ignore_errors=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
