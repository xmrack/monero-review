# FCMP++ and Carrot: state, rules and traps

What master and the integration branch hold, and the rules the integration
must keep. Each section ends with questions to ask of a pull request that
brings part of it to master.

Checked against master `a9f6afe1d` (2026-12-30). Branch claims name
`01a30a80a` (2026-12-12), the tip of `fcmp++-stage` in
`seraphis-migration/monero`. "On master" is about master unless it says
otherwise. Elsewhere, headings and paragraphs carry **(branch)** or
**(master)**.

**A pull request will not match this snapshot.** The branch reaches master in
pieces: names move, rules split, fork numbers change. Use this file for
invariants and questions. Where a PR disagrees with it, the code under review
wins.

What proofs, papers and audits require is in `audits-fcmp-carrot.md`. The
consensus layer and the severity ladder are in `trust-boundaries.md` §9 and
"Severity".

---

## On master

**Built and linked, and no consensus check runs it.** Get both halves right.
No `RCTTypeFcmpPlusPlus` exists, no `HF_VERSION_FCMP*` or `HF_VERSION_CARROT`,
and no block header field for a tree root. Rate a defect as it will run once
live (`refutations.md`, "Not refutations").

| Part | State |
|---|---|
| Curve tree growth, trim and DB migration | runs only with `ENABLE_FCMP_INTEGRATION` |
| Amount commitments passed to `add_block` | runs in every build |
| `crypto::get_valid_torsion_cleared_point_vartime` | live in wallets and Trezor, through `crypto::pubkey_clear_torsion` |
| `fcmp_pp::verify`, `rct::batchVerifyFcmpPpProofs` | test callers only |
| `rct::verPointsForTorsion` | test callers only |
| X25519 (`x25519.h`, `ge_p3_to_x25519`, `edwards_bytes_to_x25519_vartime`) | test and fuzz callers only |
| Proving, key images or addresses for FCMP++/Carrot | absent |

### Behind `ENABLE_FCMP_INTEGRATION`

The CMake option is `OFF` by default. The CI job that runs `core_tests` turns
it on, so CI never runs `core_tests` on the default build
(`build-and-tests.md`).

- `BlockchainDB::add_block` calls `handle_fcmp_tree`, which runs
  `add_locked_outs` and `advance_tree`, then `grow_tree`.
  `BlockchainLMDB::remove_block` calls `BlockchainDB::trim_block`.
- LMDB `VERSION` is 7 instead of 5. `migrate_5_7` and six tables exist:
  `locked_outputs`, `timelocked_outputs`, `leaves`, `layers`, `tree_edges`,
  `tree_meta`.
- `blockchain_prune.cpp` copies the database table by table and lists the same
  six tables again. A new or renamed table must change there too.
- On master, version 6 means "migration in progress". The branch uses 6 for a
  finished migration. A flagged master build that opens a branch database
  therefore runs `migrate_5_7` on it.

The flag guards the calls, not the code. The tree functions compile in every
build, and the `BlockchainLMDB` constructor always builds `curve_trees_v1()`.
Nothing outside `db_lmdb.cpp` reads `get_tree_root_at_blk_idx`.

**Unlock rules are consensus constants in waiting.**
`get_last_locked_block_index_for_tree` (`cryptonote_format_utils.cpp`) decides
when an output enters the tree.

- It ignores non-coinbase `unlock_time` from `UNLOCK_TIME_DEPRECATION_BLOCK`
  (3686382). That is a mainnet height, used on every network.
- It turns time-based locks into heights with `HF_V16_HEIGHT` and
  `HF_V16_TIMESTAMP`, also mainnet values.
- The branch uses another timestamp for the same height (§2). Two builds that
  differ here grow different trees.

### In every build

`Blockchain::handle_block_to_main_chain` and `blockchain_import.cpp` call
`collect_transparent_amount_commitments` and pass the map to `add_block`.
`BlockchainDB::add_transaction` throws if the amount of a v2 miner transaction
is missing from it. A missing v1 amount surfaces only in flagged builds, in
`get_outs_by_last_locked_block`. So a PR that narrows what the map collects
can look correct in a default build.

### Carrot on master

`txout_to_carrot_v1` has only `key`. The view tag and anchor are commented
TODOs, so adding them changes its wire size. It reuses binary tag `0x1` of a
removed output type that was also 32 bytes, so old bytes still parse.
`check_output_types` rejects it at every version. `to_output_pair` already
maps it to `CarrotOutputPairV1`, a type that skips torsion clearing
(`refutations.md`, "`CarrotOutputPairV1` skips torsion clearing by contract").

### The Rust crate and its pins

`src/fcmp_pp/fcmp_pp_rust` is a static library in every node and wallet.

- **monero-oxide** crates (`helioselene`, `ec-divisors`,
  `generalized-bulletproofs`, `full-chain-membership-proofs`,
  `monero-fcmp-plus-plus` and `monero-fcmp-plus-plus-generators`) share one
  git `rev`. Master pins `77788c36`. The branch pins `31c26d96e` and adds
  `monero-ed25519`.
- **crates.io** supplies `rand_core`, `multiexp`, `ciphersuite` and
  `dalek-ff-group`.
- **`crypto-bigint`** is patched to a branch of a personal fork. Only
  `Cargo.lock` holds its commit (`architecture.md`).
- **A `rev` bump** needs matching changes in `src/crypto/generators.cpp`
  (`subsystems-crypto.md`) and possibly in the hand-written `fcmp++.h`.

In a review checkout, `rust-deps/<repo>/` holds each git dependency at its
pinned commit. `rust-deps/crates/<name>-<version>/` holds crates.io packages
that changed. `git -C` is refused there. Use `rg`, or
`rtool git rust-deps/<repo> log`.

### What the FFI checks, and what it leaves to C++

`fcmp_pp_verify_input_new` checks null pointers, zero inputs or layers, the
key image count, and `proof_len` against `fcmp_pp_proof_size`. It has no
production caller yet. The caller must still check:

- **The caps.** It does not compare with `FCMP_PLUS_PLUS_MAX_INPUTS` or
  `FCMP_PLUS_PLUS_MAX_LAYERS`. In C++ only `fcmp_pp::membership_proof_len`
  does.
- **The root's curve.** The layer count's parity decides whether the root is a
  Selene or a Helios point. A mismatch panics in monero-oxide's
  `Fcmp::verify`, and the process aborts.
- **That there is a proof.** An empty batch verifies as true, in Rust and in
  `rct::batchVerifyFcmpPpProofs`.

The smaller exports check less. The `*_from_bytes` functions check only the
output pointer. The `*_to_bytes` functions check nothing. `hash_grow_*`
accepts a null `Slice.buf` only when `len` is 0.

`CurveTrees::outputs_to_leaves` catches a failure of `output_to_tuple` per
output and skips that output. Its later `fe_batch_invert` failure throws for
the whole batch.

---

## 1. What changes at the fork

**Fork constants (branch).** `src/cryptonote_config.h` sets
`HF_VERSION_FCMP_PLUS_PLUS` and `HF_VERSION_CARROT` to 17 and `MAX_HF_VERSION`
to 18. Other v17 rules ride the same fork: `HF_VERSION_REJECT_UNLOCK_TIME`,
`HF_VERSION_REJECT_LARGE_EXTRA`, `HF_VERSION_REJECT_MANY_MINER_OUTPUTS`,
`HF_VERSION_POW_COMMITMENT` and others. The mainnet v17 and v18 rows in
`src/hardforks/hardforks.cpp` are marked "Mock values for tests" and sit one
and two blocks after v16. Testnet and stagenet have no v17 row.

**Two forks (branch).** v17 is a transition. v18 is FCMP++ only.

| | v16 | v17 | v18 |
|---|---|---|---|
| RCT type | `RCTTypeBulletproofPlus` | BP+ with legacy outputs, or `RCTTypeFcmpPlusPlus` with Carrot outputs | `RCTTypeFcmpPlusPlus` |
| Non-coinbase outputs | `txout_to_tagged_key` | either | `txout_to_carrot_v1` |
| Coinbase outputs | `txout_to_tagged_key` | `txout_to_carrot_v1` | `txout_to_carrot_v1` |
| Ring size | 16 | 16, or 0 for FCMP++ | 0 |

The rules sit in three places: `Blockchain::check_tx_outputs`,
`check_output_types` and the mixin block of `Blockchain::check_tx_inputs`.

**Wire types (branch).**

- `rct::RCTTypeFcmpPlusPlus = 7` keeps BP+ and `p.pseudoOuts`. It adds
  prunable `reference_block`, `n_tree_layers` and `fcmp_pp`. The last is a
  byte vector with **no length prefix**; its length is
  `fcmp_pp_proof_len(inputs, n_tree_layers)`.
- `txout_to_carrot_v1` gains a 3-byte view tag and a 16-byte encrypted anchor.
  Amount and commitment stay in `rctSigBase`.
- `block` gains `fcmp_pp_n_tree_layers` and `fcmp_pp_tree_root`, serialized
  only from `HF_VERSION_FCMP_PLUS_PLUS`.
- Inputs stay `txin_to_key`, with `amount == 0` and empty `key_offsets`.

**What the proofs cover (branch).**

- One membership proof covers all inputs, against the tree root at
  `reference_block`.
- Each input has a spend-authorization-and-linkability (SA/L) proof over a
  re-randomized tuple. It proves `O = xG + yT` and binds `L = x·I`.
- The pseudo-out is the re-randomized commitment `C~`. C++ still checks the
  balance (`rct::verRctSemanticsSimple`).
- **The signed message is narrower than for CLSAG.** `get_pre_mlsag_hash`
  covers the prefix hash and `rctSigBase`. It leaves out the range proof,
  `reference_block`, `n_tree_layers` and the pseudo-outs.
- Leaving the pseudo-outs out is not a finding. Each SA/L challenge hashes its
  own `C~` (`Input::transcript` in monero-oxide). A PR that drops `C~` from
  that challenge leaves the pseudo-outs unsigned.

**Key image generator (branch).** `crypto::derive_key_image_generator` picks
the hash-to-point by **output type**. `fcmp_pp::use_biased_hash_to_point` is
true for `LegacyOutputPair`, so old outputs keep their key image. It is false
for `CarrotOutputPairV1`. `output_to_tuple` derives `I` from the **original**
output key, not the torsion-cleared one. Otherwise a torsioned legacy output
would have one key image before the fork and another after it. Master's
`output_to_tuple` already does the same.

**Cross-fork double spend (branch).** A ring signature always uses the biased
map, so a ring member that is a Carrot output would get a second key image.
From v17, `Blockchain::check_tx_inputs` rejects a ring transaction whose
newest ring member is at or above the first FCMP++ height.

Questions:

- Is each fork comparison (`>=`, `>`, `==`) deliberate? v17 must accept both
  paths.
- Is the rule gated in parsing as well as in validation? `block` branches on
  the fork; the RCT type branches on its tag.
- Do the mainnet heights still hold test values?
- Can a ring transaction reach a post-fork output by any path: alt chain, pool
  re-validation, a reorg across the fork height?

---

## 2. The curve tree is consensus state

Every node keeps a tree of every spendable output. A leaf is
`{O.x, O.y, I.x, I.y, C.x, C.y}`. Layers alternate Selene and Helios points,
with chunk widths 38 and 18. Two honest nodes must hold the same root at every
block, or the chain splits.

### When an output enters (branch)

- `cryptonote::handle_fcmp_tree` (`blockchain.cpp`) runs after each block, in
  `handle_block_to_main_chain` and in `blockchain_import.cpp`. On master the
  function of that name is a `BlockchainDB` method inside `add_block`.
- **The tree runs ahead of the chain.** The default last locked block of block
  `n` is `n + 9`. Header `n + 1` carries the root that spends outputs whose
  last locked block is `n + 9`. An apparent off-by-nine here is intended.
- Coinbase outputs follow their `unlock_time` (height + 60).
  `is_custom_timelocked` returns false for them.
- `get_last_locked_block_index` maps old time-based locks to heights with
  `hf_v15_time` and `hf_v15_height`. These are consensus constants.
- **An output that cannot become a leaf is skipped, not rejected.**
  `CurveTrees::outputs_to_leaves` drops it when `output_to_tuple` throws: bad
  encoding, or `O` or `C` equal to the identity after torsion clearing. It is
  unspendable after the fork.
- Legacy outputs have torsion cleared. Carrot outputs skip that, because
  consensus rejects torsion in Carrot `K_o` and `C` first. The check is
  `rct::verPointsForTorsion`, called from `ver_non_input_consensus` and
  `Blockchain::validate_miner_transaction`.
- A coinbase needs at least one output from the fork on, and already from the
  first coinbase whose `unlock_time` reaches the fork height. The comment in
  `validate_miner_transaction` says this keeps every usable root unique.

### Storage, migration, reorgs (branch)

- `migrate_5_6` builds the tree from all existing outputs in two resumable
  steps. It ends in `advance_tree` per block, so it shares the code above.
- `BlockchainDB::trim_block` trims to the previous block's `n_leaf_tuples`. It
  puts the trimmed outputs back in `locked_outputs`.
- The daemon builds no tree for alt chains. `create_block_template` therefore
  refuses alt-chain templates after the fork. An alt block's header root is
  checked only when a reorg applies it, which is not a missing check.

### What a transaction references (branch)

`get_fcmp_tx_tree_root` (`blockchain.cpp`) requires:

- `reference_block < height`, and `reference_block + 1` at or above the first
  FCMP++ height;
- `n_tree_layers` equal to the stored count at that block. The proof size
  depends on it.

There is no maximum age. Weight always assumes 7 layers; the comment in
`get_fcmp_pp_transaction_weight_v1` gives the reasons.
`handle_block_to_main_chain` checks the header root and layer count against
the DB.

Questions:

- Does every node classify every historical output the same way: valid,
  cleared or skipped? Include invalid points and coinbase outputs that never
  had a torsion check.
- Is leaf order fixed by the chain alone (`unified_id`), not by threads,
  hash-map order or batch boundaries?
- Do the two torsion routines agree? The daemon tree uses
  `get_valid_torsion_cleared_point_vartime`. The wallet `TreeCache` asks for
  `get_valid_torsion_cleared_point_fast_vartime`, whose own comment calls the
  fast check a risky optimization. A PR that lets the daemon use it is a
  consensus change.
- After popping N blocks and re-adding them, is every table byte-identical?
  Cover a layer boundary, a block that adds no leaf, the fork height, and
  outputs moving between `locked_outputs` and the tree.
- Is the migration result equal to a fresh sync, at any kill point?
- Can a Carrot output enter the tree without `verPointsForTorsion` having run?
  `ver_non_input_consensus` is skipped below the fast-sync height
  (`trust-boundaries.md` §9).
- `reference_block` is outside the signed hash. What keeps a relayer from
  changing it, and so the txid, without breaking the proof? Does the PR keep
  tree roots unique per block?

---

## 3. Proof verification and the Rust boundary

### Who checks what (branch)

| Check | Where |
|---|---|
| Proof length; 1 to 128 inputs; 1 to 12 layers | `serialize_rctsig_prunable`, `is_canonical_fcmp_plus_plus_layout`, `verRctSemanticsSimple` (C++) |
| At most 16 outputs; outputs strictly ascending by key | `is_canonical_fcmp_plus_plus_layout`, `check_transaction_output_pubkeys_order` (C++) |
| Balance, BP+ | `rct::verRctSemanticsSimple` (C++) |
| Key image domain, uniqueness, descending order, not spent | `core::check_tx_semantic`, `Blockchain::check_tx_inputs` (C++) |
| `reference_block`, `n_tree_layers` | `get_fcmp_tx_tree_root` (C++) |
| Expanded key images equal `vin` | `check_fcmp_pp_expanded_tx` (C++) |
| Membership and all SA/L proofs | `fcmp_pp_verify` in `fcmp_pp_rust/src/lib.rs` (Rust) |

Rust decodes key images and input points with `Ed25519::read_G`, which rejects
non-canonical and torsioned points. The C++ checks run first and must reject
the same set. Otherwise the key image in the DB could differ from the one the
proof binds.

### FFI contracts (branch)

- `fcmp_pp_verify_input_new` trusts `proof_len` and only `debug_assert`s it.
  Every caller must check the length first. Master returns an error instead.
- It does not check the tree-root and pseudo-out pointers.
  `collect_fcmp_pp_tx_verify_input` checks that the root is not null.
- `panic = "abort"` and `overflow-checks = true` hold here too. A panic that a
  relayed transaction can reach aborts every node it reaches. Look for
  `unwrap`, `expect`, indexing and length arithmetic.
- Batch weights come from `OsRng`. Honest proofs must pass whatever the draw.

### Batching, caching, cost (branch)

- `batch_ver_fcmp_pp_consensus` verifies a block's unverified FCMP++
  transactions together. `rct::batchVerifyFcmpPpProofs` spreads them over the
  thread pool by input count. One bad proof fails its batch.
- `make_input_verification_id(txid, tree_root, n_tree_layers)` marks a
  verified transaction. A matching ID skips re-verification.
- `expect_invalid_tx_inputs` in `tx_pool.cpp` uses that ID to stop relaying
  transactions that a reorg invalidated. It acts only from v18, because
  `max_used_block_height` means `reference_block` only for FCMP++.
- Cost grows with inputs and layers. The caps are 128 inputs and
  `FCMP_PLUS_PLUS_MAX_TX_WEIGHT`. The fee follows weight, which assumes 7
  layers whatever the real depth.

Questions:

- Can any transaction field reach Rust without a C++ length or range check?
  Count bytes at the largest legal input and layer counts.
- Is anything cached by txid alone? The txid does not cover the tree root.
- When a block's batch fails, is the verdict the same as verifying each proof
  alone?
- Is worst-case verification bounded per byte of fee? Can a peer make a node
  verify one expensive proof twice, with another `reference_block` or across a
  reorg?
- Does a monero-oxide `rev` bump come with the changes "On master" lists?

---

## 4. Carrot addressing and scanning

Carrot is the output format for FCMP++. On the branch, `src/carrot_core` holds
the protocol and `src/carrot_impl` the transaction glue, devices and
serialization.

**The branch implements an older specification text.** Section and step
numbers in this file and in `audits-fcmp-carrot.md` follow the text of
2026-09-21 (`4acb810` in `jeffro256/carrot`), which the branch implements. A
revision merged on 2026-12-02 (`4ab4373`) changes the transcripts:

| | 2026-09-21 text and branch | Revised text |
|---|---|---|
| Special enotes, special Janus anchor | external self-sends: in 2-output transactions (text), at any output count (branch) | withdrawn, for sender privacy |
| `enote_type` | input to `k_a` | input to `s_sr^ctx` |
| Anchor mask `m_anchor` | from `s_sr^ctx` | from `s_sr` and the input context |
| Internal enotes, legacy key hierarchy | none | keyed by `k_v` |
| External scan accepts | `payment` and `change` | `payment` only |

Ask which text a PR implements. A PR that brings the special enotes to master
implements a withdrawn rule. If a PR follows only part of the revision, sender
and receiver derive different keys and the wallet misses the enote.

### The enote (branch)

- On chain: `K_o`, view tag and encrypted anchor in the output, `C_a` in
  `outPk`, an 8-byte encrypted amount in `ecdhInfo`.
- X25519 ephemeral keys `D_e` go in `tx_extra`. One output, or two outputs
  with the same `D_e`, share one key. Otherwise there is one per output
  (`store_carrot_ephemeral_pubkeys_to_extra`).
- `store_carrot_to_transaction_v1` always writes an encrypted payment ID.
- `carrot::is_carrot_transaction_v1` looks at the first output only. That is
  enough because consensus makes all outputs share one type.
- Every derivation is Blake2b over a fixed transcript with a separator from
  `carrot_core/config.h`. For enotes and accounts, all but one are keyed by a
  secret. The exception is `d_e` (`make_carrot_enote_ephemeral_privkey`),
  whose secret, the anchor, is in the transcript.
- **Short outputs are not truncations.** `derive_bytes_3`, `_8` and `_16` set
  the Blake2b digest length, which changes the hash. The spec writes `[:3]`
  and `[:16]`. A second implementation that truncates a 32-byte digest finds
  no enotes.

### X25519 (branch)

- **mx25519 does not clamp.** Its header says it differs from RFC 7748. Carrot
  calls the `_unclamped` functions. Adding clamping, or swapping the library,
  changes every shared secret.
- It picks portable, ARM64 or AMD64 code at run time. All must give identical
  bytes. No consensus check uses X25519; the daemon uses it only to build a
  Carrot coinbase (`construct_miner_tx`). A mismatch hides funds. It does not
  split the chain.
- The sender rejects an address view key outside the prime-order subgroup
  (`try_make_carrot_shared_key_sender`) and uses no cofactor.
- **The receiver does not check `D_e`.** For a small-order `D_e` the shared
  secret can be zero, so the view tag and the amount commitment can both
  match. Only the Janus check rejects such an enote, so a change that skips it
  for external enotes is a finding. A review asked for an explicit check
  (`audits-fcmp-carrot.md` §3.5).

### What the scan checks (branch)

`try_scan_carrot_enote_external_receiver` (`scan.cpp`, helpers in
`scan_unsafe.cpp`) works in this order:

1. Match the view tag. Recover `K_s^j' = K_o - k_g^o G - k_t^o T`.
2. Decrypt the amount. Match `C_a` as `PAYMENT`, then as `CHANGE`.
3. Janus check: recompute `D_e` from the anchor, with the payment ID and then
   with a null one. Failing both, compare the special anchor keyed by `k_v`.
4. The wallet then requires `K_s^j'` in its subaddress map
   (`wallet/scanning_tools.cpp`).

Internal enotes use the view-balance secret and have no Janus check. Coinbase
enotes go only to main addresses and take only the normal Janus check. Their
mask `k_a` is 1, so the commitment proves nothing. The scan must match
`K_s^j'` against the main spend keys instead.

- **Burning bug.** The input context is `'R' || first key image`, or
  `'C' || height` for coinbase. It feeds the view tag and the shared secret,
  so one `K_o` cannot scan as spendable in two transactions. Strictly
  ascending `K_o` rules out duplicates within one. wallet2 also keeps its old
  duplicate-key handling.
- **Janus attack.** Mixing keys from two of the victim's addresses must fail
  the Janus check. `janus_protection_*` in `tests/unit_tests/carrot_core.cpp`
  covers it.
- **Payment IDs** are bound into `d_e`, so the Janus check confirms them. A
  transaction has at most one integrated destination
  (`get_output_enote_proposals`).

### Keys and tiers (branch)

Spec §5, `carrot_core/account_secrets.cpp`:

| Secret | Can do |
|---|---|
| `s_ga` | make addresses; sees nothing on chain |
| `k_v` | see external payments and special self-sends; no internal enotes, no key images |
| `s_vb` + public `K_ps` | all of the above, internal enotes and key images |
| `k_ps` with `k_gi` | spend (`y` in SA/L) |

wallet2 runs only the legacy hierarchy under Carrot.
`get_view_balance_secret_device` and `get_carrot_address_device` return empty,
and `get_spend_device` passes `(k_s, null)`. So it makes no internal enotes.
FCMP++/Carrot multisig throws "unimplemented". Address prefixes are unchanged.

Questions:

- Does a change to a transcript, separator, integer width or byte order update
  `tests/unit_tests/carrot_convergence.cpp`? If a format change leaves every
  vector unchanged, no test covers it.
- Is every point from the chain or `tx_extra` decoded by a function that
  rejects bad encodings, with the result checked?
- Do two self-sends that share `D_e` still have different enote types? The
  same type gives the same `K_o`.
- When wallet2 adopts the new hierarchy, does each tier get only its own
  secrets? A view-only wallet must not hold `k_ps`.
- Around the fork, does the wallet scan legacy and Carrot outputs, and both
  hierarchies for a hybrid wallet (`get_all_main_address_spend_pubkeys`)?

---

## 5. Wallet tree sync and transaction building

### What the wallet keeps (branch)

`fcmp_pp::TreeCache` (`tree_cache.{h,cpp}`) holds paths for the wallet's own
outputs and the tree's last chunks, grown from downloaded blocks. Two calls
take tree data from the daemon instead of building it:

- On restore from a height, `/get_blocks.bin` returns `init_tree_sync_data`.
  `TreeCache::init` starts from it.
- `scan_tx` fetches paths with `/get_path_by_unified_id.bin`.
  `CurveTrees::audit_path` checks each one: the output is in the leaf chunk,
  and each hash is in the layer above. The leaf count comes from the daemon,
  and the path's root is not compared with the wallet's root.

### Building a transaction (branch)

In `wallet/tx_builder.cpp`, `reference_block` is the wallet tree's tip
(`n_synced_blocks() - 1`). The wallet runs `ver_non_input_consensus` and
checks each SA/L proof before returning. Re-randomization scalars come from
`crypto::random32_unbiased` in C++ (`make_balanced_rerandomized_output_set`),
except the last input's `r_c`, which is set so the transaction balances. SA/L
and membership proving draw from `OsRng`. Hot/cold signing instead derives the
re-randomization scalars from a shared seed (`wallet/hot_cold.cpp`), so both
sides must derive the same bytes.

### What a malicious daemon can still do (branch)

Decoy selection is gone. These remain:

- **Wrong tree.** Bad `init_tree_sync_data` or bad blocks give a root that no
  honest node holds, and the spend fails. Nothing in `src/wallet` reads the
  header's `fcmp_pp_tree_root`, so the wallet does not notice earlier.
- **Ownership by query.** A path request by `unified_id` names an owned
  output. So would any new per-output RPC.
- **Timing.** `reference_block` records how far the wallet had synced. It is
  on chain for good.
- **Fee.** Still from daemon fee data (`trust-boundaries.md` §4).
- **Crash.** Every daemon-sized vector in tree data is untrusted.

Questions:

- Is daemon tree data checked against something the daemon cannot choose?
- Does a reorg below the wallet's tree tip restore its cache exactly?
- Is every new RPC bounded on the restricted port, like
  `MAX_RESTRICTED_PATHS_COUNT`? The wallet's `N_PATHS_PER_REQ` must not exceed
  that cap, or requests to restricted nodes fail.
- Does a change to the `reference_block` choice keep it the same for all
  wallets in the same state?
- Does the PR send the daemon a key image, path or output ID it did not send
  before?

---

## 6. Checklist for any FCMP++/Carrot PR

1. **Fork gating.** Each new rule names its `HF_VERSION_*`. v16, v17 and v18
   behave as in §1. Parsing and validation agree.
2. **One key image per output.** Legacy: biased generator from the original
   key. Carrot: unbiased. No ring references a post-fork output.
3. **Tree determinism.** Same chain, same root, on every node, thread count
   and platform, through migration, sync and reorg.
4. **Leaf validity.** Torsion clearing, identity checks and skip rules match
   in daemon, migration and wallet.
5. **Reference binding.** `n_tree_layers` matches the DB at `reference_block`.
   Proof size follows from `(inputs, n_tree_layers)` before Rust sees a byte.
6. **No reachable abort.** No Rust panic or overflow from transaction bytes.
   No C++ `assert` guards transaction data.
7. **Cost.** Weight and fee bound the worst-case verification. Caches key on
   the root as well as the txid.
8. **Canonical encodings.** C++ and Rust accept the same key images and points
   (`trust-boundaries.md` §9).
9. **Carrot binding.** Input context, commitment and Janus checks gate every
   external scan. `K_o` is unique and torsion-free. The PR names its spec
   text.
10. **Wallet trust.** Daemon data is checked before use. No new request
    reveals owned outputs or key images.
11. **Tests.** Format changes update `carrot_convergence.cpp`. Tree changes
    add a pop-and-replay test. The branch has tests to port:
    `curve_trees.cpp`, `tree_cache.cpp`, `fcmp_pp.cpp`, `carrot_*.cpp`,
    `wallet_scanning.cpp` and `wallet_tx_builder.cpp` in `tests/unit_tests`.

**Rating.** Use `trust-boundaries.md` "Severity" with modifier 5: staged code
is rated as it will run.

- Two key images for one output, a forged proof accepted, a skipped balance
  check: CRITICAL.
- Nodes disagreeing on tree content, root or a fork gate: CRITICAL.
- A Rust panic or a crash on a relayed FCMP++ transaction: CRITICAL.
- Verification cost out of line with weight: HIGH.
- A wallet crediting an output it cannot spend: CRITICAL if any sender can do
  it.
- A malicious daemon hiding funds or corrupting the wallet's tree: HIGH or
  MEDIUM, by effect.
- A leak written on chain, such as a `reference_block` fingerprint: HIGH.
  Permanence raises it.
