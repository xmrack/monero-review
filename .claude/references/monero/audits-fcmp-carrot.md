# FCMP++ and Carrot: what the audits require of a pull request

> Nothing in this resource is intended to express any opinions for any audit firms. Please review their source documents for their own words. Summaries here may not fully cover the nuances of their opinions and observations.

What the proofs assume of the code, what each audit found and where the code
stands, and which apparent bugs the record already answers (§4). What is live,
staged or branch-only is in `subsystems-fcmp-carrot.md`, "On master".

Checked against master `a9f6afe1d` (2026-12-30). Branch claims name
`01a30a80a` (2026-12-12). Each code claim carries the tag of its tree:

- **(master)** and **(branch)** are those two commits.
- **(oxide)** is monero-oxide `31c26d96e`, which the branch pins. Master pins
  `77788c36`. Every (oxide) claim holds there too: the two differ only in
  zeroization in `crypto/helioselene`. Paths are relative to the monero-oxide
  root, which a review checkout holds under `rust-deps/`.

**Names.** "FCMP++ spec" is Parker's paper. "Cypher Stack 2024" is the FCMP++
security proof; "Cypher Stack GBP 2024" is the Generalized Bulletproofs (GBP)
proof. "Carrot spec" is jeffro256's text of 2026-09-21, which the branch
implements. A later revision changed it (`subsystems-fcmp-carrot.md` §4).
"Carrot audit" is Cypher Stack's first review of that spec, "follow-up" its
second, and "`carrot_core` audit" its review of the C++.

**Severities** are each source's own. Where a table shows none, the source
gave none.

---

## 1. What each proof assumes of the code

### 1.1 The composed statement

Per input, FCMP++ proves that some leaf `(O, I, C)` exists with `O = xG + yT`,
`L = x·I` and `C~ = C + r_c·G` (Cypher Stack 2024, §4). The membership proof
shows that `(O~, I~, C~, R)` re-randomizes a leaf and needs no spend key. The
SA/L proof shows knowledge of `x, y` for `O~` and ties `L` to them. The
informal properties hold only if the code keeps these duties:

| Property | Obligation on the code |
|---|---|
| Membership | the verifier takes the root and the layer count from its own DB |
| Unspent | the verifier rejects any repeated `L` |
| Authorized | the challenge hashes the whole statement and the message |
| Balance | the C++ balance check still runs over `C~` |
| Range | output range proofs stay, because membership does not open `C` |

Two more assumptions sit outside the proof code:

- **`L ≠ 0` stays a verifier check.** If every challenge-multiplied element
  were zero, nothing would bind the message. Cypher Stack (2024, §8.1) says
  Monero's check "should be retained".
  `core::check_tx_inputs_keyimages_domain` (master, branch) rejects the
  identity and torsion. `SpendAuthAndLinkability::verify` (oxide) does not
  test `L` for identity, so the C++ check is the only one.
- **`G, H, T, U, V`, the GBP generators and the hash-init points have no known
  relation.** Release builds do not check it; debug builds re-derive the five
  (`generators.cpp`). A diff that changes one must show its derivation:
  `monero-oxide/ringct/fcmp++/generators/src/lib.rs` (oxide) and
  `src/crypto/generators.cpp` (master, branch).

**No proof establishes these.** A report that only points out the gap is not a
code finding. A PR that relies on one needs its own argument:

- Simulation extractability of the composed protocol. Cypher Stack (2024,
  §6.3, §7) proves it for SA/L only.
- Non-slanderability for `O = xG + yT`: an adversary's valid proof that reuses
  an honest `L`. Prior proofs cover `y = 0`, and Cypher Stack (2024, §8.2)
  calls the transfer "difficult to definitely claim".
- Forward secrecy against a discrete-log solver for the whole transaction. The
  FCMP++ spec (§5.5) argues it for SA/L (Cypher Stack 2024, §8.3).

### 1.2 SA/L

(oxide) `SpendAuthAndLinkability` in
`monero-oxide/ringct/fcmp++/src/sal/mod.rs`. Its `challenge` hashes the
signable transaction hash, the input tuple, `L`, `P`, `A`, `B`, `R_O`, `R_P`
and `R_L`. Removing any of them breaks the strong Fiat-Shamir assumption.
Removing `C~` also leaves the pseudo-outs unsigned, because no other signed
hash covers them.

### 1.3 Membership circuit

The circuit alternates over Selene and Helios. The last step, `root_blind_pok`
in `Fcmp` (oxide), proves that the blinded root and the claimed root differ
only by the blind generator. What it leaves to the code around it:

- **The root and the layer count are the verifier's.** The circuit does not
  know which root is on chain (FCMP++ spec §4.6).
- **`R` must reach SA/L.** It ties the membership proof to `L` and `I~`.
  Membership alone gives no replay protection (Veridise 2025, trust model).
- **Blinds are fresh and unique** per branch and input. Privacy rests on that
  (Veridise 2025).
- **Unused chunk entries are unconstrained**, and none need to be (FCMP++ spec
  §4.6; see §4 below).

### 1.4 Generalized Bulletproofs

**The proven relation is wider than the name suggests.** A vector commitment
opens as `c_L·G_bold + c_R·H_bold + c'·H`, and the verifier cannot force
`c_R = 0` (Cypher Stack GBP 2024, §4). Circuit constraints see only `c_L`. The
shipped prover uses only `G_bold`; the statement proved to the verifier still
allows `H_bold` (`audits/generalized-bulletproofs/README.md`, oxide).

The proof also needs a full-rank `W_V`, so each external scalar commitment
needs its own constraint. Two more limits for anyone who cites a proof:

- The deployed protocol includes a later fix by Goodell. `Security Proofs.pdf`
  and `Updated Security Proofs.pdf` in `audits/generalized-bulletproofs/`
  (oxide) predate it.
- zkSecurity's Lean proofs cover an abstract, interactive protocol. The oxide
  README says they are "not claimed to directly correspond to the version
  implemented here".

### 1.5 The divisor discrete-log gadget

The gadget proves `P = Σ s_i·(2^i·G)` with a committed divisor witness.

- **Coefficients are mod q, not bits.** The FCMP++ spec (§4.4.2) leaves `s_i`
  unconstrained on purpose. It needs only that `Σ 2^i·s_i mod q` cannot be
  changed. A consumer that reads the coefficients as integers, for range or
  balance, is unsound.
- **The divisor must be non-zero**, or the check is vacuous. The circuit fixes
  the x-coefficient to 1 and never reads it from the proof. The prover scales
  the divisor to match (`Poly::normalize_x_coefficient` in
  `crypto/divisors/src/poly.rs`, oxide).
- **Some blinds have no usable divisor, and the caller must check.**
  `audits/divisors/README.md` (oxide) says sampled masks "MUST be followed by
  checking they have a divisor associated". Nothing in monero-oxide resamples.
  `normalize_x_coefficient` calls `invert().unwrap()`, and
  `ScalarMulAndDivisor::new` in `crypto/fcmps/src/prover/blinds.rs` calls it
  unguarded. The prover panics in that case, with negligible probability.
- **The verifier recomputes `α` and `β`** from challenge points bound in the
  transcript. They are part of the relation (zkSecurity 2026).
- **A discrete-log challenge must be sampled after every commitment it
  checks.** The circuit shares one such challenge among several claims on the
  same curve (`dlog.rs` says it is reusable). That sharing is not a finding.

No machine-checked proof covers the deployed non-interactive gadget.

### 1.6 Curve trees

Hashing only x-coordinates would let `−H~` stand in for `H~`. Two choices
prevent that, and both sides must keep them:

- **The hash starts from `B_curve`** (FCMP++ spec §4.7). (oxide)
  `crypto/fcmps/src/lib.rs` adds `curve_1_hash_init` and `curve_2_hash_init`
  in the prover and the verifier. The C++ tree uses `helios_hash_init_point`
  and `selene_hash_init_point`.
- **Padding is `Z = 0`** (FCMP++ spec §6.1.3). That is safe only because no
  point on Helios or Selene has x = 0, and no prime-order Wei25519 leaf has
  either. So leaves must be torsion-free and not the identity.

### 1.7 Helios and Selene

- **Twist security depends on decoding.** Veridise (2025) called the first
  nominated pair's twist "a rather serious security risk", and the deployed
  pair replaced it. `from_bytes` in `crypto/helioselene/src/point.rs` (oxide)
  rejects an off-curve x.
- **Not every formula is complete.** `Add` in helioselene uses a complete one
  (`add-2015-rcb-3`). `double()` does not cover the identity and selects it
  explicitly. The circuit's `incomplete_add_*` gadgets are incomplete.
- **Formal verification does not cover everything.** Veridise's Dafny work
  marks the five point routines, `from_bytes` and `to_bytes` among them, as
  not verified. It verifies a Dafny translation at an older commit, not the
  Rust as written.

---

## 2. Findings by component

### 2.1 Ed25519-to-leaf pipeline

Sources: Trail of Bits (2026), which excluded the proof system, the tree and
the divisors, and the Cypher Stack Function Analysis (2026). Trail of Bits did
not confirm that every validation path enforces the team's spendability rules.
That question stays with the reviewer.

| Finding | Rating | Code now |
|---|---|---|
| TOB-MAGIC-FCMP-1: `point_to_wei_x_y` inverts zero for `(0, −1)` | Informational, Resolved | `fe_batch_invert` returns `-1` on a zero product; `ed_derivatives_to_wei_x_y` propagates it (master, branch) |
| TOB-MAGIC-FCMP-2: `ge_double_scalarmult_base_vartime_p3` and `ge_double_scalarmult_precomp_vartime2_p3` leave `r3` unset when both scalars are zero | Informational, Resolved | (master) both call `ge_p3_0(r3)` first. **(branch) neither does**, so porting branch code can undo the fix |
| TOB-MAGIC-FCMP-3: `fe_equals` might not be constant time | Informational, Resolved | `crypto_verify_32` (master, branch) |
| TOB-MAGIC-FCMP-4: `fe_c` is the negated IETF root | Informational, Resolved | `0x70d9…81e7` in `src/crypto/crypto-ops-data.c` (master, branch); `to_xy` in `crypto/divisors/src/lib.rs` (oxide) uses the same sign, and both must change together |
| TOB-MAGIC-FCMP-5: `sc_check` left-shifts negative values | Informational, Resolved | `signed_lshift` (master, branch) |
| TOB-MAGIC-FCMP-6: the `SeleneScalar` FFI relies on layout | Informational, **Partially Resolved** | size and alignment asserts in `lib.rs`, `fcmp++.h` and `fcmp_pp_types.h`; layout still depends on the `crypto-bigint` patch |

Function Analysis observations that still shape a review:

- **`fe_batch_invert` checks overlap only with an `assert`** (master, branch).
  The assert compares the two pointers for equality, so it misses a partial
  overlap even in debug builds. Aliasing corrupts the output silently.
- **`fe_frombytes_vartime` masks bit 255** (master, branch). Two encodings
  decode alike, so it is not a canonicality check.
- **`edwardsYZ_to_x25519` returns `-1` when `Z = Y`** (master, branch). The
  caller must check it. Earlier code turned the identity into a 2-torsion
  point.
- **`EC_INV_EIGHT` exists twice on the branch**: as `ec_point` in `crypto.h`
  and as `ec_scalar` in `fcmp_pp_crypto.h`. Master has neither.
- **The identity check after torsion clearing is not redundant.** The Function
  Analysis (§6.4.2) saw an earlier version with a `mul8_is_identity` check
  before it and called the later one redundant. That pre-check is gone, except
  in the branch's `get_valid_torsion_cleared_point_fast_vartime`.

**A PR here is risky if it:**

- deletes the `EC_I` comparison in `get_valid_torsion_cleared_point_vartime`.
  `rct::verPointsForTorsion` has no other identity check. The leaf path
  repeats it in `output_to_tuple` and `point_to_ed_derivatives`;
- passes chosen data to `fe_batch_invert` and ignores its return value;
- derives `I` from the torsion-cleared `O`. Clearing maps distinct keys to one
  point, so `I` must come from the original key (Function Analysis §10.2);
- changes which outputs `outputs_to_leaves` skips. A wider skip strands
  spendable funds. A narrower one admits `x = 0` or torsioned leaves;
- makes grow and trim asymmetric, or changes the last-locked-block mapping.
  Either changes every later root;
- moves `fe_c`, `fe_a_inv_3` or the Weierstrass formulas without a
  known-answer test;
- calls a `ge_double_scalarmult_*_p3` function with scalars that can both be
  zero, on a tree without `ge_p3_0(r3)`.

### 2.2 Key image generator and transparent commitments

- `unbiased_hash_to_ec` is Elligator 2 applied twice and added, with the
  "Monero" Blake2b personalization (master, branch). It matches `H_p^2` in the
  Carrot spec (§3.3.2).
- `zeroCommitVartime` was found correct (Function Analysis §3.3). Its test
  boundary is `2^32`, where an earlier version shifted `1UL`.

**A PR here is risky if it:**

- changes the preimage or personalization of `unbiased_hash_to_ec`. Every
  Carrot key image changes, and so does `T`, which is `dc42e1d3…` in the
  Carrot spec and in `src/crypto/generators.cpp`;
- uses `blake2b_monero` for a second hash-to-curve without its own domain tag
  (Function Analysis §9.3.3);
- shifts a plain `1` or `1UL` by an amount bit.

### 2.3 FCMP circuit (oxide `crypto/fcmps`)

Veridise (2025) reported one Warning and one Info, both about code clarity and
both fixed. It called the manual tape indexing error-prone.

**A PR here is risky if it:**

- adds a prover-chosen value that no vector commitment binds before its
  challenge;
- reorders tape reads or writes;
- reuses a blind across branches or inputs;
- lets `Fcmp::proof_size` or `ipa_rows` see zero or oversized inputs or
  layers. They may panic on overflow and return a wrong value for zero. The
  C++ caps must run first (`subsystems-fcmp-carrot.md`, "On master" and §3).

### 2.4 Generalized Bulletproofs (oxide `crypto/generalized-bulletproofs`)

zkSecurity (2026) found nothing above Low.

| # | Finding | Rating | Status at (oxide) |
|---|---|---|---|
| 00 | `LinComb::add` concatenates instead of coalescing, so it can grow exponentially | Low | documented only |
| 01 | Pippenger `multiexp` makes secret-dependent memory accesses in the prover | Low | the commit message says resolved in the dependency |
| 02 | `PedersenVectorCommitment::commit` reallocates without zeroizing | Low | deferred; code unchanged |
| 03 | a rank-deficient `W_V` binds only an aggregate, not each opening | Low | `ArithmeticCircuitStatement::new` requires a constraint per Pedersen commitment |
| 04 | `Generators::new` checks `g` only in `debug_assert!` | Informational | `assert!` |
| 05 | `IpStatement::prove` accepts generator vectors of the wrong length | Informational | `IpWitness::new` and `IpStatement::new` require power-of-two lengths |
| 06 | the padded tail of a vector commitment is unconstrained unless the caller constrains it | Informational | documented on `ArithmeticCircuitStatement::new` |

The #03 check is stricter than full rank, so it rejects some valid statements.
That is intended.

**A PR here is risky if it:**

- relaxes the #03 check, or builds a statement that needs it relaxed;
- treats a vector commitment as "exactly these `n` values". The `G_bold` tail
  and every `H_bold` coordinate are free unless constrained;
- forces `c_R = 0` in the verifier as a "fix". That is another relation, which
  the existing proof does not address.

### 2.5 Divisors (oxide `crypto/divisors`, `crypto/fcmps/ec-gadgets`)

Reviewers disagreed about this gadget. Cypher Stack's Further Review (2025)
asked for more research before deployment: no stated soundness definition,
only asymptotic bounds, and one proof that covers a family of statements.
Veridise (2025) answered with explicit bounds. zkSecurity (2026) then
formalized the relation. The oxide README adds that Cypher Stack later
believed its own SLVer Bullet equations equivalent to Veridise's. Do not
report the 2025 points again without a new argument.

`ec-divisors` is unaudited. Building a divisor (`scalar_mul_divisor`, `Poly`)
is prover-only, so a bug there costs a proof or privacy, not soundness. The
`DivisorCurve` methods `to_xy`, `a` and `b` are not: the verifier uses all
three, and the generator tables and tree hashing use `to_xy`. A bug there is a
consensus bug.

**A PR here is risky if it:**

- uses the gadget where coefficients act as integers (range, balance);
- lets the verifier read `α`, `β` or another challenge-derived hint from the
  proof;
- changes how challenge points are sampled, derived or assigned to gadgets;
- lets the proof carry the x-coefficient that the circuit fixes to 1. A zero
  divisor then passes the check.

### 2.6 Helios/Selene (oxide `crypto/helioselene`)

| Source | Finding | Rating | Status at (oxide) |
|---|---|---|---|
| Least Authority (2026), Issue A | `from_bytes` decoded zero bytes to `{x:0, y:1, z:1}`, not the identity, which reached verifier equations through `read_G` | **High** | Resolved: `from_bytes` selects the identity for x = 0 and rejects a negative identity |
| Least Authority (2026), Issue B | zeroization leaves copies, because the types are `Copy` | Undetermined | Partially Resolved. The README at `77788c36` says it will not treat a lack of inherent zeroization as a security issue, and that pin has more `zeroize` calls |
| Veridise Dafny (2026) | the partial-width loop in `invert` returned a non-inverse while reporting success, e.g. for `3·2^66` | none | fixed; test `invert_3_66` in `src/field/verified/invert.rs` |

**A PR here is risky if it:**

- changes `from_bytes`, `to_bytes` or `read_G` around the identity, `-0` or
  the sign bit;
- narrows a loop in `invert` to fewer limbs, or drops `invert_3_66`;
- cites the formal proofs for decoding, 32-bit builds or constant time;
- moves the pinned `rev` to a commit without either fix.

---

## 3. Carrot

Function names are (branch) unless tagged. The key tiers and the scan order
are in `subsystems-fcmp-carrot.md` §4.

### 3.1 Key hierarchy

`k_gi` binds the partial spend key: `k_gi = ScalarDerive(s_gp ‖ k_ps·T)`
(`make_carrot_generateimage_key`). Older diagrams show it without `k_ps·T`.

**A PR here is risky if it** gives a tier a secret from above it, or derives a
secret from another parent than the spec's (§5). Internal forward secrecy
rests on `s_vb` staying out of the lower tiers (Carrot audit, §3.3.2).

### 3.2 Input context and burning bug

The scan binds one `K_o` to one input context. That rests on collision
resistance and on `C_a` (Carrot audit, §3.1.4). Uniqueness of the context
comes from consensus: the first key image, or the coinbase height
(`make_carrot_input_context`, `make_carrot_input_context_coinbase`).

### 3.3 Janus protection

The scan of an external enote must pass one of two checks:

- **normal**: re-derive `d_e'` from the anchor, input context, `K_s^j'`,
  `K_v^j'` and payment ID, then compare `D_e'` with `D_e`. It runs once with
  the decrypted payment ID and once with the null one
  (`verify_carrot_normal_janus_protection`);
- **special**: compare the anchor with a hash of `D_e`, the input context and
  `K_o`, keyed by `k_v` (`make_carrot_janus_anchor_special`). The revised spec
  withdraws this one.

Coinbase uses only the normal check. Internal enotes need none, because
`s_sr = s_vb` proves self-origin.

- **`d_e` binds `K_v^j`.** The follow-up (§2.3) accepted a text without it but
  called hash-input removal "risk-prone". The spec put it back, and
  `make_carrot_enote_ephemeral_privkey` has it.
- Dropping `K_s` from the special anchor (§2.4) and adding `a ‖ K_s^j` to
  `k_a` (§2.2) were reviewed as having no security effect.

**A PR here is risky if it:**

- adds a scan path (external, coinbase, sender-side or batched) that returns
  success without a Janus check;
- drops a field from any Carrot transcript. Each removal needs its own
  argument;
- skips the `D_e'` comparison when the payment ID is null.

### 3.4 View tags

The follow-up (§3.1) withdrew the two security uses that the first audit gave
the view tag. It is a speed filter. **A PR is risky if** a view-tag match
stands in for the commitment or Janus check.

### 3.5 Subgroup and cofactor checks

X25519 here is **unclamped** (spec §3.3.1), so small-subgroup defence must be
explicit. The follow-up (§0.1) asks for an order-ℓ test on `D_e` and "all
pertinent public values". Orders `2ℓ`, `4ℓ` and `8ℓ` exist, so "not order 8"
is not enough.

| Check | Required by | Where (branch) |
|---|---|---|
| `D_e` in order ℓ before scanning | follow-up §0.1 | **not implemented**; `try_make_carrot_shared_key_receiver` computes `k_v·D_e` unchecked |
| `K_o` in the prime-order subgroup | follow-up §0.1; `carrot_core` audit §4.6 | sender: `get_output_enote_proposals`, `get_coinbase_output_enotes`. Consensus: `rct::verPointsForTorsion`, for `K_o` and `C_a` |
| `K_s^j'` in the prime-order subgroup | spec §8.1, step 18 | omitted; the `carrot_core` audit (§5.2) calls it redundant given a torsion-free `K_o` |
| Key images in the prime-order subgroup | spec §4.2 | `core::check_tx_inputs_keyimages_domain` |

**About `D_e`.** The follow-up argues that an order-8 `D_e` gives `s_sr = O`
about 12.5% of the time. The view tag and the commitment then match, because
the sender can compute both. The normal check fails. The follow-up says the
special check passes "by construction", but the branch keys that anchor with
`k_v`, which the sender lacks. So the Janus check is what stops the enote, and
the order-ℓ test is requested defence in depth. Its absence on the branch is
known. **Weakening either Janus check is a finding.**

**A PR here is risky if it:**

- adds clamping, or a clamping X25519 in place of `mx25519`. Every shared
  secret changes;
- replaces an order-ℓ test with "not small order";
- lets a Carrot output into the tree without `verPointsForTorsion`;
- omits the `K_s^j'` test while taking `K_o` from a source that consensus did
  not check;
- uses a new externally supplied point in ECDH without an order-ℓ check.

### 3.6 Where the C++ and the spec text differ on purpose

From the `carrot_core` audit (Cypher Stack 2026). A second implementation must
copy the C++, or it finds no enotes.

- §5.1: Blake2b in keyed mode where the spec writes concatenation. `hash_base`
  sets the "Monero" personalization and puts the secret in the key block. The
  audit notes that equivalence is not proven.
- §5.3: coinbase uses separate separators, "Carrot coinbase extension G/T",
  over `s_sr^ctx ‖ a ‖ K_s^j`. The spec (§7.4.1) now says the same. The audit
  found `carrot-rs` using the standard ones.
- §5.2: the `K_s^j'` subgroup test is omitted (§3.5).

---

## 4. Looks like a bug, is not

Candidate findings that the audits and the construction already answer. In
most, the mechanism is real and the security impact is not.

**Torsion in range-proof commitments.** `audits-crypto.md` §1.3 has the
argument and zkao's reports. The verifier accepts `C + T` for a proof of `C`,
and no inflation follows. **Limit under FCMP++:** the tree needs prime-order
leaves, and `output_to_tuple` does not clear torsion for Carrot outputs. On
the branch, consensus enforces it with `verPointsForTorsion`. Relaxing that
check is a real bug.

**Vector commitments that open over `H_bold`.** zkao (August 2026) rated this
Medium, soundness.

- The wider opening is the proven relation (§1.4). zkSecurity #06 covers the
  same behaviour as Informational.
- zkao's report finds no membership forgery. The root-blind proof and the
  cross-curve links bind whole points, so using the slack needs a discrete-log
  relation.
- Unused chunk entries need no constraint (FCMP++ spec §4.6).

The real hazard is a new circuit that reads the `G_bold` tail of a vector
shorter than a power of two.

| Looks like | Why it is not | Source |
|---|---|---|
| Unconstrained `s_i` in the discrete-log gadget | the relation is mod q by design. A bug only in a consumer that needs integers (§1.5) | FCMP++ spec §4.4.2; zkSecurity 2026 |
| Divisor arithmetic that looks wrong modulo the field prime | earlier candidates of this shape were refuted by the gadget's own constraints. Read those first | §1.5 |
| A point and its negation hash to the same x | `B_curve` is added first, so `±H~` give different x (§1.6) | FCMP++ spec §4.7 |
| A divisor proof malleated onto a related statement | the Further Review puts its own attack at the cost of a hash collision | Cypher Stack 2025; zkSecurity 2026 |
| Errors raised about SLVer Bullet, such as the "2y factor" | FCMP++ deploys Veridise's gadget, not SLVer Bullet | oxide `audits/divisors/README.md` |
| Divisors with a zero x-coefficient | completeness only: the prover fails. Never a false statement, never a blocked output (§1.5) | oxide `audits/divisors/README.md` |
| `invert().unwrap()` on that coefficient | prover-only, on a random blind, with negligible probability. A finding if a peer can choose the blind | §1.5 |
| Membership does not extract an opening of `C` | intended; the range proof opens `C` | Cypher Stack 2024 §4 |
| `r_j` is not extractable from SA/L | the composition extracts what the main relation needs | Cypher Stack 2024 §6, §7 |
| Commitment masks are not independent | the last mask is chosen to balance, so the others fix it | Cypher Stack 2024 §4 |
| Pseudo-outs outside the signed hash | each SA/L challenge hashes its own `C~` (§1.2) | oxide `Input::transcript` |
| `reference_block` outside the signed hash | deliberate, for transaction chaining. (branch) A required coinbase output keeps every usable root unique, so a relayer cannot point the proof at another block | FCMP++ spec §5.6, §6.6; `Blockchain::validate_miner_transaction` |
| Variable-time torsion clearing | inputs are public chain data | Function Analysis §6.5 |
| Cofactor cleared before the sum in `unbiased_hash_to_ec` | equal to RFC 9380's order | Function Analysis §9.3.3 |
| `point_to_wei_x_y` on `(0, −1)`; the sign of `fe_c` | both gave correct results before the fixes | TOB-MAGIC-FCMP-1, -4 |
| Zero scalars in `ge_double_scalarmult_*_p3` | the callers are the range-proof provers, with random scalars. Real for a new caller on a tree without `ge_p3_0(r3)` | TOB-MAGIC-FCMP-2 |
| `K_s^j'` subgroup check missing (step 18) | redundant given a torsion-free `K_o` | `carrot_core` audit §5.2 |
| C++ and Rust coinbase extensions differ | the spec matches the C++ (§3.6) | `carrot_core` audit §5.3 |
| A 3-byte view tag | a speed filter, not security | follow-up §3.1 |
| The special anchor "is not an HMAC" | naming only | follow-up §0.2, §3.3 |
| `SecretDerive(x) ⊕ SecretDerive(y) = anchor_enc` invites a birthday attack | an open request for a better formal argument. Cypher Stack shows no attack | Carrot audit §3.1.5 |
| Cofactor removed from `s_sr` | accepted, provided the §3.5 checks hold | follow-up §2.1 |
| Twist attacks on Helios/Selene | the deployed pair has a secure twist and decoding rejects off-curve x. A report needs a path that skips `from_bytes` | oxide `audits/helioselene/README.md` |
| A discrete-log solver can forge proofs | all of FCMP++ and Carrot assumes that discrete log is hard. Carrot claims only address-conditional and internal forward secrecy | Carrot spec §9.3 |

---

## 5. Which section a diff needs

| The diff touches | Ask first | Section |
|---|---|---|
| `rct::batchVerifyFcmpPpProofs`, `fcmp_pp::verify` or a new caller | do root, layers, `L` checks, balance and range checks all run in C++? | §1.1, §2.3 |
| `generators.cpp`, `unbiased_hash_to_ec` | does each generator still match its derivation, in C++ and Rust? | §1.1, §2.2 |
| `crypto-ops.c`, `fcmp_pp_crypto.cpp` | are return values checked, and do master and branch keep each other's fixes? | §2.1 |
| `curve_trees.cpp`, tree tables | same skips, same torsion cosets, same roots on every node? | §1.6, §2.1 |
| A challenge or transcript | is everything the challenge depends on hashed before it? | §1.2, §1.3 |
| A GBP statement or circuit | what is the relation before and after? A wider one needs a new proof | §1.4, §2.4 |
| The divisor gadget | does anything read coefficients as integers, or hints from the proof? | §1.5, §2.5 |
| The monero-oxide `rev` | does it keep the `from_bytes`, `invert` and GBP fixes? Read the diff of `audits/*/README.md` for newly declined advice | §2.4, §2.6 |
| `src/carrot_core`, `src/carrot_impl` | which spec text does it implement, and does every success path pass a Janus check? | §3 |
