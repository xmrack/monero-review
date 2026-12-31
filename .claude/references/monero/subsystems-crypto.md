# Cryptography subsystems

`src/crypto`, `src/ringct`, `src/multisig`, the primitive layer of
`src/fcmp_pp`, and the proof-of-work path through `external/randomx`. What
audits and papers require of a diff here is in `audits-crypto.md`.

**The same computation is implemented several ways**: C and assembly,
interpreter and JIT, hardware and software AES, C++ and Rust. Every path must
give the same bytes, or nodes split and wallets miss funds. So ask first
whether all the paths still agree, then whether the changed one is right.

Checked against master `a9f6afe1d` (2026-12-30).

---

## Who checks what

Most functions here check less than their names suggest. Find the row before
you report a missing check, or accept a caller that relies on one.

| Function | Checks | Leaves to the caller |
|---|---|---|
| `ge_frombytes_vartime` | rejects `y >= p`, off-curve points, and `x = 0` with the sign bit set | identity, subgroup |
| `crypto::check_key` | the same decode, nothing more | identity, subgroup |
| `rct::isInMainSubgroup`, `rct::toPointCheckOrder` | decode, `l*P == identity` | **returns true for the identity** |
| `crypto::get_valid_torsion_cleared_point_vartime` | false if undecodable, or identity after clearing | does not say whether the input had torsion; compare input and output, as `rct::verPointsForTorsion` does |
| `crypto::pubkey_clear_torsion` | wraps the row above | returns `EC_I` on failure, not an error |
| `crypto::generate_key_derivation` | decode | a small-order key gives the identity derivation and returns true |
| `crypto::check_signature` | `c`, `r` reduced, `c != 0`, commitment not the identity, key decodes | identity and subgroup of the public key |
| `crypto::check_tx_proof` | points decode, `c`, `r` reduced, version is 1 or 2 | identity, subgroup, zero challenge |
| `crypto::check_ring_signature` | key image not the identity and in the subgroup; scalars reduced; ring keys decode | subgroup of ring keys |
| `crypto::secret_key_to_public_key` | rejects an unreduced scalar | zero |
| `crypto::hash_to_scalar`, `rct::hash_to_scalar` | reduces | can return zero; see the `src/ringct/` invariants for who rejects a zero challenge |
| `rct::skGen`, `crypto::random32_unbiased` | reduced and never zero | nothing, so "this random weight may be zero" is not a finding |
| `crypto::rand_idx(sz)` | nothing | `sz == 0` returns any value of the type |

**Scalar range.** `rct::scalarmultBase` reduces its scalar. `scalarmultKey`,
`scalarmultH`, `addKeys2`, `addKeys3`, `addKeys_aGbBcC` and `addKeys_aAbBcC`
do not. The `crypto-ops.c` code under them needs `a[31] <= 127`. A wire scalar
that reaches one of them without `sc_check` is a real finding. The known
exception is `verifyBorromean`, which takes `s0`, `s1` and `ee` unreduced. Only
blocks up to v8 reach it, and a check added now could reject one of them.
monero-oxide copies the behaviour on purpose (`ref10_slide_scalar_vartime`).

**Two error styles.** `crypto::` check and derive functions return false on a
bad point. `generate_tx_proof` throws, and `generate_ring_signature` aborts
the process. `rct::` point operations throw. Most verifiers in `rctSigs.cpp`
catch everything and return false. `verRctMG` and `MLSAG_Ver` do not, and rely
on `verRct` and `verRctMGSimple` to catch. `bulletproof_VERIFY` and
`bulletproof_plus_VERIFY` can throw; only `verBulletproof` and
`verBulletproofPlus` catch. A new direct caller needs its own handler.

**Where consensus checks the points of a transaction:**

| Object | What is required | Where |
|---|---|---|
| Output key | decodes; torsion and the identity are accepted | `check_outs_valid`, from `core::check_tx_semantic` |
| Key image | not the identity, `l*I == identity` | `core::check_tx_inputs_keyimages_domain`, from `core::check_tx_semantic` |
| `outPk.mask` | decodes; torsion is accepted | `expand_transaction_1`, which computes `V` from it |
| `pseudoOuts` | decodes; torsion is accepted | `verRctSemanticsSimple` and the ring verifier |
| Bulletproof points, CLSAG `D` | stored multiplied by `INV_EIGHT`; the verifier multiplies by 8 | the verifiers |

- `verRctCLSAGSimple` and `verRctMG` compare the key image with the identity
  only. The subgroup check is the one in the table, so it must run on every
  path that reaches a ring verifier.
- `check_tx_semantic` runs inside `ver_non_input_consensus`. Blocks under an
  embedded checkpoint hash skip it.
- An undecodable key image makes `check_tx_inputs_keyimages_domain` throw.
  `core::handle_incoming_tx` and `Blockchain::add_new_block` catch it.
- The wallet is stricter than consensus about decoys.
  `wallet2::tx_add_fake_output` drops a ring member whose key or commitment is
  outside the main subgroup.

When a wallet check and a daemon check cover the same object, ask whether they
accept the same set. A difference is itself the bug, whichever side is
stricter, unless a line above explains it.

**Comparison and printing of secrets.** `==` on `crypto::secret_key` and
`rct::key` is libsodium's `crypto_verify_32`. On `public_key`, `ec_point`,
`key_image`, `hash` and `view_tag` it is `memcmp`. `key_derivation` is a
shared secret, but it compares as an `ec_point`, and it has an `operator<<`.
So does `rct::key`, which often holds a mask or a secret key. `secret_key` has
no `operator<<` on purpose (`secret_key_explicit_print_ref`). A log line that
prints a derivation or an `rct::key` compiles without a warning, so read what
it holds.

---

## `src/crypto/`

**Hash-to-point exists in two maps, and one map exists twice.**

- The biased map is `8 * f(cn_fast_hash(pub))`. It is written once as the
  file-static `biased_hash_to_ec` in `crypto.cpp` and again as
  `rct::hash_to_p3` in `rctOps.cpp`. Both define key images, so they must
  agree.
- The unbiased map is `crypto_ops::unbiased_hash_to_ec`. It maps each half of
  a 64-byte `blake2b_monero` digest, multiplies each by 8 and adds them.
  `generators.cpp` uses it too.
- `f` is `ge_fromfe_frombytes_vartime` for both. It is not legacy-only code.
- `crypto_ops::derive_key_image_generator(pub, biased, out)` picks the map.
  `src/fcmp_pp/curve_trees.cpp` calls it, with the choice made by output type.

**On a typical Linux build the wallet runs assembly for two scanning
functions, and `crypto-ops.c` for the rest.** `MONERO_WALLET_CRYPTO_LIBRARY`
defaults to `auto`. On UNIX with an x86-64 processor and an ASM-ATT compiler
that selects `amd64-64-24k` from `external/supercop`. Exactly two functions
are swapped: `crypto::wallet::generate_key_derivation` and
`crypto::wallet::derive_subaddress_public_key` (`src/crypto/wallet/crypto.h`,
called from `src/device/device_default.cpp`).

- The assembly must accept the same points as `ge_frombytes_vartime`. The
  decoder `unpack_vartime` in `external/supercop/src/amd64/amd64.c.inc`
  rejects a non-canonical `y` and `x = 0` with the sign bit. A supercop pin
  that loses either check makes the wallet accept keys other builds reject.
- It clears the cofactor with three doublings after the multiplication, which
  the comment there calls "non-standard, monero specific". A resync with other
  Ed25519 code would drop them.
- The CTest `wallet-crypto-bench` compares the output bytes with the C code,
  for valid keys only.

**Torsion clearing is live wallet code, not FCMP++ groundwork.**
`pubkey_clear_torsion` runs in payment ID decryption
(`wallet2::process_new_transaction`), `get_tx_proof`, `check_tx_proof`,
`get_reserve_proof`, `check_reserve_proof` and the Trezor protocol. In
`check_tx_proof` it clears the transaction key for inbound proofs only. For
outbound proofs the key goes in as it is on chain.

**The random generator is seeded once, on first use.** `random.c` guards the
seeding with `CTHR_ONCE_CALL`, and `crypto.cpp` wraps each draw in a mutex. A
data race claim against `generate_random_bytes_not_thread_safe` needs a caller
outside that mutex.

**X25519 has no caller in `src` on master.** That covers `x25519.h` and, in
`crypto-ops.c`, `ge_p3_to_x25519` and `edwards_bytes_to_x25519_vartime`. The
rules for its use are in `subsystems-fcmp-carrot.md`.

---

## `src/ringct/`

**The type predicates do not partition as their names suggest** (`rctTypes.h`,
`rctTypes.cpp`):

| Predicate | True for |
|---|---|
| `is_rct_simple` | every type except `Null` and `Full` |
| `is_rct_borromean` | `Full`, `Simple` |
| `is_rct_bulletproof` | `Bulletproof`, `Bulletproof2`, `CLSAG`; **false for `BulletproofPlus`** |
| `is_rct_clsag` | `CLSAG`, `BulletproofPlus` |

**Most verifiers run only on old blocks.** `Blockchain::check_tx_outputs`
rejects Borromean proofs after v8, every type up to `Bulletproof2` after v13,
and every type except `BulletproofPlus` after v15. Two mainnet transactions
are exempt from the second rule. A verifier bug in an older type is not
reachable with a new transaction. A changed verdict on an old block still
splits the chain for nodes that verify it in full.

**Proof dimensions** are checked in the serializer, `expand_transaction_1`,
`ver_mixed_rct_semantics` and the verifiers before anything is sized by them.
See `refutations.md`, "Proof-dimension bugs in RingCT and Bulletproofs+".

**Invariants.**

- CLSAG, MLSAG, Bulletproof and Bulletproof+ scalars pass `sc_check` before
  use. A new proof field needs the same line.
- Identity is rejected for the CLSAG key image and `8*D`, for the MLSAG key
  images, and for each derived Bulletproof generator.
- Zero Fiat-Shamir challenges. The Bulletproof and Bulletproof+ provers retry;
  `CLSAG_Gen` and `MLSAG_Gen` do not check. Their four verifiers and
  `check_signature` reject one. `verifyBorromean`, `check_ring_signature` and
  `check_tx_proof` do not test for it.
- **What a signature covers** is defined once, in `get_pre_mlsag_hash`: the
  prefix hash, the serialized `rctSigBase` and the range-proof fields. A new
  proof type must be added there.
- That hash leaves out `p.pseudoOuts` and the ring. This is not a gap. CLSAG
  hashes the ring and the pseudo-output (`C_offset`) into every challenge, and
  MLSAG does it through its key matrix.
- `V` is not serialized and not hashed either. `expand_transaction_1` computes
  it from `outPk.mask`, which `rctSigBase` covers. The transaction hash
  therefore binds it.
- **The balance equation** `sum(outPk.mask) + fee*H == sum(pseudoOuts)` is
  checked in `verRctSemanticsSimple`, on encoded bytes. `RCTTypeFull` is
  different: its balance is the last row of the MLSAG, in `verRctMG`.
- Batch verification weights are random. They must not change the verdict for
  a valid proof.

**Traps.**

- **The consensus deserializer for RingCT is in a header**, `rctTypes.h`
  (`serialize_rctsig_base`, `serialize_rctsig_prunable`).
- **`bulletproofs.cc` and `bulletproofs_plus.cc` define static helpers with
  the same names.** `get_exponent`, `init_exponents`, `invert`, `Hi_p3` and
  `Gi_p3` differ; `multiexp` and `is_reduced` are copies. A fix in one is
  often missing in the other. The Bulletproof+ `invert` throws on zero; the
  Bulletproof one does not, and relies on the verifier's own checks.
- **`rct::cn_fast_hash` and `rct::hash_to_scalar` share names with `crypto::`
  functions**, and the `.cpp` files here say `using namespace crypto`.
- **A second CLSAG challenge implementation** is in
  `src/multisig/multisig_clsag_context.cpp`. It must reproduce the `mu_P`,
  `mu_C` and round hashes of `verRctCLSAGSimple`. Otherwise multisig wallets
  cannot spend.
- `make_dummy_bulletproof`, `make_dummy_bulletproof_plus` and
  `make_dummy_clsag` build proofs with no meaning. They are used only when the
  device is in `TRANSACTION_CREATE_FAKE` mode, for fee estimation.
- **`RangeProofType` numbers are a file format.** `RCTConfig` is stored in
  unsigned and multisig transaction sets. The enum skips from 0 to 3 to match
  files from the `release-v0.18` branch. Renumbering breaks them silently.
- `rct::zeroCommitVartime` is variable time by design. Every caller passes a
  public amount. A new caller with a hidden amount is a leak.
- `rct::key64` is an array type. A `const key64` parameter is a pointer, and
  `cn_fast_hash(const key64)` always hashes 64 keys.
- `bos_coster_heap_conv_robust` in `multiexp.cc` runs only in tests.
  Production uses `straus` and `pippenger`. They skip zero digits, not
  identity points; the identity skip in `straus_p3` is behind a macro that is
  not defined.

---

## `src/fcmp_pp/`: the primitives

What FCMP++ code is live on master, the FFI contract and the tree rules are in
`subsystems-fcmp-carrot.md`. Two facts belong with the primitives.

**The generators exist in C++ and in Rust.** `src/crypto/generators.cpp` holds
`T`, `U` and `V` as raw bytes. They must equal `CompressedPoint::T`
(`monero-oxide/ed25519/src/compressed_point.rs`), `FCMP_PLUS_PLUS_U` and
`FCMP_PLUS_PLUS_V` (`monero-oxide/ringct/fcmp++/generators/src/lib.rs`) at the
`rev` pinned in `src/fcmp_pp/fcmp_pp_rust/Cargo.toml`.

- A release build does not catch a mismatch. `init_gens` checks the first byte
  at compile time and the full derivation only in debug asserts.
- Compare all three when either side changes: a new `rev`, or an edit to
  `generators.cpp`. Commit `25a7c97bb` ("fix T,U,V generator raw values") had
  to correct the C++ values once.

**Weierstrass conversion needs a torsion-free point.**
`fcmp_pp::point_to_ed_derivatives` and `point_to_wei_x_y` expect the output of
`get_valid_torsion_cleared_point_vartime`. A release build rejects only the
identity and an undecodable point. The header calls the result for a torsioned
point undefined. So check that each new caller clears torsion, or is given a
point that was. `refutations.md` covers the one deliberate exception,
`CarrotOutputPairV1`.

---

## `src/multisig/`

The question here is usually **authentication of configuration, not
arithmetic**. Can a participant, or someone posing as one, change the signers,
their keys or the threshold, and would the others notice? They notice only if
a wallet shows a confirmation, so check which one is in use
(`subsystems-wallet.md`).

- **The checks on the number of keys in `multisig_account_kex_impl.cpp` are
  equalities.** A round needs exactly `combinations_count(round, signers - 1)`
  distinct keys, even when some signers are missing. The last round needs the
  exact number of shares for the group. Relaxing one to a minimum lets a
  signer add shares. The checks on the number of signers, and of
  recommendations per key, are minimums by design.
- `multisig_kex_msg.cpp` rejects null, identity and torsioned keys when it
  parses and when it builds a message. Later code relies on that.
- A signing nonce is used once. `wallet2::get_multisig_k` wipes it as it
  returns it.
- `multisig_clsag_context.cpp` must match `verRctCLSAGSimple`; see the RingCT
  traps.

---

## Proof of work: `rx-slow-hash.c` and `external/randomx`

`src/crypto/rx-slow-hash.c` is the whole Monero side. The rest is the
`tevador/RandomX` submodule. A pin move brings in code that decides consensus,
so diff the two commits.

**Seed height** is consensus: `rx_seedheight(height)` is 0 up to `blocks +
lag`, then `(height - lag - 1) & ~(blocks - 1)`, with 2048 blocks and a lag of
64.

- The environment variables `SEEDHASH_EPOCH_BLOCKS` and `SEEDHASH_EPOCH_LAG`
  override both values on any network. Only a power of two within the default
  is accepted. Anything else falls back to the default silently.
- `rx_set_main_seedhash` rebuilds the cache in a detached thread, which stores
  the new seed first. From then on, hashes for the new seed wait for the main
  cache and use it in light mode until any dataset is ready. Hashes for the
  old seed go through the secondary cache. That is slower, not different.

**Where the paths could disagree:**

- **Virtual machines.** `randomx_create_vm` picks one of many classes from the
  full-memory, JIT, hardware-AES, large-page and secure flags.
- **Which run on real nodes.** The Guix hosts are x86-64, aarch64 and riscv64,
  and each has its own JIT compiler. The interpreter runs on other
  architectures and where `MONERO_RANDOMX_UMASK` clears the JIT flag. Software
  AES runs on every CPU without AES instructions. See `refutations.md`, "The
  divergent path does not ship".
- **Rounding mode.** `CFROUND` must set the same mode in every backend. The
  default MXCSR value `0x9FC0` is in `intrin_portable.h` and again as raw
  bytes in `jit_compiler_x86.cpp`.
- **Configuration.** Each value in `external/randomx/src/configuration.h` is
  consensus. `common.hpp` asserts that the instruction frequencies sum to 256,
  which does not catch two edits that cancel out. The x86 JIT for MSVC reads a
  checked-in generated copy, `external/randomx/src/asm/configuration.asm`.

**Traps.**

- **`external/supercop` is not proof of work.** It is Ed25519 for the wallet.
- **`slow-hash.c` defines `cn_slow_hash` four times**, under nested `#if` on
  `NO_AES`, architecture and compiler. Read back to the nearest one. A
  CryptoNight change must cover all four.
- **Proof of work is often not computed.** A block under an embedded
  checkpoint hash skips it (`fast_check` in `handle_block_to_main_chain`). A
  hash already in `m_blocks_longhash_table` is reused.
- **The last argument in `get_block_longhash(this, bl, height, 0)` is the seed
  hash pointer**, not a thread count. The `miners` parameter is ignored.
- **`get_altblock_longhash` always calls `rx_slow_hash`.** It checks neither
  `major_version` nor the block 202612 exception. Its caller,
  `handle_alternative_block`, tests the version first.
- **Full memory is off by default.** `rx_alloc_dataset` needs
  `MONERO_RANDOMX_FULL_MEM` or a miner thread. Once the dataset exists, block
  verification in that process uses it too.
- **Miner VMs run the JIT without `RANDOMX_FLAG_SECURE` by design**, so their
  code pages are writable and executable. Verification VMs add the flag. On
  macOS arm64, OpenBSD and NetBSD, RandomX forces it for every VM.
- **A VM alias without `HardAes` in its name uses software AES.** Read the
  template parameters in `vm_compiled.hpp`.
- **Input checks in RandomX are `assert`s.** Release builds drop them,
  including the bounds of `randomx_init_dataset`. Monero's caller must pass
  good values.
- `rx_slow_hash_allocate_state` is empty. A call to it allocates nothing.
- In `rx-slow-hash.c`, a failure to allocate a cache, a light VM or thread
  data calls `local_abort`, which ends the process. A failure to allocate the
  dataset or a full-memory VM is only logged, and hashing goes on in light
  mode. Neither returns an error to the caller.

For the fuzz targets, see `build-and-tests.md`, "The fuzz target list is a
map".
