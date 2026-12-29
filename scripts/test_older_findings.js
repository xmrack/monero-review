#!/usr/bin/env node
/* How .claude/workflows/monero-deep-scan.js reports findings older than the pull
   request, run with stand-in agents: every confirmed one is reported, below HIGH
   after the pull request's own, and the stamp's counts add up.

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
// the published label, or null when it is refuted], then options.
const CASES = {
  'old low': [OLD, 'LOW', [OLD, OLD], OLD],
  'old medium': [OLD, 'MEDIUM', [OLD, OLD], OLD],
  'new low': [NEW, 'LOW', [NEW, NEW], NEW],
  'exposed medium': [REACHED, 'MEDIUM', [REACHED, REACHED], REACHED],
  'old high': [OLD, 'HIGH', [OLD, OLD], OLD],
  'new high': [NEW, 'HIGH', [NEW, NEW], NEW],
  'old critical': [OLD, 'CRITICAL', [OLD, OLD], OLD],
  'called new, one verifier says old': [NEW, 'MEDIUM', [NEW, OLD], NEW],
  'called new, both verifiers say old': [NEW, 'LOW', [OLD, OLD], OLD],
  'high, one verifier says old': [NEW, 'HIGH', [NEW, OLD], OLD],
  'restored old': [OLD, 'LOW', [OLD, no], OLD],
  'refuted old': [OLD, 'LOW', [no, no], null],
  'same defect, changed copy': [NEW, 'LOW', [NEW, NEW], NEW, { file: 'src/twin.cpp' }],
  'same defect, untouched copy': [OLD, 'LOW', [OLD, OLD], NEW, { file: 'src/twin.cpp' }],
}

const failures = []
const check = (what, ok, detail) => { if (!ok) failures.push(what + (detail === undefined ? '' : ': ' + JSON.stringify(detail))) }

async function scan(names, extra) {
  const file = (n) => (CASES[n][4] || {}).file || 'src/' + n.replace(/[^a-z]+/g, '_') + '.cpp'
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
    if (label.startsWith('research:'))
      return { candidates: names.map(candidate) }
    if (label.startsWith('verify:')) {
      const n = named(prompt), [, severity, votes] = CASES[n]
      const i = angles.get(n) || 0
      angles.set(n, i + 1)
      return votes[i] === no
        ? { holds: false, reasoning: 'r', decidingLine: 'd', provenance: NEW, consequence: 'c', consequenceClass: 'none', graphRoute: 'g' }
        : { holds: true, reasoning: 'r', decidingLine: 'd', provenance: votes[i], consequence: 'c', graphRoute: 'g',
            consequenceClass: 'resource-exhaustion', severity, anchorMatches: true }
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
      const label = CASES[n][3]
      const f = out.findings.find((x) => sitesOf(x).includes(n))
      check(at + n, label ? f && f.provenance === label : !f && out.refuted.some((r) => r.candidate.title === n), f && f.provenance)
    }
    const order = out.findings.map((f) => f.severity + ' ' + (f.provenance === OLD ? 'old' : 'new'))
    const severe = order.filter((x) => /^(CRITICAL|HIGH)/.test(x)).length
    const rest = order.slice(severe).map((x) => x.split(' ')[1])
    check(at + 'CRITICAL and HIGH lead', order[0] === 'CRITICAL old' && order.slice(0, severe).every((x) => /^(CRITICAL|HIGH)/.test(x)), order)
    check(at + 'then its own before older ones', rest.includes('new') && rest.lastIndexOf('new') < rest.indexOf('old'), order)
    check(at + 'and by severity in each', order.slice(severe).join() === 'MEDIUM new,MEDIUM new,LOW new,LOW new,MEDIUM old,LOW old,LOW old,LOW old', order)
    check(at + 'ids follow the order', out.findings.every((f, i) => f.id === 'F' + (i + 1)))
    check(at + 'candidates add up', c.confirmed + out.refuted.length + c.candidatesUnverified === c.candidatesDistinct, c)
    check(at + 'findings add up', c.published + c.fixedOnMaster + c.merged === c.confirmed && c.published === out.findings.length, c)
    check(at + 'reread on master', calls.filter((x) => x.label.startsWith('master:')).length === (master ? out.findings.length : 0))
  }
  if (failures.length) { console.error(failures.join('\n')); process.exit(1) }
  console.log('ok')
}
main().catch((e) => { console.error(e); process.exit(1) })
