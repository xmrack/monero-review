# Classic Monero cryptography: past audits, papers, and what they mean for a diff

> Nothing in this resource is intended to express any opinions for any audit firms. Please review their source documents for their own words. Summaries here may not fully cover the nuances of their opinions and observations.

Checked against master `a9f6afe1d` (2026-12-30).

What past audits and papers require of the cryptography on master, where each
obligation is met, and which findings are already fixed. It covers key images,
ring signatures, range proofs, amounts, hashing, RandomX and multisig.
Contracts of single functions are in `subsystems-crypto.md`. FCMP++ and Carrot
are in `audits-fcmp-carrot.md`. Severities are the ones each source gave.

**No unit test catches a change made to a prover and its verifier together.**
The tests build a proof and verify it with the same code. For RingCT the one
exception is `tx1_preconditions` in
`tests/unit_tests/verRctNonSemanticsSimple.cpp`, which verifies a mainnet
transaction with a CLSAG and a Bulletproof+. Plain and CryptoNote ring
signatures have fixed vectors in `tests/crypto/tests.txt`, and `fcmp_pp.cpp`
verifies stored FCMP++ proofs. The older transactions in `tests/data/txs` are
only parsed. A changed transcript, generator or hash in the Bulletproof, MLSAG
or Borromean code therefore passes every test and splits the chain on old
blocks. Ask for a proof from the chain.

---

## 1. Key images and the cofactor

**First ask whether a point is a tag or a value.**

- A *tag* must be unique: a key image, the CLSAG `D`, a multisig partial key
  image. Torsion gives a second valid encoding, so it must be rejected.
- A *value* carries an amount: `outPk.mask` and the range-proof points.
  Torsion adds no amount. Clearing it in the equation is enough.

**The 2017 key-image bug (critical).** Nothing checked that a key image was in
the prime-order subgroup, so one output could be spent several times. The
Monero Research Lab found it and it was not exploited. luigi1111 and Riccardo
Spagni disclosed it on 2017-05-17. The fix and its call path are in
`past-vulnerabilities.md`, "Key-image domain".

**The same class outside consensus.** In 2026 zkao reported that a reserve
proof accepted a shifted key image; that entry follows the 2017 one.

**A PR is risky here if it**

- adds a path into the pool or chain that skips `ver_non_input_consensus`,
  other than blocks under an embedded checkpoint;
- changes state before `check_tx_inputs_keyimages_domain` runs;
- stores or compares a key image in another form than its wire bytes, for
  example after a multiplication by 8;
- passes an external point to `check_tx_proof` or `check_signature` without
  its own identity and subgroup check, where uniqueness matters.

**Torsion in a commitment is known and accepted.** Provers store points times
`INV_EIGHT` and verifiers multiply by 8. So a prover can make a valid range
proof for `C + T`, where `T` has small order. `verifyBorromean` checks no
subgroup either.

- ZenGo X raised the missing identity check after the multiplication by 8, and
  the hashing of points before it. The Monero Research Lab and the auditors
  agreed that Fiat-Shamir blocks both. They warned against hashing only the
  multiplied points, which would allow false proofs.
- zkao reported the same behaviour in the monero-oxide verifiers in 2026 and
  showed no inflation.
- Rejecting such a commitment in consensus is a hard fork, not a fix.

So a torsion report about a commitment needs an amount that changes, or a
caller outside consensus that relies on unique bytes.

---

## 2. Ring signatures: MLSAG and CLSAG

**What the CLSAG proofs need, and where `src/ringct/rctSigs.cpp` does it:**

- The coefficients `mu_P` and `mu_C` hash the tag, `P`, `C_nonzero`, `I`,
  `sig.D` and `C_offset`. Each round hashes the tag, `P`, `C_nonzero`,
  `C_offset`, the message, `L` and `R`. So `I` and `D` reach a round only
  through `mu`. This is not a gap.
- `sig.D` is `D` times `INV_EIGHT`, and `mu` hashes that stored form. The
  verifier rejects it when `8*sig.D` is the identity.
- Only `I` prevents double spends. `D` is not a second tag.
- `rct::clsag::I` is not serialized. `Blockchain::expand_transaction_2` copies
  it from `vin`, and `expand_tx_and_ver_rct_non_sem` compares them again.

**A PR is risky here if it**

- changes what `mu_P_to_hash`, `mu_C_to_hash` or `c_to_hash` holds, or its
  order, without the same change in `CLSAG_Gen`, `verRctCLSAGSimple` and
  `multisig::signing::CLSAG_context_t`;
- hashes `C` in place of `C_nonzero`, or `8*D` in place of `sig.D`;
- changes the `INV_EIGHT` step for `D` in one place only. The places are
  `CLSAG_Gen`, `multisig_tx_builder_ringct.cpp` and `CLSAG_context_t::init`. A
  Ledger returns the unscaled `D` from `clsag_prepare`, and sees `sig.D` only
  through `mu_P` and `mu_C` in `clsag_sign`. A Trezor returns the finished
  CLSAG, `D` included;
- removes the identity checks on `I` and `8*D`, `sc_check`, or the check for a
  zero round challenge;
- takes `I` from anything but `vin`.

**Aumasson and Vennard, CLSAG review (2020).**

- *3.4.1 key struct misuse prevention, Low.* `rct::key` is a plain struct, so
  a default copy of a secret escapes `memwipe`. The advice was not adopted.
  Secret copies are wiped by hand, so check each new copy.
- *3.4.2 unnecessary code duplication, Informational.* This is about the two
  `scalarmultKey` overloads, and they are still there.
- Hardware devices were out of scope.

**CLSAG proof revisions (Cypher Stack, 2024).** A review of Zano's d/v-CLSAG
found two gaps in the unforgeability proof that also apply to CLSAG. Monero's
code was not affected. One gap is an unstated condition that parts of the
verification equation are non-zero. In Monero the identity checks on `I` and
`8*D` and the zero-challenge check meet it. So those checks are part of the
security argument, not redundant code.

**Arcturus was withdrawn.** Its soundness rested on a new "dual-target
discrete log" assumption, which was shown to fail in 2021. ePrint 2020/312 is
marked withdrawn. A PR that builds on it has no security proof.

---

## 3. Range proofs and multi-exponentiation

Three verifiers are live: `verRange` (Borromean) and `bulletproof_VERIFY` for
historical transactions, and `bulletproof_plus_VERIFY` for new ones. The two
Bulletproof verifiers share `src/ringct/multiexp.cc`.

### 3.1 Findings, and where each is handled now

Kudelski Security, Bulletproofs (2018):

| Finding | On master |
|---|---|
| BP-F-001, unsafe use of environment variables, Low | no `getenv` in `src/ringct` |
| BP-F-002, lack of input validation in prover, Low | both provers check `sv` and `gamma` with `is_reduced` |
| BP-F-003, integer overflow in L size computation, Low | `n_bulletproof_max_amounts_base` bounds `L` at parse time |

`expand_transaction_1` still computes `1 << (L.size() - 6)` for Bulletproofs.
It is safe only because parsing bounded `L` first. A caller that fills an
`rctSig` another way must bound `L` itself.

Quarkslab, Bulletproofs (2018). The status is read from the code, not from the
report:

| Finding | On master |
|---|---|
| 5.1 zero challenges, High | provers retry, verifiers reject. In `bulletproofs.cc` this is the only protection: its batch `invert` checks for zero only under `DEBUG_BP` |
| 5.3 overflow in the double scalar multiplication, Critical | `slide()` still needs `a[31] <= 127` and `addKeys2` does not reduce. Neither Bulletproof verifier calls it any more |
| 5.4 identity result in Bos-Coster, Critical | fixed; production no longer calls that function |
| 5.5 dropped element in Pippenger, Critical | a largest scalar that was a power of two lost its top bit. `straus_p3` and `pippenger_p3` loop while `!(maxscalar < pow2(...))` |
| 5.6 unchecked verifier input, High | scalars pass `is_reduced`, points decode in `scalarmult8`, sizes are capped |
| 5.7 key compromise in Schnorr signatures, High | `generate_signature` retries on zero `c` or `r`. `check_signature` rejects zero `c` and an identity commitment |
| 6.2.1 an empty proof vector verifies | **still true.** `verRctSemanticsSimple` tests `empty()` before the call |

The `<` in 5.5 looks as if it could be `<=`. It cannot.

ZenGo X, Bulletproofs+ (2021). For the two findings about the multiplication
by 8, see section 1.

- A zero challenge `e` was not rejected. It is now.
- `n = 0` passed `sum_of_even_powers`, `sum_of_scalar_powers` and
  `vector_of_scalar_powers`. It does not now.
- The report did not analyse how a proof is bound to its transaction. On
  master that is `get_pre_mlsag_hash`.

**CSIRO, Bulletproofs+ paper review (Nan Wang and Dongxi Liu, 2026).** It
covers the proofs in the paper, not Monero's code. It reports gaps in the
extraction argument, supplies repairs and shows no attack. The repaired proof
does not describe Monero exactly, because Monero sets `z = hash_to_scalar(y)`
and does not draw `z` independently.

### 3.2 Transcripts, generators and weights

**Frozen Heart (Trail of Bits, 2022)** hit Bulletproofs code whose first
challenge did not hash the commitments, as in the original paper. Monero is
not affected. Both transcripts start from `hash_to_scalar(V)`, and each later
challenge chains from the last.

- The transcripts hash points as they are stored, before the multiplication by
  8. That is deliberate (section 1).
- Bulletproofs+ starts from `HASH_KEY_BULLETPROOF_PLUS_TRANSCRIPT`. The
  original Bulletproof transcript has no tag. That is known and cannot change,
  because old blocks depend on it.
- `get_exponent` derives each generator by hashing, and rejects the identity.
- Batch weights come from `rct::skGen`, which never returns zero. They are
  drawn after the proofs are fixed.

**A PR is risky here if it**

- adds, drops or reorders a transcript input, or changes a tag;
- hashes one `V` and verifies another, or treats `V` as `outPk` elsewhere;
- adds a parameter such as a bit width without hashing it;
- relaxes `L.size() == 6 + logM`, `V.size() <= maxM`, the parse-time bound or
  the rule of one proof per transaction (`is_canonical_bulletproof_layout`,
  `is_canonical_bulletproof_plus_layout`);
- calls a range-proof verifier on a vector that may be empty;
- derives a batch weight from the proof, or shares one between proofs;
- passes a scalar from the wire to `addKeys2`, `ge_scalarmult`,
  `ge_scalarmult_base` or `ge_double_scalarmult_base_vartime` unreduced;
- edits the loops, cache sizes or algorithm switch in `multiexp.cc` without a
  differential test. The cases that broke before are in
  `tests/unit_tests/multiexp.cpp`: a power-of-two scalar, zeros and
  identities;
- merges or caches terms by key in a verifier, so that a second entry
  overwrites the first. That was the Halo2 "query collision" bug (zkSecurity,
  2025).

No audit checked the provers for constant time, and they branch on amount
bits.

---

## 4. Amounts and addresses

- **The commitment check in the wallet is the only one that catches a false
  amount.** Consensus never decodes `ecdhInfo`. `rct::decodeRct` recomputes
  the commitment and throws when it differs, and the wrapper in `wallet2.cpp`
  turns that into an amount of zero. A PR that decodes an amount another way
  must repeat the check.
- `zeroCommitVartime(amount)` uses a mask of 1, for coinbase and pre-RingCT
  outputs. With another mask those outputs could not be spent.
- `Blockchain::check_tx_outputs` gates the RingCT types by hard fork.
  `Blockchain::check_tx_inputs` gates the ring size and transaction version.
- **Subaddress `(0,0)` is the main address, not a derived one.**
  `get_subaddress_spend_public_key` returns early for it. The batch function
  beside it and each device need the same case.
- `HASH_KEY_SUBADDRESS` is hashed with its trailing NUL
  (`get_subaddress_secret_key`). A port that hashes the string without it
  derives other addresses.
- The transaction key is `s*D` only when the transaction pays exactly one
  subaddress and no standard address. Other transactions that pay a subaddress
  need additional keys. `classify_addresses` in `cryptonote_tx_utils.cpp`
  counts them, and change does not count.

---

## 5. Hashing

### 5.1 Hash-to-point

- **One application of the map is not uniform.** It reaches only part of the
  curve, and membership can be tested. The biased map is acceptable for key
  images and generators, because they need only an unknown discrete log.
  Anything that needs a uniform point must use `unbiased_hash_to_ec`, which
  adds two independent images.
- `ge_fromfe_frombytes_vartime` does not mask bit 255 of its input. The
  Research Lab note on this function says the load is `fe_frombytes` from
  ref10, but that function masks the bit. Do not "fix" the load: about half of
  all key images and Bulletproof generators would change, those whose hash has
  bit 255 set. A test on one or two can pass by luck.
- A footnote in MRL-0005 says that in practice `Hp(P)` is `Keccak(P)*G`. That
  has a known discrete log and would reveal the signer. The code does not do
  it.

### 5.2 The block Merkle tree

`tree_hash` once rounded the leaf count wrongly. For 514 leaves it left two
hashes out of the root, so two different blocks could have one id. The bug was
exploited in block 202612 on 2014-09-04 and is analysed in MRL-0002.

- `tree_hash_cnt` relies on `assert` for its range of 3 to 2^28. Release
  builds drop it.
- `get_block_hashing_blob` appends the transaction count, which binds it into
  the block id. That line is part of the defence.
- The exception for block 202612 is in two places, `calculate_block_hash` and
  `get_block_longhash_202612`. `calculate_block_hash` also refuses another
  block that hashes to that id.

### 5.3 Domain separation

**These have no domain tag, by history.** Do not report them again, and do not
add a tag: `derivation_to_scalar`, `generate_signature`, the CryptoNote ring
signature, the MLSAG rounds, the original Bulletproof transcript, and version
1 transaction proofs. New hashes need a new `HASH_KEY_*` constant in
`src/cryptonote_config.h`.

`HASH_KEY_ENCRYPTED_PAYMENT_ID` and `HASH_KEY_WALLET_CACHE` are both `0x8d`.
One is hashed after a key derivation and the other after a wallet password
key, so the inputs do not meet. The shared value is not a finding.

### 5.4 Transaction proofs

`check_tx_proof` proves that two discrete logs are equal. The version 1
challenge hashes only the message, `D` and the two commitments. It leaves out
`R`, `A` and `B`. Version 2 adds them and the tag `HASH_KEY_TXPROOF_V2`.

- `wallet2::check_tx_proof` still accepts version 1. The wallet creates only
  version 2.
- The function checks that points decode, not their subgroup. The wallet
  clears torsion from the transaction keys for inbound proofs only.
- **A PR is risky here if it** accepts version 1 in a new place, or adds a
  proof whose challenge omits part of the statement.

---

## 6. RandomX

Four audits of RandomX were done in 2019. The reports are in
`external/randomx/audits`. The points that still bind Monero:

- **Any difference between implementations is a fork.** Trail of Bits
  (TOB-ARW-002, Low) found too little testing of the virtual machine, and
  Quarkslab advised comparing the interpreter with the JIT. Monero has no
  known-answer test of its own for RandomX. The submodule's `randomx-tests`
  target is not in Monero's test suite. A PR that moves the pin must show that
  someone ran it on each backend.
- **NULL, zero-divisor and BLAKE2 result checks are `assert`s** (raised by
  Kudelski Security as observations). Release builds drop them.
- **Writable and executable JIT pages were reported and answered** with the
  optional `RANDOMX_FLAG_SECURE` (X41 D-Sec, RNDX-PT-19-107, severity None).
  `rx-slow-hash.c` sets it for verification and not for mining.
- **The AES parts are safe only inside RandomX.** Kudelski and X41 both note
  that `AesHash1R` is not a secure hash. Do not reuse it.
- **Key size is not checked** (Quarkslab, RNDX-M3, Medium). Monero always
  passes a 32-byte seed hash.

**Reseeding is a cost an attacker can trigger.** `rx_slow_hash` keeps one
secondary cache. A block from another seed epoch rebuilds it under a write
lock, which its comment puts at up to 200 to 500 ms per hash. A PR is risky if
it lets a peer reach that path before cheaper checks, reorders the dataset and
cache locks, or drops the second test of the seed after a lock is taken.

---

## 7. Multisig

- **Key aggregation.** `compute_multisig_aggregation_coefficient` hashes the
  key, the sorted list of all keys and `HASH_KEY_MULTISIG_KEY_AGGREGATION`.
  The list is what stops a signer from cancelling the others' keys (MuSig,
  MRL-0009). Its comment says it tests the order but not that keys are
  canonical and in the subgroup. `multisig_kex_msg` does that.
- **Two nonces per signer.** `kAlphaComponents` is 2, and a factor `b` binds
  them, as in MuSig2. One nonce, or a `b` that omits a value, can let a signer
  forge from parallel sessions. `b_params` in `CLSAG_context_t` holds the
  ring, message, nonces, `I`, `D`, fake responses, real index and both counts.
- **A PR is risky here if it** removes anything from `b_params`, drops the
  sorted list or the tag, or uses a nonce for a second attempt.

---

## 8. Weighing a paper against the code

- A gap in a published proof is not a vulnerability by itself. CLSAG and
  Bulletproofs+ both had proofs corrected with no change to Monero.
- A proof is not a guarantee for the code either. The 2017 key-image bug broke
  a scheme with a proof, because the code did not enforce the group order that
  the proof assumed.
- The reviewed version matters. For a PR that adds a proof system, ask for a
  reviewed proof of that exact variant, test vectors and an audit of the
  implementation. Cypher Stack's 2024 review of Bulletproofs++ reported errors
  in its proofs, and master has no code for it.
