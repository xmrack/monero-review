#!/usr/bin/env python3
"""Checks the split route and long reports.

    python3 -I scripts/test_public_copy.py

public_copy.py: nothing of a withheld finding is in the copy, the copy's stamp
adds up, and everything it is unsure of leaves the report private whole.
disclosure.py --split: only findings in live code split a report.
issue_parts.py: a long report comes back from its parts, and the two readers
find the findings in the comments.
"""
import copy
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import issue_parts  # noqa: E402
import labels  # noqa: E402
import neutralise  # noqa: E402
import public_copy  # noqa: E402
import render_report as rr  # noqa: E402
import test_render_report as base  # noqa: E402

FAILED = []
TOKEN = "zzleakzz"


def check(name, ok):
    if not ok:
        FAILED.append(name)
        print(f"FAILED: {name}")


def report(**over):
    """The sample report with a HIGH in live code as F1, named in every field."""
    r = copy.deepcopy(base.REPORT)
    f = r["findings"][0]
    f["provenance"] = "pre-existing"
    f["sites"] = [dict(f["sites"][0], path="src/p2p/own.cpp", symbol="own::site")]
    for key in ("title", "what", "where", "fixBrief", "defect", "impact", "needs", "fix", "cameFrom"):
        f[key] = f"{TOKEN} {f[key]}"
    r["result"] = "3 findings: 1 HIGH, 1 MEDIUM, 1 LOW · 2 introduced here, 1 pre-existing · a peer can stall sync"
    r["summary"] = "Bounds the ping reply. F2 needs a look, and F3 is minor."
    r["fixedOnMaster"] = []
    r["disclosure"] = "none"
    r["earlier"][1]["settles"] = "published as F3"
    r["stamp"].update(fixedOnMaster=0, confirmed=5, candidates=6, privacy=2, funds=1)
    r.update(over)
    return r


class Case:
    """One report on disk, with its render and the gate's verdict."""

    def __init__(self, r, private=("F1",), rule="live-code", verdict=None, state="open"):
        self.dir = tempfile.mkdtemp(dir=ROOT)
        self.r, self.state = r, state
        base.exec_log(r, self.path("log.jsonl"))
        self.write("rendered.md", rr.render(r))
        heads = {f["id"]: f"### [{f['severity']}] {rr.title(f['title'])}" for f in r["findings"]}
        heads.update({x["title"]: f"### {rr.title(x['title'])} (was {x['was']})" for x in r["fixedOnMaster"]})
        severe = [f["id"] for f in r["findings"] if f["severity"] in ("CRITICAL", "HIGH")]
        self.write("verdict.json", json.dumps(verdict if verdict is not None else {
            "private": [{"finding": heads.get(i, i), "rule": rule, "where": "src/a.cpp:1", "why": "w"} for i in private],
            "public": [{"finding": heads[i], "why": "w"} for i in severe if i not in private]}))

    def path(self, name):
        return os.path.join(self.dir, name)

    def write(self, name, body):
        with open(self.path(name), "w", encoding="utf-8") as fh:
            fh.write(body)

    def read(self, name):
        with open(self.path(name), encoding="utf-8") as fh:
            return fh.read()

    def run(self, script, *args):
        return subprocess.run([sys.executable, "-I", os.path.join(HERE, script), *args], text=True,
                              capture_output=True, env=dict(os.environ, PR_STATE=self.state))

    def copy(self, mode, answer=None):
        extra = []
        if answer is not None:
            self.write("answer.txt", answer if isinstance(answer, str) else json.dumps(answer))
            extra = ["--answer", self.path("answer.txt")]
        got = self.run("public_copy.py", mode, "--log", self.path("log.jsonl"), "--rendered", self.path("rendered.md"),
                       "--verdict", self.path("verdict.json"), "--out", self.path("split"), *extra)
        check("public_copy.py printed something", not got.stdout and not got.stderr)
        return got.returncode

    def units(self):
        return json.loads(self.read("split/state.json"))["units"]

    def clear(self):
        return self.copy("apply", {"checked": len(self.units()), "reveals": []})

    def route(self, private=None, split=True):
        args = ["--verdict", self.path("verdict.json")]
        if private is not None:
            self.write("private.json", json.dumps({"ok": True, "issues": private}))
            args += ["--private", self.path("private.json"), "--pr", "77"]
        if split:
            args += ["--split", self.path("split")]
        return self.run("disclosure.py", *args, self.path("rendered.md")).stdout.split("\n")[0]


def stamp(body):
    line = re.findall(r"<!-- deep-scan [^>]*-->", body)[-1]
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}


def copies():
    c = Case(report())
    check("a live HIGH alone can be split", c.copy("prepare") == 0)
    check("not split before the check cleared it", c.route() == "route=private")
    check("an answer that names nothing clears it", c.clear() == 0)
    check("split", c.route() == "route=split")
    check("private without --split", c.route(split=False) == "route=private")
    public, held, whole = c.read("split/public.md"), c.read("split/withheld.md"), c.read("rendered.md")
    check("the finding is not in the copy", TOKEN not in public and TOKEN in held and TOKEN in whole)
    check("what is left is numbered again",
          "F1 needs a look, and F2 is minor" in public and "published as F2" in public and "F3" not in public)
    check("the count line", "**Result:** 2 findings: 1 MEDIUM, 1 LOW · 1 introduced here, 1 pre-existing · a peer" in public)
    check("no corrections and no marker", "workflow-updates" not in public and "disclosure" not in public)
    s, headings = stamp(public), len(re.findall(r"^### \[", public, re.MULTILINE))
    check("the stamp adds up", s["confirmed"] + s["refuted"] + s["unverified"] == s["candidates"]
          and s["published"] + s["fixedOnMaster"] + s["merged"] + s["preExisting"] == s["confirmed"]
          and s["published"] == headings == 2 and s["preExisting"] == 1)
    c.write("labels.md", public)
    got = c.run("labels.py", c.path("labels.md")).stdout.split()
    check("the copy's labels", "high" not in got and {"medium", "low"} <= set(got))
    c.write("labels.md", held)
    check("the private issue's labels", set(c.run("labels.py", c.path("labels.md")).stdout.split()) == {"high", "pre-existing"})
    stripped = c.run("disclosure.py", "--strip", c.path("split/public.md")).stdout
    check("proposal counts by class are cut", "privacy=" not in stripped and "funds=" not in stripped and "comments=" in stripped)

    # A field that names the withheld finding is cut from the copy and kept in
    # the private body.
    r = report()
    r["earlier"][1]["settles"] = f"published as F1 {TOKEN}"
    r["refuted"].append({"proposal": "another", "reason": f"see F1 {TOKEN}"})
    r["stamp"]["refuted"] += 1
    r["stamp"]["candidates"] += 1
    for key in ("notCovered", "checkedClear"):
        r[key].append(f"F1 was checked twice {TOKEN}")
    r["commentDiscrepancy"].append({"path": "src/b.cpp", "line": 9, "text": f"See F1 {TOKEN}"})
    r["needsHumanReview"].append({"path": "src/b.cpp", "line": 9, "text": f"See F1 {TOKEN}"})
    r["coverage"]["areas"].append({"area": "x", "files": "1", "readFor": f"F1 {TOKEN}"})
    for key in public_copy.LINES:
        r["coverage"][key] = f"Kept {key}. F1 moved {TOKEN}."
    r["stamp"].update(comments=2, drift=2, driftPublished=2)
    c = Case(r)
    check("prepare with references", c.copy("prepare") == 0 and c.clear() == 0 and c.route() == "route=split")
    public, held = c.read("split/public.md"), c.read("split/withheld.md")
    check("every reference is cut", TOKEN not in public and public_copy.GONE not in public)
    check("nothing beside it is", all(f"Kept {key}." in public for key in public_copy.LINES))
    check("and each is kept privately", held.count("It names a withheld finding.") == 7 + len(public_copy.LINES))
    s = stamp(public)
    check("the counts follow", (s["prior"], s["refuted"], s["comments"], s["driftPublished"]) == (2, 1, 1, 1)
          and s["confirmed"] + s["refuted"] + s["unverified"] == s["candidates"])

    # Naming a finding leaves the summary that cites it marked, not cleared.
    c = Case(report())
    c.copy("prepare")
    unit = [i for i, u in enumerate(c.units(), 1) if u[0].startswith("finding:")][0]
    rc = c.copy("apply", {"checked": len(c.units()), "reveals": [{"unit": f"U{unit}", "why": "w"}]})
    check("a summary citing a finding named later is marked", rc == 3
          and public_copy.GONE in dict((u[0], u[2]) for u in c.units())["summary"] and c.clear() == 1)

    # A summary that names it cannot be cleared as it stands.
    c = Case(report(summary="F1 is the one that matters."))
    check("a named summary is never cleared", c.copy("prepare") == 0 and c.clear() == 1
          and not os.path.exists(c.path("split")) and c.route() == "route=private")

    # Every passage the check can name: it is gone, or written again, or the
    # whole report stays private.
    c = Case(report(summary="Bounds the ping reply and says so."))
    c.copy("prepare")
    first = c.units()
    for i, (key, _, said) in enumerate(first, 1):
        c.copy("prepare")
        rc = c.copy("apply", {"checked": len(first), "reveals": [{"unit": f"U{i}", "why": "w"}],
                              "summary": "Bounds the ping reply.", "reach": "nothing else"})
        if key in ("prTitle", "change", "head"):
            check(f"{key} named gives up", rc == 1 and not os.path.exists(c.path("split")))
            continue
        left = [u for u in c.units() if u[0] == key]
        check(f"{key} named is asked again", rc == 3 and c.route() == "route=private")
        check(f"{key} named is gone", left == [] or (key in ("summary", "reach") and left[0][2] != said))
        check(f"{key} then clears", c.clear() == 0 and c.route() == "route=split")

    n = len(first)
    for name, answer in {
            "no answer": "", "prose": "looks fine to me", "not an object": "[]", "no count": {"reveals": []},
            "a wrong count": {"checked": n - 1, "reveals": []}, "a boolean count": {"checked": True, "reveals": []},
            "no list": {"checked": n}, "an unknown passage": {"checked": n, "reveals": [{"unit": f"U{n + 1}", "why": "w"}]},
            "passage 0": {"checked": n, "reveals": [{"unit": "U0", "why": "w"}]},
            "no reason": {"checked": n, "reveals": [{"unit": "U6"}]},
            "no new summary": {"checked": n, "reveals": [{"unit": "U5", "why": "w"}]},
            "a long summary": {"checked": n, "reveals": [{"unit": "U5", "why": "w"}], "summary": "x" * 901}}.items():
        c.copy("prepare")
        check(f"{name} gives up", c.copy("apply", answer) == 1 and not os.path.exists(c.path("split")))
    c.copy("prepare")
    rounds = [c.copy("apply", {"checked": len(c.units()), "reveals": [{"unit": "U5", "why": "w"}], "summary": f"Try {i}."})
              for i in range(public_copy.MAX_ROUNDS)]
    check("the check is asked a bounded number of times", rounds == [3] * (public_copy.MAX_ROUNDS - 1) + [1])
    c.copy("prepare")
    c.write("rendered.md", c.read("rendered.md") + "x")
    check("a render that is not this report's gives up", c.copy("prepare") == 1)


def routes():
    """What may be split, and what stays private whole."""
    r = report()
    r["findings"][1]["severity"] = "HIGH"
    for name, c in {
            "a critical fix": Case(report(), private=("the patch",), rule="critical-fix"),
            "a public report": Case(base.REPORT | {"fixedOnMaster": [], "stamp": report()["stamp"]}, private=()),
            "no verdict": Case(report(), verdict={}),
            "an undecided HIGH": Case(r, verdict={"private": [], "public": []})}.items():
        if name != "a public report":
            check(f"{name} is private", c.route() == "route=private")
        check(f"{name} cannot be split", c.copy("prepare") == 1 and c.route() != "route=split")
    both = Case(report(), verdict={"private": [
        {"finding": f"### [HIGH] {rr.title(report()['findings'][0]['title'])}", "rule": "live-code", "where": "a", "why": "w"},
        {"finding": "the patch", "rule": "critical-fix", "where": "a", "why": "w"}], "public": []})
    check("live code beside a critical fix stays whole", both.copy("prepare") == 1 and both.route() == "route=private")

    merged = Case(report(), state="merged")
    check("a merged pull request's HIGH is split", merged.copy("prepare") == 0 and merged.clear() == 0
          and merged.route() == "route=split")
    fixed = Case(report(fixedOnMaster=[dict(base.REPORT["fixedOnMaster"][0], title=f"{TOKEN} stale")],
                        stamp=dict(report()["stamp"], fixedOnMaster=1, confirmed=6, candidates=7)),
                 private=("F1", f"{TOKEN} stale"), state="merged")
    check("a HIGH fixed on master is withheld too", fixed.copy("prepare") == 0 and fixed.clear() == 0
          and TOKEN not in fixed.read("split/public.md") and f"{TOKEN} stale" in fixed.read("split/withheld.md")
          and stamp(fixed.read("split/public.md"))["fixedOnMaster"] == 0 and fixed.route() == "route=split")

    # The private repository is read after the copy is made.
    c = Case(report())
    c.copy("prepare")
    c.clear()
    f, other = c.r["findings"][0], c.r["findings"][1]
    entry = lambda f: {"severity": f["severity"], "title": f"[{f['severity']}] {rr.title(f['title'])}",
                       "where": f"`{f['sites'][0]['path']}:{f['sites'][0]['line']}` · `{f['sites'][0]['symbol']}`"}
    held = lambda f, pr="", n=5: {"issue": n, "pr": pr, "unverified": False,
                                  "findings": [dict(entry(f), severity="HIGH")]}
    away = dict(f, sites=[dict(f["sites"][0], path="src/z.cpp", symbol="zed")])
    check("nothing matches the private repository", c.route([held(dict(away, title="Something else"))]) == "route=split")
    check("the withheld finding was reported before", c.route([held(f, n=6)]) == "route=split")
    check("another finding was", c.route([held(other)]) == "route=private")
    check("an open private review of this pull request", c.route([held(away, pr="77")]) == "route=private")
    c.write("private.json", "{}")
    got = c.run("disclosure.py", "--verdict", c.path("verdict.json"), "--private", c.path("private.json"), "--pr", "77",
                "--split", c.path("split"), c.path("rendered.md")).stdout
    check("an unread private repository", got.startswith("route=private"))
    for name, spoil in {"uncleared": lambda s: s.update(cleared=False), "truthy": lambda s: s.update(cleared=1),
                        "other findings": lambda s: s.update(withheld=["x"])}.items():
        state = json.loads(c.read("split/state.json"))
        keep = c.read("split/state.json")
        spoil(state)
        c.write("split/state.json", json.dumps(state))
        check(f"{name} state", c.route() == "route=private")
        c.write("split/state.json", keep)
    c.write("split/public.md", c.read("rendered.md"))
    check("a copy that still holds the finding", c.route() == "route=private")
    c.write("split/public.md", "")
    check("an empty copy", c.route() == "route=private")


def long_report():
    r = copy.deepcopy(base.REPORT)
    r["findings"] = [dict(r["findings"][i % 3], id=f"F{i + 1}", title=f"Finding number {i + 1}",
                          defect=f"Frame {i}. " * 150) for i in range(60)]
    r["checkedClear"] = [f"check {i} " + "y" * 700 for i in range(80)]
    r["coverage"]["areas"] = [{"area": f"area {i}", "files": "z" * 1400, "readFor": "bounds"} for i in range(60)]
    r["stamp"].update(published=60, confirmed=63, candidates=64)
    return rr.render(r)


def parts():
    short = rr.render(base.REPORT)
    check("a report that fits is unchanged", issue_parts.parts(short) == [short] and not issue_parts.continues(short))
    whole = long_report()
    got = issue_parts.parts(whole)
    check("a long one is cut", len(got) > 3 and all(len(p) <= issue_parts.LIMIT for p in got))
    check("each part has its marker", [issue_parts.MARK.search(p).groups() for p in got]
          == [(str(i), str(len(got))) for i in range(1, len(got) + 1)] and issue_parts.continues(got[0]))
    check("no comment is cut", all(p.count("<!--") == p.count("-->") for p in got))
    for p in got:
        rows = [i for i, line in enumerate(p.split("\n")) if line.startswith("|")]
        lines = p.split("\n")
        check("a cut table has its header", all(lines[i - 1].startswith("|") or re.match(r"\|[ :|-]+\|$", lines[i + 1])
                                                for i in rows))
    # Published as neutralise.py leaves it, read back in any order, with a
    # reader's comments in between.
    sent = [neutralise.neutralise(p, "monero-project/monero") for p in got] if hasattr(neutralise, "neutralise") else got
    sent = [p[0] if isinstance(p, tuple) else p for p in sent]
    check("the markers survive neutralise.py", [bool(issue_parts.MARK.search(p)) for p in sent] == [True] * len(got))
    back = issue_parts.join(got[0], ["nice find", *reversed(got[1:]), "x <!-- report-part 2/9 -->"])
    words = lambda s: [w for w in re.findall(r"\S+", s)]
    heads = lambda s: re.findall(r"^#+ .*$", s, re.MULTILINE)
    check("nothing is lost", heads(back) == heads(whole) and all(back.count(f"check {i} ") == 1 for i in range(80))
          and all(back.count(f"| area {i} |") == 1 for i in range(60)) and set(words(whole)) <= set(words(back)))
    check("nothing is added", back.count("report-part") == 0 and "The report continues" not in back)
    for body in ("w" * 200000, "a b " * 50000, "x\n" * 70000, "<!-- " + "c" * 59000 + " -->\n" + "d\n" * 40000,
                 "e\n" * 28000 + "```\n" + "in\n" * 2000 + "```\n" + "f\n" * 20000,
                 "| " + "h" * 40000 + " |\n| --- |\n" + "| r |\n" * 20000):
        got = issue_parts.parts(body)
        check(f"odd body {body[:8]!r}", all(len(p) <= issue_parts.LIMIT for p in got)
              and all(p.count("```") % 2 == 0 for p in got))


def readers():
    """prior_findings.py and private_findings.py against a stub of the API."""
    got = issue_parts.parts(long_report())
    bot, owner = "github-actions[bot]", "o"
    row = lambda body, who=bot: {"body": body, "user": {"login": who}}
    forged = got[1].replace("Finding number", "Forged number")
    issue = {"number": 9, "title": "Review: monero-project/monero#77 @ 0123456789ab", "body": got[0], "comments": 50,
             "state": "open", "user": {"login": bot}, "labels": [{"name": "pr-77"}],
             "created_at": "2026-12-01T00:00:00Z", "html_url": "x"}
    held = dict(issue, number=10, title="Withheld findings: monero-project/monero#77 @ 0123456789ab")
    comments = [row(forged, "stranger"), row("thanks", "stranger"), *map(row, got[1:])]

    class Stub(http.server.BaseHTTPRequestHandler):
        fail = False

        def do_GET(self):
            path = self.path.split("?")[0]
            if path.endswith("/comments"):
                body = [c for c in comments if "/o/public/" in path or c["user"]["login"] == bot]
            else:
                body = [issue, held] if "/o/private/" in path else [issue]
            self.send_response(500 if Stub.fail and path.endswith("/comments") else 200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = dict(os.environ, API=f"http://127.0.0.1:{server.server_port}", GH_TOKEN="t", REVIEW_BOT=bot)
    run = lambda script, *args: subprocess.run([sys.executable, "-I", os.path.join(HERE, script), *args], text=True,
                                               capture_output=True, env=env)
    private = json.loads(run("private_findings.py", "o/private").stdout)["issues"]
    names = lambda found: {int(n) for n in re.findall(r"Finding number (\d+)", json.dumps(found))}
    check("the private reader finds what is in comments", names(private[0]["findings"]) == set(range(1, 61)))
    check("withheld findings hold no pull request", [i["pr"] for i in private] == ["77", ""]
          and names(private[1]["findings"]) == set(range(1, 61)))
    prior = run("prior_findings.py", "o/public", "77", "f" * 40).stdout
    first = names(issue_parts.SAID.sub("", got[0]))
    check("the public reader does too", len(names(prior)) > len(first) and "Forged" not in prior)
    server.shutdown()


ROOT = tempfile.mkdtemp()


def main():
    import shutil
    try:
        copies()
        routes()
        parts()
        readers()
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    print("ok" if not FAILED else f"{len(FAILED)} failure(s)")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
