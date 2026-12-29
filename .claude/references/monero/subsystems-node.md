# Node subsystems

Directory-by-directory for everything `monerod` is made of. For each: what it
owns, the files that carry it, the invariants a change must preserve, and the
traps — the things that make a competent reader draw the wrong conclusion.

Wallet subsystems are in `subsystems-wallet.md`; crypto in
`subsystems-crypto.md`; the end-to-end paths through all of these are in
`flows.md`.

Verified against master `ef78ff3d` (2026-11-13). Symbols confirmed by grep; cited by file
and enclosing function or symbol, not line number.

---

## `contrib/epee/include/storages/` — portable_storage, the wire DOM

Every P2P payload and every RPC request and response passes through here. It
is a `boost::variant` DOM with hand-written binary and JSON back ends, driven
by the `KV_SERIALIZE` macro family.

**Files.** `portable_storage_base.h` is the object model (`section` is just a
struct around `std::map<std::string, storage_entry> m_entries`); `portable_storage_from_bin.h` is the
binary parser — header-only, and the primary untrusted-input
surface; `portable_storage_from_json.h` is a hand-rolled JSON parser (**not**
rapidjson); `portable_storage_val_converters.h` range-checks every scalar
conversion; `portable_storage_template_helper.h` is the public façade
(`load_t_from_binary`, `load_t_from_json`, …).

**Where bounds live.** All of them are in `throwable_buffer_reader`, and all
throw rather than return:

- `read(void*, count)` — refuses to read past the remaining input.
- `read_ae<T>()` — `size <= m_count / ps_min_bytes<T>::strict` *before*
  `reserve()`. The bound is proportional to bytes that actually arrived.
- `RECURSION_LIMITATION()` — an RAII counter at the top of every method, limit
  100 (`EPEE_PORTABLE_STORAGE_RECURSION_LIMIT_INTERNAL`).
- `max_objects` / `max_fields` / `max_strings` — **only when a `limits_t` is
  passed.** See "Three limit regimes" in `flows.md`; the defaults are
  `SIZE_MAX`.

**Traps.**

- **The (de)serializers do not exist in the source.** `store`, `_load`, `load`
  and `serialize_map<is_store, t_storage>` are emitted by
  `BEGIN_KV_SERIALIZE_MAP()`. Grep for the field name, not the function.
- **`KV_SERIALIZE_N` discards its result.** The macro body is a bare
  expression statement — no `if`, no `return`. A missing field, or a non-object
  where an object is expected, leaves the member unchanged and parsing
  continues. A scalar that does not convert to the member's type throws
  (`ASSERT_AND_THROW_WRONG_CONVERSION`, `portable_storage_val_converters.h`).
- **`load` and `_load` are different.** `load` wraps `serialize_map` in
  try/catch and logs "Exception on unserializing"; `_load` does not catch, and
  nested objects go through `_load`.
- **`store()` is declared `const` and is not** — it `const_cast`s `*this` and
  runs the same non-const `serialize_map` body.
- **`load_from_binary` does not check that the input was consumed.** The body
  (`contrib/epee/src/portable_storage.cpp`) ends
  `buf_reader.read(m_root); return true;//TODO:`. Trailing bytes after a
  valid message are ignored.
- **Duplicate keys are rejected on the binary path and accepted on the JSON
  path** (a repeated scalar key: last one wins; a repeated object key is
  merged into the existing section via `open_section`). The binary check is a `lower_bound` comparison in
  `read(section&)`.
- `ps_min_bytes<T>::strict` is 1 for `section`, so for it the proportional
  bound permits a count equal to the whole remaining input.
- **Nested arrays are rejected on the binary path.**
  `load_storage_array_entry` has no `SERIALIZE_TYPE_ARRAY` case and throws
  "unknown entry_type code"; `read_ae` `static_assert`s it is never
  instantiated for `array_entry`.
- On a 32-bit build, `read_varint`'s `v` is a `size_t`, so the 64-bit marker
  branch truncates before the shift.
- epee's JSON parser is hand-written. Do **not** assume rapidjson semantics
  (number handling, duplicate keys, UTF-8 validation). It has its own depth
  bound, `EPEE_JSON_RECURSION_LIMIT_INTERNAL` (100) in `run_handler`, and no
  object/field/string limits at all.

---

## `contrib/epee/include/net/` — Levin, the TCP server, HTTP, TLS

The transport under both P2P and RPC.

**The Levin frame** (`levin_base.h`): `struct bucket_head2` carries
`m_signature` (`LEVIN_SIGNATURE` = `0x0101010101012101LL`), `m_cb` — a
`uint64_t` body length straight off the wire — plus command, flags and
protocol version. `LEVIN_DEFAULT_MAX_PACKET_SIZE` is 100 MB after the
handshake; 256 KiB before it. `m_max_packet_size` is a public
`std::atomic<uint64_t>` that flips at handshake.

**The server** (`abstract_tcp_server2.inl` — an implementation, not a
fragment): `boosted_tcp_server` with a boost::asio io_context, per
connection **two strands** — `m_strand` serializing socket reads and writes,
`connection_basic::strand_` serializing protocol-handler work. `handle_read`
posts to the second strand specifically so queued writes cannot deadlock
against it; the comment says so.

**The HTTP server** (`http_protocol_handler.inl`) is a hand-written state
machine. It is where total request size is bounded — `m_bytes_read` against
`m_max_content_length` in `handle_buff_in`, set to `MAX_RPC_CONTENT_LENGTH`
(1048576) for the daemon (`core_rpc_server::init`) and 100× that for
wallet-rpc — plus `HTTP_MAX_URI_LEN` (9000) and `HTTP_MAX_HEADER_LEN`
(100000). Request bodies are framed only by `Content-Length`:
`parse_cached_header` rejects any `Transfer-Encoding` header and repeated
`Content-Length` headers that disagree, and `get_len_from_content_lenght`
rejects a comma-listed value whose entries disagree.

**Traps.** The connection filter (`is_remote_host_allowed`) and connection
limit (`is_host_limit`) are virtuals called from
`connection<T>::start_internal` (`abstract_tcp_server2.inl`) before
`handle_recv` sees any bytes; the limit applies only to inbound
(`is_income`). The I2P SAM inbound handler (a lambda in
`node_server::handle_command_line`) receives bytes before `start_internal`
and runs both checks itself; `start_internal` then checks again. The daemon
implements both in `node_server`. The RPC server's limit
is `http_server_impl_base::is_host_limit`; it has no filter of its own —
`core_rpc_server::init` installs the `node_server`
(`set_connection_filter(&m_p2p)`). Any HTTP 500 sets `m_want_close`
(`handle_request_and_send_response`), so a URI-mapped handler that throws or
returns false also closes the connection. JSON-RPC methods are different:
`MAP_JON_RPC_WE_IF` catches the exception and answers a JSON-RPC error with
status 200.

---

## `src/serialization/` — the consensus archive

The other serialization system, and the one whose output **is** the
transaction and block identity.

**The DSL.** A type writes `BEGIN_SERIALIZE_OBJECT() FIELD(x) VARINT_FIELD(y)
END_SERIALIZE()` and the macros generate a *pair* of function templates
parameterised on `Archive<W>` where `W` is `is_saving`. One body serves as
both reader and writer, which is how round-trip fidelity is maintained by
construction. Dispatch is through overloaded free `do_serialize` functions at
**global** scope, selected by SFINAE.

**Archives.** `binary_archive<false>` (read, over an `epee::span`),
`binary_archive<true>` (write, over a `std::ostream`), `json_archive<true>`,
`debug_archive`.

**Invariants that matter.**

- `serialization::serialize` on a reading archive succeeds only if
  `ar.eof()`. Callers that must tolerate trailing bytes say
  `serialize_noeof` explicitly — `parse_and_validate_tx_prefix_from_blob` is
  one. `parse_and_validate_tx_base_from_blob`
  (`src/cryptonote_basic/cryptonote_format_utils.cpp`) sidesteps both: it
  calls `tx.serialize_base(ba)` directly, then
  `check_stream_state(ba, !require_eof)`, and `require_eof` defaults to
  `false` (`cryptonote_format_utils.h`), so it **tolerates trailing bytes by
  default**. Every caller takes the default except the pruned-blob branch of
  `make_pool_supplement_from_block_entry`
  (`src/cryptonote_protocol/block_entry_utils.h`), which passes
  `require_eof=true`.
- Varints must be **canonical**: `tools::read_varint` returns
  `EVARINT_REPRESENT` (-2) for a `0x00` continuation byte at a non-zero shift,
  `EVARINT_OVERFLOW` (-1) above the target width, and `EVARINT_EOF` (-3) when
  the input ends after a byte with the continuation bit set; only empty input
  returns 0 (`src/common/varint.h`).
- Every read-side allocation bound is keyed on
  `binary_archive<false>::remaining_bytes()`, and there are only a handful:
  `container.h` (element count ≤ bytes left, then
  `reserve(min(N, bytes/sizeof(T) * ratio))`), `string.h`, `crypto.h`,
  `serialization.h` (`prepare_custom_vector_serialization`) and
  `transaction_prefix::deserialize_vin` in `cryptonote_basic.h`.
- `PREPARE_CUSTOM_VECTOR_SERIALIZATION(size, vec, min_wire)` resizes only if
  `remaining_bytes() / size >= min_wire`, so the bound is only as good as the
  caller's `min_wire` (`vin.size()` for `signatures` passes 0). Its call sites
  (`grep -rn 'PREPARE_CUSTOM_VECTOR_SERIALIZATION(' src/cryptonote_basic
  src/ringct`) each supply a count derived from already-parsed data, not from
  the wire.

**Traps.**

- **Two directories are called `serialization` and both are on the include
  path.** `"serialization/serialization.h"` is `src/`;
  `"serialization/keyvalue_serialization.h"` is epee.
- `json_archive` is **write-only**: `json_archive<false>` is declared and never
  defined.
- `src/serialization/json_object.{h,cpp}` shares *nothing* with
  the archive DSL — it is a hand-written rapidjson mapping for the ZMQ/JSON
  RPC types.
- `VARIANT_TAG` values legitimately collide across different variants: both
  `txin_to_script` and `txout_to_script` are `0x0`. Tags are scoped to their
  own variant's type list. `txout_target_v` tag `0x1` is now
  `txout_to_carrot_v1` (32-byte `key`, the size `txout_to_scripthash` had);
  `check_output_types` rejects it. `variant.h` serializes `std::variant` as
  well as `boost::variant`.
- `std::list` and `std::forward_list` are **not** serializable, despite
  `serialization.h` including `<list>` — `is_container` (`containers.h`)
  lists only deque, map,
  multimap, set, unordered_map, unordered_multimap, unordered_set, vector.
- `ar.begin_array()` and `ar.begin_array(cnt)` are different functions: the
  no-arg form emits no count.

---

## `src/cryptonote_basic/` — the consensus types

The bottom of the consensus stack, and three risk levels in one directory.

**Consensus surface:** the `BEGIN_SERIALIZE` bodies in `cryptonote_basic.h`
(which *are* the wire format), the `VARIANT_TAG` byte assignments, tx and
block hashing, `get_block_longhash`, `get_block_reward`, `check_hash` and
`next_difficulty` in `difficulty.cpp`, the `HardFork` state machine.

**Wallet/scanner surface:** `account_keys` encryption,
`generate_key_image_helper`, `is_out_to_acc_precomp`, view-tag matching,
address encode/decode.

**Node-local, not consensus:** `miner.cpp` (about a quarter of the
directory's `.cpp` lines — `wc -l src/cryptonote_basic/*.cpp`; mining is not
verification), `print_money`,
`connection_context.cpp` (the per-command P2P byte caps).

**Key functions.** `parse_and_validate_tx_from_blob` is the main untrusted
entry, and the chain is `passes_max_size_check` → `serialization::serialize`
→ `expand_transaction_1` → `invalidate_hashes` + `set_blob_size` →
`get_transaction_hash` (the `tx_hash` overload in
`src/cryptonote_basic/cryptonote_format_utils.cpp`). Two things follow.
`expand_transaction_1` is where fields that are not on the wire are
reconstructed, so a field it fails to rebuild is absent rather than wrong,
and the `//TODO: validate tx` just before `get_transaction_hash` is literal —
**this function does not validate anything beyond parsing**. The parse path
does carry chain-wide ceilings derived from `CRYPTONOTE_MAX_TX_SIZE`:
`transaction_prefix::deserialize_vin` caps the input count (`MAX_VIN_COUNT`)
and total key offsets (`MAX_TOTAL_KEY_OFFSETS`), `txin_to_key` uses
`CONTAINER_FIELD_CAPPED(key_offsets, …)`, and `vout` is capped by a local
`MAX_VOUT_COUNT` that is `MAX_NON_COINBASE_VOUT_COUNT` (from
`CRYPTONOTE_MAX_TX_SIZE`) or, for coinbase or input-less transactions,
`MAX_COINBASE_VOUT_COUNT` (from the 100 MB Levin packet size). Fork-specific
limits (ring size etc.) live in consensus checks, not here. Every
`parse_and_validate_tx_*` and `parse_and_validate_block_from_blob` body is
wrapped in `TRY_ENTRY`/`CATCH_ENTRY`, so a throw during parsing returns
`false` rather than propagating.
`calculate_transaction_hash` is v1 = hash of the whole blob, v2 =
`cn_fast_hash` over three sub-hashes (prefix, base-rct slice, prunable hash).
`get_block_hashing_blob` is the **PoW preimage** and is distinct from what
`calculate_block_hash` hashes.

**Traps.**

- **`max_size_check` defaults to `false`** on every
  `parse_and_validate_tx_*` function. Only a handful of call sites pass
  `true`.
- **`parse_and_validate_block_from_blob` has no size parameter at all.** The
  only block-level structural bound is `CRYPTONOTE_MAX_TX_PER_BLOCK` inside the
  serializer, checked *after* the vector is deserialized. Blob size is checked
  by the caller: `core::handle_incoming_block` runs
  `check_incoming_block_size` (cumulative weight limit plus
  `BLOCK_SIZE_SANITY_LEEWAY`) before parsing.
- **`get_transaction_unprunable_summary` is a second, hand-rolled byte
  parser** built from local `READ_VARINT`/`READ_BYTE`/`SKIP` macros that are
  `#undef`'d at the end of the function. It must accept exactly the same
  layout as the DSL serializer; a change to one needs a change to both.
- **`outPk[n].dest` and the bulletproof `V[i]` are not on the wire.**
  `expand_transaction_1` synthesises them after parsing — `dest` from the
  output public key, `V[i]` from `outPk[i].mask` times `INV_EIGHT` — so their
  bytes are not hashed directly; they are bound only through the hashed
  fields they are derived from.
- **Two separate hardcoded exceptions for block 202612**, in two functions,
  with different constants: one substitutes the block id in
  `calculate_block_hash`, the other short-circuits `get_block_longhash`.
- `blobdata_ref` is a `boost::string_ref` — a **non-owning view**. Several
  functions take it by value and accept a temporary `std::string` implicitly.
- `parse_hash256` is in the **global** namespace, declared at the bottom of
  `cryptonote_basic_impl.h` outside `namespace cryptonote`.
- **`HardFork` acceptance is an exact version match, not a floor:**
  `block_version == heights[current_fork_index].version`.
- `check_hash_128`'s fast-check branch is dead code — `#define
  FORCE_FULL_128_BITS` sits immediately above the `#ifndef`.
- `verification_context`'s fields are misspelled **`m_verifivation_failed`**
  and `m_verifivation_impossible`, consistently across the whole tree.
  `m_verification_failed` matches nothing.
- **No FCMP++ or Carrot consensus code on master.** The RingCT type enum
  (`rctTypes.h`) ends at `RCTTypeBulletproofPlus`; `src/fcmp_pp` is linked by
  `ringct` and the unit tests, and the node directories mention FCMP++ only in
  TODO comments (`grep -rni fcmp src/cryptonote_* src/blockchain_db src/rpc`).
  A finding that assumes an FCMP++ transaction reaches node validation on
  master is describing a different branch.

---

## `src/cryptonote_core/` — the core facade and the pool

`cryptonote::core` is what the protocol handler, the RPC servers and the miner
all talk to. It owns a `BlockchainAndPool` and the outermost lock, and
forwards nearly everything.

**`BlockchainAndPool`** (`blockchain_and_pool.h`) exists because `Blockchain`
and `tx_memory_pool` take references to each other. Both constructors are
private with `friend struct BlockchainAndPool`; neither can be constructed
alone.

**The lock order is documented**, in `Blockchain::prepare_handle_incoming_blocks`
(`blockchain.cpp`, search `Order of locking`):

```
m_incoming_tx_lock (optional)  ->  m_tx_pool lock  ->  blockchain lock
```

with the note that "Something which takes the blockchain lock may never take
the txpool lock if it has not provably taken the txpool lock earlier".

**The pool is not an in-RAM map.** Transactions live in LMDB txpool tables;
`m_spent_key_images`, `m_txs_by_fee_and_receive_time` and `m_txpool_weight`
are RAM indexes over that table, rebuilt by `tx_memory_pool::init`.

**Traps.**

- **`handle_incoming_txs` (plural) does not exist.** The batching API was
  folded into `core::handle_incoming_tx`. Anything referring to the plural is
  describing an older tree.
- **`core::handle_incoming_block` takes no lock and opens no DB batch** (both
  overloads; the one without a `pool_supplement` just forwards to the other)
  — it assumes the caller bracketed it. `handle_single_incoming_block` is the
  self-contained one used for fluffy blocks.
- **`prepare_handle_incoming_blocks` locks and `cleanup_handle_incoming_blocks`
  unlocks, in different functions.** Every path between them must reach the
  cleanup.
- **`add_new_tx` returns `true` for a transaction already in the pool or on
  chain.** `tvc.m_added_to_pool` is the field that means "newly accepted", and
  it is also `false` when an existing entry merely has its relay method
  upgraded.
- **`tvc.m_relay` is only set when `meta.fee > 0`** (and the method is not
  `forward`; `tx_memory_pool::add_tx`), so a zero-fee transaction
  leaves it `relay_method::none` and is silently not relayed.
- **`relay_category::legacy` includes `relay_method::none`.**
- **Two unrelated `check_tx_inputs`:** `tx_memory_pool::check_tx_inputs` is a
  memoising wrapper; `Blockchain::check_tx_inputs` does the work.
- **`core::check_tx_semantic` is never called from `cryptonote_core.cpp`.** Its
  only caller is in `tx_verification_utils.cpp`.
- `tx_sanity_check` is **not** a consensus rule — it is opt-in per RPC request
  and is also linked into `wallet2`.
- `construct_tx` (`cryptonote_tx_utils.cpp`) hard-codes `rct=false`; it builds
  only pre-RingCT v1 transactions. Real wallets call
  `construct_tx_and_get_tx_key`.
- `m_input_cache` is `mutable`, consulted from a `const` method, cleared only
  when the tip moves, and **has no size cap**.

---

## `src/cryptonote_core/blockchain.cpp` — validation and reorganisation

The only place that decides whether a block extends the main
chain, becomes an alternative, or triggers a reorg.

**Entry points.** `add_new_block` (takes txpool then blockchain lock),
`handle_block_to_main_chain`, `handle_alternative_block`,
`switch_to_alternative_blockchain`, `check_tx_inputs`,
`get_output_distribution` / `get_outs` (the decoy-availability surface the RPC
consumes).

**Invariants.**

- `hf_version` means different things on the two paths:
  `handle_block_to_main_chain` uses `get_current_hard_fork_version()` (state at
  the tip); `handle_alternative_block` uses `get_ideal_version(block_height)`.
  Mixing them up changes verdicts.
- `update_next_cumulative_weight_limit()` must run after every height change
  and every fork transition — `m_current_block_cumul_weight_median` is what
  `validate_miner_transaction` bounds the reward against.
- The difficulty window cache is only valid for a single-block advance.
- An alt block's cumulative difficulty is 128-bit but `alt_block_data_t` stores
  it as two `uint64_t`s; the split and the reassembly must stay inverse.
- `build_alt_chain` must leave `alt_chain` ordered front = oldest.
- `pop_block_from_blockchain` must never pop genesis and must call
  `m_hardfork->on_block_popped(1)`.

**Traps.**

- **There is no in-memory alternative chain map.** `m_alternative_chains` does
  not exist; alt blocks are in the LMDB `alt_blocks` table.
- **There is no maximum reorg depth.** Checkpoints
  (`checkpoints::is_alternative_block_allowed`) are the only bound.
- **The cumulative-difficulty comparison is strict `<`** — equal difficulty
  does not reorg, first seen keeps the chain.
- **`handle_alternative_block` returns `true` for an orphan** (setting
  `bvc.m_marked_as_orphaned`). Read `bvc`, not the return value.
- **`handle_alternative_block` does not run `check_tx_inputs`.** Only
  `ver_non_input_consensus` over the pool supplement, whose transactions are
  then inserted into the mempool with `relay_method::block`. Input validity
  is checked when the alt chain is reapplied through the main-chain path.
- **`fast_check`** (under `PER_BLOCK_CHECKPOINT`, on by default) is set when
  the block's id matches the compiled-in `m_blocks_hash_check` entry for its
  height; it then skips the PoW hash, `ver_non_input_consensus` and per-tx
  `check_tx_inputs`. Any new consensus check placed in the non-fast branch
  is skipped during sync below that height.
- **`goto leave`** — several jump sites in `handle_block_to_main_chain`
  (`grep -c 'goto leave' src/cryptonote_core/blockchain.cpp`), one label
  sitting inside the first `if` (the `prev_id` check) immediately before
  `return false`. Every jump is backwards to that label, so any cleanup
  must be done before the `goto`; locals are destroyed, nothing else runs.
- `check_for_double_spend` exists but its only call site is commented out; the
  DB's duplicate-key-image error catches it instead.
- `add_block_as_invalid` inserts into `m_invalid_blocks`, which is **unbounded**
  and only cleared by the `flush_cache` RPC.
- `get_long_term_block_weight_median` is `const` but mutates two `mutable`
  cache members.
- `DIFFICULTY_BLOCKS_COUNT` is an unparenthesised macro
  (`DIFFICULTY_WINDOW + DIFFICULTY_LAG`).

---

## `src/blockchain_db/` — BlockchainDB, LMDB, pruning

`new_db()` unconditionally returns a `BlockchainLMDB`. There is no runtime
backend choice, so LMDB's behaviour is effectively consensus-relevant: an
output index returned wrong is a chain split.

**Schema.** `#define VERSION` in `db_lmdb.cpp` takes a higher value under
`ENABLE_FCMP_INTEGRATION` (CMake option, default `OFF`), which also adds
`migrate_5_7` and the tree tables `locked_outputs`, `timelocked_outputs`,
`leaves`, `layers`, `tree_edges` and `tree_meta`. The `migrate_0_1` …
`migrate_4_5` ladder runs from `open()` via `migrate()`. `open()` opens the
sub-databases (the `lmdb_db_open(txn, LMDB_` calls in `open()`; `migrate_0_1`
repeats some; some in `open()` are conditional) under `mdb_env_set_maxdbs(m_env, 32)`. Most DUPFIXED tables use a dummy 8-byte all-zero key
(`zerokval`), so the logical key is the first field of the *data*. Not all:
the schema comment above `LMDB_BLOCKS` names `output_amounts`,
`locked_outputs`, `layers` and `timelocked_outputs` as keyed DUPSORT tables,
and `txs_prunable_hash` / `txs_prunable_tip` key on the tx id
(`BlockchainLMDB::add_transaction_data`).

**Transactions.** `m_writer` records the thread that opened a write batch, and
`batch_commit` / `batch_stop` / `batch_abort` all re-check it. `do_resize`
throws if a write txn is open (and returns silently, without resizing, when
free disk space is under 1 GiB), and its barrier is
`prevent_new_txns()` → `wait_no_active_txns()` → `mdb_env_set_mapsize` →
`allow_new_txns()`, implemented as **lock-free spins** on a `std::atomic_flag`
and an atomic counter.

**Pruning** (`src/common/pruning.{h,cpp}`): stripe arithmetic over a seed.
`prune_worker` only ever deletes from `m_txs_prunable` and
`m_txs_prunable_tip`; it never prunes v1 transactions or tip blocks
(`CRYPTONOTE_PRUNING_TIP_BLOCKS` = 5500). **The tip guarantee is
`prune_worker`'s only**, see the next paragraph. Pruned block sync
(`--sync-pruned-blocks`) starts at `HF_VERSION_DYNAMIC_FEE` (the RingCT fork),
and `get_pruned_transaction_weight` (`cryptonote_format_utils.cpp`)
reconstructs weight for every type from `RCTTypeFull` to
`RCTTypeBulletproofPlus`, Borromean included. It also needs the range to lie
inside the compiled block-hash area
(`Blockchain::is_within_compiled_block_hash_area`), a local pruning seed, and
a prevalidated weight in `m_blocks_hash_check` for each block
(`Blockchain::has_block_weights`); see `should_ask_for_pruned_data` in
`cryptonote_protocol_handler.inl`. With `--fast-block-sync=0`,
`Blockchain::load_compiled_in_block_hashes` returns early on `!m_fast_sync`,
`m_blocks_hash_of_hashes` stays empty, and the node never requests or accepts
a pruned block.

**Pruned sync can leave the node's own tip pruned.** A block received pruned
is stored with a zero-length `txs_prunable` record
(`BlockchainLMDB::add_transaction_data` writes `blob.size() - unprunable_size`
bytes even when that is 0), including blocks in the last 5500 of the node's
current height: `should_ask_for_pruned_data` never reads the local chain
height. While syncing, `get_payload_sync_data` (same file) advertises that
height and the pruning seed, so peers treat those blocks as unpruned.
`BlockchainLMDB::get_tx_blob` returns false only on `MDB_NOTFOUND`, so a
full-data request for them gets the pruned blob back with no error.

**Traps.**

- **`src/lmdb/` is not this.** It is a separate `expect<T>`-based C++ LMDB
  wrapper (`lmdb_lib`) linked only by `tests/unit_tests`, not by the block
  store.
- **The cursor names do not exist as identifiers.** `m_cur_blocks` is a macro
  for `m_cursors->m_txc_blocks`; `CURSOR(x)` / `RCURSOR(x)` paste the name.
- `TXN_POSTFIX_RDONLY()` is an **empty macro** — a missing call changes
  nothing.
- **A new table breaks read-only opens.** `open()` passes `MDB_CREATE` even
  under `DBF_RDONLY`, and opening a missing table in a read-only txn fails.
  Existing tables handle it with a `!(mdb_flags & MDB_RDONLY)` gate
  (`hf_starting_heights`) or a `DB_OPEN_FAILURE` catch that asks for a
  conversion (`locked_outputs`).
- **Values from `mdb_cursor_get` are invalid after any write in the same
  txn** (`lmdb.h`: "valid only until a subsequent update operation"). Copy
  them out before a put or delete.
- **`block_rtxn_start()` silently returns the *write* transaction** when
  called on the writer thread with a write txn (e.g. a batch) open, so reads on that thread see
  uncommitted data.
- `batch_start()` **returns false** rather than throwing when a batch is
  already active; callers spin on that with the locks released.
- **`LockedTXN`'s destructor calls `abort()`**, not commit
  (`src/blockchain_db/locked_txn.h`). An early `return`
  between the writes and `lock.commit()` silently discards them, and both
  `commit()` and `abort()` swallow exceptions into `MWARNING`.
  But note it only owns a batch it started: the constructor stores
  `m_batch = m_db.batch_start()`, which **returns false when a batch is
  already active**, and both `commit()` and `abort()` are gated on `m_batch`.
  Nested inside an existing batch, a `LockedTXN` is a no-op — so "the DB batch
  is rolled back" only holds when that `LockedTXN` opened it.
- **`txpool_tx_meta_t` is written raw** and pinned by two asserts after
  the struct in `src/blockchain_db/blockchain_db.h`:
  `static_assert(sizeof(txpool_tx_meta_t) == 192)` and
  `static_assert(offsetof(txpool_tx_meta_t, valid_input_verification_id) == 160)`.
  Those two are the invariant, **not the field count**. The struct carries
  reserve in two places, and they behave differently. One is a
  bitfield byte — `double_spend_seen:1, pruned:1, is_local:1,
  dandelionpp_stem:1, is_forwarding:1, prunable_hash_valid:1, bf_padding:2` —
  with only **two spare bits left**, so a third flag has to come out of
  `padding` instead. The other is `uint8_t padding[12]; // til 160 bytes`,
  between `crypto::hash prunable_hash` and
  `crypto::hash valid_input_verification_id`. A field carved out of
  either reserve needs **no** migration: records written by older daemons read
  back as all-zero there, which every consumer must treat as "absent". Adding
  a field is a DB migration only when it changes the size or moves an existing
  offset — and moving `valid_input_verification_id` trips the `offsetof`
  assert at compile time, which is the point of it. The writers that zero the
  reserve are the two branches of `tx_memory_pool::add_tx`
  (`src/cryptonote_core/tx_pool.cpp`)
  (`meta.bf_padding = 0; memset(meta.padding, 0, sizeof(meta.padding));`); a
  new write path that forgets that pair persists stack garbage into the DB.
  That pair does not touch `prunable_hash_valid` / `prunable_hash`; both
  branches set them via `cache_prunable_hash` (the second only when the
  `meta` read back from the DB lacks them), so a new write path must set
  them too.
- The table schema is **duplicated** in
  `src/blockchain_utilities/blockchain_prune.cpp`; `open()`'s comment says to
  change both.
- `BlockchainDB::fixup()` will pop blocks back to height 202612 on a mainnet
  chain missing a specific key image.
- `external/db_drivers/liblmdb` is vendored third-party code with its own
  licence and style; do not hold `mdb.c` to Monero conventions.
- Two different `tools::get_pruning_stripe` overloads mean different things.

---

## `src/cryptonote_protocol/` — the NOTIFY layer

Everything between "a Levin notify arrived" and "core is asked to add a block
or a transaction", plus the reverse.

**Commands** (`cryptonote_protocol_defs.h`), base `BC_COMMANDS_POOL_BASE` =
2000: `NEW_BLOCK` 2001, `NEW_TRANSACTIONS` 2002, `REQUEST_GET_OBJECTS` 2003,
`RESPONSE_GET_OBJECTS` 2004, `REQUEST_CHAIN` 2006, `RESPONSE_CHAIN_ENTRY`
2007, `NEW_FLUFFY_BLOCK` 2008, `REQUEST_FLUFFY_MISSING_TX` 2009,
`GET_TXPOOL_COMPLEMENT` 2010. **2005 is unallocated** — counting structs gives
the wrong id.

**The handler** is `cryptonote_protocol_handler.inl`, the real
implementation. `cryptonote_protocol_handler-base.cpp` contains just a
vestigial network-throttle base class (the directory's other `.cpp` files are
`block_queue.cpp` and `levin_notify.cpp`). `block_entry_utils.h` holds
`make_pool_supplement_from_block_entry`, which turns the transaction blobs
in a `block_complete_entry` into a `pool_supplement` (count checked against
the block's tx hashes, pruned blobs only when allowed, `max_size_check`
on); the fluffy handler calls it with `allow_pruned=false`, and
`make_full_pool_supplement_from_block_entry` (sync path in
`try_add_next_blocks`, and `blockchain_import`) parses the block, rejects
duplicate tx hashes and passes `allow_pruned = blk_entry.pruned`.
`handle_request_get_objects` rejects more than
`CURRENCY_PROTOCOL_MAX_OBJECT_REQUEST_COUNT` (now in `cryptonote_config.h`)
blocks.

**Invariants.** Every `NOTIFY_` id needs an entry in **three** places: the
struct's `ID`, `cryptonote_connection_context::get_max_bytes`, and the
`BEGIN_INVOKE_MAP2` table. A missing map entry logs "Unknown command" and
returns `LEVIN_OK` for notifies — a silent no-op. `m_sync_lock` is **always**
taken with `try_to_lock`, at every site (`grep -n m_sync_lock
cryptonote_protocol_handler.inl`). Nothing under
`m_check_span_queue_mutex` may call a core path that takes the txpool lock;
the comment says so.

**Traps.**

- **The nine handlers have no callers grep will find** — they are reached
  through `HANDLE_NOTIFY_T2` (the one exception is
  `handle_notify_new_fluffy_block`, called from `handle_notify_new_block`).
- **`NOTIFY_NEW_BLOCK` has no independent implementation**: it converts to a
  fluffy request and tail-calls the fluffy handler. The two commands carry
  different size caps.
- `MLOG_P2P_MESSAGE` already prepends `context`; one call site passes it
  again and prints it twice. `MLOGIF_P2P_MESSAGE`'s first argument is *code*,
  skipped when the log level is off.
- `context.get_expected_hash(h)` returns `boost::optional` compared directly
  against a `crypto::hash`; `boost::none` compares unequal, so an out-of-range
  height silently fails closed.
- **`m_expected_heights` is a vector of hashes, not heights.**
- `handle_notify_new_transactions` passes `relay_method::forward` as the
  incoming relay method for non-public zones (`stem` for public; `fluff` if
  the sender set `dandelionpp_fluff`), but
  `tx_memory_pool::add_tx` never copies `forward` into `tvc.m_relay`, so the
  later switch on `tvc.m_relay` treats `forward` as "not supposed to happen
  here" and relays nothing for it.
- In the noise (I2P/Tor) mode, `relay_method::stem` is silently downgraded to
  `local` with an `MWARNING`.
- **Dandelion++ state is strand-confined, not mutex-protected.** Every mutator
  asserts `running_in_this_thread()`.
- `block_queue` stores spans in a `std::set` ordered by start height;
  `has_next_span` looks only at `begin()`. `get_next_span` does search: it
  iterates the set and returns the first span with blocks when `filled` is
  true, its default (loop with `if (!filled || !i->blocks.empty())` in
  `block_queue::get_next_span`, `src/cryptonote_protocol/block_queue.cpp`).
  `span::operator<` (`block_queue.h`) compares `start_block_height` alone, so
  `insert` refuses a second span with the same start height.
- One `node_server` shares **one** protocol handler across all zones, but each
  zone has its own `levin::notify`.

---

## `src/p2p/` and `src/net/` — the node and the address layer

`node_server` implements four interfaces at once: `levin_commands_handler`,
`i_p2p_endpoint`, `i_connection_filter` and `i_connection_limit`. It is a
template on the payload handler; `net_node.inl` is emitted from
`src/rpc/instantiations.cpp`.

**Zones.** Public / Tor / I2P, each with its own `boosted_tcp_server`,
peerlist, peer id and connect function. Only the public zone's peer id is
random (`node_server::init_config`); Tor and I2P keep the constant 1 from the
`m_peer_id(1)` initialiser in `net_node.h`. **All non-public zones borrow the
public zone's `io_context`.** On non-public zones only `COMMAND_HANDSHAKE`,
`COMMAND_TIMED_SYNC` and `NOTIFY_NEW_TRANSACTIONS` are allowed
(`is_filtered_command`).

**I2P over SAM.** `--i2p-sam` (`src/net/i2p_sam.{h,cpp}`, `docs/I2P_SAM.md`)
replaces `--tx-proxy`/`--anonymous-inbound` for the I2P zone: outbound uses
`sam_connect`; inbound sockets are opened by monerod to the router's SAM
bridge (`STREAM ACCEPT`) and handed to `boosted_tcp_server::add_connection`
with `is_income = true`, the bytes read past the SAM reply passed as
`initial_data`, and the remote I2P destination taken from that reply. The
inbound key is persisted as `i2p_private_key` in the data directory.

**Peer lists.** White (verified), gray (heard about), anchor (eclipse
resistance). An address enters the white list only after a successful outbound
handshake or a successful **back-ping** proving the advertised port accepts
connections and returns the same peer id. `last_seen` from a remote peer is
never trusted — `sanitize_peerlist` zeroes it.

**Lock order inside the node:** `m_host_fails_score_lock` →
`m_blocked_hosts_lock` → `m_peerlist_lock`. No comment states it; it is the
order the code takes them (`add_host_fail` → `block_host`;
`handle_remote_peerlist` → `merge_peerlist`).

**Traps.**

- `node_server::handle_invoke_map`, `invoke` and `notify` **do not exist in
  any source file** — `BEGIN_INVOKE_MAP2` / `CHAIN_LEVIN_INVOKE_MAP2` generate
  them.
- `block_host` is declared with **different default arguments** in the
  interface (`seconds = 0`) and the implementation (`P2P_IP_BLOCKTIME`).
- **Most of `peerlist_manager` lives in the header**, not the `.cpp`.
- `get_peerlist` exists three times with three different meanings, one of
  which *appends*.
- `m_network_zones.at(zone)` throws; `m_network_zones[zone]` **inserts**. It
  is a `std::map`, so held references survive (see the comment above it in
  `net_node.h`), but an insert after configuration is an unsynchronised write
  and creates a zone with no `m_connect` (`network_zone()` sets it to
  `nullptr`).
- **Ping connections are real connections** that must not be counted;
  `is_ping` marks them.
- `get_random_index_with_fixed_probability` is deliberately **not uniform** —
  a cubic bias toward the most recently seen white peer.
- `block_subnet` and `unblock_subnet` are asymmetric: unblock erases blocked
  hosts inside the range and splits each stored subnet around it
  (`subtract_ipv4_subnet`), keeping the remainder blocked.
- `--igd` / `--no-igd` are accepted and do nothing (a non-default `--igd`
  only logs a warning); UPnP was removed.
- `i2p_address::store` writes port **1**, not 0, for compatibility.
- In `src/net/parse.cpp`, `get_network_address` returns
  `net::error::unsupported_address` for anything hostname-shaped, and callers
  treat that specific error as "try DNS". `get_tcp_endpoint` returns the same
  error for a valid `.onion` or `.i2p` address, so such a caller must refuse
  those names itself, as `socks::endpoint::get` does.

---

## `src/rpc/` — the daemon's RPC surfaces

Two independent surfaces with unrelated restriction sets.

**HTTP** (`core_rpc_server.{h,cpp}`): a compile-time `else if` chain generated
by `BEGIN_URI_MAP2`, matching **exact byte equality against the raw request
target**. Three codecs chosen by macro: `MAP_URI_AUTO_JON2` (epee JSON),
`MAP_URI_AUTO_BIN2` (binary portable_storage), `BEGIN_JSON_RPC_MAP`
(JSON-RPC 2.0 over `/json_rpc`). Each RPC server runs **exactly two** io
threads (`m_server.run(2, false)`, `src/daemon/rpc.h`).

**ZMQ** (`daemon_handler.cpp`, `zmq_server.cpp`, `daemon_messages.cpp`): one
thread on a `ZMQ_REP` socket, rapidjson-based, 10 MiB frame cap
(`net::zmq::max_message_size`, applied as `ZMQ_MAXMSGSIZE`), no auth, no
TLS, no per-IP limit. Its `handlers[]` table and its restricted blocklist
(`zmq_restricted_methods.h`, `check_blocked_methods_sorted`) must both stay
lexicographically sorted — the `DaemonHandler` constructor throws
`std::logic_error` otherwise. The same `ZmqServer` optionally runs a
`ZMQ_XPUB` socket (`init_pub`, `zmq_pub.cpp`) that publishes chain,
miner-data and txpool events.

**Restricted mode has two forms**, and a new endpoint needs both considered:
the dispatch-level `MAP_..._IF(..., !m_restricted)` (whole method hidden: a
URI endpoint answers **404**, a JSON-RPC method answers JSON-RPC `-32601`
"Method not found" from `END_JSON_RPC_MAP`; never a 403), and the in-handler
`const bool restricted = m_restricted && ctx;` (caps and redaction; `ctx` is
NULL for in-process callers). The restricted and unrestricted HTTP servers are
two *different* `core_rpc_server` objects on two different ports.

**ZMQ restriction is a different flag entirely.** The HTTP servers read
`cryptonote::core_rpc_server::arg_restricted_rpc` (`--restricted-rpc`); the
ZMQ server reads `daemon_args::arg_restricted_zmq_rpc`
(`--restricted-zmq-rpc`, `t_internals` constructor in `src/daemon/daemon.cpp`). One flag does not feed
both. `--public-node` enables neither — it only advertises the port, and
throws "restricted RPC mode is required" unless restriction is already on
(`parse_public_rpc_port`, `src/daemon/main.cpp`).

**Traps.** `/get_transaction_pool_hashes.bin` is mapped with
`MAP_URI_AUTO_JON2` — a JSON endpoint despite the suffix. The `.bin` request
bodies are parsed with **no** portable_storage count limits
(`MAP_URI_AUTO_BIN2` calls `load_t_from_binary` without `limits`). Response
serialization has no size limit; the only backstop is the queued-byte soft
limit (`--rpc-response-soft-limit`, default `DEFAULT_RPC_SOFT_LIMIT_SIZE`
= 25 MiB) checked in `connection<T>::send` after the response is already
built in memory.
`rpc_handler.cpp`'s `get_output_distribution` keeps a process-wide
function-local static cache behind a mutex, shared by the HTTP and ZMQ paths.

---

## `src/daemon/`, `src/daemonizer/`, `src/blockchain_utilities/`

The executable and the offline tools. The startup and shutdown ordering is in
`flows.md` §5 — it is a contract expressed as member declaration order, and
the destructors are where durable state is written.

Worth knowing: **`t_core::run()` returns true and does nothing** — all of
core's work happens in the constructor. `tx_memory_pool::deinit()` and
`core::load_state_data()` are stubs too. The `monerod <command>` positional
form is a completely separate program flow that never constructs a node.

`src/blockchain_utilities/` holds `blockchain_import`, `_export`, `_prune`,
`_stats`, `_usage`, `_ancestry`, `_depth`, `_prune_known_spent_data`.
`src/debug_utilities/` holds `cn_deserialize`, `object_sizes` and
`dns_checks`; the first two are useful as reading aids.

---

## `src/common/` and the logging system

`src/common` builds the `common` library nearly everything links: filesystem
and process helpers (`util.cpp`), the global thread pool, an HTTP
downloader, a libunbound DNSSEC wrapper, the MoneroPulse update check, base58,
varints, `expect<T>`, a password prompt, and `boost::program_options` wrappers.

**`tools::threadpool`** has two process-wide singletons —
`getInstanceForCompute()` (sized from `tools::get_max_concurrency()`, which
`--max-concurrency` can lower) and `getInstanceForIO()` (8 threads). Two things to internalise: `submit` **runs a non-leaf task inline on
the caller** when depth > 0 or every thread is busy with work still queued
(`threadpool::submit`, `src/common/threadpool.cpp`); a leaf task is always
queued, at the front (`queue.push_front`). And `waiter::wait()` **drains
the queue on the calling thread** before blocking. "This runs on a worker
thread" is never guaranteed. `create` spawns `max - 1` threads because the
submitter is expected to contribute.

**`expect<T>`** (`src/common/expect.h`) is the modern alternative to
exceptions, used in `src/net`, `src/lmdb` and `src/rpc/zmq_*` — with
`MONERO_PRECOND`, `MONERO_CHECK`, `MONERO_UNWRAP` and `MONERO_THROW` — and
where `src/p2p`, `levin_notify.cpp` and the daemon command parser call into
`src/net`. The consensus code (`cryptonote_basic`, `cryptonote_core`,
`blockchain_db`) does not use it.

**Logging.** `MERROR` / `MWARNING` / `MINFO` / `MDEBUG` / `MTRACE` expand
through `MCERROR` → `MCLOG` → `MCLOG_TYPE`, gated by a category string that is
a **per-translation-unit macro**: every `.cpp` does
`#undef MONERO_DEFAULT_LOG_CATEGORY` then `#define` its own. Consequences:

- **Arguments are only evaluated if the category and level pass.** A logging
  statement must never carry a needed side effect.
- **Grepping for a category string finds the single `#define`, never the call
  sites.** To find what writes to `net.dns`, find the file that defines it.
- **`LOG_PRINT_L0` does not mean level 0.** `L0 → MWARNING`, `L1 → MINFO`,
  `L2 → MDEBUG`, `L3 → MTRACE`.
- **`MGINFO` and friends hardcode the category `"global"`**, ignoring the
  file's own, and every preset enables `global` at INFO or finer — so they
  always print.
- **Category matching is last-match-wins, not most-specific-wins** — the
  registry iterates `m_categories` with a `const_reverse_iterator`.
- `external/easylogging++` is vendored **and locally patched**: the whole
  category system Monero depends on is a Monero addition.
- The M\* macros are not variadic, so a top-level comma in the logged
  expression is a compile error.

**Other facts worth having.** `src/common/i18n.h` is a stub —
`i18n_translate(str, context)` returns `str` and there is no `i18n.cpp`
anywhere in the tree, so every `tr("...")` is a no-op today.
`src/common/timings.cc` and `src/common/aligned.c` are not `.cpp`, so a
`*.cpp` glob misses them. `stack_trace.cpp` compiles only under the
`STACK_TRACE` option and interposes on `__cxa_throw` process-wide.
`memwipe` and `wipeable_string` live in `contrib/epee`, not here.
