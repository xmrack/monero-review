# Architecture

The structural facts that prevent a category error: which binary carries the
code, which parser reads the bytes, whose code it is, and whether a node's
verdict depends on it.

Checked against master `a9f6afe1d` (2026-12-30).

## What ships

- `src/daemon/` builds `monerod`.
- `src/simplewallet/` builds `monero-wallet-cli`. The CMake target is named
  `simplewallet`.
- `src/wallet/wallet_rpc_server.cpp` builds `monero-wallet-rpc`, a second
  front end over the same `wallet2`.
- `src/wallet/api/` is the `wallet_api` library that the GUI and mobile
  wallets link. It is `EXCLUDE_FROM_ALL`, so a default build skips it.

**The offline tools ship too.** The Guix build copies everything in
`build/bin` into the release archive (`contrib/guix/libexec/build.sh`). That
covers `src/blockchain_utilities/` (`monero-blockchain-import` and the rest),
`src/gen_multisig/` and `src/gen_ssl_cert/`. `src/debug_utilities/` does not
ship: it builds only with `BUILD_DEBUG_UTILITIES`, which a release leaves off.

## Link edges that surprise

- **`cryptonote_protocol` links `p2p`, and `p2p` links `cryptonote_core`.**
  Templates break the cycle: `node_server` takes the protocol handler as a
  parameter, and the handler takes the core.
  `src/rpc/instantiations.cpp` instantiates both.
- **`ringct` and `blockchain_db` link `fcmp_pp`**, and so the Rust archive.
  `monerod` and the wallets carry that code today.
- **`wallet` links `cryptonote_core`**, for transaction construction
  (`cryptonote_tx_utils.h`) and `tx_sanity_check.h`. A wallet never runs a
  `Blockchain`, so consensus checks there do not protect the wallet.
- **The `serialization` target is not the archive code.** It builds only
  `json_object.cpp`, the ZMQ JSON layer. The archives in `src/serialization/`
  are header-only.

## Which parser reads the bytes

The tree has four serialization systems and a separate rapidjson layer.
Settle this first for a change to any serialized struct: it decides who
controls the bytes and which bounds apply.

| bytes | read by |
|---|---|
| block and transaction blobs, `tx_extra` | `src/serialization/` archives. **Consensus**: the serialization is the format |
| Levin payloads, HTTP RPC bodies (`.bin` and JSON) | epee `portable_storage`, through the `KV_SERIALIZE` maps |
| ZMQ RPC requests | rapidjson: `src/rpc/message.cpp`, then `fromJsonValue` in `src/serialization/json_object.cpp`. A different JSON parser from epee's |
| ZMQ publisher output | written only: `wire` for the minimal formats, `toJsonValue` for full blocks and transactions |
| peer list file | Boost `portable_binary_iarchive`, then `binary_iarchive` (`peerlist_storage::open`) |
| wallet cache | `binary_archive`, then the Boost fallbacks (`wallet2::load_wallet_cache`) |
| wallet keys file | `binary_archive` envelope (`keys_file_data`), then rapidjson, then epee `load_t_from_binary` for `key_data`. The oldest files are that epee blob with no JSON |
| unsigned, signed and multisig transaction sets, output and multisig exports | `binary_archive` only. The older Boost formats are refused |
| LMDB rows | raw structs for indexes and metadata, `src/serialization/` for blocks and transactions |

- **`wire` has no reader.** `json_reader` is forward-declared in
  `contrib/epee/include/serialization/wire/json/fwd.h` and defined nowhere.
  No attacker bytes reach `wire` until a change adds one.
- **ZMQ `send_raw_tx` takes a transaction as JSON fields.**
  `DaemonHandler::handle` re-serializes it with `tx_to_blob` before
  `handleTxBlob`. A new transaction field needs a `json_object.cpp` entry too,
  or ZMQ drops it silently.
- **A transaction has two hand-written descriptions.** The consensus one is in
  `cryptonote_basic.h`. The Boost one, in `cryptonote_boost_serialization.h`,
  serves old wallet caches, `monero-blockchain-ancestry` and
  `tests/core_tests`. They can drift, and only the first is consensus.
- **A failed wallet cache decrypt is not the end.** `load_wallet_cache` then
  parses the raw file with Boost, without the wallet's keys. See
  `trust-boundaries.md`, boundary 8.

`macros.md` has the macro expansions. `subsystems-node.md` has the read paths
and their bounds.

## Vendored code

- **Submodules**: `rapidjson`, `randomx`, `supercop`, `gtest`, `mx25519`,
  `polyseed`, `utf8proc`. The PR diff shows only a commit ID for these.
- **In-tree copies with Monero-local changes**: `db_drivers/liblmdb`,
  `easylogging++` and `linenoise`. Comparing them with upstream misses local
  fixes; read `git log -- external/<dir>`.
- **`external/boost/archive/` is a parser of local files.**
  `#include <boost/archive/portable_binary_iarchive.hpp>` looks like system
  Boost but resolves here. It reads the peer list and old wallet caches.
- **`polyseed` and `utf8proc` enter through `src/mnemonics/` only**, so they
  see seed words and passphrases. Those can arrive over `monero-wallet-rpc`,
  but never from a peer or a daemon.
- **`mx25519` is a dependency of `cncrypto`**, so every binary links it.
  `subsystems-crypto.md` says who calls it.

## The Rust boundary

`src/fcmp_pp/fcmp_pp_rust/` is a static library that every node and wallet
links. A change under it, or to its `Cargo.lock`, is a supply-chain change
even when the diff looks like arithmetic.

- **`Cargo.toml` does not pin everything.** The monero-oxide crates share one
  git `rev`. The `crypto-bigint` patch names a *branch* of a personal fork, so
  only `Cargo.lock` holds its commit. The build runs `cargo build --locked`.
- **A Rust panic or integer overflow kills the process.** Both profiles set
  `panic = "abort"` and `overflow-checks = true`. A remotely reachable panic
  is a denial of service, not a caught error.
- **`fcmp++.h` is written by hand.** Size and alignment assertions on both
  sides cover the scalars, points, `OutputTuple` and the two scalar slices,
  but not `ObjectSlice` or `FcmpPpVerifyInputSliceUnsafe`, which also pass by
  value. CMake compiles `ffi_api_c_compat.c` to prove the header is valid C.
  Nothing compares the function signatures with `lib.rs`, so compare them
  yourself.

**FCMP++ is linked but not live.** No consensus check on master calls it and
no `HF_VERSION_*` names it. `blockchain_db` grows the curve tree only with
`ENABLE_FCMP_INTEGRATION`, default `OFF`. Calling it consensus-reachable is
wrong, and so is calling it absent. Pull requests add callers, so grep the
head under review. `subsystems-fcmp-carrot.md`, "On master", has the state.
Rate a defect as it will run once live: `refutations.md`, "Not refutations".

## Consensus versus everything else

The question is not which directory changed. It is whether a node running this
code reaches a different accept or reject verdict on the same block.

**Inside the fence, and easy to miss:**

- `src/cryptonote_basic/`: the types, `check_output_types`, difficulty,
  `hardfork.cpp`. `get_block_longhash` is split: the hash is in
  `cryptonote_format_utils.cpp`, the seed-hash wrapper in
  `cryptonote_core/cryptonote_tx_utils.cpp`.
- `tx_verification_utils.cpp`: `ver_non_input_consensus` serves both the pool
  and blocks. It is the only caller of `core::check_tx_semantic`.
- `src/serialization/`: a stricter or looser archive changes which blobs
  parse.
- `src/blockchain_db/`: validation reads its answers, and it rejects duplicate
  key images itself.
- `src/checkpoints/` and `src/blocks/checkpoints.dat`: they decide which
  history is accepted without full checks.
- `src/ringct/`, `src/hardforks/`, the consensus constants in
  `src/cryptonote_config.h`, `external/randomx/`, and the parts of
  `src/crypto/` that verification calls.

**Outside the fence:** relay policy in the pool, `src/p2p/`, `src/rpc/`, the
wallet, and `src/cryptonote_basic/miner.cpp`, because mining is not
verification.

**The pool is half inside.** `tx_memory_pool::add_tx` runs the same
`ver_non_input_consensus` and `Blockchain::check_tx_inputs` as block
validation. A defect found through the pool can still be a consensus defect.

Fork gates are the `HF_VERSION_*` names in `src/cryptonote_config.h` and the
tables in `src/hardforks/hardforks.cpp`. `trust-boundaries.md`, boundary 9,
says how to review one.

## The networks

`MAINNET`, `TESTNET` and `STAGENET` are chosen at run time. Their fork tables
differ, so a height or version that is safe on one can be wrong on another.

**`FAKECHAIN` is a fourth network**, used by `--regtest` and by any
`test_options` passed to `core::init`. It borrows mainnet's `get_config`, but
takes its forks from `test_options`. `--regtest` starts mainnet's newest fork
at height 1, so the functional tests never cross a fork boundary.

`FAKECHAIN` skips `load_compiled_in_block_hashes` and `BlockchainDB::fixup()`.
Code behind `m_nettype != FAKECHAIN`, the fast-sync path included, therefore
never runs in `core_tests` or the functional tests.
