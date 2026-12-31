# Where each weakness class lives in this tree

One section per class in the review's fixed set. Read the sections for your
classes before the code. Each names the places in this tree that the class
reaches and that the diff does not show. None of it lowers the bar: a
candidate still needs the input, the operation and the missing guard, each
cited.

Checked against master `a9f6afe1d` (2026-12-30). Claims marked "branch" are
about `fcmp++-stage` at `01a30a80a` (2026-12-12). When the tree disagrees with
this file, the tree wins and the disagreement is a `referenceUpdates` entry.

## consensus-divergence

**Consensus rules live outside `Blockchain` too:**

- `ver_non_input_consensus` and `ver_input_proofs_rings` in
  `tx_verification_utils.cpp`, which the pool and the chain share;
- `core::check_tx_semantic`, which `ver_non_input_consensus` calls;
- the parser: `MAX_VIN_COUNT`, `MAX_NON_COINBASE_VOUT_COUNT`,
  `MAX_COINBASE_VOUT_COUNT` and `MAX_TOTAL_KEY_OFFSETS` in
  `cryptonote_basic.h`;
- `get_block_reward`, which returns false for a block over twice the median
  weight. That is the consensus cap on block weight;
- `src/blockchain_db/`, because a wrong output index is a chain split.

**A cached verdict skips a rule.** A diff that changes a rule must say what
happens to verdicts already stored:

- `txpool_tx_meta_t` keeps `nic_verified_hf_version` and
  `valid_input_verification_id` in LMDB. `tx_memory_pool::init` does not check
  them again.
- `handle_block_to_main_chain` skips `ver_non_input_consensus` when
  `nic_verified_hf_version` equals the block's version. A rule changed without
  a new version is therefore skipped for a stored transaction.
- `fast_check` skips PoW, `ver_non_input_consensus` and inputs below the
  compiled-in hashes.
- The pool's overload of `Blockchain::check_tx_inputs` returns true for a
  `kept_by_block` transaction in the same range.

**Policy is not consensus.** A check in `tx_memory_pool::add_tx` behind
`!kept_by_block` is a relay rule. Examples are `check_fee`,
`MAX_TX_EXTRA_SIZE` and a nonzero `unlock_time`. A block can still carry what
they reject. Moving a check across that line is a consensus change in either
direction. On the branch the extra cap and `unlock_time == 0` are consensus
from v17 (`HF_VERSION_REJECT_LARGE_EXTRA`, `HF_VERSION_REJECT_UNLOCK_TIME`).

## fork-gating

**A grep for `HF_VERSION_` misses most gates.** They also appear as:

- bare integers compared with `hf_version` or `version`: `check_tx_outputs`,
  `check_tx_inputs`, `create_block_template`, `validate_miner_transaction`,
  `get_min_block_weight`, `get_block_reward`, `get_block_template_backlog`,
  `cryptonote_core.cpp` and `cryptonote_tx_utils.cpp`;
- `RX_BLOCK_VERSION` in `src/crypto/hash-def.h`;
- `wallet2::use_fork_rules(n, early_blocks)`, often with a bare number, in
  `wallet2.cpp` and `src/wallet/api/wallet.cpp`. The second argument moves the
  switch some blocks early or late;
- `bp_version` in `src/multisig/multisig_tx_builder_ringct.cpp`;
- block heights: `UNLOCK_TIME_DEPRECATION_BLOCK` and `HF_V16_HEIGHT` in
  `cryptonote_format_utils.cpp`. They are mainnet heights used on every
  network, by design.

**Which version object is right depends on the path.** The main-chain path
uses the current version and the alternative path the ideal one
(`subsystems-node.md`, `blockchain.cpp`).

**Regtest does not use the fork table.** It has two entries, version 1 and
then the newest mainnet version. A test on regtest does not exercise a
transition.

## chain-state

**Caches tied to the tip.** A path that lowers or replaces the tip must reset
each one:

- `m_timestamps` and `m_difficulties`, through
  `m_reset_timestamps_and_difficulties_height`;
- `m_blocks_longhash_table`, `m_scan_table` and the block template;
- the RandomX main seed (`rx_set_main_seedhash`), the hard-fork state
  (`HardFork::on_block_popped`) and the pool (`on_blockchain_dec`).

The long-term weight cache needs no reset. It compares the tip hash before
each use.

**In the wallet**, `handle_reorg` lowers `m_skip_to_height`, and
`detach_blockchain` rewinds transfers, payments, confirmed transactions and
the hash chain. New per-output or per-transaction state must be rewound there.
`detach_blockchain` throws on a key image or public key it cannot find, so
"the resync erases it" is not unconditional.

The order of a reorg is in `flows.md` §6, and of a wallet detach in §3.

## db-transaction

- **The two guards do opposite things when they go out of scope.** `LockedTXN`
  aborts. `db_wtxn_guard` commits: its destructor calls `stop()`, which calls
  `block_wtxn_stop()`. Only the genesis paths use it today. New code that
  returns early or throws under one keeps the writes made so far, unless it
  calls `abort()`.
- **A failed block does not abort the batch.** Only an exception from
  `add_block` does (`flows.md` §1). Writes made before an ordinary
  verification failure are committed.
- **Most record structs in `db_lmdb.cpp` have no `static_assert` on their
  layout.** `txpool_tx_meta_t`, `mdb_leaf`, `layer_val` and the unified output
  size have one. A changed `mdb_block_info`, `outkey` or `txindex` compiles
  and misreads old databases. It needs a `migrate_*` step and a new `VERSION`.
- **Writes come in pairs.** `add_block` and `pop_block`, and `add_transaction`
  and `remove_transaction`, must stay inverse. A table written by one and not
  the other is correct until the first reorg.

## wire-deserialization

- **Limits differ by entry point, for the same parser.** Levin and the HTTP
  client pass a `limits_t`. The daemon's `.bin` endpoints do not. See
  `flows.md`, "Three limit regimes on one parser", before you rely on an
  object or string count.
- **`P2P_DEFAULT_PACKET_MAX_SIZE` is neither sent nor enforced.** The enforced
  caps are `LEVIN_INITIAL_MAX_PACKET_SIZE` before the handshake,
  `LEVIN_DEFAULT_MAX_PACKET_SIZE` after it, and the per-command table (see
  `p2p-levin`).
- **A payload is parsed before the handler checks the connection state.** A
  parser bug is reachable even where the handler would refuse the message.
- **The transaction format has a second, hand-written parser.**
  `get_transaction_unprunable_summary` walks the raw bytes for the RPC's
  pruned replies. `is_v1_tx` reads the version alone, for LMDB pruning and for
  the pruned transactions the node serves.
- **`parse_tx_extra` has already filled its output when it returns false.**
  Some callers use the partial result on purpose.
- Boost archives have no count limits. `trust-boundaries.md` §8 says which
  files reach one.

Expand the macros (`macros.md`) before you judge a serializer.

## serialization-compat

- **One struct often has several serializers.** A field added to one is lost,
  or default-constructed, on the path that uses another. `macros.md`, "The
  multi-serializer trap", has the cases where the obvious block is not the one
  that runs.
- **The wallet cache has a chain of fallbacks.** `load_wallet_cache` tries the
  binary format twice, the second time with an old varint bug. It then tries
  Boost, under older ciphers and unencrypted. A binary load that newly fails
  therefore surfaces as a Boost error.
- **For a transaction or a block, field order is the hash.** Raw LMDB records
  are the other format without a version field (see `db-transaction`).

## p2p-levin

- **A new command has no size cap until someone adds one.**
  `get_command_max_bytes` in `src/cryptonote_basic/connection_context.h`
  returns `SIZE_MAX` for an unlisted command. The other places to register a
  NOTIFY are in `subsystems-node.md`, `src/cryptonote_protocol/`.
- **Less obvious handlers:** `handle_notify_tx_pool_hash`,
  `handle_request_tx_pool_txs`, `handle_notify_get_txpool_complement` and
  `handle_request_fluffy_missing_tx`. Each acts on a list that the peer wrote.
- **Transaction requests are scheduled in another file.**
  `request_manager.{h,cpp}` decides which peer is asked and when. Its calls
  sit in the pool-hash handler, the transaction and block handlers,
  `check_tx_request_queue`, `on_callback`, `set_sync_state` and
  `on_connection_close`. A handler that skips its call leaves a request in
  flight or a stale peer (`privacy-and-network.md`, "Tx relay v2").
- **The caps on sync requests are in the handler, not the parser.**
  `CURRENCY_PROTOCOL_MAX_OBJECT_REQUEST_COUNT` is tested after the message is
  parsed.

## rpc-surface

- **The restriction is in two places on HTTP and a third on ZMQ.** HTTP uses
  `_IF(..., !m_restricted)` in the table or `m_restricted && ctx` in the
  handler. ZMQ has its own name list, `blocked_in_restricted_mode`, and its
  own `restricted_max_*` caps. A new ZMQ method is public until it is on that
  list.
- **`m_restricted && ctx` is false for the daemon's own console**, which calls
  the handlers with no `ctx`. A missing `ctx` is therefore not a bypass. A
  handler that calls another must pass its `ctx` on, as `on_generateblocks`
  does.
- **`MAX_RESTRICTED_FAKE_OUTS_COUNT` is defined and never used.** The live cap
  on requested outputs is `MAX_RESTRICTED_GLOBAL_FAKE_OUTS_COUNT`. The rest of
  the `RESTRICTED_*` caps are at the top of `core_rpc_server.cpp`.
- **`monero-wallet-rpc` has no table of restricted methods.** Each handler
  tests it (`subsystems-wallet.md`).

## crypto-correctness

`subsystems-crypto.md`, "Who checks what", says what each function checks and
what it leaves to the caller. Use it first. `audits-crypto.md` and
`audits-fcmp-carrot.md` say what past audits required.

- **Scalars:** a wire scalar needs `sc_check`, and `sc_isnonzero` where zero
  breaks the statement. Several `rct::` multiplications do not reduce.
- **Points:** `crypto::check_key` only decodes. `rct::isInMainSubgroup`
  accepts the identity. Neither replaces the other, and neither excludes the
  identity.
- **Key images:** the subgroup check is
  `core::check_tx_inputs_keyimages_domain`, reached through
  `core::check_tx_semantic`. The ring verifiers do not repeat it. Without it,
  a key image plus a small-order point spends the same output again.
- **Transcripts:** each public value the statement depends on is hashed before
  the challenge that must bind it. Compare the prover, the verifier and the
  multisig builder, which hash separately.
- **Batches:** `ver_mixed_rct_semantics` batches only some RingCT types and
  verifies the others one by one. A new type falls to the `default` case and
  is rejected until it is added.
- **FFI:** both sides must agree on lengths, encodings and error returns. A
  Rust panic cannot cross `extern "C"`; it aborts the node (`architecture.md`,
  "The Rust boundary").

## key-handling

- **`rct::key` drops the protection of `crypto::secret_key`.** `secret_key` is
  locked in memory and wiped. `rct::key` is a plain struct with an
  `operator<<`. `rct::sk2rct` is a cast, so a copy of its result is neither
  wiped nor protected from a log line.
- **`crypto::key_derivation` is a shared secret with the type of a point.** It
  prints and compares like public data, and its type does not wipe it.
- **Core dumps are disabled only in wallet programs**, in `wallet_args.cpp`
  and the wallet API. A secret in `monerod` has no such cover.
- **The wallet API returns secrets as `std::string`** (`subsystems-wallet.md`,
  `src/wallet/api/`).

## side-channel

Secret-dependent work is in more places than `src/crypto/crypto-ops.c`:

- `external/supercop`: assembly that wallet builds may use for scanning,
  through `src/crypto/wallet/crypto.h`. A constant-time fix in `crypto-ops.c`
  does not reach it;
- `src/fcmp_pp/` and `src/device/`;
- monero-oxide, which a review checkout places under `rust-deps/`:
  helioselene, `ec-divisors` and the FCMP++ prover. `dalek-ff-group` comes
  from crates.io;
- Carrot scanning, which is C++ in `src/carrot_core/` (branch only).

Check the C++ caller of a Rust function too. A constant-time function called
with a length or flag derived from a secret is not constant-time.

Name the observer, the measurement and the number of samples. The observer is
a co-located process, a remote peer that times replies, or the host of a
hardware device. A leak that no observer can measure is LOW
(`trust-boundaries.md`, "Severity").

## counterparty-protocol

- **The checks on a loaded transaction are in
  `src/wallet/pending_tx_validation.cpp`**, not beside the loaders in
  `wallet2.cpp`. `subsystems-wallet.md` lists what they do not cover.
- **Only `simplewallet` passes an `accept_func`** (`accept_loaded_tx`), which
  shows the user a loaded transaction and asks. The wallet API has its own
  copy for unsigned sets, `UnsignedTransactionImpl::checkLoadedTx`, which
  fills `confirmationMessage()`. It has none for multisig sets.
  `monero-wallet-rpc` asks nobody. A check in the callback protects one front
  end of three.
- **The blobs come in through many doors:** `load_multisig_tx`,
  `load_unsigned_tx`, `parse_tx_from_str`, `import_multisig`,
  `import_outputs`, `import_key_images` and the key-exchange messages in
  `src/multisig/`.
- **A hardware device's reply is untrusted input** (`trust-boundaries.md` §7).
  `src/device_trezor/` parses it in its own code.

The question that matters most is nonce reuse: what happens when a co-signer
aborts, replays or asks again (`subsystems-wallet.md`, "Multisig nonces").

## privacy

`privacy-and-network.md` holds the observers, the guards and the regression
shapes. A break in what the protocol itself puts on the chain or the wire is
HIGH at least (`trust-boundaries.md`, "Severity").

Places a diff reaches without looking like a privacy change:

- **`wallet2::get_outs` picks decoys in several ways.** Besides `gamma_picker`
  it has segregated, pre-fork, post-fork and triangular branches. A fix in the
  picker leaves the others;
- **Input and output order.** `construct_tx_with_tx_key` shuffles the outputs.
  The multisig builder orders them in its own code;
- **Which pool query is used.** `relay_category::broadcasted` hides a stem
  transaction. `relay_category::legacy` also matches `relay_method::none`, a
  transaction the user asked not to relay;
- **RPC answers about the pool.** `request_has_rpc_origin` and
  `allow_sensitive` decide who sees stem transactions, for each handler;
- **What the wallet asks the daemon**, and in what order. A new request keyed
  by a wallet's output is a leak even when the reply is ignored;
- **A difference between front ends or versions** in fee, `tx_extra`, ring or
  input order. It marks the wallet.

## memory-safety

- **The C files take raw pointers and trust their callers for lengths:**
  `src/crypto/*.c`, above all `slow-hash.c`, `tree-hash.c` and `keccak.c`.
  `tree-hash.c` sizes its work by the block's transaction count.
- **LMDB values point into the map.** A value read by a cursor is invalid
  after the next write in that transaction (`subsystems-node.md`).
- **What a `threadpool` job captures by reference must be declared before the
  `waiter`.** Otherwise a throw destroys it while jobs still write to it
  (`errors-and-concurrency.md`).
- **`monero-wallet-rpc` replaces `m_wallet` while it runs.** A pointer or
  reference kept across `open_wallet` or `close_wallet` dangles.

## integer-overflow

- **`MONEY_SUPPLY` is the maximum of `uint64_t`.** No amount is out of range
  by itself, so any sum of peer amounts can wrap. The guards are
  `check_money_overflow`, from `core::check_tx_semantic`, and
  `check_outs_overflow`, for the miner transaction. They cover cleartext
  amounts only.
- **`relative_output_offsets_to_absolute` adds peer offsets with no check of
  its own.** Callers must treat the result as an arbitrary index.
- **Coins generated so far are capped in two functions**,
  `handle_block_to_main_chain` and `handle_alternative_block`.
- **Rust builds have `overflow-checks` on.** An overflow in Rust aborts the
  process instead of wrapping: a crash, not a forged value.

## concurrency

`errors-and-concurrency.md` lists the threads, the lock order and the
serialization that already exists. Read "Before calling something a race"
before you file one.

- **The wallet's real concurrency is in `src/wallet/api/`.** `WalletImpl` has
  a refresh thread beside the caller's threads. `simplewallet` and
  `monero-wallet-rpc` serialize most of theirs.
- **`m_blockchain_lock` lets readers run together.** A write under `RLOCK`
  needs another lock, and a path from `RLOCK` to an exclusive lock throws.
- **`m_invalid_blocks` and the difficulty cache have their own locks**, and
  some readers do not hold `m_blockchain_lock`.

## resource-exhaustion

Costs that the size caps do not bound:

- **An alternative block costs a PoW hash before its transactions are
  checked**, and one from an old epoch needs another RandomX seed.
- **A reply can cost far more than its request:**
  `handle_request_get_objects`, `handle_request_fluffy_missing_tx`,
  `handle_notify_get_txpool_complement` and the RPC handlers that return
  blocks or outputs.
- **The daemon's RPC has few worker threads.** One slow handler blocks other
  clients. The ZMQ server handles one request at a time.
- **Some sets have no size cap:** `m_invalid_blocks` and `m_input_cache`. Say
  what an entry costs the attacker (`subsystems-node.md`).
- **`request_manager` keeps state for each announced hash and peer.** Look at
  the bound for each peer and at the cleanup on disconnect.

`past-vulnerabilities.md`, "RPC resource exhaustion" and "P2P and consensus",
shows the shapes that were real.

## wallet-boundary

The daemon is not trusted (`trust-boundaries.md` §4), and a sender's outputs
and `tx_extra` reach the scanner directly (§5). Daemon data enters through
more than `pull_blocks`:

- `fast_refresh` and the hash chain, which skip blocks without scanning them;
- `scan_tx`, and the pool scan;
- `get_outs`, for decoys and for the real output's index;
- `node_rpc_proxy.cpp`: height, fork heights, adjusted time, weight limit and
  fee, which later code uses as facts;
- `get_tx_for_proof`, for payment proofs;
- error strings, which some front ends show to the user;
- epee's `http_client.h`, which parses the reply before any of the above.

`refutations.md`, "The lying daemon's chain view does not survive the resync",
says when a false view is temporary and when it is not.

## supply-chain

- **`src/blocks/checkpoints.dat` and the testnet and stagenet `.dat` files are
  binary and compiled in.** They decide which blocks skip verification. A diff
  shows only "binary file changed".
- **A patch or an option in `contrib/depends` changes the build with no hash
  change.** Look at `$(package)_config_opts` and `contrib/depends/patches/`,
  not only at `$(package)_sha256_hash`.
- **Some vendored code is a modified copy in the tree**, not a submodule:
  `external/db_drivers/liblmdb`, `external/easylogging++`,
  `external/linenoise` and `external/boost`. Compare it with upstream plus the
  local patches.
- **A git dependency in `Cargo.toml` may name a branch.** Then only
  `Cargo.lock` pins it.
- **The Guix build pins the vendored crates by its own hash**,
  `RUST_DEPS_HASH` in `contrib/guix/guix-build`.

`build-and-tests.md` covers the workflows and what an untrusted pull request
can reach in CI.

## txpool-relay

- **`kept_by_block` turns off most of `add_tx`.** Such an entry may have
  failing inputs. Two entries may then spend one key image. Only
  `get_block_template_backlog` checks inputs again, through
  `is_transaction_ready_to_go`. After a fork, `update_nic_tx_verification`
  repeats the non-input rules, but keeps `kept_by_block` entries. Other
  readers of the pool must not treat an entry as valid.
- **`add_tx` builds `meta` in two branches** (`subsystems-node.md`). A field
  set in one is missing in the other.
- **`m_spent_key_images`, `m_txs_by_fee_and_receive_time` and
  `m_txpool_weight` are RAM indexes** beside LMDB. An early return between the
  two leaves them different until a restart, when `init` rebuilds them.
- **`prune` skips `kept_by_block` entries.** The weight limit does not bound
  them.
- **A stem transaction can become public in several ways.** Examples are the
  embargo timer, a loop back to a node that has it, a missing stem peer and a
  block. `privacy-and-network.md` §3 says which are intended.

## pow-difficulty

- **`check_hash` has two implementations**, `check_hash_64` and
  `check_hash_128` in `difficulty.cpp`. The size of the difficulty selects
  one. They must agree at the border.
- **The difficulty window is built in three places:**
  `get_difficulty_for_next_block`, `get_next_difficulty_for_alternative_chain`
  and `recalculate_difficulties`.
- **The RandomX seed is chosen in several more:** `get_block_longhash`,
  `handle_alternative_block` with `get_altblock_longhash`,
  `create_block_template` and `get_miner_data`.
- **During sync the hash is computed elsewhere.**
  `prepare_handle_incoming_blocks` fills `m_blocks_longhash_table`, and the
  block check reads it.
- **`--fixed-difficulty` replaces the calculation.** It is for test networks.
- `merge_mining.cpp` serves the merge-mining RPC, and block validation does
  not call it.

## fee-and-weight

- **The daemon and the wallet compute the fee with different formulas.**
  `Blockchain::check_fee` uses `get_dynamic_base_fee` with a small tolerance.
  The wallet uses the daemon's `get_dynamic_base_fee_estimate_2021_scaling`,
  through `node_rpc_proxy.cpp`.
- **Weight has four forms:** `get_transaction_weight`,
  `get_pruned_transaction_weight`, the wallet's `estimate_tx_weight`, and the
  sum in `tx_memory_pool::get_block_template_backlog`. A new proof type or
  field must reach the first three.
- **`get_pruned_transaction_weight` rebuilds the size of data it does not
  have.** It copies the layout in `rctTypes.h`. If the two differ, a pruned
  sync gets other weights than a full one.
- **`Blockchain::check_block_weights` is not the consensus cap.** It compares
  a pruned sync batch with compiled-in weights. The cap is in
  `get_block_reward`.

## peer-management

`privacy-and-network.md` §4 has the selection rules and the known attacks.

- **A ban names one exact host.** `m_blocked_hosts` is keyed by `host_str()`.
  Only `block_subnet` covers a range.
- **Limits on Tor and I2P are weaker.** `is_blockable()` is false for an
  unknown hidden-service address, which many inbound peers have.
  `has_too_many_connections` returns false outside the public zone.
- **Not every misbehaviour raises the score.** `request_manager` drops a slow
  peer with no `add_host_fail`, deliberately, because a slow peer may be
  honest.
- **`drop_connections(address)` acts on every connection from the same host.**
  Behind a NAT, honest peers share it.

## fail-open

- **`KV_SERIALIZE_N` discards its result.** A missing scalar keeps its old
  value and a missing container is emptied, with no error. A scalar of the
  wrong type or out of range throws, and `load` then returns false
  (`subsystems-node.md`, "Wrong types differ").
- **The return value is not the verdict.** Read `bvc` and `tvc`. The flag is
  spelled `m_verifivation_failed`, so a grep for the right spelling finds
  nothing.
- **`threadpool::waiter::wait()` returns false after an exception in a task.**
  A dropped result accepts work that never finished.

`errors-and-concurrency.md`, "The specific traps" and "Swallowed errors", has
the rest.

## randomness

- **`crypto::rand_idx(0)` returns any value of the type.** The caller must
  exclude an empty range.
- **The remaining modulo draws are not findings.** `% (1 << 53)` in
  `wallet2::get_outs` and the pruning stripe divide by a power of two, so they
  are exact. `get_random_index_with_fixed_probability` has a bias too small to
  measure.
- **`generate_random_bytes_not_thread_safe` needs the mutex** that
  `generate_random_bytes_thread_safe` holds. A direct call from another thread
  can repeat output.
- For decoys the question is the distribution, not the generator
  (`privacy-and-network.md` §2).

## name-resolution

- **Read the two flags together.** `dnssec_available` is true for a signed or
  a bogus answer. `dnssec_valid` is true only for a signed one. So "available
  and not valid" means bogus, and "not available" means unsigned.
- **OpenAlias has separate callers with separate rules:**
  `get_account_address_from_str_or_url`, the daemon's `start_mining` in
  `command_parser_executor.cpp`, and `WalletManagerImpl::resolveOpenAlias`.
  Compare how each treats an unsigned answer.
- **The other DNSSEC users** are `load_checkpoints_from_dns`,
  `tools::check_updates` and `update_dns_blocklist`. `resolve_hostname` in
  `src/net/resolve.cpp` has no caller. Peer host names (`append_net_address`),
  the HTTP client's host (`net_helper.cpp`) and a proxy host name
  (`src/net/parse.cpp`) go to the system resolver, without DNSSEC.
- **The seed nodes are not looked up.** `node_server::get_seed_nodes` returns
  compiled-in addresses.

`trust-boundaries.md` §11 says what each answer can do.

## address-parsing

- **`address_from_txt_record` checks only the length and the base58
  checksum.** `get_account_address_from_str` checks the network prefix and
  decodes the keys. A caller of the first must still call the second.
- **Regtest uses the mainnet prefixes.** `get_config(FAKECHAIN)` returns the
  mainnet values, so a mainnet address that parses on regtest is not a
  finding.
- **`wallet2::parse_uri_impl` has a caller outside the URI commands:**
  `pending_tx_validation.cpp`. It rejects a repeated parameter and only
  reports an unknown one, so the caller decides what an unknown parameter
  means.
- `refutations.md`, "An address string cannot carry an identity or torsioned
  key", says what the decode does and does not exclude.

## local-files

- **`monerod` does not set the strict umask.**
  `set_strict_default_file_permissions` runs only in `wallet_args.cpp`,
  `wallet_manager.cpp` and `gen_ssl_cert`. `save_string_to_file` creates with
  mode 0666 less the umask. A daemon file with a secret must pass its own
  mode, as `store_ssl_keys` does.
- **`save_string_to_file` refuses a symlink and overwrites in place.** A crash
  leaves a truncated file. A caller that needs the old content must write a
  `.new` file and call `tools::replace_file`.
- **Less obvious files:** the `monero-wallet-rpc.<port>.login` file, the
  shared `ringdb`, the I2P SAM key, `p2pstate.bin`, `.address.txt` and the
  background cache.

`subsystems-wallet.md`, "Files on disk", covers the keys file and the cache.

## unsafe-defaults

- **`wallet2::init` and `set_daemon` default to `trusted_daemon = true`.** A
  caller that leaves the argument out trusts the daemon. Follow the call to
  see whether `set_trusted_daemon` corrects it.
- **`tools::is_local_address` decides the default trust** where the user gave
  none. A change to it changes what a remote daemon may do.
- **`confirm_external_bind` does not cover the restricted bind address**, by
  design. For ZMQ, see `trust-boundaries.md` §2.
- **`--daemon-ssl autodetect` authenticates nobody.** Encryption without a
  pinned certificate or a CA stops only a passive observer.

## Parallel implementations

Monero does many things in two or three places. A guard added to one copy does
not guard the others, and a fix often misses one. For each defect and each
guard the diff adds, check the siblings.

**Into the node**

- **Transactions into the pool:** P2P (`handle_notify_new_transactions`), JSON
  RPC (`on_send_raw_tx`) and ZMQ (`SendRawTx`) all reach
  `core::handle_incoming_tx`, with different `relay_method` values.
  `tx_sanity_check` runs only for JSON.
- **Transactions from blocks:** alternative blocks and popped blocks put
  theirs in the pool as `relay_method::block`. A main-chain block's supplement
  never enters the pool.
- **Blocks:** the fluffy handler at the tip, `try_add_next_blocks` during
  sync, `core::handle_block_found` for the RPC and the built-in miner, and
  `blockchain_import`. `handle_notify_new_block` only converts to a fluffy
  block. ZMQ `SubmitBlock` is a stub that no client can reach.
- **Main and alternative chain:** `handle_block_to_main_chain` and
  `handle_alternative_block` each compute the difficulty, timestamp window,
  seed, weight and coins.
- **Template and validation:** `create_block_template`, `construct_miner_tx`
  and `get_block_template_backlog`, against `validate_miner_transaction`. The
  backlog has its own weight cap. A difference makes miners build blocks the
  node rejects.
- **Daemon RPC:** the JSON handlers, their binary twins (`on_get_outs` and
  `on_get_outs_bin`, `on_get_output_distribution` and its `_bin`) and the ZMQ
  `DaemonHandler::handle` overloads. Each has its own caps.

**In the wallet**

- **Front ends:** `simplewallet`, `wallet_rpc_server` and `src/wallet/api/`
  each validate user input before they call `wallet2`. They do not enforce the
  same rules, so compare all three.
- **Scanning:** refresh (`process_new_transaction`), `scan_tx`, the pool scan
  and `import_outputs`. On the branch, legacy and Carrot scanning as well.
- **Signing:** `rct::genRctSimple`, the multisig builder in
  `multisig_tx_builder_ringct.cpp`, and the devices. `device_ledger` overrides
  `hw::device` call by call. Trezor inherits `device_default` and signs the
  whole transaction through `device_cold`.

**Below both**

- **Curve arithmetic:** `crypto-ops.c`, and `external/supercop` for wallet
  scanning. `src/crypto/crypto_ops_builder/` is reference code that is not
  compiled.
- **Hash to point:** `biased_hash_to_ec` in `crypto.cpp` and
  `rct::hash_to_p3`. They must give the same key image base.
- **PoW hashes:** CryptoNight in `slow-hash.c` has x86, ARM and portable
  versions. RandomX has a JIT and an interpreter. Any difference is a chain
  split.
- **Serialization:** the binary serializer, epee's key-value layer and Boost,
  often for one struct.
- **Weight, fee, difficulty and seed:** see `fee-and-weight` and
  `pow-difficulty`.
