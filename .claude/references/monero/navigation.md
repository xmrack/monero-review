# Navigating the tree

How a search misleads you here, the recipes that beat a plain grep, and the
names and locations that suggest the wrong thing.

Every recipe was run on master `a9f6afe1d` (2026-12-30). Paths are relative to
the Monero checkout root. The patterns are ripgrep syntax.

## Before you grep

1. **`.inl` files are implementations.** `src/p2p/net_node.inl` and
   `src/cryptonote_protocol/cryptonote_protocol_handler.inl` hold most of the
   P2P node and the protocol handler. `net_node.cpp` has the proxy connects
   and `is_filtered_command`. A search limited to `*.cpp` and `*.h` misses the
   two most exposed files in the daemon.
2. **Generated code does not exist as text.** Macros produce the RPC and Levin
   dispatch functions, `operator==` on the `crypto::` key types, and most KV
   `load` and `store` functions. A grep for those names finds no definition.
   `macros.md` says which macro to search for instead.
3. **`git grep` skips submodules** unless you pass `--recurse-submodules`. Or
   use `rg`, or `rtool git external/<name> grep`. `src/fcmp_pp/fcmp_pp_rust`
   is only a C shim: the verifier is in monero-oxide, under `rust-deps/` when
   the run fetched it.
4. **The verdict flag is misspelled.** It is `m_verifivation_failed`, next to
   `m_verifivation_impossible`. The correct spelling matches nothing.

## Prefer the symbol index when a run has one

`rtool help` lists the commands. What each answer does not tell you:

- **`rtool callers` prints at most 60 text matches.** It says how many it
  dropped. For a common name, run `git grep -nw` yourself before you say that
  nothing else calls it.
- **`rtool callers` drops the namespace.** `Blockchain::init` returns the
  callers of every `init`.
- **cscope misses a call inside a macro argument**, and most guards are
  written that way. All calls to `passes_max_size_check` sit inside
  `CHECK_AND_ASSERT_MES(...)`, and `cscope -L3` finds none. Read the text
  matches too.
- **`cscope.out` leaves out `tests/`.** Those callers are in `tests.out`.
- **`rtool reach` and `rtool path` read a graph of one default Linux build of
  master.** They resolve virtual, template and callback calls. They do not
  hold calls the pull request adds, or callers under an option that is off,
  such as `ENABLE_FCMP_INTEGRATION`. A missing path proves nothing.
- **A graph of the head comes from the pull request's own code.** Treat it as
  a lead, never as evidence.

## Recipes

**All P2P commands, their IDs and their size caps:**
```
rg -n 'COMMANDS_POOL_BASE \+' src/p2p src/cryptonote_protocol
rg -n -A40 'get_command_max_bytes\(const int' src/cryptonote_basic/connection_context.h
```
The caps are not next to the commands. A command with no `case` there gets
`SIZE_MAX`, so only the connection's packet limit bounds it. Both limits are
enforced in `levin_protocol_handler_async.h`.

**A type's consensus or wallet serializer:**
```
rg -n 'BEGIN_SERIALIZE(_OBJECT)?(_FN)?\(' src
rg -n 'member_do_serialize\(|bool do_serialize' src
rg -n 'serialize_rctsig_|serialize_base\(|deserialize_vin\(|void serialize\(Archive' src
```
The first misses hand-written serializers. The second finds those named
`do_serialize` or `member_do_serialize`, such as the `tx_extra` padding and
merge-mining tags. The third finds the transaction and RingCT parsers, and the
boost ones.

**The byte that selects each variant type:**
```
rg -n '^VARIANT_TAG\(binary_archive' src
```
These lines are the only mapping, far from the structs they name. The
`tx_extra` ones are at the bottom of `tx_extra.h`.

**Types serialized as raw memory:** `rg -n '^BLOB_SERIALIZER' src`. A field
added to one changes the wire format with no other edit.

**Who parses epee binary, and with which limits:**
```
rg -n 'load_from_binary\(|load_t_from_binary\(' contrib/epee/include src
```
A call without a `limits` argument has no count caps. The daemon's `.bin`
endpoints are one such call, inside `MAP_URI_AUTO_BIN2`. `flows.md`, "Three
limit regimes on one parser", says what still bounds it.

**Fork gates:**
```
rg -n 'HF_VERSION_|hf_version|get_current_hard_fork_version|get_ideal_version|RX_BLOCK_VERSION' <dir>
rg -n 'version\s*(<|>|<=|>=|==)\s*[0-9]|use_fork_rules\(' <dir>
```
The second finds gates written as a number, as in `get_min_block_weight`. It
also prints transaction-version checks. `RX_BLOCK_VERSION` is a bare `#define`
in `src/crypto/hash-def.h`, not in `cryptonote_config.h`. A search for
`HF_VERSION_` alone misses every RandomX gate.

**Every request a wallet sends to the daemon:**
```
rg -n 'invoke_http_(bin|json|json_rpc)\(' src/wallet src/simplewallet
```
`wallet2.cpp` and `node_rpc_proxy.cpp` are not all of them.
`simplewallet.cpp`, `wallet_rpc_server.cpp` and `api/wallet_manager.cpp` parse
daemon responses too.

**RPC restriction:**
```
rg -n '_IF\(.*m_restricted' src/rpc/core_rpc_server.h
rg -n 'm_restricted' src/rpc/core_rpc_server.cpp
rg -n 'm_restricted|CHECK_IF_RESTRICTED_BACKGROUND_SYNCING|PRE_VALIDATE_BACKGROUND_SYNC' src/wallet/wallet_rpc_server.cpp
```
The daemon hides methods in the table and trims others in the handler. The
wallet RPC table has no restricted entries: a handler without one of those
checks is open in restricted mode. `CHECK_IF_BACKGROUND_SYNCING()` is not one
of them, although the name is close.

**Functions of a very large file, in order:**
```
rg -n '^([^ /#].*)?\bBlockchain::~?\w+\(' src/cryptonote_core/blockchain.cpp
```
The same works with `BlockchainLMDB::` in `db_lmdb.cpp` and `wallet2::` in
`wallet2.cpp`.

## Where things live when the name does not suggest it

| looking for | it is in |
|---|---|
| the P2P node and handler instantiation | `src/rpc/instantiations.cpp` |
| the RingCT consensus deserializer | `serialize_rctsig_base` and `serialize_rctsig_prunable` in `src/ringct/rctTypes.h`, **not** the `BEGIN_SERIALIZE_OBJECT` blocks of `rctSigBase`, `rctSigPrunable`, `rctSig`, `mgSig` or `clsag`. They do call the blocks of `BulletproofPlus`, `Bulletproof` and `rangeSig`, and of `ecdhTuple` for the older types |
| alternative chains | the LMDB `alt_blocks` table. There is no in-memory map |
| the RPC URI table | `src/rpc/core_rpc_server.h`, not the `.cpp` |
| the wallet cache types | `src/wallet/wallet2_basic/wallet2_types.h`. Their serializers are in two other files there: `wallet2_serialization.h` and `wallet2_boost_serialization.h` |
| the block store | `src/blockchain_db/lmdb/`. `src/lmdb/` is an unrelated C++ wrapper that no shipped binary links |
| `memwipe`, `wipeable_string` | `contrib/epee`, not `src/common` |
| the RandomX shim | `src/crypto/rx-slow-hash.c`, declared in `hash-ops.h` |
| `slow_hash_allocate_state` | no header. `blockchain.cpp` and `miner.cpp` each declare it `extern "C"`, so a changed signature still links |
| address prefixes, ports, `NETWORK_ID`, genesis | three copies in `src/cryptonote_config.h`: `config`, `config::testnet`, `config::stagenet` |
| FCMP++ and Carrot | `subsystems-fcmp-carrot.md`, "On master" |

## Things that look like one thing and are another

- **`core::add_new_tx` returns true** for a transaction already in the pool or
  the chain, without verifying it.
- **`WalletImpl::checkBackgroundSync()` returns true** when the operation must
  be refused.
- **An engaged `boost::optional<std::string>`** from `node_rpc_proxy` is the
  *error*.
- **`is_rct_bulletproof()`** is false for `RCTTypeBulletproofPlus`.
- **`m_expected_heights`** is a vector of hashes.
- **`hashchain::size()`** returns a height, not a count.
- **`TXN_PREFIX_RDONLY()`** declares locals named `m_txn` and `m_cursors`. In
  a read function those are not members. `m_cur_blocks` and its siblings are
  macros that use whichever `m_cursors` is in scope.
- **`/get_transaction_pool_hashes.bin`** is a JSON endpoint despite the
  suffix.
- **`i18n_translate`** returns its argument unchanged, so every `tr()` is a
  no-op. No translation file can supply a format string.
- **`rx_slow_hash_allocate_state`** is an empty function.

## Before you claim "nothing calls this"

Check, in order:

1. an `.inl` file;
2. a macro that generates the caller: `HANDLE_NOTIFY_T2`, `BEGIN_URI_MAP2`,
   `BEGIN_KV_SERIALIZE_MAP`, `CRYPTO_MAKE_HASHABLE`;
3. an explicit template instantiation in `src/rpc/instantiations.cpp`;
4. a submodule that `git grep` cannot see;
5. a caller under an option that is off, such as `ENABLE_FCMP_INTEGRATION`;
6. `tests/`, which `cscope.out` leaves out.

`rct::verPointsForTorsion` passes all six: only `tests/unit_tests/crypto.cpp`
calls it.
