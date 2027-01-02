# Threat model and trust boundaries

What Monero protects, who attacks it, where their input enters the code, and
how bad each outcome is. Name the boundary, trace the calls from it to the
changed code, then rate the result with "Severity".

Checked against master `a9f6afe1d` (2026-12-30). When the tree disagrees, the
tree wins. `navigation.md` has the symbol index commands for finding
definitions and callers.

## What is being protected, in order

1. **Supply integrity.** Amounts are hidden, so nobody can audit the supply by
   adding up balances. A break in a range proof, the balance check or
   key-image uniqueness can be permanent and never noticed. A past exploit can
   only be ruled out by a scan written after someone finds the flaw.
2. **Funds and keys.** A theft or burn cannot be reversed.
3. **Privacy.** The chain is public forever. A privacy bug fixed in the next
   release still exposes every transaction made before it. The project's
   post-mortem for one such wallet bug rated it HIGH with an untrusted daemon
   (`find_and_save_rings`, in `privacy-and-network.md`).
4. **Consensus agreement.** Two nodes running shipped code must reach the same
   verdict on every block and transaction.
5. **Availability.** Nodes and wallets stay up and keep syncing. This is
   recoverable, so it ranks last. A crash that **every** node suffers stops
   the network, and that has item 4's severity.

## Who the adversary is

Name one of these in every finding. "An attacker" is not specific enough to
judge reachability or rate severity.

| Adversary | What they can do | Cost and realism |
| --- | --- | --- |
| **P2P peer** | Open connections and send any Levin message; occupy peer slots; answer our outbound requests with whatever they like | Free, and running many is cheap. Spy and proxy nodes are a measured share of the network (`privacy-and-network.md`), so holding many of a victim's peers is a realistic position for **privacy** attacks |
| **Transaction sender** | Put crafted but valid data on chain: `tx_extra`, output keys, amounts, many outputs to one key | Only the fee. Wallet accounting has been robbed this way (section 5) |
| **Miner** | Choose block contents, the coinbase, timestamps and nonzero `unlock_time`; withhold blocks; reorg | One crafted block needs no special position, because small miners find blocks daily. Reorgs and withholding need a large share. A large minority pool has already produced a reorg deeper than the 10-block lock. Above 50% is out of scope (VRP preamble 6) |
| **Remote node operator** | Answer every wallet request with whatever it likes; see the wallet's IP, timing and the transactions it submits | The common configuration for GUI and mobile users. A network attacker is usually equivalent (section 4) |
| **Restricted-RPC client** | Call the public RPC surface of a node that runs one | Anyone, wherever public remote nodes exist |
| **Counterparty** | A multisig co-signer, the hot half of a cold-signing pair, the payer or payee in a payment, an exchange | Inside the protocol on purpose. Multisig flaws that let one signer steal have been disclosed |
| **Passive chain analyst** | Read every transaction ever made, forever | Free. Ring statistics, decoy-selection bias, fee and `tx_extra` fingerprints |
| **Network observer** | Watch traffic between nodes, or between wallet and node; on-path, an ISP, a DNS resolver | Watching costs nothing; tampering needs an on-path position (MEDIUM) |
| **Local unprivileged** | A browser page making cross-site requests; another process or user on the same machine; whoever supplied a file the user opens | Needs the user to be running something or to open something |
| **Hardware device, or the host it is plugged into** | Each can lie to the other | Flaws that let a host extract a device's spend key have been disclosed more than once |
| **Supply chain** | Change what gets built or downloaded | The project's download site has served replaced binaries |

## 1. P2P messages — any peer, no authentication

`src/cryptonote_protocol/cryptonote_protocol_handler.inl`,
`src/p2p/net_node.inl`

A peer controls every structure these handlers receive. The maps list them:
`HANDLE_NOTIFY_T2` in `cryptonote_protocol_handler.h` and
`BEGIN_INVOKE_MAP2(node_server)` in `net_node.h`.

**A "response" is whatever the peer chose to send.** Cryptonote protocol
messages are one-way notifications. `context.m_expect_response` checks only
the message type. Each handler has to match the contents to the request
itself:

- `handle_response_get_objects` drops the peer unless the blocks are the ones
  requested and chain together, with the right transaction count, pruning
  flags and weights.
- `handle_response_chain_entry` checks the start height, the total height, the
  weights length, the hash count and duplicates.
- Transaction blobs are matched to the block's `tx_hashes` later, in
  `make_full_pool_supplement_from_block_entry`.

A new field or a new response handler has none of these checks until someone
writes them.

**Two ways into the peer list.** Both feed the eclipse surface.

- *Peer lists arrive only in responses to our requests*: `local_peerlist_new`
  in the handshake and timed-sync responses. That includes peers that dialled
  us, because `peer_sync_idle_maker` times-syncs inbound connections too.
- *An inbound handshake* carries a peer-chosen `my_port`. If the peer answers
  our ping-back on it, the peer enters the white list.

**Parsing comes before the state check.** Any known command that fits the
pre-handshake cap is fully deserialized before the handler looks at the
connection state. The size caps are:

- `LEVIN_INITIAL_MAX_PACKET_SIZE` before the handshake and
  `LEVIN_DEFAULT_MAX_PACKET_SIZE` after it (`levin_base.h`). On a connection
  we dial, `async_invoke` raises the cap when it **sends** the handshake, so
  the peer has the large cap before it has answered.
- `get_command_max_bytes` per command
  (`src/cryptonote_basic/connection_context.h`). A command missing from that
  switch gets no cap of its own.

**Connection limits.** Inbound connections are unlimited by default
(`--in-peers` is -1), and nothing limits the rate of accepting them.
`--max-connections-per-ip` is 1, with IPv6 grouped by /64.
`has_too_many_connections` does not apply to Tor or I2P peers. Those peers
may send only handshake, timed sync and `NOTIFY_NEW_TRANSACTIONS`
(`is_filtered_command`). The filter tests the remote address's zone, so it
also covers hidden services this node dials.

`past-vulnerabilities.md` ("P2P and consensus") has the incidents.
`privacy-and-network.md` has relay and peer selection.

## 2. RPC — public or admin, and the difference matters

`src/rpc/core_rpc_server.cpp`, handlers named `on_*`; URI and JSON-RPC maps in
`src/rpc/core_rpc_server.h`

The server is either **restricted** (public, what a remote wallet talks to) or
**unrestricted** (full admin). You cannot tell from the method name which one
serves it. Check two places before claiming remote reach:

- **The map.** Admin-only entries carry `!m_restricted`.
- **The handler.** Shared handlers compute
  `const bool restricted = m_restricted && ctx` and apply the `RESTRICTED_*`
  and `MAX_RESTRICTED_*` limits.

`submit_block`, `get_block_template`, `get_outs`, `get_output_distribution`,
`send_raw_transaction` and `get_public_nodes` are on the restricted surface. A
public client with valid PoW reaches full block validation through
`submit_block`.

**Options that mislead:**

- `--restricted-rpc` defaults to false, so the main port is admin.
- `--rpc-restricted-bind-port` adds a second, restricted server.
  `--rpc-login` applies to it too, unless `--rpc-restricted-no-login` is set.
  Binding it off loopback needs no `--confirm-external-bind`.
- `--public-node` restricts nothing. It advertises an RPC port to peers, and
  the daemon refuses to start if that port is not restricted
  (`parse_public_rpc_port`, `src/daemon/main.cpp`).

**Before any login.** The epee HTTP parser (`http_protocol_handler.inl`) and
the digest parser (`contrib/epee/src/http_auth.cpp`) see the bytes before the
login check and the restriction. Both are pre-authentication surface on every
HTTP RPC server, `monero-wallet-rpc` included.

**The HTTP daemon RPC bans hosts.** A failed chain lookup in `get_blocks.bin`
or `get_hashes.bin` adds to a score (`core_rpc_server::add_host_fail`). Above
`RPC_IP_FAILS_BEFORE_BLOCK` the host goes on the P2P block list, which every
HTTP RPC server of the daemon uses as its filter. Loopback is not exempt, so
clients behind one local forwarder share a ban. `--disable-rpc-ban` turns it
off.

**Who opened the interface decides whether admin reach is a finding.**

- *The operator pointed the client at the admin port.* That client can already
  do far worse by design. A finding only it can reach is usually not a
  finding.
- *The request arrived uninvited*, from a browser page or a co-resident
  process reaching `127.0.0.1:18081`. Nobody trusted that client. Rate the
  effect, less the user-interaction step where one is needed. The
  `Unrestricted-RPC-only` row under Severity does not apply.

The case behind the second rule is a cross-site request to `/stop_daemon` on a
default daemon:

- `MAP_URI_AUTO_JON2_IF` never checks the HTTP method, and
  `json::load_from_json` accepts an empty or whitespace-only body as `{}`.
  Missing fields get their defaults, so a `GET` with no body can run a JSON
  URI handler. `/json_rpc` and the `.bin` endpoints need a body. A page can
  also send a simple `POST` with a body.
- CORS headers decide only whether the page can read the reply. The request
  has already run.
- The server parses `Host` into `http_header_info::m_host` and compares it to
  nothing, so DNS rebinding can make replies readable too. A grep for `m_host`
  also hits unrelated members in `abstract_tcp_server2.*` and `http_client.h`.

**ZMQ RPC** (`src/rpc/zmq_server.cpp`, `daemon_handler.cpp`) is on unless
`--no-zmq` is given. It binds `127.0.0.1`, has no authentication, and is
unrestricted unless `--restricted-zmq-rpc` is set. That mode has its own
blocked list (`blocked_in_restricted_mode`, `zmq_restricted_methods.cpp`) and
its own `restricted_max_*` limits, and its help text disclaims filtering of
sensitive data. A browser cannot speak ZMTP. A co-resident process can. When a
restriction changes on one RPC server, check the others.

**`monero-wallet-rpc`** requires digest login unless `--disable-rpc-login` is
set. With no login configured it generates a random password. Reach without
that login is a finding. So is a state-changing call that gets past the
wallet's own `--restricted-rpc`, which is off by default.

## 3. Deserialization — the widest surface

`src/serialization/`, `contrib/epee/include/serialization/`,
`contrib/epee/include/storages/`

This is where attacker-chosen counts meet `resize()` and `reserve()`. The
limits are uneven, so find the one on your path before you report or refute:

| Input | What bounds the counts |
| --- | --- |
| Levin payload | `default_levin_limits` |
| Daemon's `.bin` reply, parsed by the wallet | `default_http_bin_limits` |
| `.bin` request, parsed by the daemon | no `limits_t`; only `MAX_RPC_CONTENT_LENGTH` and the bytes that arrived |
| JSON | `EPEE_JSON_RECURSION_LIMIT_INTERNAL`, and on a server the body cap |
| Consensus blobs (`binary_archive`) | the bytes left in the input |
| ZMQ RPC (rapidjson) | the ZMQ frame cap |
| Boost archives (old wallet caches) | nothing (section 8) |

`portable_storage::limits_t` defaults to **unlimited**, so a new caller that
does not pass one gets no count limit. `flows.md` ("Three limit regimes on one
parser") has the numbers. `refutations.md` says when the reader already bounds
the allocation.

## 4. Daemon → wallet — the daemon is NOT trusted

`src/wallet/wallet2.cpp`, `src/wallet/node_rpc_proxy.cpp`

The case to rate against is a GUI wallet or `wallet-rpc` using a public remote
node. In scope is anything the node can say that corrupts wallet memory,
crashes the wallet, makes it spend wrongly, or makes it reveal which outputs
are its own. The wallet holds keys, and `wallet-rpc` often runs unattended at
exchanges and services.

Ask of each value the wallet takes: what does it do if the node lies? The
node supplies:

- **Blocks and transactions**, parsed by `process_parsed_blocks`,
  `process_new_blockchain_entry` and `process_new_transaction`. The epee HTTP
  client (`contrib/epee/include/net/http_client.h`) parses the reply first.
- **Decoys**: `get_output_distribution` and `get_outs`.
- **The fee** (`get_fee_estimate`) and the height.
- **Data behind proofs**, such as spent status, `in_pool` and confirmations.
  It cannot swap the transaction itself. `get_tx_for_proof` and
  `check_reserve_proof` compare the hash with the txid, and refetch a pruned
  v1 transaction whole.

Outside the proof paths, a pruned v1 transaction is not authenticated.
`get_pruned_tx` takes its hash from the reply ("for v1, we trust the daemon").

**A network attacker is usually equivalent to the node.** `--daemon-ssl`
defaults to `autodetect`, which authenticates nobody:

- If the TLS handshake fails, `blocked_mode_client::connect`
  (`net_helper.h`) reconnects in plaintext.
- If it succeeds, the verify callback in `contrib/epee/src/net_ssl.cpp`
  accepts any certificate and logs "SSL peer has not been verified".

A pinned fingerprint or a CA file authenticates the node only when SSL support
is `enabled`. Giving one on the wallet's command line sets that, unless
`--daemon-ssl` is given too.

**Only some front ends refuse weak verification.** List the checks with
`git grep -n has_strong_verification -- src contrib`.

- *Refused:* a proxy, or SSL support set to `enabled`, without strong
  verification, unless any certificate is explicitly allowed. The check is
  `verification_required` in `make_basic` (`src/wallet/wallet2.cpp`), for the
  wallet startup options, and in `wallet_rpc_server::on_set_daemon`.
- *Strong* means a user CA, a pinned fingerprint or a `.onion` or `.i2p` host.
  System CAs do not count (`ssl_options_t::has_strong_verification`,
  `contrib/epee/src/net_ssl.cpp`).
- *Not checked:* `WalletImpl::doInit` (`src/wallet/api/wallet.cpp`) and
  simplewallet's interactive `set_daemon` command
  (`simple_wallet::set_daemon`). Through `src/wallet/api/`, a proxied clearnet
  daemon can stay on `autodetect`.

**`--trusted-daemon` is about privacy and correctness, not parsing.** The
wallet assumes it for `localhost`, `*.localhost` and loopback literals
(`tools::is_local_address`). It unlocks:

- mining control, `rescan_spent` and spent checks on key-image import;
- naming the wallet's own amounts in the histogram request behind
  `sweep_unmixable`. An untrusted daemon is asked for the whole histogram, and
  its answer still picks the outputs;
- `scan_tx` re-requesting transactions the user did not name;
- the daemon's own error text.

It does not make the daemon's data safe to parse.

What each call leaks is in `privacy-and-network.md`, "Wallet-to-daemon leaks".

## 5. On-chain data → the recipient's wallet

`wallet2::process_new_transaction`, `process_outgoing`, the coinbase and
`tx_extra` paths, `src/cryptonote_basic/tx_extra.h`

Any sender or miner can put consensus-valid data on chain. The recipient's
wallet parses it, decides what it owns, and reports a balance that an exchange
or merchant credits. The classes:

- **Double counting.** Duplicate or extra transaction public keys make the
  wallet count one output several times. An exchange for a Monero fork was
  robbed through this.
- **Burning.** A sender pays many outputs to one one-time key. Only one can
  ever be spent, so a wallet that credits more than one shows money that does
  not exist. `wallet2` keeps only the largest.
- **Crafted coinbase.** A miner shapes a coinbase so the wallet credits an
  amount it did not receive.
- **Lock times.** The wallet shows an output locked far into the future as
  spendable. Relay refuses a nonzero `unlock_time`; a miner can still include
  one.

The question here is never only "can this crash". Ask: can a sender make the
wallet report funds it cannot spend, or miss funds it owns? Both are fund loss
for whoever acts on the balance. `past-vulnerabilities.md` ("Wallet accounting
and `tx_extra` parsing") has the mechanisms and today's guards.

## 6. Co-signer messages — multisig and cold signing

`src/multisig/`, `src/wallet/wallet2.cpp` multisig paths,
`src/wallet/pending_tx_validation.cpp`, and the unsigned and signed transfer
blobs a cold wallet exchanges

A co-signer is a counterparty, not a colleague. The wallet holds a key share
and combines it with something a stranger chose. These are all
attacker-controlled input:

- key-exchange rounds (`parse_and_validate_msg` in `multisig_kex_msg.cpp`);
- partial signatures, and the nonce commitments they carry;
- the unsigned and signed transaction blobs carried between a view-only
  wallet and an offline signer.

A finding here is a message that makes the wallet reuse a nonce, reveal a
share, or sign a different transaction than the one shown.

**Most of the enforcement is in `pending_tx_validation.cpp`**, not
`wallet2.cpp`. The `wallet2` functions of the same names are thin wrappers
that add a key-image check when the caller asks for one
(`make_transfer_ki_resolver`). These paths call it:
`parse_unsigned_tx_from_str`, `sign_tx`, `parse_tx_from_str`,
`make_multisig_tx_set`, `save_multisig_tx`, `parse_multisig_tx_from_str`,
`load_multisig_tx`, `sign_multisig_tx` and `cold_sign_tx`. `commit_tx` calls
it too, but a failure there does not stop the relay. Read both files before
you conclude a blob goes unchecked. `subsystems-wallet.md` says what these
checks cannot cover.

An M-of-N setup assumes a threshold of the signers is honest, and the rest are
not. Say which assumption a finding breaks. Multisig is off by default behind
an experimental flag. That limits who is exposed. It does not make the code
unreachable.

## 7. Hardware device responses

`src/device/device_ledger.cpp`, `src/device_trezor/`, `device.hpp`

"The device is trusted" does not settle a question here. The user trusts the
device INSTEAD of the host, so each side is hostile input to the other:

- *Device to host.* A malicious or spoofed device can return key material, a
  signature over the wrong data, or a malformed reply. The host parses it in
  `device_ledger::exchange`, `receive_secret` and the protobuf code under
  `device_trezor/trezor/`. Report a change that widens what the host accepts.
- *Host to device.* A compromised host can have the device display one thing
  and sign another, or coax key material out of it.

The Trezor `BridgeTransport` speaks plain HTTP and JSON to `127.0.0.1:21325`,
or to `TREZOR_BRIDGE_PORT`. Any local process holding that port can pose as
the device. `UdpTransport` is always compiled, but device enumeration tries it
only in builds with `WITH_DEVICE_TREZOR_UDP`.

## 8. Wallet cache, key files and other blobs the user is handed

"The user opened a file they were given" is realistic for custodial and
multi-user setups. Treat cache parsing as untrusted input, not as local state.

**The attacker does not need the wallet's keys.** `wallet2::load_wallet_cache`
decrypts with ChaCha20, which has no MAC, and tries `binary_archive`, then
older Boost schemes. If all of them fail, it parses the raw file as an
**unencrypted** `portable_binary_iarchive`, then `binary_iarchive`. The index
checks against `m_transfers` and the address check run only after parsing.

**The Boost fallbacks have no bound on counts.** They `resize`, and so touch,
whatever the stream's count says, for vectors and for strings.
`binary_archive` checks the count against the bytes left.

Other blobs that arrive from outside and are parsed or believed:

- `import_key_images`, `import_outputs_from_str`, `import_multisig` and
  `parse_uri`.
- The proof checkers: `check_tx_proof`, `check_spend_proof` and
  `check_reserve_proof`. A proof that verifies when it should not is a
  finding, because its purpose is to convince a stranger.
- `.raw` bootstrap files in `monero-blockchain-import`. Its
  `--dangerous-unverified-import` skips verification.

## 9. Consensus validation

`src/cryptonote_core/blockchain.cpp`, `tx_pool.cpp`,
`tx_verification_utils.cpp`, `src/cryptonote_basic/`, `src/ringct/`,
`src/crypto/`, `src/hardforks/`

Ask two questions of any change here. Does every node still reach the same
verdict on every block and transaction? Can anything create money? The input
is an ordinary transaction from anyone, or an ordinary block from any miner.

**Which layer a rule lives in matters as much as the rule.** A rule that moves
between layers can silently stop running on some path.

| Layer | What it enforces | Where it does not run |
| --- | --- | --- |
| `ver_non_input_consensus` (`tx_verification_utils.cpp`) | blob ≤ `CRYPTONOTE_MAX_TX_SIZE`, version bounds, weight ≤ `get_transaction_weight_limit`, RingCT semantics and batched range proofs | below the fast-sync height |
| → `core::check_tx_semantic` | input types, output keys are valid points (`check_outs_valid`), amount overflow (`check_money_overflow`), key-image domain and uniqueness within the tx, no repeated ring member, output types and view tags per fork (`check_output_types`) | below the fast-sync height |
| → `Blockchain::check_tx_outputs` | RCT and range-proof types per fork, zero clear amounts in v2, `check_output_types` again | below the fast-sync height. `ver_non_input_consensus` is its only caller |
| `Blockchain::check_tx_inputs` | ring size, at least two outputs, inputs sorted by key image, the 10-block minimum age (`CRYPTONOTE_DEFAULT_TX_SPENDABLE_AGE`), unlock times, key image not already spent, ring signatures | below the fast-sync height, and for alt-chain blocks until a reorg applies them. The signature check is also skipped when a stored verification ID matches |
| `prevalidate_miner_transaction`, `validate_miner_transaction` | the coinbase: one `txin_gen` at the block height, unlock at height + `CRYPTONOTE_MINED_MONEY_UNLOCK_WINDOW`, version, RCT type and output types per fork, and the claimed amount against reward plus fees | the coinbase never goes through `check_tx_semantic`, so its output keys are not checked as valid points |
| The DB | no duplicate key image or txid anywhere in the chain | — |
| `tx_memory_pool::add_tx` (**relay only**) | minimum fee (`check_fee`), `MAX_TX_EXTRA_SIZE`, `unlock_time == 0`, conflicts with key images already in the pool | blocks. A transaction mined by someone else skips all of these |

Two consequences reviewers miss:

- **Relay rules are not consensus.** Fee, `tx_extra` size and unlock time are
  pool policy on master, so changing them is not a fork. Applying one to block
  validation tightens consensus, and must be gated on a hard-fork version. On
  the FCMP++ branch (`01a30a80a`, 2026-12-12) `tx_extra` size and
  `unlock_time == 0` become consensus at v17 (`HF_VERSION_REJECT_LARGE_EXTRA`,
  `HF_VERSION_REJECT_UNLOCK_TIME`). The fee stays policy. Check which version
  a change targets.
- **The pool remembers verdicts, and blocks trust them.** Pool metadata in
  LMDB stores `nic_verified_hf_version` and `valid_input_verification_id`.
  `get_block_template_backlog` and `handle_block_to_main_chain` skip
  `ver_non_input_consensus` when the stored version equals the current one,
  and skip ring signatures when the ID matches. The values survive a restart.
  - A non-input rule tightened **without** a new hard-fork version is never
    re-checked on transactions already in the pool.
  - The ID hashes only the txid and the ring members, so a changed signature
    check is not re-run on them even at a fork.
  - If `is_transaction_ready_to_go` passes a transaction that block validation
    rejects, every default miner that holds it builds invalid blocks. A pool
    entry that fails that check is only skipped, and some are held by design.

**Economic rules.** All of it is integer arithmetic, and some lives in
`contrib/epee`: `mul128` and `div128_64` (`int-util.h`), `misc_utils::median`
and `rolling_median_t`. A change there can be a consensus change.

- `get_block_reward` (`cryptonote_basic_impl.cpp`) cuts the reward above the
  median weight and refuses a block above twice the median. From
  `HF_VERSION_EXACT_COINBASE` the coinbase must claim the amount exactly.
- Transaction weight is not blob size (`get_transaction_weight`, the
  bulletproof clawback).
- **Every consensus value must be recomputable from the chain alone.** Past
  bugs here were caches: the long-term block weight cache and the
  timestamp/difficulty cache each drifted from the chain. The verdict must not
  depend on cache warmth, startup order or which node did a refresh.
- Spam that grows the medians and miners that hold them down are both studied
  attacks. Rate a change that makes either cheaper by its effect on fees and
  on the cost of verifying a block.

**Difficulty and time.**

- `next_difficulty` has three callers that must agree:
  `get_difficulty_for_next_block`, which is cached,
  `get_next_difficulty_for_alternative_chain`, and `recalculate_difficulties`,
  which rewrites the stored cumulative difficulties. `check_hash` has a 64-bit
  and a 128-bit path.
- `check_block_timestamp` compares the upper bound with the node's **clock**.
  Checkpoints apart, it is the one acceptance rule at current versions that is
  not a function of the chain. That is tolerable only because the rejection is
  not permanent. Ask whether a change makes a verdict depend on anything else
  local.
- Timestamps steer difficulty, so a miner who controls them steers it.

**Proof of work.** The order of checks on peer blocks matters. A block under a
seed that is neither the main nor the secondary one rebuilds a RandomX cache,
one thread at a time (`rx_slow_hash`). Ask whether PoW still runs before other
expensive work, and whether a peer can make the node switch seeds repeatedly.
`subsystems-crypto.md` has the seed rules and the paths that must agree.

**Trust roots.**

- *Hard-coded checkpoints* (`src/checkpoints/checkpoints.cpp`) are the only
  limit on reorg depth. An alt block is refused only at or below the highest
  checkpoint that the node has already passed
  (`checkpoints::is_alternative_block_allowed`).
- *Fast sync* (`src/blocks/checkpoints.dat`, its sha256 pinned in
  `blockchain.cpp`, `--fast-block-sync` on by default) covers nearly the whole
  mainnet chain at release. Up to that height the node skips PoW,
  `ver_non_input_consensus` and input checks. For that history, supply
  integrity rests on the release binary. A change to that file, its hash or
  what the fast path skips changes what a new node trusts.
- *DNS checkpoints* are in section 11.

**Hard forks.** Heights are in `src/hardforks/hardforks.cpp`, the
`HF_VERSION_*` constants in `src/cryptonote_config.h`. `HardFork::check`
requires a block's major version to equal the scheduled version, and its minor
version (the vote) to be at least that. Gate every behaviour change to the
right version. Check `>` against `>=` at the boundary, and the grace forks
where two values are allowed. Ask explicitly whether an ungated change makes
old and new nodes disagree.

**Reorgs.** `pop_block_from_blockchain` returns transactions to the pool
already marked verified for the popped version. Alt blocks are fully validated
only when a reorg applies them. Check that an alt-chain path applies the same
rules as the main-chain path. They have diverged before (the RandomX seed
entry in `past-vulnerabilities.md`).

**Determinism.** Outside proof of work, consensus uses no floating point; keep
it that way. RandomX and CryptoNight variant 2 do use it, so compiler flags
and rounding modes matter there. Watch for:

- `assert` guarding consensus arithmetic. Release builds compile it out, and
  `get_block_reward` relies on some.
- `size_t` arithmetic that differs on 32-bit.
- Anything that depends on unordered-container iteration, sort stability,
  `getenv`, build flags or DB contents.

Cuprate, a second node implementation, follows the same rules. A monerod quirk
is a split risk too.

**Canonical encodings.** The DB compares key images byte for byte. That is
sound only because decoding is canonical: `ge_frombytes_vartime` rejects
non-canonical points and `sc_check` rejects non-canonical scalars. A
replacement decoder, such as a Rust library or a new `ge_*` routine, must
accept and reject exactly the same inputs. Otherwise two encodings of one key
image both become spendable. `mx25519` is not such a decoder: it works on
X25519, and no consensus check calls it.

**FCMP++ and Carrot** (`src/fcmp_pp/`). No consensus check on master calls
this code. Rate it as it will run once activated, not as dead code.
`subsystems-fcmp-carrot.md` has what is live on master, what the branch adds
and the questions to ask. Three things decide severity here:

- **It adds consensus state, not only rules.** Every node must build the same
  curve tree from every output already on chain, malformed ones included, and
  restore it exactly after a reorg.
- **A Rust panic is a node abort.** Both Cargo profiles set `panic = "abort"`
  and `overflow-checks = true`. A panic or overflow that a relayed transaction
  can reach stops every node, and C++ cannot catch it.
- **Verification costs far more per input than a ring signature.** Cost per
  byte becomes a DoS question.

FCMP++ removes ring statistics and decoy selection. Fee, output-count and
`tx_extra` fingerprints and every network-level leak remain.

## 10. Build and CI

`CMakeLists.txt` files, `.github/workflows/`, `contrib/depends/`,
`contrib/guix/`, `.gitmodules`, `src/fcmp_pp/fcmp_pp_rust/Cargo.toml` and
`Cargo.lock`

This is not consensus code, but it is a supply-chain surface. Report a change
that does any of these, even though it is not a memory-safety bug:

- alters what gets compiled in, or weakens a release workflow;
- removes a hardening flag, narrows its condition, or turns `USE_HARDENING`
  off;
- changes a dependency source or a pinned hash, including a submodule commit
  or a Cargo git `rev`;
- drops `--locked` from the Rust build. A crate pinned by `branch` is held
  only by `Cargo.lock`.

Release integrity rests on the reproducible Guix builds and the signed hashes.
`build-and-tests.md` has the flags and their exceptions.

## 11. DNS and the other ways the node learns about the world

`src/common/dns_utils.cpp`, `src/common/updates.cpp`,
`node_server::get_seed_nodes`, `core::check_updates`,
`core_rpc_server::on_get_public_nodes`

- **Seed nodes are compiled in.** `get_seed_nodes` and `get_ip_seed_nodes`
  (`net_node.inl`) hold the IP, onion and I2P addresses. No DNS lookup finds
  seeds. A change to those lists changes which peers every new node trusts
  first, which is an eclipse question.
- **Operator hostnames are always resolved.** `append_net_address`
  (`net_node.inl`) resolves hostnames given to `--add-peer`,
  `--add-priority-node`, `--add-exclusive-node` and `--seed-node` with the
  system resolver, whatever `--proxy-allow-dns-leaks` says. That option gates
  only the automatic lookups below.
- **TXT records** (`load_txt_records_from_dns`) need a valid DNSSEC answer and
  the same record set from a majority of the domains. They feed update checks
  (`--check-updates`, default `notify`), DNS checkpoints and the DNS blocklist
  (`--enable-dns-blocklist`, default off). Whoever controls the moneropulse
  zones is trusted here, by design. The unrestricted `/update` RPC uses the
  same gate (`core::is_dns_allowed`). It refuses to download over an existing
  `path` unless that file already has the announced SHA-256.
- **DNS checkpoints are fetched on mainnet without
  `--enforce-dns-checkpointing`.** Once the node is synced, each new block
  calls `core::update_checkpoints`, which fetches at most hourly. It does not
  run during initial sync. `--disable-dns-checkpoints` stops it, and so does
  `--proxy` without `--proxy-allow-dns-leaks`.
  - *Unenforced*, a mismatch with the local chain is only logged.
  - *Enforced*, the node also fetches at startup, and a mismatch rolls the
    chain back. A DNS checkpoint that conflicts with a known one stops the
    daemon. A failed fetch does not (`load_checkpoints_from_dns` returns
    true).
  - A `checkpoints.json` in the data directory is enforced without a flag, for
    heights above the highest known checkpoint. The same function rereads it
    at most every 10 minutes. Both settings above turn it off too.
- **OpenAlias** (`addresses_from_url`) turns one resolver's TXT answer into a
  payment address, with no majority check. It returns addresses whatever the
  DNSSEC status. `address_from_txt_record` checks only their length and base58
  checksum, not the network or the keys. Every caller takes the first address,
  but they treat DNSSEC differently:
  - The wallet RPC handlers and the daemon's `start_mining` command refuse any
    status except `dnssec_status::valid`.
  - simplewallet's `oa_prompter` shows the status and asks the user, who can
    accept an unsigned or bogus answer.
  - `WalletManagerImpl::resolveOpenAlias` returns the address and a
    `dnssec_valid` flag. The flag does not tell bogus from unsigned, and
    nothing there checks the network type.

  List the callers with `git grep -n -w
  'addresses_from_url\|get_account_address_from_str_or_url\|get_account_address_as_str_from_url'
  -- src`.
- **Public nodes.** Peers advertise an RPC port in their handshake and
  peer-list entries. `get_public_nodes` (restricted surface) serves those
  entries to wallets, which offer them as remote nodes. A P2P peer can
  therefore nominate itself as a wallet's remote node (section 4).
- **ZMQ pub** (`--zmq-pub`, off by default) has no authentication. A
  non-loopback address only logs a warning; the socket still binds, and no
  confirm flag is needed. Its `ZMQ_XPUB` socket parses subscription requests
  from anyone who connects.

**Not surfaces any more:** DNS seed lookups, the multisig messaging system,
bootstrap-daemon mode, RPC payments and UPnP. `rpc_credits_per_hash` is still
parsed from peers, but only displayed. `--igd` and `--no-igd` are accepted and
do nothing. Notify hooks (`--block-notify`, `--tx-notify` and the rest) use
`tools::spawn` with `execve` and no shell, and substitute only hashes and
integers.

## Severity

The ladder is `CRITICAL`, `HIGH`, `MEDIUM`, `LOW`. The finding standard
(`.claude/specs/finding-spec.md`) summarises it. Rate in this order:

1. Name the asset the defect harms and the adversary who can reach it.
2. Find the row in a tier below.
3. Apply the modifiers.

**CRITICAL** — harm to the whole network, or theft with no special position.

- Counterfeiting or inflation reachable by anyone who can submit a
  transaction or mine a block: range proof, balance, key-image uniqueness or
  subgroup checks. Any consensus proof that accepts a forgery is here: a range
  proof, CLSAG or MLSAG, the FCMP++ membership proof or SA/L.
- A consensus divergence between nodes running shipped code on an ordinary
  block or transaction. This includes a fork-gating error in staged code that
  would split the chain when it activates.
- A crafted transaction or block that crashes or stalls **every** default node
  it reaches, because relay or mining delivers it everywhere. A Rust panic
  under consensus counts, since it aborts the node.
- Anything that stops the chain: a pool or template rule that makes default
  miners build invalid blocks, or a valid block nodes cannot accept.
- Memory corruption or code execution reached from an unauthenticated peer,
  the restricted RPC, a remote daemon talking to a wallet, or on-chain data
  parsed by a wallet.
- A wallet crediting funds that do not exist or cannot be spent, triggered by
  any sender or miner.

**HIGH** — harm to individual nodes or users, from a position anyone can
take.

- A relayed transaction or a block that is cheap to make and expensive to
  verify, slowing every node it reaches without crashing them.
- A consensus rule that no longer holds as intended, when every node still
  agrees and nothing is minted, such as a limit or minimum age that can be
  bypassed. If the rule protects supply, it is CRITICAL instead.
- Crash, permanent hang or OOM of a default node by an unauthenticated peer or
  restricted-RPC client. A thread the node needs that never returns is a
  permanent hang, even if other threads still answer.
- A remote daemon crashing a wallet, making it spend more than the user chose,
  or learning which outputs or transactions are the user's.
- A privacy break that weakens every transaction the reference wallet makes,
  or that is written into the chain: decoy-selection bias, a wallet
  fingerprint, a link between addresses or between the real spend and the
  decoys.
- Any protocol-level privacy break, defined below the tiers.
- Theft or key disclosure by a counterparty the protocol is meant to tolerate:
  a multisig co-signer, the hot wallet in cold signing, a host against a
  hardware device.
- Control of a wallet by someone who was not given it: a bypassed wallet-rpc
  login or restriction, or an unprivileged local process reaching it.

**MEDIUM** — it needs a significant position, or the effect is limited.

- An on-path network position or control of the DNS resolver, for anything
  short of the CRITICAL rows.
- A miner below 50% hashrate exploiting reorg depth, timestamps or block
  withholding.
- Resource exhaustion that slows a node down and then ends, without a crash
  or a permanent hang.
- An out-of-band wallet proof check that accepts a forged proof:
  `wallet2::check_tx_proof`, `check_spend_proof`, `check_reserve_proof`,
  `check_tx_key` or a message signature (`wallet2::verify`).
- A privacy leak to an observer who must be in a particular place at a
  particular time, which is not written into the chain and is not
  protocol-level, such as linking a node's Tor and clearnet identities.
- A sender making a wallet unable to spend or sweep, without loss.
- A timing, cache or memory-access leak of secret key material (a spend or
  view key, a Carrot or FCMP++ secret, a multisig share) with a named observer
  who can measure it, such as a co-located process or a peer timing replies.
  HIGH when a remote observer can recover a spend key.
- A HIGH effect that only works if the user takes an action the attacker
  needs, such as visiting a page while the daemon runs (a cross-site
  `stop_daemon`).

**LOW** — defence in depth, or a real defect with no attacker path today.

- Code with no production caller, or reachable only from trusted
  configuration or an operator who opened the admin interface on purpose.
- A side channel with no observer who can measure it. Name the observers you
  considered.
- Attacks needing more than 50% of hashrate, which the VRP puts out of scope.
- Hardening: a missing check that something else already enforces.

**A protocol-level privacy break is HIGH at least.** It is a flaw in what
Monero's protocol itself reveals, not one wallet's or one node's mistake:

- the transaction format, and what consensus accepts in it;
- the membership and spend proofs (rings, CLSAG, FCMP++) and key images;
- output and address construction (subaddresses, Carrot, view tags, encrypted
  amounts);
- the relay protocol's origin hiding (Dandelion++).

It lets an observer link a spend to the output it spends, link outputs,
addresses or transactions to each other, learn an amount, or find where a
transaction came from, for users who follow the protocol as designed. It is
HIGH whichever wallet built the transaction and wherever the observer has to
sit. The observer-position MEDIUM row and modifiers 3 and 4 do not lower it.
Only modifier 6 does, for code that is not and will not be live. It is
CRITICAL where a CRITICAL row also applies, such as the same flaw letting a
proof be forged.

**Modifiers.**

1. **Propagation raises.** If the input is relayed or mined before it does
   harm, it reaches every node, not one. A crash on validating a transaction
   that relays is CRITICAL, not HIGH.
2. **Permanence raises.** A privacy leak recorded in a transaction cannot be
   fixed by a later release. Do not discount it because a fix would be easy.
3. **User interaction lowers by one tier.** It must be an action the attacker
   needs the victim to take (visit a page, open a file, approve a signing
   request), not the ordinary use of the software. Syncing, receiving a
   payment and running `wallet-rpc` unattended are ordinary use.
4. **Non-default configuration lowers only for rare configurations.** Rate
   against the people who actually run it.
   - *Common, so no reduction:* `--restricted-rpc`,
     `--rpc-restricted-bind-port` and `--public-node` (public remote nodes),
     `wallet-rpc` (exchanges), `--tx-proxy` and `--anonymous-inbound` (privacy
     users), `--zmq-pub` (P2Pool miners).
   - *Rare, so lower:* `--dangerous-unverified-import`, `--disable-rpc-login`
     on a public interface, a debug build.
5. **Staged code is rated as it will run** (FCMP++, anything a future fork or
   new `RCTType` switches on).
6. **Unreachable lowers to LOW. It does not refute.**

Rate undefined behaviour by the worst the shipped build can produce;
`finding-spec.md` has the rule.

## Severity anchoring by boundary

The same ratings, looked up by where the input enters. This is a starting
point. The tiers and modifiers above decide.

| Reached from | Typical rating |
| --- | --- |
| P2P or restricted RPC (1, 2) | Memory corruption CRITICAL. One node crashed, hung or out of memory HIGH. A slowdown that ends MEDIUM |
| Unrestricted-RPC-only, by a client the operator pointed there; test-only code | LOW, usually not reportable |
| Cross-site or unattended reach to the default-unrestricted daemon (2) | Its effect, one tier lower for the visit. NOT the row above |
| Malicious daemon → wallet (4) | Memory corruption CRITICAL. Crash, wrong spend or owned-output leak HIGH |
| On-chain data → wallet (5) | Memory corruption or a wrong balance credited CRITICAL. Unable to spend, without loss, MEDIUM |
| Co-signer, cold-signing partner, device or host (6, 7) | Theft or key disclosure HIGH |
| A file or proof handed to the user (8) | A forged wallet proof accepted MEDIUM. A file the user must open: its effect, one tier lower (modifier 3) |
| Relayed transaction or mined block (9) | Inflation, forgery, divergence, a crash of every node or a halted chain CRITICAL. Cheap to make and expensive to verify, or a non-supply rule bypassed by everyone alike, HIGH |
| On-path network, DNS, or a miner below 50% (11) | MEDIUM |
| Any observer, for privacy | Protocol-level HIGH at least. In the reference wallet's transactions or written on chain HIGH. One place at one time MEDIUM |

## How this maps to the project's own scale

Monero's Vulnerability Response Process, the VRP (`monero-project/meta`,
`VULNERABILITY_RESPONSE_PROCESS.md`), has three tiers. Translate before you
quote one:

- Its HIGH "impacts network as a whole … results in the loss of monero". It is
  roughly CRITICAL here, plus fund-loss HIGH.
- Its MEDIUM "impacts individual nodes, routers, wallets, or must be carefully
  exploited". It is roughly the rest of HIGH here, plus MEDIUM.
- Its LOW "is not easily exploitable or is low impact".

The VRP pays less for "DoS's which do not crash a node remotely". It requires
any report made with AI assistance to disclose that, and to include a working
proof of concept and logs. A finding that rests on reading alone is a lead for
a human to confirm, not a report to send.
