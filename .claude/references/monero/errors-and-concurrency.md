# Errors and concurrency

Two dimensions where a wrong assumption produces a confident, wrong
conclusion. Read part 1 before you judge a failure path. Read part 2 before
you call anything a race or a deadlock.

Checked against master `a9f6afe1d` (2026-12-30).

---

# Part 1: error reporting

**Identify the directory's dialect before you judge its error handling.** No
convention wins across the tree.

| convention | where it rules |
|---|---|
| `bool` return plus out-param; the reason is **logged, not returned** | `cryptonote_basic`, `cryptonote_core`, `cryptonote_protocol`, `p2p`, most of `rpc` |
| typed exceptions from `tools::error` | `src/wallet` (not `api/`) |
| `DB_EXCEPTION` via `throw0` / `throw1` | `src/blockchain_db` |
| `std::runtime_error` via `CHECK_AND_ASSERT_THROW_MES` | `multisig`, `fcmp_pp`, `device_trezor`, and `ringct` *construction*. `device_trezor` also throws its own `exc::` types, which derive from `std::exception` only |
| `bool` with a catch-all that turns any exception into `false` | `ringct` *verification* (`verRct*` in `rctSigs.cpp`) |
| `expect<T>` with `std::error_code` | `src/common`, `src/net`, `src/lmdb`, `src/rpc/zmq_*`, address parsing in `src/p2p` |
| `boost::system::error_code` | the SOCKS and I2P SAM clients in `src/net` |
| `bool` plus a sticky status object | `src/wallet/api` |
| `int` status across the Rust FFI (`0` ok, negative error) | `fcmp_pp_rust/src/lib.rs`; the C++ wrappers throw through `CHECK_FFI_RES`. `fcmp_pp_verify` returns `bool`. `fcmp_pp_verify_input_new` catches and returns `nullptr` |
| process exit, no channel at all | `src/crypto` (`local_abort`), a Rust panic |

`src/crypto/crypto.cpp` is mixed. Most functions return `bool`. The tx-proof
generators and `unbiased_hash_to_ec` throw `std::runtime_error`.
`generate_ring_signature` calls `local_abort` on an invalid key image or ring
member.

**Two paths end the process, and no `catch` stops them.** Judge either one as
a crash when remote input reaches it.

- A Rust panic or integer overflow aborts, because `fcmp_pp_rust/Cargo.toml`
  sets `panic = "abort"` and `overflow-checks = true` in both profiles. This
  covers the `monero-oxide` crates it pins. On new Rust code, ask which
  indexing, `unwrap`, `expect` or arithmetic an input can reach.
- `local_abort` calls `_exit(1)` in release builds (`NDEBUG`) and `abort()`
  otherwise. `_exit` leaves no core dump and runs no destructors. The
  `VARIANT1_CHECK` macro in `slow-hash.c` also calls `_exit(1)`, when the
  hashed blob is shorter than 43 bytes.

## Grep lies about error handling

- **`grep 'throw '` finds about a quarter of the raise sites in `src/`.** The
  rest are inside `CHECK_AND_ASSERT_THROW_MES`, `THROW_WALLET_EXCEPTION[_IF]`,
  `THROW_ON_RPC_RESPONSE_ERROR`, `throw0` / `throw1`, `CHECK_FFI_RES` and
  `MONERO_THROW`. A hunk with no `throw` token can still throw.
- **`grep 'catch'` misses the clauses behind `TRY_ENTRY()` /
  `CATCH_ENTRY*(...)`.** Each `CATCH_ENTRY*` hides two. `net_peerlist.h`,
  `portable_storage*` and `abstract_tcp_server2.inl` use them most.
- **`grep 'return'` misses the early returns** in the assert macros,
  `MONERO_PRECOND`, `MONERO_CHECK`, `CHECK_CORE_READY` and
  `RETURN_ON_RPC_RESPONSE_ERROR` (six per use).
- **The compiler does not report a discarded `bool` error return.** Only the
  I2P SAM code (`src/net/i2p_sam.h` and two functions in `src/p2p/net_node.*`)
  uses `[[nodiscard]]`.

## The specific traps

- **The second argument of `CHECK_AND_ASSERT_MES` is a *return value*, not a
  boolean.** Reading `false` there as "assert this is false" inverts the
  logic. When a function's return type changes, every such value in its body
  converts silently.
- **Exception hierarchies do not share the base you would guess.**
  - `DB_EXCEPTION` derives from `std::exception`. A
    `catch (const std::runtime_error&)` around a DB call catches nothing.
  - Most of `tools::error` derives from `std::logic_error` through
    `wallet_logic_error`. A `catch (const std::runtime_error&)` gets only
    `wallet_internal_error` and a few multisig and password types.
  - `CHECK_AND_ASSERT_THROW_MES` throws a plain `std::runtime_error`. Errors
    from ringct, multisig and many `src/wallet` checks are therefore outside
    `tools::error`. `wallet_rpc_server::handle_rpc_exception` gives them the
    generic error code.
- **Return polarity is not uniform.** In `node_rpc_proxy.cpp` an **engaged**
  `boost::optional<std::string>` is the *error*, even when the string is
  empty. `WalletImpl::checkBackgroundSync` returns **true when the caller must
  refuse**. Elsewhere `boost::optional` is an ordinary "maybe".
- **In an RPC handler, `return true` does not mean success.**
  `CHECK_CORE_READY` sets `res.status = CORE_RPC_STATUS_BUSY` and returns
  true.
- **The HTTP client helpers do not look at `res.status`.** `invoke_http_json`
  returns true for any HTTP 200 whose body parses. `invoke_http_json_rpc` also
  fails on a non-zero `error.code` or a non-empty `error.message`. A caller
  must check `status` itself.
- **Most `wallet2` daemon calls check `status` with
  `THROW_ON_RPC_RESPONSE_ERROR`, but not all.** `get_current_hard_fork` tests
  it by hand. `get_tx_entries`, `check_reserve_proof` and `unset_ring` test
  only the bool and the number of entries. The macro treats an empty `status`
  as "no connection".
- **A daemon JSON-RPC handler that fails without filling `error_resp` sends
  `{"error":{"code":0,"message":""}}`.** `MAP_JON_RPC_WE[_IF]` does this when
  the handler throws and when it returns false. That object passes the error
  test in `invoke_http_json_rpc`, so the client sees a default result. Plain
  `MAP_JON_RPC` sends `-32603` instead.
- **The epee KV map reports almost no failure.** On a new RPC or P2P field,
  state where the field is validated.
  - `KV_SERIALIZE_N` discards the bool and `END_KV_SERIALIZE_MAP()` returns
    true. A missing scalar or object keeps its old value. A missing container
    is emptied.
  - A blob field of the wrong size keeps its default. A POD container blob
    whose size is not a multiple of the element leaves the container empty.
  - A scalar sent where a container belongs is ignored.
  - A scalar with a type or range that does not fit throws, and so does an
    array sent for a scalar.
  - Malformed binary framing throws inside `throwable_buffer_reader`.
    `portable_storage::load_from_binary` catches that and returns false.
- **`expect<T>::operator*` and `operator->` only `assert()`.** Dereferencing
  an errored `expect` is undefined in a release build. `.value()` is the form
  that throws.
- **Levin return codes differ between notifications and invokes**
  (`levin_protocol_handler_async.h`). After a *notification*, a negative code
  closes the connection and any other code is ignored. The
  `cryptonote_protocol` handlers return `1` for success although `LEVIN_OK` is
  `0`. After an *invoke* (handshake, timed sync, ping), the code goes to the
  peer and does not close the connection.
- **An exception in a P2P handler does not crash the node.** In a notify
  handler it drops the peer, so evaluate it as a disconnect or eclipse
  surface. In an invoke handler the peer gets `-4` and stays connected.
  - `END_INVOKE_MAP2` turns a `std::exception` into
    `LEVIN_ERROR_CONNECTION_TIMEDOUT` (`-4`).
  - `connection<T>::handle_read` wraps `handle_recv` in
    `CATCH_ENTRY_SWALLOW_EX` and shuts the connection down.
  - `boosted_tcp_server::worker_thread` catches what escapes an asio handler
    or timer, logs it, and runs the `io_context` again.
  - An exception on another thread has no such net. `Blockchain`'s
    `m_async_pool` thread runs a bare `io_context::run`.

## Swallowed errors

**Read the lines after an empty `catch`, not only inside it.** Most empty
catches in `src/` are deliberate. They guard a best-effort side effect or a
destructor, or they fall back on a flag set inside the `try`. The defect is
code after the block that assumes the `try` succeeded.

- `LockedTXN` (`locked_txn.h`) swallows by design. `commit()` and `abort()`
  only log an exception from the batch call. When a batch is already active it
  does nothing, so its `abort()` rolls back nothing.
- `parse_tx_extra` returns false on a malformed field and keeps every field
  parsed before it. Callers that discard the bool rely on that, some with the
  comment `// ok if partially parsed`.
- `epee::scope_guard` and `epee::unique_scope_guard` destructors swallow what
  the action throws. `unique_scope_guard::reset()` runs the action now and
  lets it throw. `release()` disarms it.
- Search block and tx verdicts by the misspelling **`m_verifivation_failed`**.

---

# Part 2: concurrency

## The threads that exist

In a running daemon:

| thread(s) | created in |
|---|---|
| **10** P2P workers, shared by **every** zone: Tor and I2P zones use the public zone's `io_context` | `node_server::run` |
| peers logger | `node_server::run` |
| **2** threads **per RPC server**; `--rpc-restricted-bind-port` adds a second server | `t_rpc::run` in `src/daemon/rpc.h` |
| one ZMQ thread | `ZmqServer::run` |
| one Blockchain async thread; it runs `store_blockchain` | `Blockchain::init` |
| shared compute pool | `threadpool::create` |
| I/O pool of 7 threads, started by the first `load_txt_records_from_dns` call | `threadpool::getInstanceForIO` |
| miner threads, which call `core::handle_block_found`, and the background miner | `src/cryptonote_basic/miner.cpp` |
| RandomX dataset threads, detached, started when the main seed hash changes | `rx_set_main_seedhash` in `rx-slow-hash.c` |
| one thread per download, a stop watchdog, console and stdin threads | `download_async`, `t_daemon::run`, `console_handler.h` |

- **The console calls `core_rpc_server` handlers in-process.** It uses the
  first server object, at the same time as that server's own threads.
- **The periodic P2P work has no thread of its own.** `idle_worker`, with
  `connections_maker` and the DNS blocklist lookup, and the protocol's
  `on_idle` are timers on the 10 workers. A blocking call there holds one of
  them.

In a wallet: the `wallet_api` refresh thread, the simplewallet idle and signal
threads, the Trezor live-refresh thread, and the same compute pool.
**`monero-wallet-rpc` runs exactly one network thread** (`run(1, true)` in
`wallet_rpc_server::run`), which also runs auto-refresh. A signal handler and
a log-reopen thread exist beside it.

## Lock order: search for "Order of locking"

`Blockchain::prepare_handle_incoming_blocks` states it:

```
// Order of locking must be:
//  m_incoming_tx_lock (optional)
//  m_tx_pool lock
//  blockchain lock
//
//  Something which takes the blockchain lock may never take the txpool lock
//  if it has not provably taken the txpool lock earlier
```

**Grepping the mutex names misses the cross acquisitions.** The pool locks the
`Blockchain` object (`CRITICAL_REGION_LOCAL1(m_blockchain)`), and `Blockchain`
calls `m_tx_pool.lock()`. Search for those forms as well as
`m_blockchain_lock` and `m_transactions_lock`.

**Three resources stay held across function boundaries.**
`core::prepare_handle_incoming_blocks` takes `m_incoming_tx_lock`. The
`Blockchain` function of the same name takes the txpool lock and opens the
LMDB batch. Only `cleanup_handle_incoming_blocks` releases them.

- A new early return between the two leaks both locks and the open batch in
  `core::handle_block_found` and `blockchain_import`, which pair them by hand.
- `try_add_next_blocks` and `core::handle_single_incoming_block` (fluffy
  blocks) pair them with a scope guard. An early return after the guard is
  safe.
- `core::prepare_handle_incoming_blocks` cleans up itself when it fails.
- While `batch_start` returns false, both `Blockchain::prepare_handle_*`
  functions release the blockchain and txpool locks, sleep, and retake them.
  `m_incoming_tx_lock` stays held. State read before that loop can be stale
  after it.

Other rules:

- `Blockchain::add_new_block` takes txpool, then blockchain.
- `handle_alternative_block` takes the txpool lock **while it holds the
  blockchain lock**, the reverse order. It is safe because its callers already
  hold the txpool lock (`add_new_block`, and
  `switch_to_alternative_blockchain` below it). A new caller can break that.
- `Blockchain::reset_and_set_genesis_block` also has the reverse order. Only
  `core_tests` reaches it.
- Inside the pool: `m_transactions_lock`, then `m_blockchain`, then
  `LockedTXN`.
- `m_invalid_blocks_lock` and `m_difficulty_lock` are leaves.
  `have_block_unlocked` reads `m_invalid_blocks` without the blockchain lock,
  and `get_difficulty_for_next_block` reads its cache without it. Both are by
  design.
- Some `Blockchain` and pool methods that take no lock say so in a `WARNING`
  comment (`get_tail_id()`, `get_block_id_by_height`,
  `tx_memory_pool::have_tx`). Many others say nothing, so read the body. Two
  such calls in a row can see two chain states.
- Block notifiers run under `m_blockchain_lock`. The txpool notifier runs
  under `m_txpool_notifier_mutex`, a plain `std::mutex`. A callback that
  registers a notifier or waits on another thread can deadlock.

In the protocol handler:

- `m_sync_lock` is **always** taken with `boost::try_to_lock`. It means "one
  thread adds blocks at a time". One site holds `m_check_span_queue_mutex`,
  which the block adder takes in `cleanup_on_exit`. A blocking acquire there
  would deadlock.
- **Nothing under `m_check_span_queue_mutex` may call a core path that takes
  the txpool lock or `m_incoming_tx_lock`**, except the block adder itself in
  `cleanup_on_exit`. Grep "If any of the functions below acquire" for the
  comment. A call that takes only `m_blockchain_lock` is not that hazard,
  because the block adder does not hold that lock between `prepare` and
  `cleanup`. Other threads do hold it across a batch of their own
  (`pop_blocks`, the pool).
- `request_manager` has one recursive mutex, a leaf, and sends nothing under
  it. **Only the connection's own strand may put a request in flight.** The
  idle loop sets a flag and calls `request_callback`; `on_callback` then calls
  `fly_available_requests`. Doing it from the idle loop would race
  `cancel_peer_requests`.
- `m_connection_stats[peer]` in `request_manager` creates an entry on access.
  A call for a peer after `remove_peer` brings its state back. Nothing does
  this today, because no handler runs after `on_connection_close`.

In the node: `m_host_fails_score_lock`, then `m_blocked_hosts_lock`, then
levin's `m_connects_lock` or the peerlist's `m_peerlist_lock` (`add_host_fail`
calls `block_host`). `m_conn_fails_cache_lock` is a leaf.

## `epee::critical_section` is recursive, but the macro takes any mutex

`epee::critical_section` is `boost::recursive_mutex`. **Locking it twice on
one thread is intended**, so that alone is not a finding.
`CRITICAL_REGION_LOCAL` deduces the lock type, so it also accepts a plain
`boost::mutex`, where a second lock deadlocks. Check the member's declared
type (`m_used_stripe_peers_mutex` in `net_node.h` and `m_sync_lock` are
plain).

## `m_blockchain_lock` is a shared lock

`Blockchain::m_blockchain_lock` is a `tools::recursive_shared_mutex`
(`src/common/recursive_shared_mutex.h`). `RLOCK` takes it shared. `RWLOCK`,
`CRITICAL_REGION_*` and `Blockchain::lock` take it exclusive.

- **Shared then exclusive on one thread throws** `std::runtime_error`
  ("upgrading shared to exclusive is not supported"). Every other nesting is
  allowed. So an `RLOCK` function that reaches an exclusive one, or a pool
  function that locks the `Blockchain` object, is a finding.
- **Readers run at the same time.** A function under `RLOCK` that writes a
  member, even a `mutable` cache, needs another lock.
- **Ownership is per thread, and a waiting writer blocks new readers.** A
  thread that holds it shared can deadlock if it waits for a pool job that
  also takes it.

## epee networking: strands and `m_state.lock`

Each connection has **two** strands, and they do not exclude each other.
`m_strand` orders socket operations. `connection_basic::strand_` orders
`handle_recv` and `handle_qued_callback`, so one connection runs at most one
protocol handler at a time. The next read starts only after `handle_recv`
returns.

- **`m_state.lock` protects the connection state, not a strand.** Every
  handler takes it, and so do `send`, `close` and `request_callback` on
  outside threads. The write queue belongs to it. A lambda posted to
  `m_strand` that reads the queue without the lock is a race.
- **`cancel_handler` releases `m_state.lock` around `release_protocol()`.**
  State can change inside `interrupt()` and `terminate()`. Code after either
  call must read it again.
- **Teardown that closes the socket must run on `m_strand`.** A composed
  `async_write` cannot be cancelled. `terminate_async` posts `terminate`
  there. Once the connection stops, the releases of `wait_init` and
  `wait_callback` go there too. A new path from `strand_` to
  `state_status_check`, `terminate` or `on_terminating` can close the socket
  under a write.
- **TLS operations are posted to `m_strand`; plaintext operations start on the
  calling thread** under `m_state.lock`. A change tested without TLS can still
  race with it.
- `send()` never waits. Over the queue limit it calls `terminate_async` and
  returns false.
- `close(true)` waits up to five seconds for the teardown. Calling it from
  `handle_recv` stalls, because the teardown waits for that handler.

**Not everything about a connection runs on its strand.**

- An invoke callback runs on `strand_` only when the response arrives. On
  timeout it runs from a timer with no strand. On teardown it runs from
  `release_protocol`. When the send fails it runs on the caller's thread,
  before the invoke returns. It fires at most once, and never when the
  connection id is unknown. Its error path can run beside a handler of the
  same connection.
- `foreach_connection` and `for_connection` run the callback on the caller's
  thread, without `m_connects_lock` and outside the strand. A comment in
  `levin_notify.cpp` still says a lock serializes them. The callback can touch
  a context while that connection's handler does.
- `on_connection_close` runs on the thread that drops the last `shared_ptr`,
  from `~async_protocol_handler`. Exceptions there are swallowed. **No handler
  or callback for that connection runs after it**, because each one holds a
  reference.
- `m_connects` can lose the connection earlier, in `close()` or
  `delete_connections`. A failed lookup by id does not mean that
  `on_connection_close` has run.
- `delete_connections` keeps every locked `shared_ptr` until it releases
  `m_connects_lock`. Dropping the last one inside the loop would re-enter
  `del_connection` and invalidate the iterator.

## Dandelion++ state is confined to a strand

In `levin_notify.cpp`, `zone::map`, `fluffing`, `flush_callbacks` and
`contexts` belong to `zone::strand`, and each noise channel has its own. No
mutex protects them. The mutators check `running_in_this_thread()` with
`assert`, which release builds drop. Access from outside is a race that no
release build reports.

`notify::on_connection_close` uses `boost::asio::post`, not `dispatch`. That
keeps the cleanup behind a handshake registration that is already queued. A
change to `dispatch` can let a dead connection stay in `contexts`.

## The threadpool does not guarantee a worker thread

Any submitted job can run on the calling thread. Do not reason from "this runs
on a worker" about reentrancy, thread-local state or LMDB transactions.

- **`submit` runs a non-leaf job inline** when a pool job submits it, or when
  every thread is busy with work queued. An exception from an inline job
  propagates to the submitter, not to the waiter.
- **A leaf job (`leaf == true`) is always queued, and `submit` throws inside
  it.** Code that itself submits throws when it runs as a leaf job
  (`CurveTrees::outputs_to_leaves`, `hash_children_chunks`).
- **Declare what a job captures by reference before the waiter.**
  `waiter::~waiter` waits for the jobs. An early return or a throw destroys
  anything declared after the waiter while jobs still write to it.
- **`waiter::wait()` also runs jobs that other submitters queued.** A caller
  that holds a lock runs their code under it.
- **A queued job's exception is dropped.** `wait()` only returns false, so a
  discarded `wait()` result hides the failure.

## LMDB

- **The writer thread is recorded and checked.** `batch_start` and
  `block_wtxn_start` set `m_writer`. Commit, stop and abort throw on any other
  thread.
- **On the writer thread, a read uses the open write transaction** and sees
  uncommitted data (`block_rtxn_start`). A pool job runs on another thread, so
  it does not see the batch.
- **A resize waits for every read transaction to end.** It spins on
  `creation_gate` and `num_active_txns`. An early return or a throw between
  `prevent_new_txns()` and `allow_new_txns()` leaves the gate set, and every
  later transaction spins forever. `do_resize` and `lmdb_resized` both have a
  `throw0` in that window.
- **That barrier covers only threads counted in `num_active_txns`.**
  - `lmdb_resized` runs when another process grew the file. It waits at the
    gate while its caller is still counted, so two threads that both get
    `MDB_MAP_RESIZED` wait for each other.
  - `need_resize`, `do_resize` and `sync` read the mapped meta page with no
    count. `m_synchronization_lock` keeps `do_resize` apart from
    `store_blockchain`, but `lmdb_resized` does not take it.
- **Waiting for `m_blockchain_lock` inside a read transaction can deadlock.**
  `prepare_handle_incoming_blocks` holds the lock while `batch_start` resizes.
  Look for a `for_blocks_range` or `for_all_*` callback that calls a locking
  `Blockchain` method. The callback in `core::get_coinbase_tx_sum` reads
  through `get_db()` for this reason. Taking the lock first is safe.
- **Nested reads on one thread do not deadlock.** `mdb_txn_safe` skips the
  gate when `num_active_txns_per_thread != 0`.
- Starting a write transaction resets the thread's own read transaction. Do
  not start one inside a `for_all_*` callback. The pool collects ids there and
  removes them after the loop.

## The wallet side

**`wallet2` is not thread-safe.** `m_daemon_rpc_mutex` serializes only the
HTTP client. It protects none of `m_transfers`, `m_blockchain` or the
subaddress table. `NodeRPCProxy` releases it before it writes its own cache.
The front end must serialize:

- **simplewallet**: `LOCK_IDLE_SCOPE()`, also inside `SCOPED_WALLET_UNLOCK()`,
  excludes the idle refresh. **Not every handler takes it.** `show_transfer`,
  `freeze_thaw`, `address_book` and `set_tx_note` run beside a refresh.
  `m_idle_mutex` is a plain mutex, so nesting the macro deadlocks.
- **wallet-rpc**: one network thread. Only `stop_refresh` reaches the wallet
  from another thread. `m_teardown`, `m_wallet_swap_active` and
  `m_stop_refresh_active` keep it off a wallet that is being deleted.
- **`wallet_api` is the one consumer with real concurrency.** `doRefresh`
  holds `m_refreshMutex2`. Outside it, only the background-sync calls take
  that mutex (`LOCK_REFRESH()`).
  - `pauseRefresh()` does not wait for a refresh in flight, so
    `createTransactionMultDest` can run beside one.
  - `AddressBookImpl`, `SubaddressImpl` and `SubaddressAccountImpl` rebuild
    their rows with no mutex.
  - `TransactionHistoryImpl` locks its vector, but `refresh` deletes the
    `TransactionInfo*` objects it handed out.

`wallet2::process_parsed_blocks` calls `hwdev` from pool jobs **without** the
`hw::device` lock that `process_new_transaction` takes. Most Ledger commands
lock themselves (`AUTO_LOCK_CMD`), so the buffers stay consistent.
`genCommitmentMask` does not, and relies on the caller's device lock. `reset`
does not either; only `connect` calls it. The outer lock protects the device
*mode* across several commands.

## Before calling something a race

1. **Can two threads reach the state at once?** Look for a lock, a strand or
   the refresh cycle that already orders them. If the operation *is*
   serialized, an attacker's write to it is deterministic, which changes the
   severity.
2. **If it is concurrent, what does the attacker control about the timing?**
