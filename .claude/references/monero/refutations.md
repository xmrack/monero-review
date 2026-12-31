# Refutation patterns

Claims about this tree that look right and are usually false. Each entry says
what kills the claim and when the claim is still real. Match your candidate
against them before you report it.

Name the guard you checked and why it does or does not hold on the head under
review. A refutation is not a standing fact: a pull request can remove the
guard or add the path it says does not exist.

Checked against master `a9f6afe1d` (2026-12-30). Branch claims name
`01a30a80a` (2026-12-12).

## The serializer already bounds it

**Claim:** an attacker-chosen count drives a huge allocation or an
out-of-range index.

**Why it usually fails, consensus archive** (`src/serialization/`):

- `do_serialize_container` rejects a count above the bytes that remain.
  `do_reserve` limits memory taken up front to a small multiple of them.
- `prepare_custom_vector_serialization` compares the count with remaining
  bytes divided by the element's minimum wire size.
- `transaction_prefix` also caps inputs, outputs and total ring members while
  it parses (`MAX_VIN_COUNT`, `MAX_TOTAL_KEY_OFFSETS` and others in
  `cryptonote_basic.h`).

**Why it usually fails, epee binary storage** (`portable_storage_from_bin.h`):
an array count may not exceed remaining bytes divided by `ps_min_bytes` of the
element.

**Still real when:**

- The bound is proportional, not absolute. One wire byte can buy a whole
  `sizeof(T)` element or an epee `section` node, so measure the ratio.
- The input is epee binary on the server side of RPC. No `limits_t` applies
  there (`trust-boundaries.md` §3).
- The input is a Boost archive (`portable_binary_iarchive`,
  `binary_iarchive`). Its vector, deque and list loaders size from the
  stream's count with no check against the input size.
  `wallet2::load_wallet_cache` falls back to them for any cache the native
  parser rejects.

`load_peers` (`src/p2p/net_peerlist.cpp`) also reserves from an unchecked
count, but `peerlist_storage::open` catches the throw, and the p2pstate file
is local.

## Proof-dimension bugs in RingCT and Bulletproofs+

**Claim:** a malformed Bulletproofs+ proof overflows an index or a buffer size
in `src/ringct/`.

**Why it usually fails:** three places check the shape before the arithmetic.
Trace the field through all three.

- The serializer: `BulletproofPlus` in `rctTypes.h` needs `L` non-empty and
  `L.size() == R.size()`. `serialize_rctsig_prunable` checks the proof count
  and capacity against the outputs.
- `expand_transaction_1` (`cryptonote_format_utils.cpp`): exactly one proof,
  `L.size() >= 6`, capacity for `vout.size()`. It then rebuilds `V` from
  `outPk`, because `V` is not on the wire.
- The first pass of `bulletproof_plus_VERIFY` (`bulletproofs_plus.cc`):
  `V.size() <= maxM`, `L.size() == 6+logM` and `max_length < 32`, all before
  it sizes `maxMN`.

**Still real when:**

- The caller skips a step. `src/multisig/multisig_tx_builder_ringct.cpp` and
  `src/device_trezor/trezor/protocol.cpp` rebuild `V` themselves and skip
  `expand_transaction_1`. Trezor's proof also skips the capacity check in
  `serialize_rctsig_prunable`. In both, only the verifier's own pass checks
  the proof size against the rebuilt `V`.
- The path relies on `expand_transaction_1` for a coinbase, a v1 transaction
  or `RCTTypeNull`. It returns true for those before any proof check. With
  `base_only` it skips the proof checks for every type.
- The proof is FCMP++. Master has no wire format for it, so nothing bounds the
  inputs of `src/fcmp_pp`. On the branch, `serialize_rctsig_prunable` reads
  exactly `fcmp_pp_proof_len` bytes, and `membership_proof_len` throws on an
  input or layer count out of range.

## The config option defaults to off

**Claim killed too early:** "non-default, so LOW". Off by default is not the
same as rare. Modifier 4 under Severity in `trust-boundaries.md` lists which
options lower a rating.

Two that surprise: the ZMQ RPC server is on unless `--no-zmq` is given, and
P2Pool miners run with `--zmq-pub`. `--public-node` is also common.

Read the default in the option's declaration, not in documentation. Say who
runs the other value.

## The RPC handler is restricted

**Claim:** a remote client abuses this RPC method.

**Why it may fail:** only an unrestricted client can reach it, and that client
is already trusted with far more. Check both gates, because the method name
does not tell you:

- `!m_restricted` on the `_IF` map entries in `src/rpc/core_rpc_server.h`
  hides a method. `MAP_URI_AUTO_BIN2` and `MAP_JON_RPC` have no `_IF` form, so
  those methods are always public.
- `const bool restricted = m_restricted && ctx` inside a handler caps or
  strips the result. A null `ctx` is an internal call and is unrestricted.

**Still real when:**

- The request reaches the admin port without the operator opening it. The
  daemon is unrestricted by default on loopback with no login, so a web page
  or another local process is an attacker there, not an admin. This entry
  never refutes that shape. See `trust-boundaries.md` §2, which has the
  body-less `GET` to `/stop_daemon`.
- The same data is served by ZMQ RPC. It has its own switch,
  `--restricted-zmq-rpc`, its own method list and its own limits.

Say which case you have: an operator who opened the admin interface, or a
request that arrived without one.

## No Monero client sends an empty request body

**Claim:** changing how the daemon treats an empty HTTP body breaks wallets.

**Why it fails:** `invoke_http_json`, `invoke_http_json_rpc` and
`invoke_http_bin` (`contrib/epee/include/storages/http_abstract_invoke.h`)
serialize the request struct first, so the body is at least `{}`. All wallet
and daemon-console calls use them. The change reaches third-party tooling
only.

**Still real when** an attacker sends the empty body. `json::load_from_json`
reads it as `{}`, so it reaches any JSON URI handler without required fields.
`/json_rpc` rejects it, because it carries no `method`.

## Boost already throws

**Claim:** catastrophic backtracking in a `boost::regex` hangs the process.

**Why it usually fails:** Boost counts matcher states and throws past a limit,
and the exposed callers catch:

- The epee HTTP server's patterns run under `handle_recv`, which
  `abstract_tcp_server2.inl` wraps in `CATCH_ENTRY_SWALLOW_EX`.
- The one caller-supplied pattern, `req.tag` with `req.regexp` in
  `wallet_rpc_server::on_get_accounts`, is compiled and matched inside the
  handler's `try`.

**Still real when:**

- The cost before the throw matters. The limit grows with the square of the
  input length, up to 100 million states. It also grows with the square of the
  pattern size, which a wallet RPC client chooses. Argue CPU cost per request,
  not a hang.
- The caller has no `try`. The wallet's HTTP client has one: `handle_reciev`
  in `contrib/epee/include/net/http_client.h` catches the throw, resets the
  stream and returns false, so only that call fails.
- The pattern is `std::regex`, which has no such limit. `rpc_version_str.cpp`
  uses it, today only for the daemon console.

List the users with `grep -rln 'boost::regex' src contrib/epee`.

## An existing assertion covers it

Walk two frames up before you call a check missing. Say which kind of
assertion you rely on, because they differ:

- `CHECK_AND_ASSERT_MES` logs and returns a value.
- `CHECK_AND_ASSERT_THROW_MES` and `THROW_WALLET_EXCEPTION_IF` throw.
- `CHECK_AND_ASSERT_MES_NO_RET` only logs and returns from a void function.
- Plain `assert` is gone from release builds (`-DNDEBUG`), so it refutes
  nothing there.

## The caller already validated it

A private helper with one or two callers that both check the precondition is
not a finding. List the callers with `rtool` or `cscope` (`navigation.md`) and
read each one. Include callers that a macro or a dispatch map hides.

## A Tor or I2P peer reaches this protocol handler

**Claim:** a hidden peer can send block, chain, get-objects, txpool-complement
or transaction-pool-hash messages.

**Why it fails:** off the public zone, `is_filtered_command`
(`src/p2p/net_node.cpp`) passes only `COMMAND_HANDSHAKE`, `COMMAND_TIMED_SYNC`
and `NOTIFY_NEW_TRANSACTIONS`. `BEGIN_INVOKE_MAP2(node_server)` runs it before
the payload handler sees the command. A handler without a `get_zone()` check
is therefore not a gap.

**Still real when** the zone is public. The zone comes from how the connection
arrived, not from the peer's network. An operator who forwards a hidden
service to the ordinary P2P port makes its visitors public-zone peers from
loopback.

## The type is wide enough

**Claim:** a `size_t` computation overflows.

**Why it usually fails:** the input is size-limited, and every Guix release
host is 64-bit (`HOSTS` in `contrib/guix/guix-build`).

**Still real when:**

- The value is narrowed first, to `int`, `uint32_t` or, on Windows, `long`.
- The target is 32-bit. CI builds i686 Linux and ARMv7 Android
  (`.github/workflows/depends.yml`), and `contrib/depends` builds more for
  self-compilers. Rate it for those users only.

## The race is actually serialized

Before you report concurrent access, name the two call sites that run at the
same time and the threads that run them. Many candidates are ordered by a lock
or by the refresh cycle (`errors-and-concurrency.md`).

A serialized write that an attacker influences is not dead. It is
deterministic, which can be the stronger claim.

## The divergent path does not ship

**Claim:** two implementations of one computation disagree, so the chain can
split.

**Why it may fail:** a split needs both paths on real nodes. A difference on
an architecture or option nobody ships is LOW.

**Still real when** release binaries carry both paths. These do:

- RandomX: the x86, ARM64 and RISC-V JITs and the interpreter.
  `randomx_get_flags` picks at run time, and the `MONERO_RANDOMX_UMASK`
  environment variable turns features off.
- CryptoNight (`slow-hash.c`): AES-NI or ARMv8 AES, with a software-AES
  fallback that `MONERO_USE_SOFTWARE_AES` forces. RISC-V builds have only the
  portable version.

Code for 32-bit ARM reaches only CI and self-compilers. See "Parallel
implementations" in `lenses.md` for more pairs.

## The construction already constrains it

A step that looks wrong alone can be constrained by the rest of the proof.
Divisor arithmetic and point-versus-negation handling have both looked like
breaks and were fine under the protocol's own constraints. Quote the
constraint that closes the gap, or say that you did not find one.

## Not refutations: "nobody reaches it" and "it is not live yet"

Neither kills a candidate. A real defect with no attacker path today holds at
LOW: no production caller, or only trusted configuration feeds it. Staged
FCMP++ code, and anything a future hard fork switches on, is rated on the path
it will have once live (Modifier 5 under Severity in `trust-boundaries.md`).
See the finding standard in `.claude/specs/finding-spec.md`.

FCMP++ is not scheduled on master. There is no FCMP++ `HF_VERSION_*` and no
`RCTType` for it, and only tests call the proof verifier. The curve tree is
not caller-free: with `ENABLE_FCMP_INTEGRATION`, `BlockchainDB::add_block`
grows it and LMDB stores and migrates it. See "On master" in
`subsystems-fcmp-carrot.md`.

**No caller is not a dead end.** "No caller" in these references describes
master. Grep the head first: a pull request that adds a caller is the case to
trace, even when the caller is outside the diff.

Where no caller exists on the head, treat every argument as
attacker-controlled, unless the function's contract or the FCMP++ design
constrains it. Cite what does. How a future caller will use the code is not a
gap to report. It is the analysis to do.

## `CarrotOutputPairV1` skips torsion clearing by contract

**Claim:** `fcmp_pp::curve_trees::output_to_tuple` lets a torsioned point into
the tree, because it does not clear torsion for a `CarrotOutputPairV1`.

**Why it fails:** the type promises torsion-free points ("No torsion" above
the struct in `fcmp_pp_types.h`), and whoever constructs one must have
checked. The torsion re-check in `output_to_tuple` is a plain `assert`, absent
from release builds. The release check rejects only the identity.

On master no untrusted point reaches the skip. The one explicit constructor,
`cryptonote::to_output_pair`, builds it only for `txout_to_carrot_v1`, which
`check_output_types` rejects at every fork version. On the branch, consensus
checks both points with `rct::verPointsForTorsion`.

**Still real when** a constructor does not check BOTH the output key and the
commitment. Retarget the candidate at that code:

- List constructors with `git grep -n CarrotOutputPairV1` and callers of
  `to_output_pair`. The branch has more, in the wallet and in `carrot_impl`.
- Deserialization is a constructor too (`VARIANT_TAG` in
  `fcmp_pp_serialization.h`). Master parses `UnifiedOutput` only from the
  database's `locked_outputs` rows. A `parse_binary` of outside bytes would be
  new.

**What a missing check costs in a release build:**

- The order-2 point (0,-1) passes `point_to_ed_derivatives`, then fails
  `fe_batch_invert` in `CurveTrees::outputs_to_leaves`. That throw is outside
  the per-output `try`, so it aborts tree growth for every output in the call.
- Any other torsioned point goes into the tree silently.

## `CurveTrees` chunk widths are not an input

**Claim:** a chunk width of 0 or 1 divides by zero or loops forever in
`CurveTrees::n_elems_per_layer`, because the constructor checks widths only
with `assert`.

**Why it fails:** the widths are the source constants `SELENE_CHUNK_WIDTH` and
`HELIOS_CHUNK_WIDTH`, the defaults of `curve_trees_v1`. No peer, RPC field,
option or database value supplies one. Only tests pass others.

**Still real when** a pull request lets a width arrive from outside the
source. List the constructions with `git grep -n 'curve_trees_v1(' -- src`.

## It is test-only code

Changes under `tests/` do not ship. They still matter when they remove a
guard:

- Deleting or weakening a test that encodes a consensus rule or a past bug is
  a finding about that rule. Say which rule loses its test.
- Weakening a fuzz harness (`tests/fuzz`) is a coverage loss, worth a LOW
  note.

## A wrong return value the API tells the caller not to trust

**Claim:** a function reports success when nothing happened.

It is a security finding only when all three answers are yes:

1. Does state change behind the wrong answer: funds, a file, a key?
2. Is the caller left without a documented second check?
   `src/wallet/api/wallet2_api.h` tells callers to check `status()` and
   `errorString()`.
3. Does an in-tree caller get hurt? "An external consumer might" is not a
   path, and neither is a user's typo.

**Settled:** `PendingTransactionImpl::commit` returns true for an empty
`m_pending_tx`, because `m_status` starts as `Status_Ok` and the broadcast
branch changes it only in its `catch` blocks. It is not harmful, because
nothing is broadcast and no wallet state changes. A failed `create*` call
copies its error into the object, so `commit` returns false there. The
remaining case is a set that is empty without an error, such as a sweep with
nothing to sweep, and `txCount()` shows it.

A claim that dies here can still be a bug the author did not intend. Send it
to `## Needs human review` with the input that shows it, without a severity.

## Nothing in the tree calls it, so the operator has to

**Claim:** an attacker triggers a defect in a public wallet API method.

**Why it narrows:** if no in-tree code calls the method, only an embedding
application does, on its user's action. A hostile daemon can widen the window
once the call runs, but cannot start it. Put "the operator must invoke this"
under **Needs:**. It often lowers the rating by one tier.

**Settled:**

- `WalletImpl::scanTransactions` calls `scan_tx` without `m_refreshMutex2`, so
  it can race the API's refresh thread over `m_transfers`. The mechanism is
  real. No in-tree code calls the method:
  `grep -rn scanTransactions src tests utils` finds only its declarations and
  definition.
- `wallet2::write_watch_only_wallet` does not refuse a multisig wallet itself.
  Its one caller in `src`, `simple_wallet::save_watch_only`, does.

**Limits:**

- `wallet2_api.h` is a public header, and GUI and mobile wallets call these
  methods. This entry refutes attacker reach, never "the code is fine".
- It expires when somebody adds a caller, which is what a pull request does.
  Run the grep again on the head.

## The lying daemon's chain view does not survive the resync

**Claim:** a hostile daemon leaves the wallet with wrong heights, indices or
outputs.

**Why it usually fails:** once the wallet refreshes from an honest daemon, the
first block hash that differs makes `process_parsed_blocks` call
`handle_reorg` and `detach_blockchain` (`wallet2.cpp`). From that height up,
it deletes transfers with their key images and public keys, payments,
confirmed transactions, background-sync records and block hashes. On the
transfers it keeps, it undoes spends recorded at or above that height. "The
wallet believes something wrong for a while" is not an impact by itself.

**Still real when:**

- The damage happens before the resync: a key image published, a txid
  revealed, funds sent, a file written.
- No held block hash differs. The daemon served altered transaction bodies
  under a genuine block id (`flows.md` §3), or its false tail is higher than
  the honest chain.
- The state did not come from block refresh. `scan_tx` records transfers
  without recording a block hash for them, so argue its state separately.
- The state lies below the height where the hashes first differ.
- The reorg is deeper than `m_max_reorg_depth`. Then `process_parsed_blocks`
  throws `reorg_depth_error`, and the false view stays until the user raises
  the limit.
- The detach throws. `handle_reorg` refuses a height below
  `m_blockchain.offset()` ("Daemon claims reorg below last checkpoint").
  `detach_blockchain` throws on a key image or public key it cannot find. A
  state you can drive into one of these throws is a finding about the detach.

**Settled:** pending multisig rescan state is applied by transfer index, so a
reorg could pair it with another output. `update_multisig_rescan_info` checks
only the number of key-image components. For M < N that catches a wrong
output: signers share keys, and their copies of a component no longer match.
For N-of-N no key is shared, so the check passes. The wrong key image stays
until a resync detaches that transfer or a new `import_multisig` overwrites
it. `m_multisig_rescan_info` is cleared at the end of a successful `refresh`,
so it outlives a throw.

## Every key-image import with `check_spent` needs a trusted daemon

**Claim:** `wallet2::import_key_images` shows an untrusted daemon's text to
the user, or trusts its spent flags. It uses
`THROW_ON_RPC_RESPONSE_ERROR_GENERIC` with the raw `res.status`, not
`get_rpc_status`.

**Why it fails:** those RPCs run only when `check_spent` is set, and no entry
point sets it for an untrusted daemon:

- `simple_wallet::import_key_images`, `on_import_key_images` in wallet RPC and
  `WalletImpl::importKeyImages` refuse an untrusted daemon.
- `wallet2::cold_key_image_sync` passes `is_trusted_daemon()` as
  `check_spent`.
- `WalletImpl::createWatchOnly` passes `false`.
- The overloads that take bare key images or a `signed_tx_set` make no RPC.

Moving those sites to `get_rpc_status` changes nothing, because it returns a
trusted daemon's status unchanged.

**Still real when** a new caller omits the argument, because `check_spent`
defaults to `true`. List callers with
`grep -rn 'import_key_images' src/simplewallet src/wallet`.

## A watch-only or hardware wallet never starts multisig

**Claim:** a front end lets a watch-only, Trezor or Ledger wallet begin
multisig setup.

**Why it fails:** `wallet2::get_uninitialized_multisig_account` passes both
account keys to `multisig::get_multisig_blinded_secret_key`, which throws on
`crypto::null_skey`. Watch-only and Trezor wallets hold a null spend key.
Ledger gives the wallet an all-zero view key
(`device_ledger::get_secret_keys`). Setup fails before any key-exchange
message exists, whatever the front end checks.

**Still real when:**

- A new path builds a `multisig_account` without that function.
- A Trezor wallet's keys are encrypted in memory at the call, because the null
  key is then not null. Today wallet RPC and the wallet API are unattended and
  keep keys in the clear, and simplewallet refuses hardware wallets.
- The build sets `WITH_TREZOR_DEBUGGING`.

## A Trezor's reply does not supply the `construction_data` the host checks

**Claim:** a Trezor's reply can put a false change address or destination into
the `construction_data` that the host checks after cold signing.

**Why it fails:** `device_trezor` fills `construction_data`, `dests` and
`change_dts` of the returned set from the host's own unsigned data, not from
the device's reply. See the assignment
`cpend.construction_data = cdata.tx_data` in
`src/device_trezor/device_trezor.cpp`. It is the only in-tree device whose
`has_tx_cold_sign` (`device_trezor.hpp`) returns true. List them with
`grep -rn has_tx_cold_sign src/device src/device_trezor`.

**Still real when** the claim is about the signed transaction itself. The
device does supply values there, and the host does not compare the outputs to
the requested destinations. That is a known limit: see "Trezor host trusts
device responses" in `past-vulnerabilities.md`.

## An address string cannot carry an identity or torsioned key

**Claim:** a crafted address makes the wallet or the miner use a small-order
or identity key.

**Why it fails:** `get_account_address_from_str` (`cryptonote_basic_impl.cpp`)
calls `check_address`, which rejects a spend or view key that is the identity
or outside the prime-order subgroup. Everything that parses an address string
inherits this, including transfer destinations and
`core_rpc_server::on_start_mining`.

**Still real when** an `account_public_address` arrives without the parser:
from a transaction set file, a wallet cache, a hardware device or a co-signer.

**An unfinished multisig address.** Until the last main key-exchange round,
`m_multisig_pubkey` is the identity, so the parser refuses the address. In the
verification round after it, the address is valid but `multisig_is_ready()` is
false. `wallet2::get_subaddress_as_str` returns an empty string then.
`account_base::get_public_address_str` and
`wallet2::get_integrated_address_as_str` do not check, so each front-end
caller must test `is_ready` first. A new caller that does not is a finding.

## A TLS key the daemon failed to store is not served

**Claim:** the daemon keeps running with a generated RPC key that it could not
save, or leaves it world-readable.

**Why it fails:** `core_rpc_server::init` returns false when `store_ssl_keys`
fails, and the `t_rpc` constructor (`src/daemon/rpc.h`) then throws.
`store_ssl_keys` (`contrib/epee/src/net_ssl.cpp`) creates the `.key` with mode
`0600` and refuses a symlink or a non-regular file.

**Limits:**

- Windows ignores the mode.
- A failure after both `.key` and `.crt` exist leaves a pair that the next
  start loads.
- A restricted server and wallet RPC never store the key they generate, so
  their certificate changes at each start.

## A hidden service shows its own zone who it is

**Claim:** the node reveals its onion or I2P address, or its chain state, to
peers.

**Why it fails:** with `--anonymous-inbound`, or `--i2p-sam` with inbound left
on (the default), two disclosures inside that zone are by design:

- `handle_timed_sync` (`src/p2p/net_node.inl`) adds the node's hidden-service
  address to its reply on an outbound connection in that zone, once the node is
  synchronized. The connection itself does not carry the address.
- `handle_handshake` sends real `CORE_SYNC_DATA` to every peer that dials the
  hidden service. A dialing peer relays only to peers at or near its own
  height (`get_out_connections` in `levin_notify.cpp`), so a hidden height
  would stop relay. This can link the hidden service to the same node on
  clearnet. `docs/ANONYMITY_NETWORKS.md` does not mention it.

**Still real when** the address goes to another zone, or real sync data goes
out on an outbound Tor or I2P connection (`is_anonymous_outbound`).

---

None of this means "do not report". A finding that names the guard and shows
why it does not hold is worth a maintainer's time.
