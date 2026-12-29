# Wallet subsystems

`wallet2` and its three consumers, plus the device abstraction.

**The governing threat model, everywhere in this file:** a user runs a wallet
against a remote node they do not control. The daemon is untrusted and the
keys are in the process. Severity is high because a defect here loses funds or
deanonymises the user directly.

**"Affects the wallet" is not specific enough.** There are three consumers with
different threat models, and a finding real in one is often
unreachable in another. Always name the one you mean.

Verified against master `ef78ff3d` (2026-11-13).

No FCMP++ or Carrot code is in the wallet on master: `grep -rli 'fcmp\|carrot' src/wallet src/simplewallet src/device`
finds nothing. Wallet-side FCMP++/Carrot work lives off master.

---

## The three consumers

| | `monero-wallet-rpc` | `wallet_api` / libwallet | `monero-wallet-cli` |
|---|---|---|---|
| built from | `src/wallet/wallet_rpc_server.cpp` | `src/wallet/api/` | `src/simplewallet/` |
| driver | an automated client over HTTP | a GUI or mobile app | a human at a terminal |
| errors | JSON-RPC codes in an out-parameter | `status()` / `errorString()` | printed |
| refresh | a 200 ms idle handler on the one RPC thread | a library-owned background thread | an idle thread under `LOCK_IDLE_SCOPE()` |
| human in the loop | **none** | prompts are the GUI's problem | yes, prompts are real |

Consequences worth carrying:

- Anything that **requires user interaction to trigger** may be unreachable
  under wallet-rpc — but anything that **processes daemon responses
  automatically** is *worse* there, because nobody is watching.
- `wallet_api` is the only consumer with **concurrent** access to
  `wallet2`: a background refresh runs alongside caller-driven calls. State
  that the CLI touches serially can be touched concurrently there.
- `wallet_api` is `EXCLUDE_FROM_ALL`, so a default build does not produce
  it; it is built only when named as a target or pulled in by a dependent
  (`libwallet_api_tests`, added only under `BUILD_GUI_DEPS`, default OFF).

---

## `src/wallet/wallet2.{h,cpp}` — the engine

About 16k lines (`wc -l src/wallet/wallet2.cpp`) in one translation unit. It
owns the account keys, a hashchain of block ids, the `m_transfers` output
set, the payment and transfer maps, the subaddress table; it drives refresh,
builds and signs transactions, and persists two files.

**Two files, two keys.** The keys file is JSON under a password-derived
chacha20 key; the cache file is monero binary serialization under
`derive_cache_key(keys_key, config::HASH_KEY_WALLET_CACHE)` — deliberately not
the same key. Both are written to a temporary file and moved into place with
`tools::replace_file` (`store_keys_file_data`; `store_to` when saving to the
current file), so saving to the current file is atomic. Saving to a new path
is not: `store_to` writes the cache straight to the target and removes the old
keys file before the cache is written. **Neither is authenticated**: chacha20
with a random IV and no MAC; on parse failure the load paths fall back
through legacy schemes (chacha8, and for the cache a key derived directly from
the secret keys). Tampering is detected only by the deserializer
failing.

**Background sync makes it four files and two key hierarchies.** Three modes
-- `BackgroundSyncOff`, `BackgroundSyncReusePassword`,
`BackgroundSyncCustomPassword`, declared in
`src/wallet/wallet2_basic/wallet2_types.h` and re-exported in `tools::wallet2`
-- are parsed from `"off"`, `"reuse-wallet-password"` and `"custom-background-password"` by
`background_sync_type_from_str`, which throws `std::logic_error` on anything
else. In the custom-password mode the wallet keeps `<name>.background` and
`<name>.background.keys` alongside the main pair
(`wallet2::make_background_wallet_file_name`,
`wallet2::make_background_keys_file_name` in `src/wallet/wallet2.cpp`),
encrypted under keys derived from `m_custom_background_key` (itself
`derive_cache_key(<password key>, HASH_KEY_BACKGROUND_KEYS_FILE)` in
`get_custom_background_key`; the cache uses a further
`derive_cache_key(..., HASH_KEY_BACKGROUND_CACHE)` in `wallet2::get_cache_key`),
so the password that opens the background cache is deliberately not the wallet
password.

Five things follow, and a diff can break each of them:

- **The background instance must not hold a spend key.** A separate `wallet2`
  is built in `process_background_cache_on_open` with `m_is_background_wallet
  = true` and `account.forget_spend_key()` (the same call is in
  `get_keys_file_data` when writing the background keys file, and in
  `start_background_sync` on the main account). That call is the entire
  security property of the feature; anything that lets a background
  instance keep or re-derive the spend key defeats it outright. It clears
  the spend key, multisig keys and polyseed only: the monero_c seed
  passphrase (`m_monero_c_passphrase`) is wiped by
  `forget_monero_c_passphrase`, which `get_keys_file_data` calls for the
  watch-only export but not for the background keys file.
- **The background cache is untrusted input on the main wallet's open path.**
  `process_background_cache_on_open` loads and merges it when a
  normal wallet is opened, so "the user opened their wallet" reaches a
  deserializer over a second, separately-encrypted file. Everything true of
  the main cache as an attack surface is true of this one.
- **Background-ness is inferred from the keys file.** In `wallet2::load_keys_buf`,
  if the password key yields neither the JSON nor the v0 format, the custom
  background key is tried and, if that parses, the wallet opens with
  `m_is_background_wallet` and `m_background_syncing` set.
- **Settings cannot be changed from a background wallet.**
  `THROW_WALLET_EXCEPTION_IF(m_background_syncing || m_is_background_wallet,
  ... "cannot change wallet settings from background wallet")` in
  `wallet2::rewrite`.
- **A missing background file is recreated, not treated as an error**
  (`process_background_cache_on_open`, under "If the background wallet files
  don't exist, recreate them"). A path that recreates on absence is a path
  an attacker can force by deleting.

**Refresh** is traced step by step in `flows.md` §3. The load-bearing summary:
the wallet recomputes every block id from the blob and chains `prev_id`, but
**there is no proof-of-work check anywhere in the wallet** — chaining proves
internal consistency of whatever the node made up. Ownership is decided purely
by local key material, and a received amount is only accepted if the
ECDH-decrypted `(amount, mask)` reopens the Pedersen commitment.

**Invariants worth testing a diff against.**

- The wallet must never take a block id from the daemon; `parsed_block.hash`
  is always the output of `parse_and_validate_block_from_blob` over the blob.
- `process_new_blockchain_entry` only ever appends —
  `height == m_blockchain.size()` is asserted before any transaction is
  processed.
- A reorg deeper than `m_max_reorg_depth` (default 100) aborts the refresh with
  `error::reorg_depth_error` rather than detaching.
- Every `m_transfers` entry with `m_key_image_known` and not
  `m_key_image_partial` has a matching
  `m_key_images` entry and every entry has a matching `m_pub_keys` entry;
  `detach_blockchain` throws if either lookup fails.
- A ring's real member must come back from `/get_outs.bin` with the wallet's
  own stored public key **and** recomputed commitment **and**
  `unlocked == true`.
- Every decoy must be in the main subgroup — both the one-time key and the
  commitment (`rct::isInMainSubgroup` in `tx_add_fake_output`).
- The per-ring `outputs` list must be **sorted by index** before the request
  leaves the wallet; the real pick order lives only in local state.
- Change must go to an address the wallet owns — `sanity_check` throws
  otherwise.
- Multisig nonces are wiped after a single use — `memwipe` under the comment
  "CRITICAL: a nonce may only be used once!" in `wallet2::get_multisig_k`.
  Nonces live in two places. The persisted one is
  `transfer_details::m_multisig_k`, a plain `std::vector<rct::key>` declared
  in `src/wallet/wallet2_basic/wallet2_types.h`. The second is the
  in-memory, unserialized `wallet2::m_multisig_rescan_k`, which
  `import_multisig` fills with a copy of every transfer's `m_multisig_k` so
  `update_multisig_rescan_info` can reinstall them after the rescan it
  triggers; `refresh` wipes and clears it at the end. `get_multisig_k` wipes
  the matching entry in both, so a change that adds a third copy, or skips
  the `m_multisig_rescan_k` wipe, lets a nonce be handed out twice.
  `wallet2::get_multisig_k` walks
  `m_transfers[idx].m_multisig_k`,
  matches a nonce by its `L = k*G`, hands it out and wipes it in place.
  Two consequences a diff can break. The wipe **leaves a zero entry in the
  vector rather than erasing it**, so the loop's `if (k == rct::zero())
  continue` is what stops a spent nonce being reused — a rewrite that drops
  that test reuses nonces. And `clear_multisig_k_and_store` wipes
  and clears the nonces of every transfer the txset spends and calls
  `store()` under the comment "Must succeed before any
  txset produced with these nonces is exposed", so a change that lets the
  txset out before the store lands is a real finding.
- Daemon error text is mostly not surfaced verbatim when the daemon is
  untrusted — most RPC error sites pass
  `get_rpc_status(m_trusted_daemon, res.status)`. **Not every site does.** In
  `src/wallet/wallet2.cpp`:
  - `wallet2::import_key_images` (its `is_key_image_spent` and
    `gettransactions` calls) uses `THROW_ON_RPC_RESPONSE_ERROR_GENERIC`
    (`src/wallet/wallet_errors.h`), which puts raw `res.status` into
    `wallet_generic_rpc_error::what()`. Not reachable from an untrusted
    daemon; see "Every key-image import with `check_spent` needs a trusted
    daemon" in `refutations.md`.
  - `get_num_rct_outputs` (`get_output_histogram`) passes raw
    `resp_t.status` to `error::get_histogram_error`, which keeps it out of
    `what()`; it appears only in `to_string()`, which `throw_wallet_ex` logs.
    Nothing calls `wallet2::get_num_rct_outputs`
    (`git grep -n get_num_rct_outputs -- src tests contrib`).
  - `to_string()` is not only logged: `WalletImpl::createTransactionMultDest`
    and `WalletImpl::createSweepUnmixableTransaction`
    (`src/wallet/api/wallet.cpp`) catch `wallet_rpc_error` and pass
    `e.to_string()`, request field included, to `setStatusError`, which the
    `wallet_api` caller reads.
  - The `get_transaction_pool_hashes.bin` and `get_txpool_backlog` sites
    pass no status at all (`error::get_tx_pool_error` carries none).

  Outside `wallet2.cpp`, `src/wallet/node_rpc_proxy.cpp` returns raw
  `res.status` as its error string. Find candidates with
  `grep -n 'THROW_ON_RPC_RESPONSE_ERROR' src/wallet/wallet2.cpp | grep -v get_rpc_status`;
  a new site that copies one of these inherits the leak.

**Traps.**

- **`THROW_WALLET_EXCEPTION_IF` is a bare `if (cond) { … }`** with no
  `do { } while(0)` wrapper — unlike `THROW_WALLET_EXCEPTION`, which has one.
  Under an outer `if`, a following `else` fails to compile; without the `;`
  it binds to the macro's hidden `if`.
- **`wallet2::encrypt_keys(key)` leaves the view key in plaintext.** It calls
  `account_base::encrypt_keys` (XOR of spend, view, multisig keys, polyseed
  and passphrase with a chacha20 keystream) and then `decrypt_viewkey` to undo
  the view-key part; `wallet2::decrypt_keys` does the reverse. Both first call
  `verify_password_with_cached_key`. The names describe the spend key only.
- **Only attended wallets encrypt their keys in memory.** `wallet2::setup_keys`
  encrypts when `m_ask_password == AskPasswordToDecrypt && !m_unattended &&
  !m_watch_only`. simplewallet passes `unattended` as `false`.
  `monero-wallet-rpc` and `WalletImpl` (the API the GUI uses) pass `true`, so
  their spend keys stay in plaintext. In an attended wallet, code that reads
  the spend key without a `wallet_keys_unlocker` gets ciphertext and does not
  fail. `setup_keys` calls `get_ringdb_key` before it encrypts for that reason:
  the first call caches a key derived from the secret keys.
- **simplewallet output can reach the log file.** `success_msg_writer` also
  writes to the `msgwriter` log category; `tools::unlogged_success_msg_writer`
  (`src/common/scoped_message_writer.h`) does not, and is used for multisig
  info and tx keys. Seeds go through `write_secret` straight to the stdout
  descriptor, and `set_log_command_arguments(false)` keeps command arguments
  out of debug logs. A new secret printed with `success_msg_writer` is logged.
  `monero-wallet-cli` writes no log at the default level (`wallet_args::main`
  calls `mlog_set_categories("")` when `--log-level` is unset and
  `log_to_console` is false, overriding `MONERO_LOGS`), so for the CLI that
  needs `--log-level` or `set_log`;
  `monero-wallet-rpc` passes `log_to_console = true` and logs by default.
- **`wallet2::sign` throws** unless the key for the requested address and
  `signature_type` derives to that address's public key, so a watch-only
  wallet cannot produce an unverifiable spend-key signature.
- **`hashchain::size()` is a height, not a container size** — it returns
  `m_blockchain.size() + m_offset`, and `operator[]` subtracts the offset.
- **`m_global_output_index` comes from the daemon and is stored unverified.**
  Scanning uses it only to match other transactions' ring members against
  owned outputs (`m_uses`, background sync); spending uses it to build ring
  offsets.
- **In the main refresh path the daemon's tx blobs are never checked against
  the block's `tx_hashes`.** The txid recorded on a `transfer_details` comes
  from the block header; the contents come from a separate blob.
- **`should_skip_block` gates scanning on the daemon-supplied block
  timestamp.**
- **`exit(1)` in `wallet2::process_new_transaction`** on the received-amount
  consistency check ("Consistency failure in amounts received") — a library
  function that terminates the host process.
- Most of `wallet2.cpp` before `namespace tools` opens is **two anonymous
  namespaces** (the large one starts with `struct options`); a helper you
  cannot find is probably in there.
- `src/wallet/wallet2_basic/CMakeLists.txt` contains **nothing but a licence
  header** — there is no target; the headers reach the build another way.
- Two independent version numbers govern the cache: `VERSION_FIELD(2)` in the
  native serializer (the `BEGIN_SERIALIZE_OBJECT` block of `tools::wallet2`
  in `src/wallet/wallet2.h`, after `MAGIC_FIELD("monero wallet cache")`) and
  `BOOST_CLASS_VERSION(tools::wallet2, 31)` (same file), plus
  per-struct Boost versions on the nested types. They are bumped independently
  and a field added to one path is not automatically carried by the other, so
  ask which serializer a new cache field is reachable through: the Boost path
  is the `serialize(t_archive &a, const unsigned int ver)` member of
  `tools::wallet2` in `wallet2.h` plus the nested types in
  `src/wallet/wallet2_basic/wallet2_boost_serialization.h`, and the native one
  is the `VERSION_FIELD` block of `wallet2.h` plus
  `src/wallet/wallet2_basic/wallet2_serialization.h`. A field present in
  one and absent from the other reads back default-constructed after a
  round-trip through the other, which is how a wallet silently loses state.
- `tx_construction_data`'s serialized `use_rct` field is a **bitfield carrying
  construction flags** (enum `construction_flags_`: `_use_rct = 1<<0`,
  `_use_view_tags = 1<<1`) under a boolean-sounding name; the in-memory
  `use_rct` member is a plain `bool`.
- `gamma_picker` holds `const std::vector<uint64_t> &rct_offsets` **by
  reference**.
- **MyMonero / light-wallet support is gone.** `light_wallet` appears zero
  times in `wallet2.{h,cpp}`; older write-ups describing it no longer apply.
- `wallet2` is **not internally thread-safe.** Its only per-instance mutex,
  `m_daemon_rpc_mutex`, serialises the HTTP client only: `NodeRPCProxy`
  writes its cached fields after releasing it (see the wallet side of
  `errors-and-concurrency.md`). Of the wallet state it guards only
  `m_pool_info_query_time`
  (`reset_pool_info_query_time`, `pull_blocks`, `update_pool_state`). The
  static `default_daemon_address_lock` guards only the process-wide default
  daemon address.

**Neighbours.** `node_rpc_proxy.cpp` is the caching daemon boundary for scalars
(height, fees, hard forks): height and `get_info` are re-fetched after 30
seconds, the fee estimate per height, and the version and hard-fork data only
after `invalidate()`. `ringdb.cpp` is a separate
LMDB store of rings keyed by the chacha-encrypted key image, so re-spending an
output reuses its ring. Three paths write it, and the last write wins:
`wallet2::get_outs` (`set_rings`) before the user confirms, `wallet2::commit_tx`
before relay, and `wallet2::process_outgoing` for each mined transaction that
spends a wallet key image. `wallet2::detach_blockchain` removes nothing from it,
so after a reorg moves an output's global index, its stored ring can lack the
real output (`own_found` in `get_outs`). `get_outs` then only warns, adds the
real output, and saves a ring that can be one member too large, which the next
`get_outs` refuses. `ringdb::get_rings` does not stop at a missing key
image: its `MDB_NOTFOUND` branch does `all_outs.emplace_back(); continue;`, so
it returns true with one entry per key image (empty = not found) and throws on
LMDB or decode errors. Callers treat empty as absent — `ringdb::get_ring` via
`all_outs.front().empty()`, `wallet2::get_outs` via `!all_outs[i].empty()`
when filling `existing_rings` — and `wallet2::get_rings` turns any exception
into `false`. `wallet2::commit_tx` records the rings (`add_rings`) **before**
relaying when `sanity_check_pending_tx` passes, so a ring sent to a daemon is reused on rebuild even if the relay
failed.

**`pending_tx_validation.{h,cpp}`** (`namespace tools::wallet`) is the
consistency check for transactions the wallet did not just build itself:
`sanity_check_unsigned_tx_set` (offline signing input, from
`parse_unsigned_tx_from_str` and `sign_tx`), `sanity_check_pending_tx` /
`sanity_check_pending_tx_set` (signed and multisig sets, via the `wallet2`
wrappers of the same names in `parse_tx_from_str`, `parse_multisig_tx_from_str`, `load_multisig_tx`,
`sign_multisig_tx`, `cold_sign_tx`, `make_multisig_tx_set`), and
`check_consistent_ins_outs` across a set. The pending-tx checks re-derive
input amounts, commitments, key images, ring members and destinations
against `m_transfers` and the account keys, and require non-zero change to
go to the sender. `sanity_check_unsigned_tx_set` takes no `m_transfers`, and
in `wallet2::sign_tx` the later `m_transfers` checks run after
`import_outputs` has loaded the transfers from the same unsigned set.
`sign_tx`, `parse_tx_from_str` and both `import_outputs` overloads refuse a
multisig wallet (`m_multisig`). Its
header states what it cannot check: URL destinations,
`tx_construction_data::extra` versus the final `tx_extra`, and `mixRing`
on deserialized txs. The destination gap is wider than URLs:
`sanity_check_pending_tx` skips the address comparison for any
`tx_destination_entry::original` that does not parse, including a valid
address with an extra byte (its `if (parsed_info)` branch in
`src/wallet/pending_tx_validation.cpp` has no `else`). Signing prompts derive
the address from `addr`, but history displays print `original` through
`tx_destination_entry::address` (`src/cryptonote_core/cryptonote_tx_utils.h`;
`git grep -n '\.address(m_wallet' -- src` lists the history callers).
In `commit_tx` the check runs only to decide whether
to record rings; a failure is logged at `MINFO` and **the transaction is
still relayed**.

---

## `src/wallet/wallet_rpc_server.*` — `monero-wallet-rpc`

About a hundred method names dispatched by a macro-generated `else if` chain
onto slightly fewer handlers (a few handlers serve two names); count them with
`grep -c 'MAP_JON_RPC_WE' src/wallet/wallet_rpc_server.h`. `main()` is at the
bottom of `wallet_rpc_server.cpp`.

**Threading.** `http_server_impl_base::run(1, true)` — **exactly one network
thread**, under an explicit comment. The only cross-thread callers are
`stop_refresh()` and `send_stop_signal()`, from the signal handler that
`t_daemon::run` installs and from `t_daemon::stop`; `stop_refresh()` touches only the `std::atomic`
members declared in `wallet_rpc_server.h` and, guarded by them, the
`m_wallet` pointer (`m_wallet->shutdown()`). Off Windows, `t_daemon::run` also
installs a `SIGUSR1` handler that only sets an atomic; a polling thread
calls `mlog_reopen`.

**Startup order.** In `t_daemon::run`, `wrpc->init` (which binds the
listener) runs before any wallet is loaded, and a generated RPC login is
written to `monero-wallet-rpc.<port>.login` only after the bind succeeds.

**Body size.** `m_max_content_length = MAX_RPC_CONTENT_LENGTH * 100` — the
wallet RPC accepts **100 MB** request bodies where the daemon accepts 1 MB.

**Authorisation** is HTTP digest auth in epee plus a coarse `--restricted-rpc`
allowlist, expressed **only as per-handler early returns — there is no central
table**. In `src/wallet/wallet_rpc_server.cpp` the gate takes three forms,
and a grep for any one of them misses the others:
- a literal `if (m_restricted)` return in the handler;
- `CHECK_IF_RESTRICTED_BACKGROUND_SYNCING()`, which expands to
  `CHECK_IF_RESTRICTED_BACKGROUND_SYNCING_BASE(true)` and tests
  `check_restricted && m_restricted` (e.g. `on_set_attribute`,
  `on_tag_accounts`); `CHECK_IF_BACKGROUND_SYNCING()` is the same macro with
  the restricted check off;
- `PRE_VALIDATE_BACKGROUND_SYNC()`, used by the three background-sync
  handlers, which has its own literal `if (m_restricted)`.

Two handlers skip only the daemon pool query in restricted mode:
`on_get_transfer_by_txid` (`if (!m_restricted)`) and `on_get_transfers`
(`if (req.refresh_pool && !m_restricted)`; `refresh_pool` defaults to true
and `false` returns the cached pool view). A new handler is unrestricted unless it says otherwise.

**Traps.**

- **A missing request field is not an error.** `KV_SERIALIZE` discards the
  serializer's return, so an absent JSON key leaves the value-initialised
  default. Every field needs a validity check in the handler.
- **A JSON string is not accepted where a `uint64_t` is declared.** epee has
  no string-to-integer coercion: such a field hits the generic
  `convert_to_integral<from, to, false>` in
  `contrib/epee/include/storages/portable_storage_val_converters.h`, which
  calls `ASSERT_AND_THROW_WRONG_CONVERSION()`; the throw is caught by the
  plain `try`/`catch` in `BEGIN_KV_SERIALIZE_MAP`'s `load()`
  (`contrib/epee/include/serialization/keyvalue_serialization.h`, reached
  via `PREPARE_OBJECTS_FROM_JSON` in
  `contrib/epee/include/net/http_server_handlers_map2.h`) and the request is
  rejected.
- A handler that returns false without setting `er.code` produces
  `{"error":{"code":0,…}}`; an escaping `std::exception` produces
  `{"error":{"code":0,"message":""}}`.
- **`get_tx_key` and `check_tx_key` are not blocked in restricted mode**, while
  `query_key` is.
- **`on_set_daemon` lets an authenticated client point the wallet at an
  arbitrary daemon and set `trusted`.**
- **`on_relay_tx` deserializes a full `tools::wallet2::pending_tx` from
  client-supplied hex** with the monero binary archive, inside a bare
  `catch(...) {}`, and passes it to `commit_tx`, which relays it whether or
  not `sanity_check_pending_tx` passes (see `pending_tx_validation` above).
- Command-type names collide with the daemon's: `COMMAND_RPC_GET_HEIGHT` and
  `COMMAND_RPC_START_MINING` exist in both `tools::wallet_rpc` and
  `cryptonote`.
- `tests/fuzz/fuzz_rpc` targets the **daemon** only — `core_rpc_server`
  (`fuzz_rpc.cpp`) and the ZMQ publisher `zmq_pub` (`fuzz_zmq.cpp`). There
  is no wallet-RPC fuzz target. The `wallet2` fuzz targets in `tests/fuzz/` are
  `cold-outputs.cpp` (`import_outputs_from_str`), `cold-transaction.cpp`
  (`sign_tx`), `signature.cpp` (`verify`), `multisig_tx.cpp`
  (`load_multisig_tx`) and `multisig_info.cpp` (`import_multisig`).
- `WALLET_RPC_VERSION_MINOR` (`#define` in
  `src/wallet/wallet_rpc_server_commands_defs.h`) must be bumped on **any**
  change to that file; MAJOR bumps reset it.
- Every dispatch-table method name must have a wrapper in
  `utils/python-rpc/framework/wallet.py` or the `check_missing_rpc_methods`
  test fails.

---

## `src/wallet/api/` — `wallet_api` / libwallet

An exception-free, pointer-based façade over `wallet2` in `namespace Monero`.
Only `wallet2_api.h` is installed, and it deliberately includes **no Monero,
Boost or epee headers** — a GUI can compile against it with just the standard
library. Do not add an include there.

**Errors do not propagate as exceptions.** Every public method must be
noexcept-in-practice: `wallet2` throws, the API catches and stores into
`m_status` / `m_errorString` behind `m_statusMutex`. `status()` and
`errorString()` are **two separate lock acquisitions**; only
`statusWithErrorString()` reads them atomically.

**Concurrency is the distinguishing risk.** `WalletImpl` owns a background
refresh thread; `doRefresh` takes `m_refreshMutex2`, and the `LOCK_REFRESH()`
macro brackets caller-driven work. But:

- `pauseRefresh()` **does not wait** for an in-flight refresh — it clears an
  atomic flag, and the source says `// TODO synchronize access`.
- `createTransactionMultDest` brackets its work with
  `pauseRefresh()`/`startRefresh()`; its sibling
  `createSweepUnmixableTransaction` does **neither**.
- Several row containers (`AddressBookImpl`, `SubaddressImpl`,
  `SubaddressAccountImpl`) delete and rebuild their rows with **no mutex at
  all**. `TransactionHistoryImpl` has one, but it protects the vector, not the
  `TransactionInfo*` objects it hands out and later deletes.
- `setListener` carries `// TODO thread synchronization;`.

**Trust.** `doInit` sets `trustedDaemon` purely from
`Utils::isAddressLocal(daemon_address)`. Changing that predicate silently
changes the trust posture of every GUI user.

**Traps.** `Wallet2CallbackImpl` — the whole GUI notification bridge — is
*defined* in `wallet.cpp` and only forward-declared in `wallet.h`. There are
two unrelated `Wallet::init` functions (a static logging bootstrap and an
instance daemon binding). `tr(x)` is defined as `(x)` here — as in
simplewallet, nothing is translated. `m_password` is a plain `std::string`
member, exposed verbatim by `getPassword()`, never wiped. `loadUnsignedTx`
returns a heap pointer the API gives no disposal method for. `use_ssl` is
forwarded and then never read.

**`checkBackgroundSync()`** guards every call site found by
`grep -n 'checkBackgroundSync(' src/wallet/api/wallet.cpp` — every operation that needs
spend keys or would corrupt the background cache. A new spend-adjacent method
needs it.

---

## `src/simplewallet/` and `src/mnemonics/`

`simplewallet.cpp` is about 12k lines (`wc -l`): the command table, argument parsing, and the
confirmation prompts. The prompts are the point — this is the only consumer
where "the user would notice" is a real control, and it is only a control if
the prompt is actually shown. A flow that batches or automates past a prompt
turns that defence into nothing. `tr()` here is a **no-op**, as in
`wallet_api`: `simple_wallet::tr` (`src/simplewallet/simplewallet.h`) calls
`i18n_translate` (`src/common/i18n.h`), which returns its argument unchanged.
There is no `translations` directory
(`git ls-files | grep -i -E 'i18n|translat'` lists only `src/common/i18n.h`),
so rewording a `tr()` string cannot lose a translation.

`LOCK_IDLE_SCOPE()` (defined at the top of `simplewallet.cpp`) is what
serialises the idle refresh thread against user commands — `wallet2` does
nothing itself.

`src/mnemonics/` is the electrum-style seed: one header per language (each
~1700 lines of word list), plus `electrum-words.cpp` for the checksum and
language detection. The word lists dominate the directory's line count and are
data, not logic — but they are no longer all of it.

**`src/mnemonics/polyseed/` is a second, independent seed scheme with its own
key derivation**, and it is logic: a C++ wrapper over libpolyseed
(`polyseed.cpp`, `data::generate_secret_key` and `data::keygen`), a
PBKDF2-HMAC-SHA256 implementation injected as the polyseed KDF (`pbkdf2.c`,
`crypto_pbkdf2_sha256`), and utf8proc normalisation of user phrases and of
the passphrase of an *encrypted* seed: `polyseed_crypt`
(`external/polyseed/src/polyseed.c`) applies NFKD before PBKDF2. For an
unencrypted seed, `data::generate_secret_key` skips `crypt()` and passes the
raw passphrase bytes to `cryptonote::decrypt_key`, with no normalisation.
Monero core calls `crypt()` only on that copy, so it never creates an
encrypted polyseed. `src/CMakeLists.txt` adds `mnemonics/polyseed` (target
`polyseed_wrapper`), which `mnemonics` links publicly.
`electrum-words.cpp` also has `words_to_bytes_ex`
(`crypto::ElectrumWords::words_to_bytes_ex`), which decides polyseed versus legacy
from an arbitrary phrase, and `normalize_mnemonic`. A reviewer who reads this
directory as word lists and a checksum will walk straight past a live
key-derivation path.

---

## `src/device/` and `src/device_trezor/`

The abstraction between wallet logic and an external signer.

`hw::device` (`src/device/device.hpp`) is a large pure-virtual interface —
key derivation, subaddress derivation, scalar and point operations, key
images, and the transaction-signing protocol. `device_type` is
`SOFTWARE = 0`, `LEDGER = 1`, `TREZOR = 2`, and `device_protocol_t` is
`PROTOCOL_DEFAULT` / `PROTOCOL_PROXY` (Ledger) / `PROTOCOL_COLD` (Trezor).

Implementations: `device_default.{hpp,cpp}` (software — the default, and what
`account_keys::m_device` points at unless the account was created against a
device), `device_ledger.cpp` (about 2.5k lines, over `device_io_hid`), and
`src/device_trezor/` (protobuf transport, gated by `USE_DEVICE_TREZOR`).

Devices are found through a **registry**: `hw::get_device(descriptor)` over a
process-wide `device_registry` that is `new`ed into a function-local static and
cleared by `atexit`.

**The review question for anything here** is not whether the device is
correct, but **what the host can convince it to do**: which values the device
derives or verifies itself, and which it accepts from the host. Key
derivation, output-index handling and change detection are where a host-supplied
value does damage.

**The Ledger host code logs raw device traffic at debug level.** In
`src/device/device_ledger.cpp`, `apdu_verbose` defaults to true, so
`device_ledger::logCMD` and `device_ledger::logRESP` print every command and
reply under the `device.ledger` category. `logRESP` redacts by a list of
instructions: `INS_GET_KEY` replies other than the public-key form, and
`INS_GET_CHACHA8_PREKEY`. A new device command that returns a plaintext secret
must be added to that list, or the secret reaches the log file at log level 2
and above (`get_default_categories` in `contrib/epee/src/mlog.cpp` maps levels
to categories).

**A concurrency note that spans this and `wallet2`:** `process_parsed_blocks`
calls `hwdev.generate_key_derivation` from several threadpool threads
**without** holding the `hw::device` lock, unlike `process_new_transaction`,
which takes `boost::unique_lock<hw::device>` around its own derivation and
around each `scan_output` call.
Any change that makes a device implementation stateful has to reckon with
that.

---

## Multisig, from the wallet side

The arithmetic lives in `src/multisig/` (see `subsystems-crypto.md`). What
lives here is the transport: `src/wallet/message_store.{h,cpp}` and
`message_transporter.{h,cpp}` move key-exchange and signing messages between
participants.

The security question is almost never the arithmetic — it is
**authentication of configuration**: whether a participant, or someone
impersonating one, can alter the signer set, their addresses, or the
threshold, and whether the other participants would notice. And "would notice"
depends on a confirmation actually being shown, which brings you back to which
of the three consumers you are talking about.
