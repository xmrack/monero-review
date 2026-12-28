#!/usr/bin/env python3
"""Findings earlier reviews of a pull request published, as JSON on stdout.

Reads this repository's open review issues for the pull request -- only the
workflow's own or the repository owner's, titled `Review: <upstream>#<n> @
<sha>` -- at any head but the one under review, and returns one entry per
`### [SEVERITY]` heading under `## Findings` that no later review settled.

A later review settles a MEDIUM or LOW finding when its `## Earlier findings`
lists it as Fixed, Does not hold, Refuted now or Still holds (that review
published it again). Those statuses are report text, so a CRITICAL or HIGH
finding is never settled by them: it is read again until its issue is
closed. A MEDIUM or LOW one marked as not introduced by the pull request is
left out too: a review no longer reports those, so nothing reads them again.
Issues are never closed automatically, so the same finding can appear
in several; it is taken once, from the newest.

Usage: prior_findings.py <review-repo> <pr-number> <head-sha12>
       prior_findings.py --count [--any-author] <review-repo> <pr-number>

--count prints how many reviews of the pull request the repository holds:
its `Review:` issues at any head, open or closed. `--any-author` trusts every
issue, for the private repository. It prints nothing and exits 1 when the
listing cannot be read in full.
Env:   GH_TOKEN (optional), API (optional base URL, for testing),
       REVIEW_BOT (issue author to trust, default github-actions[bot]; the
       repository owner is trusted too, for reviews run locally and filed by
       hand).

Prints `[]` on any failure: this is context, never a reason to lose a review.
"""
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import issue_parts  # noqa: E402

API = os.environ.get("API", "https://api.github.com")
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
REVIEW_BOT = os.environ.get("REVIEW_BOT", "github-actions[bot]")
# A finding body is cut here; the reader re-reads the code anyway.
MAX_BODY = 2500
SEVERITY_ORDER = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
SETTLED = ("Still holds", "Fixed", "Does not hold", "Refuted now")
# A guard on fan-out; the most measured on one pull request was 26.
MAX_FINDINGS = 60
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1[ \t]*$|\Z)", re.M | re.S)
# On the locator line, as render_report.py writes it.
OLDER = re.compile(r"^`[^`\n]+` · .* · not introduced by this pull request[ \t]*$", re.M)
EARLIER = re.compile(
    r"^- \*\*(Still holds|Fixed|Does not hold|Refuted now|Not settled)\*\*"
    r" · `#(\d+)` · (.*?) \(was [A-Z]+\)", re.M)


def get(path, params):
    url = f"{API}{path}?" + "&".join(f"{k}={v}" for k, v in params.items())
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "monero-review",
        **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}),
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def key(title):
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def section(body, name):
    m = re.search(rf"^## {name}[ \t]*\n(.*?)(?=^## |\Z)", body, re.M | re.S)
    return m.group(1) if m else ""


def findings_of(body):
    """(severity, title, text) for each finding under `## Findings`."""
    out = []
    for part in re.split(r"^(?=### \[)", section(body, "Findings"), flags=re.M):
        h = re.match(r"### \[([A-Z]+)\][ \t]*(.*)\n", part)
        if not h:
            continue
        out.append((h.group(1), h.group(2).strip(), part[h.end():].strip()[:MAX_BODY]))
    return out


def settled_by(body):
    """(issue, title key) for each earlier finding this review settled."""
    text = section(FENCE.sub("", body), "Earlier findings")
    return {(int(n), key(t)) for s, n, t in EARLIER.findall(text) if s in SETTLED}


def select(issues, owner, pr, head):
    title_re = re.compile(rf"^Review: \S+#{re.escape(pr)} @ ([0-9a-f]{{12}})\b")
    trusted = {REVIEW_BOT, owner}
    out, seen, dropped, settled = [], set(), set(), set()
    # Newest first: a review can only settle findings of older ones, and a
    # finding repeated across reviews is taken from the latest.
    for issue in sorted(issues, key=lambda i: i["number"], reverse=True):
        if "pull_request" in issue:
            continue
        if (issue.get("user") or {}).get("login") not in trusted:
            continue
        t = title_re.match(issue.get("title", ""))
        if not t or t.group(1) == head:
            continue
        body = issue.get("body") or ""
        for sev, title, text in findings_of(body):
            k = key(title)
            if k in seen:
                continue
            if sev not in ("CRITICAL", "HIGH") and (
                    k in dropped or (issue["number"], k) in settled or OLDER.search(text)):
                dropped.add(k)
                continue
            seen.add(k)
            out.append({"issue": issue["number"], "sha": t.group(1),
                        "severity": sev, "title": title, "body": text})
        settled |= settled_by(body)
    rank = {s: i for i, s in enumerate(SEVERITY_ORDER)}
    out.sort(key=lambda f: rank.get(f["severity"], len(rank)))
    if len(out) > MAX_FINDINGS:
        print(f"warn: {len(out) - MAX_FINDINGS} earlier finding(s) over the cap left out",
              file=sys.stderr)
    return out[:MAX_FINDINGS]


def reviews(issues, owner, pr, any_author=False):
    title_re = re.compile(rf"^Review: \S+#{re.escape(pr)} @ [0-9a-f]{{12}}\b")
    trusted = {REVIEW_BOT, owner}
    return sum(1 for issue in issues
               if "pull_request" not in issue
               and (any_author or (issue.get("user") or {}).get("login") in trusted)
               and title_re.match(issue.get("title", "")))


def listing(repo, pr, state):
    issues = []
    for page in range(1, 11):
        rows = get(f"/repos/{repo}/issues", {
            "state": state, "labels": f"pr-{pr}", "per_page": 100, "page": page})
        issues.extend(rows)
        if len(rows) < 100:
            return issues, True
    return issues, False


def whole(repo, issues):
    """The issues, each body followed by the parts of its report that are in
    comments. Anyone can comment here, so only a trusted account's are read."""
    trusted = {REVIEW_BOT, repo.split("/")[0]}
    for issue in issues:
        body = issue.get("body") or ""
        if (not issue.get("comments") or not issue_parts.continues(body) or "pull_request" in issue
                or (issue.get("user") or {}).get("login") not in trusted):
            continue
        try:
            rows = get(f"/repos/{repo}/issues/{issue['number']}/comments", {"per_page": 100})
            issue["body"] = issue_parts.join(body, [
                c.get("body") or "" for c in rows if (c.get("user") or {}).get("login") in trusted])
        except Exception as exc:  # noqa: BLE001 -- the first part still counts
            print(f"warn: the comments of #{issue['number']} could not be read ({exc})", file=sys.stderr)
    return issues


def count(args):
    any_author = args[:1] == ["--any-author"]
    repo, pr = args[1:3] if any_author else args[:2]
    if not pr.isdigit():
        return 1
    try:
        issues, complete = listing(repo, pr, "all")
    except Exception:  # noqa: BLE001 -- a count is shown or left out, never guessed
        return 1
    if not complete:
        return 1
    print(reviews(issues, repo.split("/")[0], pr, any_author))
    return 0


def main():
    repo, pr, head = sys.argv[1], sys.argv[2], sys.argv[3][:12]
    issues, _ = listing(repo, pr, "open")
    print(json.dumps(select(whole(repo, issues), repo.split("/")[0], pr, head), indent=1))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--count"]:
        sys.exit(count(sys.argv[2:]))
    try:
        main()
    except Exception as exc:  # noqa: BLE001 -- context only, never fatal
        print(f"warn: earlier findings could not be read ({exc})", file=sys.stderr)
        print("[]")
