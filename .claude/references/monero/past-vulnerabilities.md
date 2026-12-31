# Past vulnerabilities in Monero's node and wallet

> Nothing in this resource is intended to express any opinions for any audit firms. Please review their source documents for their own words. Summaries here may not fully cover the nuances of their opinions and observations.

Real bugs that shipped in `monero-project/monero`, and a few from adjacent
projects. Each entry leads with the guard a pull request could remove. Then it
says what broke without it, and which diff shape brings it back.

Checked against master `a9f6afe1d` (2026-12-30). Where the tree disagrees with
this file, the tree wins.

## Three patterns that recur

- **The guard is on one path and not its sibling.** Examples: additional tx
  keys, Wallet API offline signing, the reserve-proof key-image check, the ZMQ
  copy of `get_output_distribution`. When a diff adds a path, look for the old
  path's guard.
- **The guard runs after the work it guards.** Examples: the `grace_blocks`
  bound, the wallet storing an output before decoding it, mempool insertion
  before PoW.
- **The fix lists routes instead of stating the invariant.** The first
  tx-pubkey fix fell to a variant for this reason.

## Wallet accounting and `tx_extra` parsing

The sender writes `tx_extra` and the encrypted amounts (`ecdhInfo`). Consensus
does not require `tx_extra` fields to be unique or canonical, and it never
decodes `ecdhInfo`. The wallet decides what it received from both.

### One output credited several times (2018, HackerOne #364904, #377592, #379049)

**Guard.** `wallet2::process_new_transaction` declares
`std::deque<bool> output_found` outside its loop over tx pubkeys.
`wallet2::check_acc_out_precomp_once` takes one flag from it and never
recognises an output twice, whichever key matched. Additional pubkeys are read
only when `pk_index == 1`. The inline derivations and the ones from
`wallet2::cache_tx_data` feed the same calls.

A second guard handles a one-time key already in `m_pub_keys`. Its "received
output ignored" branch subtracts the amount from `tx_money_got_in_outs`. The
transaction can still leave a payment row, with amount 0.

**Without it.** A sender listed one tx pubkey N times and `m_payments`
credited N deposits, which exchanges pay out from. The first fix deduplicated
primary pubkeys only. An additional (subaddress) pubkey equal to the real key
then matched the output again.

**Comes back if a PR**

- calls `check_acc_out_precomp` instead of `check_acc_out_precomp_once` on a
  scanning path;
- declares `output_found` inside the per-pubkey loop, or reads additional
  pubkeys on every iteration;
- adds a key source (a `tx_extra` field, an ephemeral key, a cached
  derivation) that skips `output_found`;
- deduplicates by key instead of by output, which also breaks honest sends of
  several outputs to one subaddress;
- writes `m_payments` from a total that misses the "received output ignored"
  subtraction.

### Wallet decoded amounts from RingCT data in coinbase transactions (2019)

**Guard.** Coinbase amounts are in the clear. `wallet2::scan_output` takes a
`miner_tx` flag and skips `tools::decodeRct` when it is set.
`wallet2::import_key_images` does the same with `is_coinbase()`. In consensus,
`Blockchain::prevalidate_miner_transaction` requires `RCTTypeNull` in v2
coinbase from `HF_VERSION_REJECT_SIGS_IN_COINBASE`.

**Without it.** A miner set the clear amount to 0, added RingCT data, and
chose the amount the wallet recorded.

**Comes back if a PR** decodes a coinbase amount from anything but
`vout.amount`, drops `miner_tx` on a scanning path, or relaxes the
`RCTTypeNull` rule without a wallet-side equivalent.

### Malformed `ecdhInfo` makes the wallet unable to sweep (2019, HackerOne #506496)

**Guard.** `wallet2::scan_output` decodes the amount before it records
anything. A zero or overflowing amount logs "Invalid output amount, skipping",
sets `tx_scan_info.error` and returns. Honest 0-value outputs are dropped too,
on purpose.

**Without it.** A sender put garbage in the encrypted amount.
`tools::decodeRct` returned 0 after the output was already stored, and that
coin made every `sweep_all` fail.

**Comes back if a PR**

- moves `outs.push_back(i)`, or a write to `tx_money_got_in_outs`,
  `m_transfers` or `m_pub_keys`, above the decode;
- makes `tools::decodeRct` return a non-zero fallback;
- adds an `RCTType*` without adding it to the `switch` in `tools::decodeRct`.
  The `default:` returns 0, so the wallet silently skips every output of that
  type.

`wallet2::import_key_images`, `check_tx_key_helper_at` and
`check_reserve_proof` also call `tools::decodeRct`. A contract change must
cover all of them.

## Deserialization and allocation

### Exabyte allocation in `portable_storage` binary load (2019, HackerOne #506498)

**Guard.** `throwable_buffer_reader::read_ae` (`portable_storage_from_bin.h`)
checks `size <= m_count / ps_min_bytes<type_name>::strict` before `reserve`.
The object and string caps apply only when the caller passes a `limits_t`.
`trust-boundaries.md` lists which inputs have one.

**Without it.** `reserve` took an array count straight from a varint. A few
bytes over P2P asked for about 4 EB.

**Comes back if a PR** sizes a `reserve`, `resize` or `new[]` by a decoded
count with no bytes-remaining check, lowers a `ps_min_bytes` value, or parses
untrusted bytes on a new path with no `limits_t`.

### Signed `char` as an array index in the JSON parser (2020, HackerOne #825091)

**Guard.** `match_string2` in `contrib/epee/src/parserse_base_utils.cpp`
indexes `isx[(unsigned char)*++it]`. The `lut` lookups cast to `uint8_t`.

**Without it.** A byte above 0x7F in any JSON RPC body read memory before the
table.

**Comes back if a PR** indexes a table with a `char`, or with an `int` made
from one. Search the diff for `[*it]`, `[c]` and `[(int)`.

### Stack VLA sized by the block's transaction count (2019, HackerOne #519120)

**Guard.** `tree_hash` (`src/crypto/tree-hash.c`) allocates with `calloc`. Its
`assert`s vanish in release builds. The `block` serializer's cap,
`CRYPTONOTE_MAX_TX_PER_BLOCK`, is 2^28 hashes (8 GiB), so it is no real limit.
The limits that matter are the transport ones: `LEVIN_DEFAULT_MAX_PACKET_SIZE`
and `MAX_RPC_CONTENT_LENGTH`.

**Without it.** A block with many `tx_hashes` overflowed the stack.

**Comes back if a PR** adds a VLA or `alloca` sized by a decoded count, or
feeds `tree_hash` a list that did not arrive through a size-limited transport.

### CryptoNight variant 1 exits the process on short input (2025, Ada Logics)

**Guard.** The C++ `crypto::cn_slow_hash` calls `cn_variant1_check`
(`src/crypto/hash.cpp`), which throws below 43 bytes.
`core_rpc_server::on_calcpow` runs the same check first, and catches what
hashing throws.

**Without it.** `VARIANT1_CHECK` in `slow-hash.c` calls `_exit(1)`, so one
crafted `calc_pow` request stopped the daemon.

**Comes back if a PR** calls the C `cn_slow_hash` overload directly, or
exposes hashing of caller-supplied bytes on a path that does not catch.

### Crafted cold-wallet files (dev meeting 2017-07-23)

**Guard.** `wallet2::parse_unsigned_tx_from_str` refuses versions `'\003'` and
`'\004'`, the old Boost format. Version `'\005'` is decrypted, read with
`binary_archive` and passed to `wallet::sanity_check_unsigned_tx_set`.

**Without it.** A crafted Boost archive could crash the loader on the machine
that holds the keys.

**Comes back if a PR** loads a Boost archive from a file that crosses a trust
boundary, or skips the sanity check on a new import path.

## RPC resource exhaustion

Public nodes expose RPC through `--restricted-rpc` or
`--rpc-restricted-bind-port`. For some entries the restricted gate is the
whole fix. Where the method is public, only a bound helps.

### `get_random_rct_outs.bin` loop (2018, HackerOne #391611)

**Guard.** None in the daemon: `get_random_rct_outs.bin` is gone, and the
wallet picks decoys.

**Without it.** The handler sampled until it had `outs_count` distinct
outputs. A large count never finished, and the loop held the blockchain lock.

**Comes back if a PR** adds a daemon method that samples until it has N
distinct items, with N from the request. Ask whether N can be unreachable and
which lock the loop holds.

### `get_output_distribution` with many amounts (2021, HackerOne #1379707)

**Guard.** On a restricted connection three handlers reject
`req.amounts != std::vector<uint64_t>(1, 0)`. They are
`on_get_output_distribution`, `on_get_output_distribution_bin` and the ZMQ
`DaemonHandler::handle(const GetOutputDistribution::Request&, …)`.
Unrestricted clients have no cap.

**Without it.** One distribution was built per listed amount, repeats
included, until memory ran out. The ZMQ handler stayed open for years after
the HTTP fix.

**Comes back if a PR** adds a transport or handler for this call without the
check, or adds a list field to a restricted method without a cap. The
`RESTRICTED_*_COUNT` constants at the top of `core_rpc_server.cpp` are the
pattern.

### Zero TCP window queues responses until OOM: CVE-2025-26819 (2024, HackerOne #2912194)

**Guard.** `connection<T>::send` (`abstract_tcp_server2.inl`) runs
`check_send_queue` before it queues. It terminates the connection past
`ABSTRACT_SERVER_SEND_QUE_MAX_COUNT` messages or `response_soft_limit` bytes.
The byte check ignores the message being added, so one oversized reply still
passes. That is intended.

**Without it.** The queue was capped by messages, not bytes. A client with a
zero TCP window made a public node queue large replies until it ran out of
memory.

**Comes back if a PR** appends to the write queue without `check_send_queue`,
counts messages but not bytes, adds a per-request buffer in a new transport,
or raises a default without saying why.

### `get_fee_estimate` with a huge `grace_blocks` (2024, HackerOne #2338094)

**Guard.** `Blockchain::get_dynamic_base_fee_estimate_2021_scaling` checks
`grace_blocks <= CRYPTONOTE_REWARD_BLOCKS_WINDOW` before any work that depends
on it. The HTTP and ZMQ handlers pass the request value straight in.

**Without it.** The check ran after `for (i < grace_blocks) rm.insert(0)`, so
one restricted request pinned an RPC thread. `100 - grace_blocks` further down
would also underflow.

**Comes back if a PR** moves the check below the loop, or uses a new request
field as a loop bound or in `size - field` with no bound at the top.

### Unbounded leading CRLFs spin the HTTP handler (2018, HackerOne #344499)

**Guard.** `simple_http_connection_handler::handle_buff_in` counts leading CR
and LF in `m_newlines` and fails past `HTTP_MAX_STARTING_NEWLINES`.

**Comes back if a PR** adds a "skip until X" loop over request bytes with no
cap, or resets `m_newlines` anywhere but at the start of a new request.

### TCP RST stops the accept loop (2018, HackerOne #363714)

**Guard.** `boosted_tcp_server::handle_accept` calls `async_accept` again on
every path. After an error it falls through to the re-arm at the end. An early
return is safe only once `accept_started` is true.

**Without it.** One reset right after the handshake stopped the node accepting
connections.

**Comes back if a PR** adds an early `return` to an accept, read or write
completion handler without re-registering it.

## P2P and consensus

Every node is exposed on P2P. A P2P bug needs no misconfiguration.

### `GET_OBJECTS` fills the send queue and sleeps a worker (2020, HackerOne #876530)

**Guard.** `handle_request_get_objects` drops a peer in
`state_before_handshake` and rejects more than
`CURRENCY_PROTOCOL_MAX_OBJECT_REQUEST_COUNT` blocks. `connection<T>::send`
terminates on a full queue instead of sleeping.

**Without it.** A peer filled its send queue before any handshake. Each worker
slept on the full queue until none was left.

**Comes back if a PR** serves a request type without the
`state_before_handshake` check, raises the block count, or adds a sleep or
blocking wait on an `io_context` worker that depends on the peer.

### Pending block queue filled past its limit (2024, HackerOne #2693786)

**Guard.** Two parts, both needed:

- **What is stored.** `handle_response_get_objects` drops the peer unless each
  block's hash equals `context.get_expected_hash(height)`. The first `prev_id`
  must match the expected hash below it, and each later `prev_id` the previous
  block. The expected hashes belong to the connection.
- **How much is stored.** `request_missing_objects` computes
  `queue_proceed_init` from the span, block and byte limits. When it is false,
  some exceptions still let the download proceed. Those are bounded by the
  `block_queue::download_limit` passed to `reserve_span`. It accepts only a
  span at the chain height, or an earlier-connecting one with a known parent.

**Without it.** Queued blocks whose parent never arrived stayed for ever. A
record of requested hashes shared between connections let one peer corrupt
another's view. Interim fixes fell to attacks from several connections.

**Comes back if a PR** widens the exceptions in `queue_proceed`, stops passing
`download_limit` or loosens it, stores blocks before the hash checks, or
shares per-peer sync state between connections.

### Transactions from invalid blocks stay in the mempool (2024, HackerOne #2315026)

**Guard.** Block transactions travel in a `pool_supplement`.
`Blockchain::handle_alternative_block` adds them to the pool only after the
PoW check and `ver_non_input_consensus`.
`Blockchain::handle_block_to_main_chain` reads them in place and never adds
them.

**Without it.** They entered before PoW as `relay_method::block`. For that
method `tx_memory_pool::add_tx` skips the fee, `MAX_TX_EXTRA_SIZE` and
unlock-time rules and keeps a transaction whose inputs fail. `prune` never
evicts it. Only `remove_stuck_transactions` does, after
`CRYPTONOTE_MEMPOOL_TX_FROM_ALT_BLOCK_LIVETIME` (a week).

**Comes back if a PR** calls `add_tx` with `relay_method::block` for
transactions whose block has no verified PoW.
`Blockchain::pop_block_from_blockchain` is the one other legitimate caller.

### Inverted ternary in `peerlist_manager::filter` (2026, HackerOne #3547349)

**Guard.** `filter` (`src/p2p/net_peerlist.h`) reads
`white ? m_peers_white : m_peers_gray`, like `foreach`.
`make_new_connection_from_peerlist` also deduplicates candidates by host.

**Without it.** Asking for the white list filtered the gray one, so one host
could hold many white-list entries on different ports.

**Comes back if a PR** adds a white-or-gray selector without testing both
branches. A caller that runs both lists, as `block_subnet` does, hides the
swap.

### RandomX seed for alternative chains (dev meeting 2019-09-08)

**Guard.** When the seed block is on the alt chain,
`Blockchain::handle_alternative_block` takes the seed hash from that chain,
not from the main one. It hashes with `get_altblock_longhash`. A reorg resets
the main seed with `rx_set_main_seedhash`.

**Comes back if a PR** verifies alt-block PoW with the main chain's seed, or
changes seed-height logic on one path only.

### Selfish mining by Qubic (2025)

**Guard.** `Blockchain::handle_alternative_block` reorganizes only on strictly
greater cumulative difficulty, so a tie keeps the first-seen chain. The one
exception is a checkpoint on the alternative chain. Lee and Kim measured the
campaign and found it earned less than honest mining at the parameters they
inferred.

**Comes back if a PR** changes fork choice, tie-breaking or block relay speed.
Each moves the selfish-mining threshold and needs a consensus-level argument.

## Key-image domain

Ed25519 has cofactor 8. A valid key image `I` is in the prime-order subgroup.
`I + T`, for a torsion point `T`, is different bytes for the same spend.

### Torsioned key images allowed up to 8 spends per output (2017)

**Guard.** `core::check_tx_inputs_keyimages_domain` rejects the identity and
any key image with `l * I != identity`. `core::check_tx_semantic` calls it,
and `ver_non_input_consensus` reaches it for pool and block transactions.
`verRctCLSAGSimple` rejects only the identity, so CLSAG depends on that
caller. `crypto_ops::check_ring_signature` does both checks itself.

**Without it.** Each torsion point gave a fresh key image, so one output could
be spent eight times.

**Comes back if a PR** adds an input type, verifier or block path that accepts
a key image without this check. A change to `check_ring_signature` changes
consensus for v1 transactions.

### Reserve proof accepted a torsion-shifted key image (2026, zkao)

**Guard.** `wallet2::check_reserve_proof` rejects a key image that is the
identity or fails `rct::isInMainSubgroup`, and rejects duplicates.

**Without it.** A prover submitted `I + T` for a spent output. The one-member
ring signature could still verify, the daemon answered "unspent" for those
bytes, and the output counted in `total`.

**Comes back if a PR** uses the bytes of a caller-supplied key image as a
lookup key before the subgroup check. New proof types, import formats and
watch-only sync are the likely places. The tree spells the check four ways:
`rct::isInMainSubgroup(x)`, `rct::scalarmultKey(x, rct::curveOrder()) ==
rct::identity()`, in `check_ring_signature` a `ge_scalarmult_p3` by `sc_l`
followed by `ge_p3_is_point_at_infinity_vartime`, and
`rct::verPointsForTorsion`, which clears torsion and compares (on master only
tests call it).

## Daemon trust and privacy

### `find_and_save_rings` sent outgoing txids to the daemon (2025)

**Guard.** `wallet2::find_and_save_rings` is `[[deprecated]]`, makes no
request, and has no caller in `src`.

**Without it.** It back-filled the ring database by asking the daemon for the
wallet's own outgoing transactions, with no trusted-daemon check.
`wallet2::load` called it whenever a cached "already done" flag was false.

**Comes back if a PR** sends the wallet's own txids, key images or output
indices to the daemon on load, refresh or any unprompted path without checking
`is_trusted_daemon()`. A cached flag that defaults to "not done yet" decides
what runs on the next load.

## Decoy selection

### Decoys could never be exactly 10 blocks old (2023)

**Guard.** The ages the wallet can spend equal the ages it can pick.
`gamma_picker` sets `end` to drop the youngest
`CRYPTONOTE_DEFAULT_TX_SPENDABLE_AGE - 1` blocks, and
`wallet2::is_transfer_unlocked` uses the same constant.
`TEST(select_outputs, exact_unlock_block)` and `exact_unlock_block_tiny` pin
the boundary.

**Without it.** The newest decoy was 11 blocks old while the wallet spent
outputs at 10. A 10-block-old ring member was therefore the real spend.

**Comes back if a PR** changes `end`, `DEFAULT_UNLOCK_TIME`,
`RECENT_SPEND_WINDOW` or the spendable age on one side only.
`privacy-and-network.md` lists the other properties of the picker.

## Wallet host and local security

The attacker is another user or process on the same machine.

### Server impersonation of `monero-wallet-rpc` (2018, HackerOne #462442)

**Guard.** Only TLS with a certificate the client pins. HTTP digest
authentication proves the client, not the server. For wallet-to-daemon traffic
the client flag is `--daemon-ssl-allowed-fingerprints`. The server's own
`--rpc-ssl-allowed-fingerprints` pins client certificates, so it does not help
here.

**Without it.** A local user who bound the port first received the victim's
requests and could answer them.

**Comes back if a PR** weakens fingerprint pinning, or treats "localhost" as
proof of the server's identity in a new client.

### Credentials file created without `O_EXCL` (2024, HackerOne #2425873)

**Guard.** `wallet_rpc_server` calls `tools::private_file::drop_and_recreate`
(`src/common/util.cpp`), which passes `O_EXCL`. Plain
`private_file::create(name)` does not add `O_EXCL` on POSIX.

**Without it.** A local user created `monero-wallet-rpc.<port>.login` first,
kept ownership and read the password. A remove-then-open fix only narrowed the
race.

**Comes back if a PR** writes a secret to a predictable name with `open`,
`fopen` or `private_file::create`, or checks for the file and then creates it.

### Password change accepted a mismatched confirmation (2020, HackerOne #803028)

**Guard.** In the CLI, `default_password_prompter(true)` asks twice.
`wallet2::change_password` compares nothing, so each caller must.

**Without it.** In monero-gui a mismatched confirmation still changed the
password and could lock the user out.

**Comes back if a PR** adds a password-setting path that does not compare the
confirmation before the change.

### Multisig behind an experimental gate (dev meetings 2022)

**Guard.** `CHECK_MULTISIG_ENABLED()` refuses multisig operations unless
`wallet2::is_multisig_enabled()`. The two copies differ:

- `simplewallet.cpp` refuses whenever the setting is off.
- `wallet_rpc_server.cpp` refuses only when the wallet is already multisig.
  `prepare_multisig` and `make_multisig` therefore pass it on a new wallet.

`wallet_rpc_server::on_get_multisig_key_exchange_booster` never uses the
macro, unlike `on_exchange_multisig_keys`. With the setting off it still runs,
both on a new wallet and on a multisig wallet in the middle of key exchange.
Check with
`grep -n CHECK_MULTISIG_ENABLED src/wallet/wallet_rpc_server.cpp`.

The Wallet API never checks the setting.

**Comes back if a PR** adds a multisig entry point without the macro, or turns
the setting on by default.

## Hardware wallets

Monero's model: the host is hostile, and the device holds the spend key and
shows what is signed. Host code is under `src/device/` and
`src/device_trezor/`.

### Device signed an `unlock_time` it never showed (2020, HackerOne #817245, Ledger LSB-009)

**Guard.** On the host, `device_ledger::get_transaction_prefix_hash` sends the
version and lock time in their own exchange and waits for the user. It then
streams the rest of the prefix as opaque chunks. The Trezor code sends
`unlock_time` as a named field.

**Without it.** Host malware could lock approved funds for a very long time.

**Comes back if a PR** adds or moves a prefix field without a device change.
On Ledger a new field lands in the opaque part, so the user never sees it.

### Ledger app returned its Keccak state, which contained both secret keys (2026, Ledger LSB-022)

**Guard.** It is in the device app, fixed in version 2.1.4. The host still
asks for a sponge-shaped value. `device_ledger::generate_chacha_key` copies
200 bytes from `INS_GET_CHACHA8_PREKEY` into
`crypto::generate_chacha_key_prehashed`.

**Without it.** The app returned the full 200-byte Keccak state. The
permutation is public and invertible, so anyone who could send commands to the
device recovered both secret keys.

**Comes back if a PR** adds a device command that returns an intermediate hash
state or a spend-key-derived value, or needs the device to export more than a
final digest.

### Wallet API offline signing accepted hardware wallets (2026, zkao)

**Guard.** There are now two:

- `UnsignedTransactionImpl::sign` refuses when `key_on_device()`, as the CLI
  and wallet-rpc do.
- `wallet2::sign_tx` ends in `sanity_check_pending_tx_set`. Its
  `validate_tx_outs` recomputes every output with the software device and
  throws on a mismatch.

`device_ledger::generate_output_ephemeral_keys` still checks only the length
of the device's answer. Its comparisons are under `#ifdef DEBUG_HWDEVICE`.

**Without it.** A compromised device could return another output key and
redirect the funds.

**Comes back if a PR** adds a signing path that has neither guard, or passes
`redacted = true` to the pending-tx check for a path that can reproduce its
outputs. To list the refusals, search for `key_on_device()`; the error text
has three spellings.

### Trezor host trusts device responses (2026, zkao)

Both points assume a compromised Trezor, which already holds the spend key.
They are known limits, not new findings.

- **Signing.** `Signer::step_set_input_ack`, `step_set_output_ack`,
  `step_all_outs_set_ack` and `step_final_ack` install what the device
  returns. The hash checks recompute over those same values.
  `wallet2::cold_sign_tx` checks the result afterwards, but with `redacted =
  true`, so nothing compares the outputs to the requested destinations.
  `subsystems-wallet.md` says what each argument turns off.
- **Tx-key recovery.** `protocol::tx::get_tx_key_ack` accepts any plaintext
  that is a multiple of 32 bytes. `wallet2::get_tx_key` rejects only an empty
  list or a null first key. `wallet2::set_tx_key` does check a user's main key
  against the chain. It checks additional keys only by count.

**Gets wider if a PR** accepts device-returned secrets or outputs on a new
path without the check the user-supplied path has, or treats a device-made
HMAC or hash as proof of what the host asked for.

## Adjacent: P2Pool (separate repository)

P2Pool's maintainer reference (v4.18, HARDFORKS chapter) lists its disclosed
bugs. These shapes also apply to monerod. Ask of a diff:

- Does it key a "seen" set on an id that omits part of the object? A share
  whose id ignored the nonce got honest relayers banned.
- Does it sort or compare by part of an identity? Sorting by spend key alone
  split the chain.
- Does it accept an encoding that does not round-trip? A re-encoded block was
  invalid, and its relayer was banned.
- Does it treat an empty proof as valid? One PoW then backed many shares.
- Does it do unchecked arithmetic on a miner's timestamp?
- Does it run expensive crypto before a cheap reject?

## What the fuzzers do not reach

Ada Logics' RPC harness (2025, `tests/fuzz/fuzz_rpc/`) calls the handlers
directly and skips the transport. No target in `tests/fuzz/` drives
`http_protocol_handler.inl`, or the accept and send paths of
`abstract_tcp_server2.inl`. #344499, #363714 and CVE-2025-26819 lived there.
`wallet-scan.cpp`, `wallet-refresh.cpp` and `p2p-commands.cpp` do reach
scanning and block sync, but they build only with the `OSSFUZZ` CMake option.
For a transport change, ask for a targeted test.

## A note on disclosure

The 2018 tx-pubkey bug was exploited against an exchange, on a Monero fork,
after the fix was public. Third parties published the 2019 coinbase bug and
CVE-2025-26819 early. A review comment on a public PR is public. Report
anything exploitable privately, not in the PR thread.
