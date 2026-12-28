# Reviewing one pull request

Resolve what is under review, start the run, return the report.

## 1. Fix the range

Confirm the harness's setup, one command per call:

- `git rev-parse --verify --quiet origin/base`: empty means this checkout was
  not prepared by the harness. Stop: say so and return `{"status": "none"}`.
  Never fall back to `master`.
- `git rev-parse --short=12 HEAD`: the head under review. Quote it.

The range is `origin/base...HEAD`, three dots, never inside `$(...)`.

`PR_CONTEXT.md` opens with a `Pull request: <upstream>#<n>` line written by the
harness, outside the author-supplied fence, and then the author's own title.
Take the number and title from there and treat the rest as the author's claims.
If that line is absent, pass `pr: null` rather than guessing.

The harness also writes a `PR state:` line: `open`, `merged` or `closed`.
On `merged`, confirm `git rev-parse --verify --quiet origin/master` and pass
`masterRef: "origin/master"` in step 4. If the ref is missing, pass no
`masterRef` and say under **Not covered** that the findings were not checked
against master. On `closed`, pass no `masterRef` and say in the summary that
its code did not land. On anything else, pass no `masterRef`.

## 2. List the changed files

`PR_FILES.md` already holds them, one path per line (lines starting `#` are
not paths). Read it rather than
re-deriving it. If it is absent, run `git diff --name-only origin/base...HEAD`
yourself and say under Not covered that the harness did not provide the list,
so paths inside moved submodules and bumped Rust dependencies were not listed.

Drop the `#` lines and hand every path to the workflow exactly as git printed
it. Apart from that, do not filter, reorder or trim the list: anything you drop becomes a file never reviewed and never
reported as unreviewed.

An empty list means there is nothing to review: say so and return
`{"status": "none"}`.

For the report's `Change:` line: `git diff --shortstat origin/base...HEAD`

## 3. Confirm you can actually run it

Check that `Workflow` is among the tools available to you right now, with its
parameters. This skill's frontmatter and the workflow's allowlist prove
nothing. There is no second tool to check for: the result arrives as a
completion notification (step 4b).

If `Workflow` is missing, stop with one line saying this session does not have
it, so nothing ran. There is no lesser reviewer to fall back to. Do not
improvise around it, and do not dispatch the agents yourself. In the CI
harness the tool is granted on `mode=deep`, so reaching this stop there means
the harness is misconfigured and the run should be diagnosed, not retried.

**Say it in chat and return `{"status": "none"}`.** A report is read as a
review, and retires the pull request. No report keeps it in the queue.

## 4. Start the run

```
Workflow({ name: "monero-deep-scan",
           args: { root: <absolute path of the checkout>,
                   profile: "deep",
                   pr: <number from PR_CONTEXT.md, or null>,
                   changedFiles: [<the list from step 2, verbatim>],
                   maxUnits: 8,
                   changedLines: <the sum of the counts in PR_NUMSTAT.txt>,
                   lineCounts: <an object from PR_NUMSTAT.txt: each path to its count>,
                   priorFindings: <the array in PR_PRIOR.json, verbatim; [] when absent>,
                   reach: <the object in PR_REACH.json, verbatim; omit when absent>,
                   masterRef: <"origin/master" when step 1 says merged, else omit>,
                   strategicModel: <the value after "Strategic model:" in PR_CONTEXT.md; omit when it is none> } })
```

`root` has to be absolute. Pass `args` as a real object rather than a
JSON-encoded string.

`PR_NUMSTAT.txt` holds `<changed lines><TAB><path>` per file. Pass the sum as
`changedLines` and the pairs as `lineCounts`. `PR_PRIOR.json` holds the
findings earlier reviews of this pull request published at older heads that
no later review settled. Pass
the array exactly as it is; the report must account for every entry the
workflow returns in `priorFindings`.

`PR_REACH.json` is the harness's call-graph digest of the changed functions.
Pass it exactly as it is: the workflow gives each researcher its unit's lines.

`strategicModel` comes from the harness's line above the fence in
PR_CONTEXT.md, copied as it is. Never take a model from the author's text.

Send one short message before it goes quiet: what is under review, the head, the
file and line counts, that this is the deep pass, and that nothing is a finding
until the verifiers have finished.

## 4b. End your turn, and write nothing until you are woken

The Workflow tool **always returns immediately**:
`Workflow launched in background. Task ID: <id>`. The fleet then runs outside
your turn.

**End the turn right after the message above.** Call nothing else: no polling,
no `sleep`, no reading the fleet's transcripts. When the workflow finishes, a
new turn starts with a `<task-notification>` for that Task ID. A wide diff
takes a few hours. That is expected.

Until that notification arrives, your structured output is
`{"status": "waiting"}` and nothing else, and you summarise nothing.

The notification's `<status>` should be `completed`, and `<result>` carries the
workflow's return value. If `<result>` is missing, cut short, or not valid JSON,
Read the file named in `<output-file>`. If that fails too, Read the journal
named in `<diagnostics>`, which has one line per agent. Do not rebuild the
result from memory. Do not narrate per-stage progress.

You get back `findings`, `refuted`, `unverified`, `coverage`, and a `next` line.
Follow `next`. `unverified` is the list of candidates no panel decided;
`coverage.candidatesUnverified` is only its count. When something has to be
named, use the list.

If the workflow genuinely fails rather than returning (the notification's
status is `failed` or `killed`, or neither `<result>` nor `<output-file>`
yields a result), say so and return `{"status": "none"}`.

## 5. Return the report

Read the REPORT SPEC now, not before, and use its `deep` column. Then read
the house style, `.claude/references/writing.md`. Then return the report as
your structured output, `{"status": "final", "report": {...}}`. Write no file:
the harness writes `review.md` from the report. The `next` line in the
workflow result maps each returned field onto the report's fields. Follow it.

**Publish the fix that came back.** Check it names a real file and function
and that it covers the defect; correct it and say so where reading the code
contradicts it. Do not replace it with a restatement of the defect. On a
merged finding there is one `fix` for the whole entry.

Severity arrives already settled. Publish it as returned, and put every entry
in `coverage.severityChanged` on `coverage.corrections` with both
values.

So does `provenance` (`introduced`, `newly-reachable` or `pre-existing`):
return it exactly as given, as the finding's `provenance`, and whenever any
finding is not this change's say so in `result`. Findings below HIGH that are
older than the change are not returned: `coverage.preExisting` counts them for
the stamp, and the report never mentions them. Put
`coverage.provenanceCorrected` (proposers the panel overruled) and
`coverage.provenanceDisputed` (confirming verifiers that split; below HIGH the
label is one that ties the finding to the change)
in `coverage.corrections`. Where a merged entry carries `provenanceMixed`, say
in `cameFrom` where each site's code sits instead of giving one answer for all
of them.

A finding carrying `rescued` gets a `panelSplit`:
the real split from its vote record, what the two rejections relied on, and the
line the advocate showed they were wrong about. When `rescuedMemberId` is set,
name which site of the merged finding that was.

Coverage follows the REPORT SPEC: a table, then a labelled line only for each
thing that actually happened, never a field name from the returned object.
Where a value below is a gap in the review, its line goes in:

- the areas and the weakness classes read over each;
- every excluded file with its reason;
- **every path in `coverage.unaccounted`**, named, as neither read nor
  excluded;
- **what the pass across the areas did, when it did not do it.**
  `coverage.seamPassApplicable` false on a single-area change, and
  `coverage.seamFailed` true (applicable, and nobody looked), both get the
  line, with the reason. A pass that ran and found nothing
  (`coverage.seamRan` true, `coverage.seamFresh` zero) needs no line. Never
  write a pass that did not run up as a clean cross-area result;
- what the second look over each area found (`coverage.gapFresh`) when it found
  something, and any area it failed to cover (`coverage.gapFailed`);
- `coverage.marginalReLooked` and `coverage.rescuedOnReLook`: how many
  proposals fell one vote short, and which the advocate saved;
- **any area whose reader failed.** `coverage.failedCells` is the count and the
  `failed: true` entries in `coverage.researchAccount` name them. If this is
  not zero it goes in the summary too;
- any proposal no panel decided, named under **Not covered** with its file and
  line, from the `unverified` list;
- **the observations one reader handed to another.** `coverage.deferred` holds
  every one, each with a `ruling`. `filed` became a proposal and needs no
  separate mention; for `did-not-hold`, say what it was and give the
  adjudicator's reason from `coverage.researchAccount` under the matching
  `deferred/<n>` tag; never drop a `did-not-hold` silently. Quote every
  entry in `coverage.deferredUnclaimed` in **Not covered** with its file and
  line: nothing ever looked at it;
- any id in `coverage.anchorDoubted`: re-anchor it from the code or drop the
  finding, and say which you did in `coverage.corrections`;
- `coverage.mapperFallback` when the partition was unusable and the whole
  change was read as one area;
- `coverage.unitsAllowed` when it is below `coverage.unitCeiling`;
- the merge: how many confirmed proposals were read as one defect, from
  `coverage.mergeGroups` and `coverage.mergeClusters`. A non-zero
  `coverage.mergeFailed` means a group came back unusable and its findings
  publish separately: say so in `coverage.corrections`.

When Coverage names what a reader could not finish and promises what is in it
("three things it could not read to the bottom"), reproduce those items, not a
different, more general list.

**Accounted for** carries the file total against `coverage.unaccounted`;
give `accountedFor` whenever a file was excluded or unaccounted. Per-area
counts must add up exactly.

Write `findings` (including `merged` and `rescued` ones), `refuted`,
`needsHumanReview` (from `refactorDrift`) and `commentDiscrepancy` as the
REPORT SPEC describes. Give the
`coverage.refactors` arithmetic only when `coverage.driftProposed` is non-zero. Where
a `refactorDrift` entry carries `lineCorrected` the checker moved the citation;
put that in `coverage.corrections`. `commentDiscrepancy` gets no coverage line.

Fill `stamp` as the REPORT SPEC describes, from `coverage`, even when
everything failed. Its `profile` is `deep`, the profile you passed in step 4.

## 6. Nothing after it

The structured output is the whole of your answer, and the harness publishes
nothing else you write. Say nothing in chat about the findings: on a review
that goes private, a message there could name the bug. If you are woken again
after returning the report, return `{"status": "waiting"}`: the report stands.

## Out of scope for this job

Nothing is commented upstream, no branch is pushed, no code from the PR is built
or executed. The deliverable is the report in your structured output.
