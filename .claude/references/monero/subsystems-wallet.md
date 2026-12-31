# Wallet subsystems

`wallet2` and its three consumers, plus the device abstraction.

**The governing threat model, everywhere in this file:** a user runs a wallet
against a remote node they do not control. The daemon is untrusted and the
keys are in the process. Severity is high because a defect here loses funds or
deanonymises the user directly.

**"Affects the wallet" is not specific enough.** There are three consumers
with different threat models, and a finding real in one is often unreachable
in another. Always name the one you mean.

Checked against master `a9f6afe1d` (2026-12-30).

No FCMP++ or Carrot code is in the wallet on master:
`grep -rli 'fcmp\|carrot' src/wallet src/simplewallet src/device` finds
nothing. That work lives off master.

---

## The three consumers

| | `monero-wallet-rpc` | `wallet_api` / libwallet | `monero-wallet-cli` |
|---|---|---|---|
| driver | an automated client over HTTP | a GUI or mobile app | a human at a terminal |
| errors | JSON-RPC codes in an out-parameter | `status()` / `errorString()` | printed |
| refresh | an idle handler on the one RPC thread | a library-owned background thread | an idle thread |
| human in the loop | **none** | prompts are the GUI's problem | yes, prompts are real |
| keys encrypted in memory | no | no | yes, by default |
| `m_callback` | null | set | set |

- A bug that needs **user interaction** may be unreachable under wallet-rpc. A
  bug in **automatic processing of daemon responses** is worse there, because
  nobody is watching.
- `wallet_api` always has a refresh thread beside caller-driven calls. The CLI
  is concurrent only in commands that skip `LOCK_IDLE_SCOPE()`, such as
  `freeze_thaw`. Wallet-rpc is serial. `errors-and-concurrency.md`, "The
  wallet side", lists the locks.
- `m_callback` is null in wallet-rpc, so `wallet2` must test it before every
  call.

---

## `src/wallet/wallet2.{h,cpp}` — the engine

### Files on disk

- **The keys file and the cache use different keys.** The keys file is JSON
  under a password-derived chacha20 key. The cache key is
  `derive_cache_key(keys_key, config::HASH_KEY_WALLET_CACHE)`.
- **Neither file is authenticated.** There is no MAC. Beyond a parse failure,
  `load_wallet_cache` checks only that map indices fit `m_transfers` and that
  the cached address matches the keys.
- **Each file is replaced atomically, but the pair is not.** `store_to` writes
  a `.new` file and calls `tools::replace_file`. `change_password` rewrites
  the keys file first, so a failed cache write leaves the two under different
  passwords.
- **Saving to a new path is not atomic at all.** `store_to` removes the old
  keys file before it writes the new cache, and writes that cache in place.
- **On POSIX the keys-file lock belongs to the process, not to the
  `wallet2`.** `tools::file_locker` takes it with `fcntl(F_SETLK)`
  (`flock_exnb` in `src/common/util.cpp`). A second `wallet2` in the same
  process can therefore take it too, and closing any descriptor on that inode,
  as `file_locker::~file_locker` does, releases it. Wallet-rpc loses the lock
  this way when `open_wallet` reopens the wallet it already has open
  (`on_open_wallet`, then `set_wallet`). On Windows `file_locker::file_locker`
  opens the file with no sharing, so a second open in the same process fails.
  The wallet side is `wallet2::load`, `lock_keys_file` and `unlock_keys_file`.
- **The cache is written only by the native serializer.** The Boost code loads
  old caches (`WALLET2_BASIC_LOAD_ONLY` in
  `src/wallet/wallet2_basic/wallet2_boost_serialization.h` enforces it). A new
  cache field belongs in the `BEGIN_SERIALIZE_OBJECT` block of
  `tools::wallet2` or in `wallet2_serialization.h`. A field added only to the
  Boost code is lost at the next save.
- `trust-boundaries.md` §8 covers the cache as attacker input, including the
  unencrypted fallback.

### Background sync

With `BackgroundSyncCustomPassword` the wallet keeps `<name>.background` and
`<name>.background.keys` beside the main pair. Their keys derive from
`m_custom_background_key`, so the background password does not open the main
wallet. A diff can break each of these:

- **The background instance must not hold a spend key.** This is the whole
  security property of the feature. `account_base::forget_spend_key` provides
  it in `get_keys_file_data`, `process_background_cache_on_open` and
  `start_background_sync`.
- **`forget_spend_key` clears only the spend key, multisig keys and
  polyseed.** The monero_c seed passphrase needs `forget_monero_c_passphrase`,
  which `get_keys_file_data` calls for the watch-only export but not for the
  background keys file.
- **`start_background_sync` also scrubs `m_cache_key`** in custom-password
  mode, because that key opens the main cache.
- **The background cache is untrusted input when the main wallet opens.**
  `process_background_cache_on_open` parses that second file and replays its
  transactions.
- **A failed replay must not run twice.** `process_background_cache` clears
  `first_refresh_done` before it detaches. Without that, the next open replays
  an emptied set and drops the detached transfers. `wallet2::load` only logs
  the failure.
- **Background-ness is inferred from the keys file.** `load_keys_buf` tries
  the custom background key when the password key yields neither known format.
  Success sets `m_is_background_wallet` and `m_background_syncing`.
- **A background wallet cannot change settings or the password.**
  `wallet2::rewrite` and `change_password` throw.
- **Missing background files are recreated, not reported.** Anyone who can
  delete them can force that path.

### Refresh

`flows.md` §3 traces the steps and lists what the daemon is trusted for. The
contracts a diff can break:

- **There is no proof-of-work check anywhere in the wallet.** Chained
  `prev_id` values prove only that the node's story is self-consistent.
- **A scanned block's id must be recomputed from its blob.**
  `parse_block_round` does this. Below the refresh start height there is no
  blob: `fast_refresh` stores the daemon's own hashes, and `trim_hashchain`
  can refill one.
- **`process_new_blockchain_entry` only appends.** It checks
  `height == m_blockchain.size()` before it processes any transaction.
- **A block's output-index lists are checked before any state changes.**
  `process_parsed_blocks` calls `check_output_indices` on every transaction
  before it handles a reorg or records a transfer.
- **An invalid output is skipped, never thrown on.** `scan_output` sets
  `tx_scan_info.error` and callers must test it. A throw there lets any sender
  stall every later refresh of the recipient's wallet.
- **A reorg deeper than `m_max_reorg_depth` aborts the refresh** with
  `error::reorg_depth_error` instead of detaching.
- **`handle_reorg` must lower `m_skip_to_height`.** Otherwise the wallet skips
  the replacement blocks.
- **Every transfer has a `m_pub_keys` entry**, and a `m_key_images` entry when
  its key image is known and not partial. `detach_blockchain` throws if either
  is missing.
- **`should_skip_block` trusts the block timestamp only without a Polyseed.**
  With one, only the two height limits decide.
- **Tx blobs are not matched to the block's `tx_hashes` in this path.** Only
  the count is checked. `scan_tx` does compare the hash.
- **`m_global_output_index` is the daemon's word.** Scanning uses it to match
  other rings (`m_uses`, background sync). Spending uses it for ring offsets.
- **`process_new_transaction` calls `exit(1)`** on "Consistency failure in
  amounts received", so a library function ends the host process.

### Spending

`privacy-and-network.md` owns the decoy and ring rules for `get_outs`.

- **Change must go to an address the wallet owns.** `wallet2::sanity_check`
  enforces it for transactions the wallet builds. It does not run on loaded
  transaction sets; `pending_tx_validation` covers those.
- **`tx_construction_data` serializes flags under the name `use_rct`.** The
  byte holds `_use_rct` and `_use_view_tags`; the member `use_rct` is a plain
  `bool`.
- **`gamma_picker` keeps `rct_offsets` by reference.** The vector must outlive
  the picker.
- **Light-wallet mode is gone.** `WalletImpl::init` still takes `lightWallet`
  and ignores it.

### Multisig nonces

- **A nonce is used once.** `get_multisig_k` finds it by `L = k*G`, hands it
  out and wipes it in place.
- **The wipe leaves a zero entry.** The loop's
  `if (k == rct::zero()) continue` is what stops that entry being used as a
  nonce.
- **Nonces live in two places.** `import_multisig` copies
  `transfer_details::m_multisig_k` into the unserialized
  `m_multisig_rescan_k`, so the triggered rescan can restore them.
  `get_multisig_k` wipes both, and `refresh` wipes the copy at its end. A
  third copy, or a skipped wipe, reuses a nonce.
- **The erasure must be on disk before the txset leaves.**
  `clear_multisig_k_and_store` wipes the nonces of every spent transfer and
  calls `store()`. `save_multisig_tx` and `sign_multisig_tx` call it before
  they return.

### Daemon error text

An untrusted daemon's `status` string must not reach the user verbatim. Most
sites pass `get_rpc_status(m_trusted_daemon, res.status)`. List the others
with
`grep -n 'THROW_ON_RPC_RESPONSE_ERROR' src/wallet/wallet2.cpp | grep -v get_rpc_status`.
The known hits:

- `get_tx_for_proof` is a false hit. The filter is on the next line.
- The two `_GENERIC` sites in `import_key_images` pass raw `res.status`. An
  untrusted daemon does not reach them; see "Every key-image import with
  `check_spent` needs a trusted daemon" in `refutations.md`.
- The `get_transaction_pool_hashes.bin` and `get_txpool_backlog` sites pass no
  status.

Three paths lie outside that grep. `interpret_rpc_response` in
`simplewallet.cpp` hands raw status to the console. `node_rpc_proxy.cpp`
returns raw `res.status` as its error string; its callers in `wallet2.cpp`
filter or drop it, and a new caller must too. `WalletImpl` passes
`wallet_rpc_error::to_string()` to `setStatusError` in its two transaction
builders. That text is already filtered, but includes the request field.

### Traps

- **`wallet2::encrypt_keys(key)` leaves the view key in plaintext.** It
  encrypts everything, then calls `decrypt_viewkey`.
- **Only the CLI encrypts its keys in memory.** `setup_keys` requires
  `AskPasswordToDecrypt`, not `m_unattended` and not `m_watch_only`.
  Wallet-rpc and `WalletImpl` pass `unattended` as true.
- **Without a `wallet_keys_unlocker`, a CLI code path reads ciphertext as the
  spend key and does not fail.** Anything derived from that key must be
  computed earlier. `setup_keys` calls `get_ringdb_key` first for this reason.
- **`wallet2::sign` cannot make an unverifiable signature.** It throws unless
  the key derives to the requested address, so a watch-only wallet cannot
  "sign" with a zero spend key.
- **CLI output can reach the log file.** `success_msg_writer` also writes to
  the `msgwriter` log category. Tx keys and the `prepare_multisig` message,
  which holds the private view key, use `unlogged_success_msg_writer`. Seeds
  and secret keys use `write_secret`.
- **The two programs log differently by default.** `monero-wallet-cli` logs
  nothing without `--log-level` or `set_log`, even if `MONERO_LOGS` is set.
  `monero-wallet-rpc` logs by default.
- **`wallet2` is not thread-safe.** `errors-and-concurrency.md` says what
  `m_daemon_rpc_mutex` does and does not cover.

### `node_rpc_proxy.cpp` and `ringdb.cpp`

- **`NodeRPCProxy` can serve stale values.** Height and `get_info` data last
  30 seconds, and the fee estimate lasts one height. Version, hard-fork and
  earliest-height data last until `invalidate()`.
- **Three automatic paths write a ring, and the last write wins.** `get_outs`
  writes before the user confirms, `commit_tx` before relay, and
  `process_outgoing` for each mined transaction that spends a wallet key
  image. The user can also write one with `set_ring` (CLI and Wallet API).
- **A ring outlives a failed relay.** `commit_tx` records it first, so a
  rebuild reuses the ring the daemon has already seen.
- **A reorg does not clean the ringdb.** If the output's global index moves,
  the stored ring lacks the real output. `get_outs` then warns, does not
  request the real output, and normally throws until `unset_ring`.
- **An empty ring means "not found".** `ringdb::get_rings` returns true with
  one entry per key image and throws only on LMDB or decode errors.
  `wallet2::get_rings` turns those throws into `false`.

### `pending_tx_validation.{h,cpp}`

This is the check on transactions that came from outside.
`trust-boundaries.md` §6 lists its callers.

- **The pending-tx checks compare against `m_transfers`**, the account keys
  and each other. They always cover the construction data's inputs, amounts
  and change. Outputs are recomputed only when `redacted` is false. Key images
  and ring offsets are compared only with `expect_imported_key_images` or a
  key-image resolver. Read the arguments at each call.
- **On a cold wallet that is consistency, not truth.** `sign_tx` first loads
  the transfers from the same unsigned set, and `import_outputs` sets their
  `m_mask` to a placeholder the check skips. A false input amount or mask
  yields a transaction the network rejects.
- **`sanity_check_unsigned_tx_set` takes no `m_transfers`.** It also requires
  valid ring member keys for non-RCT transactions, because legacy ring signing
  aborts on an invalid one.
- **The header lists what cannot be checked:** URL destinations,
  `tx_construction_data::extra` against the final `tx_extra`, and `mixRing`.
- **A multisig wallet is refused** by `sign_tx`, `parse_tx_from_str` and both
  `import_outputs` overloads. Multisig sets have their own functions.
- **In `commit_tx` the check does not gate the relay.** It only decides
  whether to record the rings. A failure is logged at `MINFO` and the
  transaction is still sent.

---

## `src/wallet/wallet_rpc_server.*` — `monero-wallet-rpc`

**Wallet lifetime.** One network thread serves all requests. `stop_refresh()`
is the exception: a signal or service thread calls it, and it dereferences
`m_wallet`. `set_wallet` and `stop` wait for it before they delete the wallet.
Code that replaces or deletes `m_wallet` in any other way is a use-after-free.

**Startup order.** `wallet_rpc_server::init` binds the listener before any
wallet is loaded. A generated login is written to
`monero-wallet-rpc.<port>.login` only after the bind succeeds.

**Authorisation** is HTTP digest auth plus a coarse `--restricted-rpc` mode.
**There is no central table**: a new handler is unrestricted unless it says
otherwise. The gate takes three forms, and a grep for one misses the others:

- a literal `if (m_restricted)` return;
- `CHECK_IF_RESTRICTED_BACKGROUND_SYNCING()`. The similar
  `CHECK_IF_BACKGROUND_SYNCING()` does **not** test the restricted mode;
- `PRE_VALIDATE_BACKGROUND_SYNC()`, in the three background-sync handlers.

`on_get_transfer_by_txid` and `on_get_transfers` stay open in restricted mode
and skip only the daemon pool query.

**Traps.**

- **`get_tx_key` and `check_tx_key` are not blocked in restricted mode**,
  while `query_key` is.
- **`on_set_daemon` lets an authenticated client choose any daemon and set
  `trusted`.** The setting also applies to wallets opened later.
- **`on_relay_tx` deserializes a full `pending_tx` from client hex** and
  passes it to `commit_tx`, which relays it even when validation fails.
- **A missing request field keeps its default**, so the handler must validate
  every field (`errors-and-concurrency.md`). A handler that returns false
  without setting `er` sends error code 0.
- **An unfinished multisig wallet must not show an address.** Handlers use
  `CHECK_MULTISIG_READY()` or `get_address_if_ready`. `get_subaddress_as_str`
  returns an empty string, but `account_base::get_public_address_str` has no
  such check.
- **Command-type names collide with the daemon's.** `COMMAND_RPC_GET_HEIGHT`
  and `COMMAND_RPC_START_MINING` exist in `tools::wallet_rpc` and in
  `cryptonote`.
- **There is no wallet-RPC fuzz target.** `tests/fuzz/fuzz_rpc` covers the
  daemon only. Other targets in `tests/fuzz/` call `wallet2` directly.
- **Any change to `wallet_rpc_server_commands_defs.h` must bump
  `WALLET_RPC_VERSION_MINOR`**, or MAJOR if it is incompatible. A new method
  needs a wrapper in `utils/python-rpc/framework/wallet.py`, or the
  `check_missing_rpc_methods` test fails.

---

## `src/wallet/api/` — `wallet_api` / libwallet

- **`wallet2_api.h` must include only the standard library.** It is the one
  installed header, and a GUI compiles against it without Monero, Boost or
  epee headers.
- **No exception may cross the API.** `wallet2` throws, and each public method
  must catch and store the error in `m_status` and `m_errorString`.
- **`status()` and `errorString()` lock separately.** Only
  `statusWithErrorString()` reads both atomically.
- **`pauseRefresh()` does not wait for a refresh in progress.**
  `createTransactionMultDest` calls it anyway, and
  `createSweepUnmixableTransaction` does not even do that. Only
  `LOCK_REFRESH()` excludes the refresh thread. `errors-and-concurrency.md`
  covers the row containers.
- **`setListener` is unsynchronised**, as its TODO says.
- **`doInit` trusts the daemon if `Utils::isAddressLocal` says so.** A change
  to that predicate changes the trust posture of every GUI user.
- **`checkBackgroundSync()` returns true when the operation must be refused.**
  A new method that needs the spend key, or writes user data, needs it.
- **`use_ssl` is accepted and never read.**
- **`m_password` is a plain `std::string`**, returned by `getPassword()` and
  never wiped.
- **The API has no dispose call for what `loadUnsignedTx` returns.**
  `disposeTransaction` accepts only a `PendingTransaction`.
- `Wallet2CallbackImpl`, the GUI notification bridge, is defined in
  `wallet.cpp`.

---

## `src/simplewallet/` and `src/mnemonics/`

**The prompts are the control.** The CLI is the only consumer where "the user
would notice" can hold, and only if the prompt is shown. A flow that batches
or automates past a prompt removes that defence.

**`src/mnemonics/` is not only word lists.** `src/mnemonics/polyseed/` is a
second seed scheme with its own key derivation:

- `data::generate_secret_key` turns a seed and a passphrase into the spend
  key. `pbkdf2.c` is injected into libpolyseed as its KDF.
- **`words_to_bytes_ex` decides Polyseed or legacy from the phrase.** It tries
  Polyseed first. Any Polyseed error except a wrong word count rejects the
  phrase without trying the legacy decoder.
- **The passphrase has two meanings.** For an encrypted seed it decrypts the
  seed, after NFKD normalisation in `polyseed_crypt`. For an unencrypted seed
  it is a legacy seed offset: `cryptonote::decrypt_key` gets the raw bytes,
  with no normalisation.
- Monero never creates an encrypted Polyseed. It only restores them.

---

## `src/device/` and `src/device_trezor/`

The review question is not whether the device is correct but **what the host
can convince it to do**: which values the device derives or verifies itself,
and which it accepts from the host. Key derivation, output indices and change
detection are where a host-supplied value does damage.

**Device objects are shared by the whole process.** `hw::get_device` returns
one object per device name from a global registry, so two wallets share it.
`process_parsed_blocks` calls `generate_key_derivation` on it from pool
threads without the device lock. A device implementation that becomes stateful
must allow for both.

---

## Multisig, from the wallet side

The arithmetic lives in `src/multisig/` (see `subsystems-crypto.md`). The
wallet has no message transport: participants exchange blobs outside it, and
`wallet2` parses what they import.

The security question here is **authentication of configuration**. Can a
participant, or someone posing as one, alter the signer set, their addresses
or the threshold? Would the others notice? That depends on a confirmation
being shown, so name the consumer.

`multisig_nofn_fast_noninteractive_setup` skips the round that proves every
signer finished setup. Funds sent to that address are stuck if one did not.
