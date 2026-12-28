#!/usr/bin/env node
/* Which confirmed findings .claude/workflows/monero-deep-scan.js reports, run
   with stand-in agents: findings older than the pull request leave the report
   below HIGH, everything else stays, and the stamp's counts still add up.

       node scripts/test_older_findings.js

   Prints `ok`, or what failed and exits 1. */
const fs = require('fs')
const path = require('path')

const SOURCE = fs.readFileSync(path.join(__dirname, '../.claude/workflows/monero-deep-scan.js'), 'utf8')
  .replace(/^export const meta/m, 'const meta')
const run = new (Object.getPrototypeOf(async () => {}).constructor)('agent', 'parallel', 'phase', 'log', 'args', SOURCE)

const [NEW, REACHED, OLD] = ['introduced', 'newly-reachable', 'pre-existing']
const no = 'rejects'
// name: [the proposer's label, its severity, each verifier's label (or `no`),
// what the report does with it, the published label], then options.
const CASES = {
  'new low': [NEW, 'LOW', [NEW, NEW], 'kept', NEW],
  'exposed medium': [REACHED, 'MEDIUM', [REACHED, REACHED], 'kept', REACHED],
  'old low': [OLD, 'LOW', [OLD, OLD], 'left out'],
  'old medium': [OLD, 'MEDIUM', [OLD, OLD], 'left out'],
  'old high': [OLD, 'HIGH', [OLD, OLD], 'kept', OLD],
  'old critical': [OLD, 'CRITICAL', [OLD, OLD], 'kept', OLD],
  'called old, one verifier says new': [OLD, 'LOW', [OLD, NEW], 'kept', NEW],
  'called new, one verifier says old': [NEW, 'MEDIUM', [NEW, OLD], 'kept', NEW],
  'called new, one says old and one exposed': [NEW, 'LOW', [OLD, REACHED], 'kept', REACHED],
  'called new, both verifiers say old': [NEW, 'LOW', [OLD, OLD], 'left out'],
  'high, one verifier says old': [NEW, 'HIGH', [NEW, OLD], 'kept', OLD],
  'old, rated high by one verifier': [OLD, 'MEDIUM', [OLD, OLD], 'kept', OLD, { rated: ['HIGH', 'LOW'] }],
  'restored, called new, its one verifier says old': [NEW, 'LOW', [OLD, no], 'kept', NEW],
  'restored, old by both': [OLD, 'LOW', [OLD, no], 'left out'],
  'refuted old': [OLD, 'LOW', [no, no], 'refuted'],
  'same defect, changed copy': [NEW, 'LOW', [NEW, NEW], 'kept', NEW, { file: 'src/twin.cpp', group: 'a' }],
  'same defect, untouched copy': [OLD, 'LOW', [OLD, OLD], 'a site', NEW, { file: 'src/twin.cpp', group: 'a' }],
  'old twice, one': [OLD, 'LOW', [OLD, OLD], 'left out', null, { file: 'src/both.cpp', group: 'b' }],
  'old twice, two': [OLD, 'MEDIUM', [OLD, OLD], 'left out', null, { file: 'src/both.cpp', group: 'b' }],
}

const failures = []
const check = (what, ok, detail) => { if (!ok) failures.push(what + (detail === undefined ? '' : ': ' + JSON.stringify(detail))) }

async function scan(names, extra) {
  const file = (n) => (CASES[n][5] || {}).file || 'src/' + n.replace(/[^a-z]+/g, '_') + '.cpp'
  const files = [...new Set(names.map(file))].concat('src/quiet.cpp')
  const candidate = (n) => ({
    title: n, file: file(n), line: 10 * (names.indexOf(n) + 1), symbol: 'f' + names.indexOf(n), snippet: 'x',
    category: 'memory-safety', untrustedInput: 'a packet', reaches: 'a read', graphReach: 'p2p', missingGuard: 'none',
    provenance: CASES[n][0], relationToDiff: 'r', fix: 'f', severity: CASES[n][1], confidence: 'high', rationale: 'r' })
  const named = (prompt) => names.filter((n) => prompt.includes(n + '\n')).sort((a, b) => b.length - a.length)[0]
  const calls = [], logs = []
  const angles = new Map()
  const agent = async (prompt, { label }) => {
    calls.push({ label, prompt })
    if (label.startsWith('map:'))
      return { units: [{ name: 'u', paths: files, role: 'r', boundary: 'b', lenses: ['memory-safety'] }], excluded: [] }
    if (label.startsWith('research:prior'))
      return { candidates: extra.prior.map(([n], i) => ({ ...candidate(n), priorId: 'P' + (i + 1) })),
               priorVerdicts: extra.prior.map((_, i) => ({ id: 'P' + (i + 1), verdict: 'holds', evidence: 'e' })) }
    if (label.startsWith('research:'))
      return { candidates: names.filter((n) => !(extra.prior || []).some(([p]) => p === n)).map(candidate) }
    if (label.startsWith('verify:')) {
      const n = named(prompt), [, severity, votes, , , opts = {}] = CASES[n]
      const i = angles.get(n) || 0
      angles.set(n, i + 1)
      return votes[i] === no
        ? { holds: false, reasoning: 'r', decidingLine: 'd', provenance: NEW, consequence: 'c', consequenceClass: 'none', graphRoute: 'g' }
        : { holds: true, reasoning: 'r', decidingLine: 'd', provenance: votes[i], consequence: 'c', graphRoute: 'g',
            consequenceClass: 'resource-exhaustion', severity: (opts.rated || [])[i] || severity, anchorMatches: true }
    }
    if (label.startsWith('relook:')) return { rebutted: true, reasoning: 'r', decidingLine: 'd' }
    if (label.startsWith('merge:')) {
      const ids = label.slice('merge:'.length).split('+')
      return { groups: [{ memberIds: ids, title: 'merged ' + ids.join(), sameDefectBecause: 'one helper' }] }
    }
    if (label.startsWith('master:'))
      return { sites: [...prompt.matchAll(/^Site (\S+):/gm)].map((m) => ({ id: m[1], holds: true, location: 'l', decidingLine: 'd' })),
               reasoning: 'r', fixedBy: [] }
    return null
  }
  const parallel = (thunks) => Promise.all(thunks.map((t) => t().catch(() => null)))
  const out = await run(agent, parallel, () => {}, (m) => logs.push(m), {
    root: '/r', pr: 1, profile: 'standard', changedFiles: files, changedLines: 50, ...extra.args })
  return { out, calls, logs }
}

const sitesOf = (f) => (f.merged ? f.merged.sites.map((s) => s.title) : [f.candidate.title])

async function main() {
  const names = Object.keys(CASES)
  for (const master of [false, true]) {
    const { out, calls } = await scan(names, { args: master ? { masterRef: 'origin/master' } : {} })
    const at = (master ? 'merged' : 'open') + ' pull request, '
    const c = out.coverage
    for (const n of names) {
      const [, , , want, label] = CASES[n]
      const f = out.findings.find((x) => sitesOf(x).includes(n))
      check(at + n, want === 'kept' || want === 'a site' ? f && f.provenance === label : !f, f && f.provenance)
      check(at + n + ' is refuted', (want === 'refuted') === out.refuted.some((r) => r.candidate.title === n))
    }
    const small = (f) => f.provenance === OLD && !['CRITICAL', 'HIGH'].includes(f.severity)
    check(at + 'no old finding below HIGH is reported', !out.findings.some(small))
    check(at + 'left out', c.preExisting === names.filter((n) => CASES[n][3] === 'left out').length - 1, c.preExisting)
    check(at + 'candidates add up', c.confirmed + out.refuted.length + c.candidatesUnverified === c.candidatesDistinct, c)
    check(at + 'findings add up', c.published + c.fixedOnMaster + c.merged + c.preExisting === c.confirmed, c)
    check(at + 'published is the findings', c.published === out.findings.length)
    // Nothing the Lead reads names one that was left out.
    const said = JSON.stringify({ ...out, next: '' })
    for (const n of names.filter((x) => CASES[x][3] === 'left out')) check(at + n + ' is named to the Lead', !said.includes(n))
    check(at + 'splits are disclosed', c.provenanceDisputed.length === names.filter((n) => CASES[n][4] &&
      CASES[n][2].some((v) => v !== no && v !== CASES[n][4])).length - 1, c.provenanceDisputed)
    const reread = calls.filter((x) => x.label.startsWith('master:'))
    check(at + 'reread on master', reread.length === (master ? out.findings.length : 0), reread.length)
    if (process.argv[2] === '--dump' && !master) console.log(JSON.stringify(c))
  }

  const prior = [['old low', 11], ['new low', 12]]
  const { out } = await scan(['old low', 'new low'], { prior, args: { priorFindings:
    prior.map(([title, issue]) => ({ issue, sha: 's', severity: 'LOW', title, body: 'b' })) } })
  const now = Object.fromEntries(out.priorFindings.map((p) => [p.issue, [p.now, p.findingId]]))
  check('an earlier finding that is older', now[11] && now[11][0] === 'older-than-this-change' && now[11][1] === null, now)
  check('an earlier finding that is not', now[12] && now[12][0] === 'still-holds' && now[12][1] === 'F1', now)

  const none = (await scan([], {})).out
  check('no candidates', none.coverage.preExisting === 0 && none.coverage.confirmed === 0 && !none.findings.length, none.coverage)
  const only = (await scan(['old low'], {})).out
  check('only an old finding', only.coverage.preExisting === 1 && only.coverage.confirmed === 1 && !only.findings.length, only.coverage)

  if (failures.length) { console.error(failures.join('\n')); process.exit(1) }
  console.log('ok')
}
main().catch((e) => { console.error(e); process.exit(1) })
