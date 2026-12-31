# End-to-end flows

Six traces through the whole system. They keep only the steps where order
matters. For each one they say what is already checked, which lock or batch is
open, what a failure undoes, and what a second path skips. Read the flow that
covers the diff before you form a theory. A local-looking change affects
whatever comes after it in the list.

Checked against master `a9f6afe1d` (2026-12-30).

On master these flows verify CLSAG/RingCT only. The FCMP++ verifiers
(`rct::batchVerifyFcmpPpProofs`, `fcmp_pp::verify`) have only test callers. A
build with `ENABLE_FCMP_INTEGRATION` (default `OFF`) also grows a curve tree
in flow 1, step 8. See `subsystems-fcmp-carrot.md`.

---

## 1. Life of a block: peer socket to LMDB

This is the path of a new block at the chain tip. Flow 6 covers blocks fetched
in spans. One P2P io thread runs the whole path and waits for any threadpool
work. It need not be the one that read the socket: `handle_read` posts
`handle_recv` to a separate strand.

1. **Framing** (`async_protocol_handler::handle_recv`,
   `contrib/epee/include/net/levin_protocol_handler_async.h`). The header
   field `m_cb` is the first attacker-controlled length. It must not exceed
   `min(m_max_packet_size, get_max_bytes(command))`.
   - `m_max_packet_size` is 256 KiB before the handshake and 100 MB after it.
     The initiating side raises it when it *sends* the handshake, before any
     response arrives.
   - The per-command table is `cryptonote::get_command_max_bytes`
     (`src/cryptonote_basic/connection_context.h`). A command without an entry
     gets `SIZE_MAX`, so only `m_max_packet_size` bounds it.
   - The cap covers the whole Levin body, so transactions bundled with a
     fluffy block count against it.
   - Fragments are reassembled first. The inner header is then checked against
     the same minimum.
   - `connection<T>::start_internal` passes I2P SAM `initial_data` straight to
     `handle_read`. Those bytes skip the throttle and timer accounting in the
     `on_read` lambda of `start_read`.
2. **Payload parse.** `buff_to_t_adapter` deserializes the payload before the
   handler sees the connection state. `default_levin_limits` applies here but
   not on every path (see "Three limit regimes on one parser").
3. **`handle_notify_new_fluffy_block`**
   (`src/cryptonote_protocol/cryptonote_protocol_handler.inl`) works in this
   order:
   1. It ignores the block unless the peer is `state_normal` and the node is
      synchronized.
   2. `check_incoming_block_size` runs before the block blob is parsed.
   3. It parses the block and rejects duplicate txids in it.
   4. `make_pool_supplement_from_block_entry` accepts a bundled blob only if
      it is unpruned, parses, and hashes to a txid that the block names.
   5. `core::handle_single_incoming_block` verifies the block.

   A failure in 2 to 4 drops the peer with no fail score. A verification
   failure scores `P2P_IP_FAILS_BEFORE_BLOCK` for bad PoW and 1 otherwise.
   `bvc.m_missing_txs` sends `NOTIFY_REQUEST_FLUFFY_MISSING_TX` instead.
   `handle_notify_new_block` converts its message and calls this handler, so
   it has no checks of its own.
4. **`core::handle_single_incoming_block`** takes `m_incoming_tx_lock`, then
   the txpool lock, then `m_blockchain_lock`, and opens an LMDB write batch.
   The txpool lock stays held until `cleanup_handle_incoming_blocks`.
   `m_blockchain_lock` does not. While `batch_start` fails, the thread
   releases the last two locks and sleeps for one second.
5. **`core::handle_incoming_block`** checks the blob size again, then discards
   the result of `add_new_block` and returns true. Only `bvc` reports the
   outcome. A few `return false` paths in `handle_block_to_main_chain` leave
   `bvc` clear, for example a zero difficulty.
6. **`Blockchain::add_new_block`** takes the txpool lock, then the blockchain
   lock, and holds both through step 9. `have_block` stops known, alternative
   and invalid blocks. If `prev_id` is the tip, the block goes to step 7.
   Otherwise it goes to `handle_alternative_block` (flow 6, step 8).
7. **`Blockchain::handle_block_to_main_chain`** checks in this order:
   1. `prev_id`, `HardFork::check`, timestamp, and difficulty.
   2. PoW, or the compiled-in hash check (the `fast_check` trap below).
   3. Checkpoints, then `prevalidate_miner_transaction`.
   4. `ver_non_input_consensus` over the supplement.
   5. Per transaction: not already on chain, found in the pool or the
      supplement, then `check_tx_inputs`. If the entry's
      `nic_verified_hf_version` is not the current fork,
      `ver_non_input_consensus` runs again first.
   6. `validate_miner_transaction`.

   A missing transaction is therefore reported only after PoW passed. Only a
   failure in 5's two verification calls puts the block id in
   `m_invalid_blocks`. PoW and supplement failures are not cached. If a diff
   caches a failure that the block id does not fix, one peer could make the
   node refuse an honest block.
8. **`BlockchainLMDB::add_block`** opens no transaction of its own and relies
   on the batch from step 4. `BlockchainDB::add_block` writes the miner
   transaction, the other transactions, the block row, and last the hard-fork
   vote. Two rules are enforced only here:
   - Two transactions in one block with the same key image fail with
     `KEY_IMAGE_EXISTS`. The explicit check in step 7 is commented out.
   - A v2 coinbase output needs its amount in the
     `transparent_amount_commitments` map built in step 7. A missing amount
     throws.
9. **After the DB write**, the node drops the block's transactions from the
   pool, updates the weight limit, and sends the txpool, miner and block
   notifications. Step 7 only copies pool transactions, so a block that fails
   leaves the pool intact.
10. **`cleanup_handle_incoming_blocks`** commits with `batch_stop` if
    `m_batch_success` is true and otherwise calls `batch_abort`. Only an
    exception from `add_block` clears `m_batch_success`. An ordinary
    verification failure commits the batch. `batch_stop` and `batch_abort`
    throw if a thread other than the batch owner calls them.

**Traps.**

- **`fast_check` skips three checks at once:** the PoW hash,
  `ver_non_input_consensus` and `check_tx_inputs`. It applies when
  `PER_BLOCK_CHECKPOINT` is compiled in (default `ON`), `--fast-block-sync` is
  on (default 1), and `m_blocks_hash_check[height]` equals the block id.
  - `prevalidate_block_hashes` fills that table from *peer-supplied* hashes
    that match a compiled-in hash of hashes (flow 6, step 4).
  - Pruned blocks in that range take their weight from the same table.
  - Most nodes take this branch for most of the chain during sync.
- **`Blockchain::check_tx_inputs` skips ring verification on a cache hit.**
  The key is `make_input_verification_id`
  (`src/cryptonote_core/tx_verification_utils.cpp`), a hash of the txid and
  the dereferenced ring. If ring verification starts to depend on another
  input, that input must enter the hash.
- **`Blockchain::check_tx_inputs` has two overloads.** Pool callers use the
  one with `kept_by_block`, which takes `m_blockchain_lock` and has its own
  checkpoint fast path. Block validation calls the other one directly.
- **Notifications fire before the commit.** A ZMQ or `--block-notify` listener
  can see a block that a later abort removes.

---

## 2. Life of a transaction: wallet to block

**In the wallet** (`src/wallet/wallet2.cpp`):

1. **`wallet2::get_outs`** picks the rings from an output distribution that
   the daemon supplies (`get_rct_distribution`). What it must check is in
   `privacy-and-network.md`, "Properties the code must keep".
   - No check compares the distribution with a second source, so a hostile one
     biases decoy selection.
   - A ring stored in the ringdb is used before any new decoy is picked.
   - Decoys are not checked against the chain. The wallet only drops locked,
     duplicate and non-main-subgroup entries.
   - `set_rings` stores the rings at selection time, before the user confirms.
2. **`cryptonote::construct_tx_with_tx_key`** shuffles outputs, sorts inputs
   by strictly descending key image, makes ring offsets relative, and zeroes
   RingCT amounts. All of this happens before the prefix is hashed, so a later
   change to any of them breaks the signatures.
3. **`wallet2::commit_tx`** records the rings (`add_rings`), then posts to
   `/sendrawtransaction`.
   - A failed `sanity_check_pending_tx` only skips the ring record. It does
     not stop the send.
   - Every relay error, a lost response included, throws before
     `add_unconfirmed_tx` and `set_spent`. The inputs then stay unspent in the
     wallet while the ring record persists.

**Entry to the node.** `core::handle_incoming_tx` takes a parsed transaction.
It rejects a blob over `get_max_tx_size()`, but only after the caller parsed
it, so each caller must cap the size before it parses. The callers are HTTP
RPC (step 4), ZMQ RPC (`DaemonHandler::handleTxBlob`, which never runs
`tx_sanity_check`) and P2P (steps 5 and 6).

4. **RPC: `core_rpc_server::on_send_raw_tx`** runs `CHECK_CORE_READY`, hex
   decode, `tx_sanity_check` unless the caller turns it off, the capped parse,
   then `handle_incoming_tx` with `relay_method::local`, or `none` for
   `do_not_relay`. The handler relays the transaction itself, with zone
   `invalid`.
5. **P2P push: `handle_notify_new_transactions`** requires `state_normal`, a
   synchronized node, and for Tor or I2P an inbound connection. It rejects
   duplicate blobs in the message, then handles one transaction at a time.
   - The method is `forward` from a non-public zone. Otherwise the sender's
     `dandelionpp_fluff` flag selects `fluff` or `stem`.
   - The first bad transaction drops the peer. Those accepted before it stay
     in the pool and are still relayed.
   - The handler does not match transactions to the hashes that the node
     requested. An unsolicited transaction gets the same processing.
6. **P2P announce and request**
   (`src/cryptonote_protocol/request_manager.cpp`) applies to peers with
   `P2P_SUPPORT_FLAG_TX_RELAY_V2`.
   - `handle_notify_tx_pool_hash` queues the announced hashes that are neither
     on chain nor `relay_category::broadcasted` in the pool. It still requests
     a transaction that it holds privately in stem phase. Skipping that
     request would reveal the transaction.
   - One peer at a time has a request in flight for a hash. When a request
     times out, the manager asks another announcing peer.
   - A peer that misses too many rounds is dropped with no fail score.
   - `handle_request_tx_pool_txs` serves only `broadcasted` transactions. It
     omits the others without an error, and an empty reply is normal.
   - The answer arrives as `NOTIFY_NEW_TRANSACTIONS` and enters at step 5.

**In the node:**

7. **`core::handle_incoming_tx`** (`src/cryptonote_core/cryptonote_core.cpp`)
   holds `m_incoming_tx_lock` for its whole body. Two transactions with one
   key image cannot race into the pool.
8. **`core::add_new_tx`** returns true at once for a transaction that is on
   chain or already in the pool as `relay_category::legacy`. A hidden entry
   (`stem`, `forward`, `local`) that arrives again goes through `add_tx`
   again. A second arrival as `stem` becomes `fluff`.
9. **`tx_memory_pool::add_tx`** (`src/cryptonote_core/tx_pool.cpp`) checks in
   this order: the timed-out list, fee, extra size, `unlock_time`, pool key
   images, then `ver_non_input_consensus`, then `check_tx_inputs`.
   - The first five set `tvc.m_no_drop_offense`, and the peer is not dropped.
     A new policy check must set it too, or a policy difference drops peers.
   - `ver_non_input_consensus` is skipped when the caller passes the current
     fork as `nic_verified_hf_version`.
   - `relay_method::block` skips the first five. If its inputs fail, the
     transaction still enters the pool with `m_verifivation_impossible`.
10. **`levin::notify::send_txs`** (`src/cryptonote_protocol/levin_notify.cpp`)
    chooses the message.
    - A fluff sends hashes to relay-v2 peers in the public zone and full
      transactions to all others. A stem always sends full transactions.
    - `on_transactions_relayed` records the method before the send.
    - A Tor or I2P zone with noise sends fixed-size covert messages. With
      `disable_noise`, it skips Dandelion++ and sends to outbound connections
      only. The pool still records the original method, so the transaction
      stays out of `relay_category::broadcasted`.
11. **In the background**, `tx_memory_pool::on_idle` runs
    `ver_non_input_consensus` again after a fork, within a time budget. Until
    an entry has passed for the current fork, `get_relayable_transactions` and
    `get_complement` leave it out.
12. **`tx_memory_pool::get_block_template_backlog`** picks transactions by
    fee. `is_transaction_ready_to_go` runs `ver_non_input_consensus` again if
    the entry was not verified at the current fork, then `check_tx_inputs`.
    The list is empty when `expected_tip` is not the current tip.
    - The category is `legacy`, or `broadcasted` when `include_sensitive` is
      false. A stem transaction is mined only with `m_mine_stem_txes`, which
      `core::init` sets only for `FAKECHAIN`.
    - `Blockchain::create_block_template` fills one block. `get_miner_data`
      and the miner notifications ask for extra transactions, so their list
      can exceed the block weight limit.
13. **`core::handle_block_found`** takes the transactions from the pool and
    calls `add_new_block` directly. It skips the size check in flow 1, step 5,
    then relays a fluffy block with no transactions.

**Traps.**

- **`add_new_tx` returning true does not mean "accepted".** Read
  `tvc.m_added_to_pool`.
- **`rct_config.bp_version` is remapped inside `genRctSimple`:** 0 and 4 mean
  Bulletproofs+, 3 means CLSAG with Bulletproofs 2, 2 means Bulletproofs 2,
  and 1 means Bulletproofs.
- **`relay_method` and `relay_category` are different enums**
  (`src/cryptonote_protocol/enums.h`, `src/blockchain_db/blockchain_db.h`).
- **`hw::device::TRANSACTION_CREATE_FAKE` makes `genRctSimple` emit dummy
  CLSAGs and Bulletproofs.** The wallet uses it only to estimate weight and
  fee.

---

## 3. Wallet refresh against an untrusted node

The governing case is a wallet that uses a remote node which the user does not
control. All steps are in `src/wallet/wallet2.cpp`.

1. **`wallet2::refresh`** builds a locator from the wallet's own hashchain. If
   the start height is above that chain, `fast_refresh` runs first. It starts
   from the nearest compiled-in checkpoint below the start height, then
   appends the block ids that `/gethashes.bin` returns. No block backs those
   ids.
2. **`wallet2::pull_blocks`** calls `/getblocks.bin` under
   `m_daemon_rpc_mutex`. The first call also returns the pool.
   - Pool data is fetched with the first blocks but processed after the block
     loop. Processing can raise a password prompt. A prompt between two
     requests would tell a traffic observer that the wallet received money.
     Keep every request before the processing.
3. **`pull_and_parse_next_blocks`** prefetches the next batch on the
   threadpool while the current batch is processed. It parses every block,
   then checks each major version against the wallet's fork table, then parses
   the transactions without their prunable data. One failure rejects the whole
   batch.
   - The version check trusts the daemon's `start_height`. It is skipped with
     `m_allow_mismatched_daemon_version`.
4. **`process_parsed_blocks`** validates the whole batch before it processes a
   transaction or handles a reorg: the `prev_id` chain, transaction counts,
   and output-index counts. The wallet recomputes each block id from the blob.
   Nothing in the wallet checks PoW. The `prev_id` chain shows only that the
   node's data is consistent.
5. **Reorg.** The depth check (`m_max_reorg_depth`) runs before
   `handle_reorg`. A reply whose first block already differs from the wallet's
   chain is an error, not a reorg.
6. **`process_new_transaction` → `scan_output`** checks that an output pays
   this wallet:
   1. The output key maps to a known subaddress spend key.
   2. The regenerated one-time public key equals the output key. Multisig and
      background-sync wallets skip this. In a watch-only wallet it compares
      the key with itself.
   3. The decrypted amount and mask reopen the commitment. Otherwise the
      static `decodeRct` wrapper returns 0.

   These checks prove that the output pays the wallet. They do not prove that
   the chain contains it.
   - **Contract:** output data comes from any sender, so bad data must skip
     the output and not throw. A throw lets one sent output stop refresh for
     good. A zero or overflowing amount follows this rule.
7. **`process_new_blockchain_entry`** stores the block id only after it has
   processed the block's transactions.
8. **On an exception**, `refresh` retries up to three times with a new
   locator. It does not undo blocks that it already applied.
   `password_needed`, `deprecated_rpc_access`, `reorg_depth_error` and
   `incorrect_fork_version` are rethrown at once.

During refresh, spend detection is a local lookup in `m_key_images`.
`rescan_spent`, and `import_key_images` with `check_spent` (the default), send
the wallet's key images to the node and store its answer.

**What the wallet takes on trust from the daemon, and does not check:**

- `m_global_output_index`, copied from `res.output_indices`. Only the count is
  checked. Spending uses it to build ring offsets. Scanning uses it to match
  ring members with `m_track_uses` and in background sync.
- The RCT output distribution (flow 2, step 1).
- Block timestamps, which `should_skip_block` uses for wallets without a
  Polyseed.
- Block ids that `fast_refresh` appended.
- **The pairing of a served tx blob with the block's `tx_hashes` entry.** The
  txid on a `transfer_details` comes from the block, the contents come from a
  separate blob, and nothing checks that they match. `scan_tx` does recompute
  the txid for v2 and later, and takes the daemon's for v1. For v2 and later,
  refresh has what it needs too: a pruned `/getblocks.bin` reply carries
  `tx_blob_entry::prunable_hash`.

**Traps.**

- **`exit(1)`** in `wallet2::process_new_transaction` follows a failed
  received-amount consistency check. The process dies mid-scan, so an input
  that reaches it is a denial of service.
- **A view-tag bug can only hide an output.** Later checks reject a false
  match. A tag check that rejects too much hides funds without an error.
- **Refresh ends when the node stops advancing, not at the node's top.**
  - The loop ends when a reply's start height repeats. It also ends after the
    batch whose last block reaches the `current_height` that the node claimed.
  - `handle_reorg` runs only when a block hash differs. If the node's chain is
    a shorter prefix of the wallet's, refresh succeeds and the wallet keeps
    its longer tail.

---

## 4. Life of an RPC request

`subsystems-node.md` has the rules for restricted mode and ZMQ methods. Steps
1 to 8 apply to the HTTP servers.

1. **Accept.** `connection<T>::start_internal` calls
   `http_server_impl_base::is_host_limit` for inbound connections.
   `after_init_connection` increments the counters later, under a separate
   lock acquisition. The check and the increment are not atomic.
2. **Buffer.** `simple_http_connection_handler`
   (`contrib/epee/include/net/http_protocol_handler.inl`) parses the headers
   and buffers the whole body. All of this runs before authentication.
   - `m_max_content_length` bounds the whole request, headers and leftover
     pipelined bytes included. The daemon sets it to `MAX_RPC_CONTENT_LENGTH`
     (1048576). wallet-rpc sets 100 times that.
   - `HTTP_MAX_URI_LEN` (9000) applies only while no newline has arrived.
     `HTTP_MAX_HEADER_LEN` is 100000.
   - `parse_cached_header` rejects any `Transfer-Encoding`, `Content-Length`
     values that disagree, and a header block that does not end at the matched
     blank line.
3. **`OPTIONS`** is answered with 200 here, before authentication. It never
   reaches a handler.
4. **Digest authentication** runs next. On `monerod` it exists only with
   `--rpc-login` or a non-empty `RPC_LOGIN` environment variable. Both are
   unset by default.
5. **URI map.** `handle_http_request_map` compares the raw request target with
   exact strings. `/get_height?x=1` and `/get_height/` both return 404. For a
   URI endpoint the restricted check is part of this comparison, so it runs
   before the body is parsed. `/json_rpc` parses the body first and checks
   when it matches the method name.
6. **Body parse**, then the handler. Failures differ by map:
   - A URI endpoint returns 400 for a bad body, and 500 when the handler
     throws or returns false. Any 500 closes the connection.
   - `/json_rpc` returns HTTP 200 with an error object for a bad body, an
     unknown method and a failed handler. A `method` that is not a string is
     the exception: it throws outside the method map and returns 500.
7. **Handler.** Many `Blockchain` calls take `m_blockchain_lock` on their own.
   Others take no lock, such as `get_current_blockchain_height`,
   `get_block_id_by_height`, `have_tx_keyimges_as_spent` and
   `get_output_distribution`. A handler that combines calls is not atomic
   against a reorg.
8. **Response.** It has no size limit of its own. The soft limit on queued
   bytes (`--rpc-response-soft-limit`, 25 MiB) applies only after the whole
   response is in memory.

An RPC timeout never stops a handler that is already running. Each daemon HTTP
server has two worker threads, so one slow handler removes half its capacity.

**ZMQ** shares none of these steps. One thread serves a `ZMQ_REP` socket with
a 10 MiB frame cap (`net::zmq::max_message_size`) and no authentication, TLS
or per-IP limit. Only the bind address separates trust domains.
`verify_zmq_rpc_bind` refuses a non-loopback bind without
`--confirm-zmq-rpc-external-bind`.

---

## 5. Daemon startup and shutdown

The ordering *is* the contract, and it is expressed as member declaration
order.

**Up:**

1. `main()` parses the command line, then the config file into the same
   `variables_map`. The command line wins because `po::store` keeps the first
   value. `mlog_configure` with the log file comes after both, so earlier
   messages reach only the console.
2. `struct t_internals` (`src/daemon/daemon.cpp`) declares
   `protocol, core, p2p, rpcs, zmq`. **C++ constructs in that order, not in
   the order of the mem-initializer list, which names `core` first.**
   - `t_protocol` is built with a reference to a `t_core` that does not exist
     yet. This is safe only because its constructor and `init(vm)` never use
     the core.
   - `set_p2p_endpoint` and `set_protocol` then link the parts. Until then the
     protocol handler and the core each point at a stub.
3. `t_core`'s constructor does all of core's work, in this order:
   1. `BlockchainLMDB::open`.
   2. `Blockchain::init` adds genesis to an empty DB, loads the compiled-in
      block hashes, and pops top blocks whose version disagrees with the fork
      table.
   3. `tx_memory_pool::init` rebuilds the RAM indices from the stored pool. It
      validates nothing against consensus. Flow 2, step 11 does that later.
   4. `core::update_checkpoints` rolls the chain back when a stored block
      conflicts with a checkpoint.
   5. `miner::init` parses flags. `--start-mining` takes effect only in
      `miner::on_synchronized`.
   6. `drop_alt_blocks` runs unless `--keep-alt-blocks` is set.
4. The P2P, RPC and ZMQ constructors bind their ports. The kernel accepts
   connections from here on, but nothing serves them until `t_daemon::run`.
5. `t_daemon::run` installs the signal handler, starts the RPC servers, then
   ZMQ, then calls `p2p.run()`, which blocks until the node stops. RPC
   therefore serves requests before P2P runs. `check_core_ready` gates the
   answers, not the connections.

**Down:**

1. `node_server::send_stop_signal` stops the payload handler, which stops the
   miner and cancels long `Blockchain` work. It then closes the connections of
   every zone, and stops the io contexts last.
2. `t_daemon::run` stops ZMQ, then the RPC servers.
3. `~t_internals` destroys in reverse order: zmq, rpcs, p2p, core, protocol.
4. **The final durable writes happen in these destructors.**
   - `~t_p2p` stores the peer list, which is otherwise written only on a
     timer.
   - `~t_core` reaches `Blockchain::deinit`, which joins `m_async_pool` before
     `m_db->close()`. That pool runs `store_blockchain`, and
     `BlockchainLMDB::close` is not thread safe.

**Traps.**

- **`t_core::run()` returns true and does nothing.**
- **Commits are not fsynced by default during sync.** The default
  `--db-sync-mode` opens LMDB with `MDB_NOSYNC`. `store_blockchain` then runs
  on `m_async_service` once a byte threshold is pending, so a system crash can
  lose or corrupt recent commits.
  - The mode toggles for the node's whole life. `process_payload_sync_data`
    calls `safesyncmode(false)` for a public peer at least 5 blocks ahead.
    `on_connection_synchronized` and `on_connection_close` call
    `safesyncmode(true)`.
  - A `--db-sync-mode` set by the user disables the toggle.
- **`MFATAL` does not terminate**, because `mlog_configure` sets
  `DisableApplicationAbortOnFatalLog`. `BlockchainLMDB::open` relies on the
  `return` after each `MFATAL`. If a diff drops one, a fatal error becomes a
  warning.
- **An existing DB gets no explicit genesis or nettype check.** The checkpoint
  check in step 3 comes closest. `core::update_checkpoints` skips it off
  mainnet, with `--disable-dns-checkpoints`, and with `--proxy` unless DNS
  leaks are allowed.
- `node_server::init_config` ignores a failed peer-list load. A corrupt
  `p2pstate.bin` gives an empty peer list, not an error.
- **`core::graceful_exit()` only raises `SIGTERM`.** During `core::init` no
  handler is installed yet, so the process dies and no destructor runs.

---

## 6. Initial sync, chain selection and reorganisation

1. **`node_server::connections_maker`** chooses peers from the anchor, white
   and gray lists. It uses seed nodes when the white list is empty or no
   connection succeeds. Seeds are compiled in (`node_server::get_seed_nodes`)
   or come from `--seed-node`. The node does no DNS seed lookup.
2. **`process_payload_sync_data`** takes a public peer's claimed height **at
   face value as the sync target**. It does so when the node lacks the claimed
   top block and the height exceeds the current target.
   - `handle_response_chain_entry` and `handle_response_get_objects` can also
     raise the target.
   - The checks are: height below `CRYPTONOTE_MAX_BLOCK_NUMBER`, fork version,
     pruning seed, and, if we hold the claimed top block, its real height.
   - The node never reads the claimed cumulative difficulty.
   - A Tor or I2P peer never starts a sync and never sets the target. It is
     marked `state_normal` first, and `is_filtered_command` drops its block
     and chain commands.
3. **`handle_response_chain_entry`** drops the peer for an unsolicited reply,
   an empty or oversized id list, or inconsistent heights. Duplicates, a
   known-invalid block after the first id, and a later main-chain id at the
   wrong height also drop it. An unknown first id must be queued at
   `start_height`. The size cap runs before `reserve()`.
   - **It does not check a known first id's height against `start_height`.**
     Code that trusts `start_height` must check it again.
4. **`Blockchain::prevalidate_block_hashes`** compares the ids with the
   compiled-in hash of hashes, one per `HASH_OF_HASHES_STEP` (512) blocks. For
   heights above that table it accepts every id. It is not a general defence.
5. **`request_missing_objects`** reserves a span in `block_queue`, which all
   connections share. `get_span_request` can also take over a span that
   another peer has not delivered. Spans can overlap, so one height can have
   two candidate bodies from different peers.
6. **`handle_response_get_objects`** checks block bodies against **the same
   peer's earlier hash claims**, the request, the parent chain and the
   transaction count. It checks no PoW and no difficulty.
7. **`try_add_next_blocks`** adds spans to the chain. The connection that wins
   `m_sync_lock` with `try_to_lock` processes every peer's spans.
   - **`context` is therefore not the peer that sent the blocks.** Penalties
     must use `span_origin` and `span_connection_id`.
   - `prepare_handle_incoming_blocks` takes `m_incoming_tx_lock` and the
     txpool lock until cleanup, and opens one write batch for the whole span.
     It computes RandomX hashes in parallel, except inside the compiled-in
     hash area.
   - Each block then goes through `make_full_pool_supplement_from_block_entry`
     and `core::handle_incoming_block` (flow 1, step 5). This helper accepts
     pruned transactions when the entry is marked pruned. The tip path never
     does.
   - A block that fails verification drops the peer but commits the blocks
     before it. An exception in `add_block` aborts the whole span.
8. **`Blockchain::handle_alternative_block`** checks in this order: checkpoint
   depth, fork version, timestamp, checkpoint hash, PoW, miner transaction,
   then `ver_non_input_consensus` over the supplement. It then inserts the
   supplement into the **real pool** and stores the block.
   - PoW runs for every alternative block, because `fast_check` does not exist
     on this path. That cost is what makes a deep reorg expensive.
   - The first two checks use the height that the coinbase claims.
     `prevalidate_miner_transaction` ties that claim to the parent's height
     later.
   - Supplement transactions enter as `relay_method::block`, even when no
     reorg follows. The policy checks in flow 2, step 9 do not run for them.
   - `add_tx` runs `check_tx_inputs` on them, but accepts a failure. Inputs
     must pass when the chain switches.
   - A checkpointed block in the alternative chain forces the switch at any
     difficulty.
9. **`switch_to_alternative_blockchain`** pops blocks to the fork point, then
   applies the alternative chain through `handle_block_to_main_chain`.
   - Popped transactions return to the pool as `relay_method::block`, already
     marked verified for the fork. Pruned ones do not return.
   - Applied blocks get an empty supplement. Their transactions come from the
     pool, where step 8 put them.
   - If a block fails, `rollback_blockchain_switching` restores the old chain.
     The failed block and its successors leave the alternative table.
   - Block notifiers fire while each block is applied, and again for every
     applied block at the end. The reorg notifier fires only at the end.

**Facts that correct a common mental model:**

- **There is no in-memory map of alternative chains.** They live in the LMDB
  `alt_blocks` table, which `core::init` empties unless `--keep-alt-blocks`.
- **The daemon has no maximum reorg depth.** Only
  `checkpoints::is_alternative_block_allowed` limits depth, up to the last
  checkpoint at or below the chain height (the tip plus one).
  `m_max_reorg_depth` is a *wallet* setting.
- **The cumulative-difficulty comparison is strict.** An equal alternative
  chain does not win, and the first seen chain stays.
- **`rollback_blockchain_switching` does more than its call-site comment
  says.** It pops the alternative blocks already applied, then adds the
  original chain again. A failure there logs `PANIC!` and leaves the chain
  partly restored.

---

## Three limit regimes on one parser

Three paths reach the same `portable_storage` binary reader with different
count limits. Do not state the P2P numbers as a property of "epee parsing".

| path | object / field / string caps | where |
|------|------------------------------|-------|
| P2P Levin | 8192 / 16384 / 16384 | `default_levin_limits`, `levin_abstract_invoke2.h` |
| wallet parsing a daemon `.bin` response | 196608 each (`65536*3`) | `default_http_bin_limits`, `http_abstract_invoke.h` |
| **daemon parsing a `.bin` request** | **none** | `MAP_URI_AUTO_BIN2` calls `load_t_from_binary` without `limits` |

The caps count objects, fields and strings only. An array of scalars is never
counted.

On the uncapped path, the reader still bounds memory by the bytes that
arrived:

- `read(void*, count)` refuses to read past the buffer.
- `read_ae<T>()` refuses a count above `m_count / ps_min_bytes<T>::strict`
  before `reserve()`.
- `RECURSION_LIMITATION()` stops at 100 nested reader calls, about 33 nested
  objects.
- `MAX_RPC_CONTENT_LENGTH` bounds a daemon RPC body.
