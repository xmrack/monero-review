# Architecture

How the Monero tree fits together: the layers, what depends on what, and the
handful of structural facts that explain most of what looks strange when you
open a file here.

Verified against `monero-project/monero` master `ef78ff3d` (2026-11-13).
Line counts and link edges move; the shape does not. Re-check anything you are
about to put in a finding.

## What ships

Three executables and one library are the whole point of the tree:

- **`monerod`** — the node. `src/daemon/`, linking essentially everything.
- **`monero-wallet-cli`** — the CLI wallet. Built from `src/simplewallet/`;
  note the target is named `simplewallet` and only the output binary
  (`OUTPUT_NAME`) is called `monero-wallet-cli`
  (`src/simplewallet/CMakeLists.txt`).
- **`monero-wallet-rpc`** — `src/wallet/wallet_rpc_server.cpp`, a second
  front end over the same `wallet2`.
- **`wallet_api`** — `src/wallet/api/`, the library the GUI and the mobile
  wallets link. Marked `EXCLUDE_FROM_ALL`, so a default build does not
  produce it.

Everything else in `src/` is a library one of those links, or an offline tool
(`src/blockchain_utilities/`, `src/debug_utilities/`, `src/gen_multisig/`,
`src/gen_ssl_cert/`).

## The layer graph

Taken from `target_link_libraries` in each `CMakeLists.txt`, internal edges
only. Read it upward: a change low down is felt everywhere above it.

```
easylogging  liblmdb  qrcodegen                                 (external/, in tree)
randomx  rapidjson  supercop  polyseed  utf8proc  mx25519       (external/, submodules)
     |
   epee ......................... contrib/epee: portable_storage, Levin, HTTP, TLS
     |
 cncrypto ....................... src/crypto  (-> epee, mx25519, randomx)
     |
  common ........................ src/common  (-> cncrypto, unbound)
     |
  +--+------------+-------------+
  |               |             |
checkpoints   ringct_basic   fcmp_pp ......... src/fcmp_pp (-> cncrypto, common,
  |               |             |                            epee, libfcmp_pp_rust.a)
  |            device           |   src/device (-> cryptonote_format_utils_basic,
  |               |             |               ringct_basic, wallet-crypto)
  |               +-- ringct <--+   src/ringct (-> common, cncrypto, device, fcmp_pp)
  |               |     |
cryptonote_basic .+     | ...... src/cryptonote_basic (-> common, cncrypto,
  |                     |          checkpoints, cryptonote_format_utils_basic,
  |                     |          device, ringct_basic)
blockchain_db           | ...... src/blockchain_db (-> cryptonote_basic, fcmp_pp, ringct_basic)
  |                     |
cryptonote_core <-------+ ...... src/cryptonote_core (-> blockchain_db, ringct,
  |                                device, hardforks, version, wire)
  +---- net ...................... src/net (-> common, epee, cncrypto, libzmq)
  |      |
  |     p2p ...................... src/p2p (-> cryptonote_core, net, version)
  |      |
  |  cryptonote_protocol ......... src/cryptonote_protocol (-> p2p)
  |
  +---- rpc_base -> rpc -> daemon_rpc_server ...... src/rpc
  |
  +---- multisig ................. src/multisig (-> ringct, cryptonote_core)
  |
  +---- wallet ................... src/wallet (-> rpc_base, multisig,
         |                            cryptonote_core, mnemonics, device_trezor, net)
         +-- mnemonics ............ src/mnemonics (-> polyseed_wrapper, which links
         |                            polyseed_static, utf8proc, sodium,
         |                            cryptonote_basic)
         +-- wallet_api, wallet_rpc_server, simplewallet
```

Three edges in that graph surprise people, and all three are real:

- **`cryptonote_protocol` links `p2p`, not the other way round.** `p2p` links
  `cryptonote_core`. The protocol handler is a template parameterised on the
  core, and `src/p2p/net_node.h` is parameterised on the protocol handler;
  the cycle is broken by templates, not by layering.
- **`ringct` links `fcmp_pp`.** FCMP++ is in the build today (see below).
- **`cryptonote_core` links `wire`**, the newest of the four serialization
  systems.

`serialization` is the odd one out: `src/serialization/CMakeLists.txt` links
`cryptonote_basic`, `cryptonote_core` and `cryptonote_protocol` — backwards
from what the name suggests. That target builds only `json_object.cpp`, the
rapidjson `toJsonValue`/`fromJsonValue` layer of the ZMQ RPC, and is linked by
`rpc_pub`, `daemon_messages`, `daemon_rpc_server` and `daemon`; the archive
machinery itself is header-only and every user just includes it.

## Where the weight is

Ten files carry a disproportionate share of the risk, and all of them are
over 2,000 lines (approximate counts; `wc -l` for current ones):

| lines | file | why it matters |
|------:|------|----------------|
| ~16000 | `src/wallet/wallet2.cpp` | the entire wallet, one translation unit |
| ~11900 | `src/simplewallet/simplewallet.cpp` | the CLI command table and prompts |
|  ~7000 | `src/blockchain_db/lmdb/db_lmdb.cpp` | the only shipped `BlockchainDB` |
|  ~5600 | `src/cryptonote_core/blockchain.cpp` | validation and reorganisation |
|  ~5500 | `src/wallet/wallet_rpc_server.cpp` | the unattended wallet surface |
|  ~4100 | `src/crypto/crypto-ops.c` | Ed25519 arithmetic, C, `ref10`-derived |
|  ~3400 | `src/p2p/net_node.inl` | the node; a `.inl`, not a `.cpp` |
|  ~3200 | `src/rpc/core_rpc_server.cpp` | the daemon's HTTP surface |
|  ~3000 | `src/cryptonote_protocol/cryptonote_protocol_handler.inl` | the P2P trust boundary |
|  ~2100 | `contrib/epee/include/net/abstract_tcp_server2.inl` | the TCP connection layer under both P2P and HTTP RPC |

The `.inl` files are implementations, not inline helpers. Grep that
skips `*.inl` misses the most attacker-exposed code in the daemon.

## Four serialization systems, not two

This is the single most useful structural fact about the tree, and the count
is four, not the two that older notes claim.

1. **`contrib/epee/include/storages/portable_storage*`** — the object model
   under every RPC and P2P *payload*, in both a binary and a JSON encoding.
   Driven by the `KV_SERIALIZE` macro family. This is the one sitting directly
   on attacker bytes.
2. **`src/serialization/`** — the template archive machinery for blocks,
   transactions, and the wallet cache. Driven by `BEGIN_SERIALIZE_OBJECT` and
   `FIELD`. Consensus-defining: the serialization *is* the format. The
   `serialization` *target* is something else: `src/serialization/json_object.cpp`,
   the rapidjson `toJsonValue`/`fromJsonValue` layer that parses ZMQ RPC
   requests (`src/rpc/message.cpp`) — a separate parser from epee's JSON.
3. **`contrib/epee/include/serialization/wire/`** plus the `wire` and
   `wire-json` targets — the newest system, a typed writer built around
   `wire::object` and `WIRE_FIELD`. **Write-only on master**: `json_reader` is
   forward-declared in `wire/json/fwd.h` and never defined, and
   `contrib/epee/src/wire/` ships `write.cpp`, `json/write.cpp` and
   `error.cpp` with no reader.
   Used today by `src/rpc/zmq_pub.cpp` and
   `src/cryptonote_core/cryptonote_tx_utils.cpp`.
4. **`boost::serialization`** — persisted local state, in a dozen-plus
   headers (`git grep -lE 'boost/serialization|boost::serialization|BOOST_CLASS_VERSION' -- src`): the peer list (`src/p2p/net_peerlist_boost_serialization.h`), the
   wallet cache types (`src/wallet/wallet2_basic/wallet2_boost_serialization.h`;
   `wallet2::load_wallet_cache` reads the current cache with `binary_archive`; any
   file that fails that encrypted parse — old format, wrong key, bad envelope or
   crafted bytes — falls through to Boost `portable_binary_iarchive`, then
   `binary_iarchive`, over the raw **unencrypted** file bytes (the outer
   `catch (...)` logging "Failed to load encrypted cache, trying unencrypted"
   builds `portable_binary_iarchive` over `cache_file_buf`), so an attacker-supplied
   cache reaches the Boost parsers without the wallet's keys; see
   `trust-boundaries.md`),
   the multisig message store, and a second full description of the tx and
   block types in `src/cryptonote_basic/cryptonote_boost_serialization.h`.
   The wallet *keys* file is not Boost: it is a binary `keys_file_data`
   envelope around chacha20 (or legacy chacha8) encrypted JSON, whose
   `key_data` field is an epee portable-storage blob; the oldest keys files
   hold that epee blob directly, with no JSON. `wallet2::load_keys_buf`,
   `verify_password` and `query_device` in `src/wallet/wallet2.cpp` read it
   with `::serialization::parse_binary(buf, keys_file_data)`, rapidjson
   `json.Parse` and `epee::serialization::load_t_from_binary`;
   `wallet2_boost_serialization.h` contains no `keys_file_data` or
   `load_t_from_binary`.

Two consequences worth carrying:

- A transaction has **two independent serialization descriptions** — the
  consensus one in `src/cryptonote_basic/cryptonote_basic.h` and the Boost one
  in `cryptonote_boost_serialization.h`. They are maintained by hand and can
  drift. The Boost one is not consensus, but legacy wallet caches and
  `tests/core_tests` (`chaingen_serialization.h`) round-trip through it.
- "Which serializer" is usually the first question to settle about a change to
  a wire-facing struct, because the macro family tells you which parser an
  attacker reaches.

`macros.md` has the expansions; `subsystems-node.md` has the read paths and
their bounds.

## Vendored code, and the Rust boundary

`external/` is other people's code held to a different standard than `src/`:
`randomx` (proof-of-work), `supercop` (assembly Ed25519 behind the
`wallet-crypto` target, chosen by `MONERO_WALLET_CRYPTO_LIBRARY`, default
`auto`, in `src/crypto/wallet/CMakeLists.txt`), `db_drivers/liblmdb` (a
vendored LMDB carrying Monero-local commits:
`git log -- external/db_drivers/liblmdb`), `boost/archive` (an in-tree
`portable_binary_iarchive`/`oarchive` that reads the peer list and legacy
wallet caches — a parser of local files), `easylogging++`,
`rapidjson`, `gtest`, `qrcodegen`, and — added for the polyseed seed scheme,
in `external/CMakeLists.txt` — `polyseed` and `utf8proc`. Those last two
reach `src/` through one edge only: `target_link_libraries` in
`src/mnemonics/CMakeLists.txt` and
`src/mnemonics/polyseed/CMakeLists.txt` make `mnemonics` link
`polyseed_wrapper`, which links `polyseed_static`, `utf8proc`, `sodium` and
`cryptonote_basic`. `mx25519` (X25519, with MPL-2.0 assembly backends
behind the `MX25519_COPYLEFT` option) is added `EXCLUDE_FROM_ALL` in
`external/CMakeLists.txt` and reaches `src/` through `cncrypto`, which links
`mx25519_static` PUBLIC in `src/crypto/CMakeLists.txt`, so every library
above `cncrypto` carries it. On master only the `src/crypto/x25519.cpp`
wrapper and `tests/unit_tests/x25519.cpp` call it.
`contrib/epee/` is Monero's own but
predates most of `src/` and follows its own conventions (the epee dialect
in `coding-style.md`).

**Monero master builds Rust.** `src/fcmp_pp/fcmp_pp_rust/` is a
`crate-type = ["staticlib"]` crate that `src/fcmp_pp/CMakeLists.txt` links as
`libfcmp_pp_rust.a`. Its manifest pulls `ciphersuite 0.4.2` and
`dalek-ff-group 0.5.0` from crates.io, `helioselene` and the FCMP++ crates
(`ec-divisors`, `full-chain-membership-proofs`, `monero-fcmp-plus-plus*`) from
one git revision of `github.com/monero-oxide/monero-oxide`, and patches
`crypto-bigint` to a branch of a personal fork. Both cargo profiles set
`panic = "abort"` and `overflow-checks = true`, so a Rust panic or integer
overflow reached through the FFI terminates the whole process — a
remotely reachable panic is a DoS, not a caught error. The build runs
`cargo build --locked`. The Ubuntu CI jobs verify `rustup-init` by SHA-256
and install a pinned toolchain (`grep -n default-toolchain
.github/workflows/build.yml`); `src/fcmp_pp/fcmp_pp_rust/CMakeLists.txt`
maps each build target to a Rust target triple, and the Guix release build
vendors the crates (`contrib/guix/rust/config.toml`). A
change under `fcmp_pp_rust/` is a supply-chain change even when the diff looks
like arithmetic.

The C++ side guards the boundary: CMake `try_compile`s
`src/fcmp_pp/ffi_api_c_compat.c` and fails the build with
`"The FCMP++ FFI API header 'fcmp++.h' has broken compatibility with C"` if
the checked-in, hand-written header `src/fcmp_pp/fcmp_pp_rust/fcmp++.h` stops
being C-compatible.

**FCMP++ is staged, not live.** On master no consensus check calls it and
there is no `HF_VERSION_*` for it. `src/blockchain_db` grows the curve tree
only when built with `ENABLE_FCMP_INTEGRATION` (default `OFF`), and
`rct::batchVerifyFcmpPpProofs` in `src/ringct/rctSigs.cpp` has test callers
only (`codebase-notes.md`, "FCMP++ work"). Carrot is groundwork only: the
`txout_to_carrot_v1` output type, which `check_output_types` rejects, and
helpers such as `ge_p3_to_x25519` in `src/crypto/crypto-ops.h`. Torsion clearing is not part of FCMP++:
`crypto::get_valid_torsion_cleared_point_vartime` is in `src/crypto/`, is
used by `src/fcmp_pp/curve_trees.cpp`, and is live in shipped code through
`crypto::pubkey_clear_torsion`: `src/wallet/wallet2.cpp` (payment-ID
decryption in `process_new_transaction`, `get_tx_proof`, `check_tx_proof`,
`get_reserve_proof`, `check_reserve_proof`) and the Trezor signing protocol
(`src/device_trezor/trezor/protocol.cpp`; see `subsystems-crypto.md`).
`rct::verPointsForTorsion` has no production caller: it appears in
`rctSigs.h`, `rctSigs.cpp` and `tests/unit_tests/crypto.cpp` and nowhere else. Describing FCMP++ as
consensus-reachable today is wrong; describing the code as absent is also
wrong. Pull requests add callers, so grep the head you are reviewing. A
defect in it is still a finding, rated as it will run once live: see
`refutations.md`, "Not refutations".

## Consensus versus everything else

The line that matters for severity is not "which directory" but "does a node
running this reach a different accept/reject verdict".

Inside the fence: `src/cryptonote_basic/` (the types and their serialization,
`get_block_longhash`, difficulty, `HardFork` in `hardfork.cpp`),
`src/cryptonote_core/blockchain.cpp`, `src/cryptonote_core/tx_verification_utils.cpp`
(`ver_non_input_consensus`, used for both pool and block transactions),
`core::check_tx_semantic` in `cryptonote_core.cpp` (called from it),
`src/ringct/`, `src/crypto/` where it is on a verification path,
`src/hardforks/`, the consensus constants in `src/cryptonote_config.h`, and
RandomX in `external/randomx/`.

Outside it, but still shipped: the pool's *relay* policy (accepting a
transaction into the pool is local, mining it is not — but
`tx_memory_pool::add_tx` runs the same `ver_non_input_consensus` and
`Blockchain::check_tx_inputs` as block validation, so a defect found via
the pool may still be a consensus defect), `src/p2p/`,
`src/rpc/`, the wallet, `src/cryptonote_basic/miner.cpp` — mining is not
verification — and all of `tests/`.

Every behaviour change inside the fence has to be gated on a hard-fork
version. The gates are the `HF_VERSION_*` names in `src/cryptonote_config.h`
and the tables in `src/hardforks/hardforks.cpp`. Mainnet is
at v16 from block 2689608; there are separate tables for testnet and
stagenet, and they do not agree with mainnet.

## The three networks

`MAINNET`, `TESTNET` and `STAGENET` are selected at runtime, not at build
time, and carry different network IDs, address prefixes, ports, seed nodes
and — the part that bites — different hard-fork tables. A change tested only
on one is tested on one. `src/cryptonote_config.h` holds all three under
`namespace config` and its `testnet`/`stagenet` sub-namespaces.

## Reading order for a newcomer agent

1. This file.
2. `flows.md` — one end-to-end trace covering whatever the change touches.
3. The matching section of `subsystems-node.md`, `subsystems-wallet.md` or
   `subsystems-crypto.md`.
4. `macros.md` before believing any grep result.
