# Design notes

Why the review prompts are shaped as they are. No agent reads this file; the
rules themselves live in `.claude/specs/`, `.claude/skills/` and
`.claude/references/writing.md`.

## Tiers

- The standard tier replaced a single reviewer holding the whole change in one
  context. That shape degrades as a diff widens: every tool result stays in the
  window, so the files read last are read worst, and nothing checked they were
  read at all. It is not kept as a fallback because its report was
  indistinguishable from the fleet's; a session without `Workflow` stops
  instead of publishing a weaker review that reads the same.
- Standard drops the seam pass and the per-unit second look. On the one
  measured deep run those two were 28.1% of the fleet's cost and produced one
  candidate, which the panel refuted unanimously. Standard runs on every
  upstream pull request.
- The 1-1 advocate exists because a tie used to be filed as refuted on one
  verifier's word, and `## Refuted` then told a maintainer the idea had been
  checked and was wrong. At deep, a real defect usually dies to a verifier
  citing a guard it assumed rather than read, so near misses get re-read.
- The merge stage exists because one defect reached from two directions,
  published twice, shows the same bug twice and makes the real finding read as
  one of three. Nothing is nominated on most reports, and the stage then costs
  nothing.
- Measured once: deep on the carrot_core change (50 files, +11398/-3) took
  3h13m and $99.79 at API rates, 8 units, 22 research cells, 4 candidates, all
  refuted. Standard measured $6.62 on 13 files; the old single reviewer ran
  $1.10 to $18.10. One sample each; read the telemetry footer instead.
- `profile` defaults to `deep` on an unrecognised value so a typo costs money
  rather than coverage.
- A threat model comes first: one agent writes the attack scenarios the
  change opens or relies on, before the mapper partitions it. Map's classes
  come from a fixed list and a path floor, so they cannot say who attacks
  this change or how. Each scenario's classes (at most three, and three per
  unit, sharing one cell at deep) are added to the units it runs through, a
  file it runs through cannot be excluded and is read beside the scenario's
  other files, and each round-one researcher gets the scenarios through its
  unit (deep's seam pass, the ones across units) as questions beside its
  classes, never in place of them.
  Deep's second look gets none: it is there to look past the first aim. The
  scenarios come from a model that read the untrusted pull request text, so
  they are labelled as leads and never shape the partition. The mapper sees
  them without their classes: a mapper that picked those classes itself
  escaped the cap, and at deep gave a large change 30-42% more cells. No
  verifier, advocate or adjudicator is given them, because a verifier handed
  a hypothesis confirms it; a researcher reports one it could not settle in
  its own words. The workflow returns only their counts, and with no usable
  answer, a schema failure included, the run is the same as without the
  phase.
- On pull requests by `MONERO_DEVELOPERS`, `STRATEGIC_MODEL` writes the threat
  model and decides the verdicts: the Verify panel, the Re-look, the Recheck
  on master and the disclosure gate's first attempt. Their changes are the
  ones most likely to be merged, and the gate is where a quiet security fix by
  one goes private. The threat model is one call that steers every
  researcher. The Lead, mapping and research stay on the review's model,
  which is where the tokens go. The harness picks the model, never the
  review's own; the Lead only passes its line on, and the workflow takes only
  a top-tier model, at effort high (xhigh for the Re-look, the
  disclosure gate and, at deep, the Verify panel, on either model). Text that steers the Lead can still change
  what it passes, so the harness reads the log for what it passed, which
  models served the run, and, from the workflow's own progress record, whether
  the strategic model answered any threat-model or verdict call. A mismatch
  goes under the report's footer and in the verification note; a record that
  cannot settle it goes in the note only. A phase it served only in part is
  counted in the execution log only.
  A call the strategic model does not answer, or answers outside its schema,
  is asked of the review's model,
  so no vote is lost to a refusal or a rate limit; its gate attempt is an
  extra one, with at most half the time, and its answer stands only if
  usable.

## Running deep on GitHub Actions

`mode=deep` must name a PR number; `pr=sweep` is refused, and a `schedule`
tick carries no inputs, so the sweep is never deep by accident.

```bash
gh workflow run review.yml --repo xmrack/monero-review -f pr=11155
gh workflow run review.yml --repo xmrack/monero-review -f mode=deep -f pr=11155
```

- Both tiers get `Workflow` and six `Agent(...)` grants appended. Waiting
  needs `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`, or print mode kills the fleet
  after ten minutes. Measured on CLI 2.1.280: the Lead ends its turn and the
  workflow result arrives as a new turn. `TaskOutput` no longer exists.
- Deep sets `CLAUDE_CODE_RETRY_WATCHDOG=1` so a usage limit is waited out
  (headless runs never wait by default), raises the job timeout to 350
  minutes (concurrent agents are capped at `min(16, max(2, vCPUs - 2))`, which
  is 2 on these runners), never records a failed attempt against the PR, and
  labels the issue `deep-review`. The title is left alone: it is the dedup
  contract `select_prs.py` and `status.py` parse.
- No separate refutation pass runs on either tier: it would rewrite
  `review.md` in place and drop `## Coverage`.
- The first two CI deep runs passed `args` as a JSON string; the harness parses
  it, but an object is the documented shape.

## Report format

- The Lead returns the report as structured output (`--json-schema
  scripts/report_schema.json`). `scripts/render_report.py` renders the last
  `final` result outside the workspace, and a step that always runs makes the
  workspace's `review.md` that render or nothing, so a file an agent or a
  sandboxed shell left there is never published, however the review pass
  ended. Every heading, severity, status, locator line and stamp comes from an
  enum, integer or pattern field; prose lands mid-line with breaks folded and
  HTML comments broken. `scripts/test_render_report.py` checks the parsers
  read back the fields, with their markup injected into every text field,
  before and after `neutralise.py`. That script changes a link's or tag's
  opening characters and nothing after them, so one field cannot close what
  another opened and take the harness's text between them. Measured on CLI 2.1.337: the CLI demands a
  structured output at every turn end, so the Lead returns
  `{"status": "waiting"}` after dispatching the fleet; a refused output is
  sent back to it to correct, naming each field, and the fifth refusal
  fails the run. The renderer's own refusal gets no retry and loses the
  review, so beyond the schema it refuses only a `final` with no report. The
  fields are still the Lead's claims.
- Section order is a contract with `scripts/labels.py`, which counts
  `### [SEVERITY]` headings until `## Refuted`. Anything carrying a bracketed
  severity stays above it; ungraded sections stay below, which is why the
  summary points to them. Measured: a template report with one MEDIUM and one
  LOW yields `medium, low`; bracketed severities in a table cell or refuted
  bullet are ignored; `## Refuted` above `## Findings` yields nothing.
- The summary has a 25-word sentence cap as well as a sentence count because
  "two or three sentences" once produced a 53-word sentence.
- A finding used to have seven labelled blocks with the fix sixth. It is now a
  locator and four blocks, the fix third.
- `· not introduced by this pull request` is fixed text because `labels.py`
  and `disclosure.py` match it literally.
- No confidence word: two graded words in one bracket read as one scale.
  `<n>/2` and `<n>/3` angles agreed carry the same information as counts that
  compare across tiers.
- Refuted entries stay because they are most of what the pipeline produces and
  stop the next review buying a panel for the same idea.
- Coverage was an essay, then eight (standard) or ten (deep) labelled lines
  that mostly said `none`; readers learned to skip it. Lines now appear only
  when they carry a fact. The fixed `This tier.` sentence and the `Proposals.`
  line were removed: the stamp and locator lines carry both. The Verification
  footer was removed; the states it reported now publish no issue at all.
- The coverage stamp exists because the fleet has two halves that die
  separately. Dead readers or dead panels both yield a report with no
  findings, which `labels.py` would publish as a clean review, retiring the
  pull request. The harness refuses on failed cells, unverified panels, or
  broken identities. `published + fixedOnMaster + merged + preExisting =
  confirmed` makes the merge stage auditable. `deferred` stamps only unclaimed
  observations because the harness publishes that number as never settled.
- A failed run returns `none` and no `review.md` is written: a report
  explaining the failure has no severity heading and would be filed as a clean
  review.
- Disclosure: the repository, run logs and artifacts are public. A report that
  says it is about a critical fix leaks the moment it is copied, even from the
  private repository. A fix on master is not a fix in a release.
- A report that is private only for CRITICAL or HIGH findings in live code is
  split: those findings are filed privately and the rest is published. Any
  other reason (a critical fix, a repeat of an embargoed finding outside the
  withheld ones, an open private review of the same pull request, no usable
  verdict) keeps it private whole. `scripts/public_copy.py` rebuilds the report
  from its fields without the findings, never by editing text, and a model with
  no tools names every passage left that gives one away, until it names none;
  after four rounds, or on any answer it cannot read, the whole report is
  private. The private issue is filed first and is titled `Withheld findings:`,
  not `Review:`, so it neither counts as a review nor sends the pull request's
  next one private whole. It also keeps every passage that was cut.
- A split report does not say it was split: that would point at its pull
  request. No public report mentions withheld findings at all, so a split one
  reads like any other. The stamp's `privacy` and `funds` counts are cut from
  every issue for the same reason.
- A report over GitHub's 65,536 characters continues in comments on its issue.
  `scripts/issue_parts.py` cuts it at a section, a finding or a paragraph and
  marks each part, and `prior_findings.py` and `private_findings.py` read the
  parts back, or a finding in a comment would be lost to the next review.
  `scripts/test_public_copy.py` covers this and the split.
- `owner/repo#N` and github.com pull links make GitHub post a reference event
  on the upstream pull request. `scripts/neutralise.py` strips them, as a
  regex over prose.
- Workflow updates are typed JSON fields, not prose, because everything a
  review reads is untrusted and the job that edits this repository must see
  only a small quotable claim. A stale reference claim sends the next review
  past the place a bug lives.
- Earlier findings are those no later review settled. `## Earlier findings`
  bullets name the issue and the exact heading, so `prior_findings.py` drops a
  MEDIUM or LOW finding a newer review listed as Fixed, Does not hold, Refuted
  now or Still holds. Those statuses are report text a prompt-injected Lead
  could write, so a CRITICAL or HIGH is read again at every head until a human
  closes its issue. Measured over 273 pull requests with two or more open
  reviews: 362 entries handed over, at most 26 on one, where the old rule,
  every title capped at 18, handed over 608 and cut 52 unsettled ones on 8
  pull requests. The cap is now 60, after sorting by severity, as a guard.
- The summary says how many times the pull request was reviewed before, from
  the review issues the harness counts, not the model. The review pass gets
  this repository's count only; on the private route the Publish step adds
  the private repository's to the private body and prints nothing, so no
  public issue or log shows that a private review exists. If that count
  cannot be read the line is left out rather than shown short.

## Finding standard

- Provenance used to be a fourth requirement. On PR 11196 the fleet traced an
  unauthenticated cross-site `GET` reaching `/stop_daemon` on a default daemon
  and published nothing because the exposure predated the change (also false:
  the unguarded line was the PR's). So they were published with the label.
- That filled reports with old bugs. In December 2026 they went from about a
  quarter of all findings to more than half, and reviews of different pull
  requests repeated them. A review is about its pull request, so a confirmed
  `pre-existing` finding below `REPORTED_WHEN_OLD` (HIGH) is now left out. At
  CRITICAL and HIGH it is a live bug and is filed privately.
- PR 11196 is why they leave in code, after the panel, and not by asking the
  researcher to filter: below HIGH, `pre-existing` needs every confirming
  verifier, and a researcher who cannot tell is told to propose. The verifiers
  still never vote on it. `preExisting` in the stamp counts them.
- An incomplete fix sits in untouched code, so the label would drop it. It goes
  in `commentDiscrepancy` against the claim it breaks. Old comments that were
  already wrong are out of that section, or it would refill with old issues.
- `prior_findings.py` does not hand over a MEDIUM or LOW finding marked `not
  introduced by this pull request`, so a re-review stops paying to read them.
- `fix` is required from the researcher because, when absent, the Lead
  invented "validate the length". The panel never sees the fix: a plausible
  remedy is a cue that the finding must be real.
- `refactorDrift` and `commentDiscrepancy` have their own channels because
  most would fail test 1 for want of an untrusted input, yet both matter to a
  maintainer and neither is a security claim. Comments are read rather than
  hidden: without them every terse guard reads as missing, and a wrong one
  talks a reviewer out of a real bug.
- Severity is re-rated by the panel in both directions, so neither inflating
  nor lowballing works.

## Call graph

- Master's graph is the trusted one: built once a day by a job that holds
  nothing, and gated. The head's graph is built per pull request by the
  callgraph-pr job, which holds nothing either, and handed over as an
  artifact, never a cache (the review restores the newest `callgraph-` cache
  as master's). Its build runs the pull request's code, which can write any
  graph, so reach.py validates every field, prints a name only the head has
  only if it is a plain C++ name (template arguments dropped) found as a word
  where the graph says it is defined, keeps master's trust for every
  function both graphs have, and compares the two only for the head commit
  under review and the same version of callgraph/.
- The head graph only adds leads: calls the pull request adds, entrypoints
  that reach a changed function only at the head, and the reach of the
  functions it adds. A lower count at the head is never reported as a
  reduction, and calls it lacks are listed only when the compiler saw them in
  master and the head graph is not much smaller. The calls of a function whose
  lines master changed since the merge-base are not compared, since the
  difference could be master's; entrypoints that reach it only at the head
  are still listed, under a note that master moved. Skipping whole files instead skipped everything on a typical
  pull request, which is weeks behind master.
- A call only the head graph has is the pull request's only if the pull
  request changes the function that makes it. The graph's master can predate
  the merge-base, and without this rule every call master added since showed
  up as a head-only path. Compiler nodes have no end line, so a function's
  span comes from ctags, or ends where the next function starts.
- A zero count is explained when it can be: the graph is one Linux build
  with default options, so reach.py looks for a caller under an option that
  is off by default and names it. Otherwise it says the zero proves nothing.
- Agents did not open PR_REACH.md or run rtool when the brief only pointed at
  them. So `PR_REACH.json`, the informative lines only (deltas, zeros,
  narrow reach; broad reach collapsed per file), goes through the
  workflow's args into each researcher's brief, and every candidate must
  carry the `rtool reach` output for its function (`graphReach`), which
  every verifier sees whatever its angle and which covers functions the pull
  request did not change.
- Over 35 runs that got researchers to run rtool reach, but no verifier did,
  so the REACHABILITY verdict must carry one `rtool path` run, or `rtool
  callers` when no entrypoint reaches the function (`graphRoute`).
- Functions are ranked by reach class (untrusted only at the head,
  untrusted, semi-trusted, neither; ties by path) before PR_REACH.md's
  60-function cap, and the brief
  keeps one line per file before a second. Taken by path, the cap left up to
  20 of 21 changed files out of the brief.
- So every prompt still says: a path is a lead, and no path proves nothing.
  The panel's reachability angle refutes; a graph that could refute would turn
  a gap in the graph into a dismissed finding.
- Changed functions are matched to the graph by file, name and scope, at the
  line the diff maps the head line to on the graph's commit (through the
  merge-base, which can be weeks behind master). Overloads share a label, so a
  match more than 3 lines off, or with a second overload as near, carries a
  caveat, and a function the diff adds whole is reported as new. Silently
  showing another overload's paths is the failure this guards against.
- Trailmark alone resolves about one call site in eight in this tree: it does
  not bind member, virtual or template calls. The edges come from GCC's
  `-fcallgraph-info`, which sees calls inside macros and after template
  instantiation, and from libclang for virtual calls, callbacks and lambdas.
- Trailmark has one node per template and GCC one per instantiation. Merged
  naively, the levin and HTTP servers shared `connection<T>` and every P2P
  handler reached the RPC dispatchers. Instantiation-specific callees are
  moved to the caller that instantiated the template, and the gate fails a
  graph in which either server reaches the other's frame parser.
- Dispatch through one object is not tracked: the daemon and wallet RPC
  servers share an HTTP handler instantiation. Untrusted paths therefore stop
  at the wallet's request handler and at daemon methods restricted mode
  refuses (their request parsers included, since the dispatcher calls them
  before the handler), which otherwise read as remotely reachable. The two
  dispatchers are semi-trusted entrypoints, so that code is not left with
  none.
- Entrypoints are the configured ones only. Trailmark's guesses (exported C
  symbols, Rust FFI) are internal boundaries and are dropped. The wallet's
  requests to the daemon, and `wallet2::refresh`, are untrusted entrypoints:
  a remote node chooses the reply, which the call graph alone cannot show.
- A libclang caller is mapped to a trailmark node only if the names agree.
  Trailmark sometimes gives one node the span of a whole file region, and
  span alone sent other functions' calls through it.
- Paths through connection teardown or the miner thread are marked
  conditional, because a finding that needs one is weaker than its hop count.

## House style

- ASD-STE100 Part 2 (the approved dictionary) is not used: it is built for
  aircraft maintenance. The specification is licensed, so its Part 1 rules are
  restated, not copied.
- GitHub renders a single newline in an issue body as a line break, so prose
  wrapped at 78 columns arrived as ragged short lines. It shipped that way
  once.
- The dash is banned because it lets a sentence avoid deciding how its halves
  relate; a colon promises the explanation follows.
