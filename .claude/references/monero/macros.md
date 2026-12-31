# The macro families

Read this before you trust a grep result, and before you say "nothing calls
this", "this cannot throw" or "this field is validated". Macros generate most
serialization, dispatch, comparison and error-exit code. Grep finds neither
the generated names nor the hidden exits.

Checked against master `a9f6afe1d` (2026-12-30).

---

## Similar names, different behaviour

Swapping one macro for its neighbour looks like style and changes behaviour.

- **`CHECK_IF_RESTRICTED_BACKGROUND_SYNCING()` and
  `CHECK_IF_BACKGROUND_SYNCING()`** (`wallet_rpc_server.cpp`). Only the first
  refuses the call under `--restricted-rpc`. The wallet RPC map has no `_IF`
  entries, so this line or a written `if (m_restricted)` is the whole gate.
- **`CHECK_FFI_RES` has two definitions.** In `tower_cycle.cpp` it takes no
  argument and reads a local named `r`. In `fcmp_pp_types.cpp` it takes the
  result, and **it evaluates that argument twice more when the check fails**,
  for the log and for the throw. Some callers pass the FFI call itself, so a
  failing call runs three times.
- **`KV_SERIALIZE` and `GET_FROM_JSON_OBJECT`.** Epee's macro ignores a
  missing key. The ZMQ macro (`json_object.h`) throws `MISSING_KEY`.
- **`KV_SERIALIZE` and `KV_SERIALIZE_OPT`.** The second also changes the
  *store* side: it omits a field that holds the default. Switching to it makes
  the field vanish from responses. `KV_SERIALIZE_VAL_POD_AS_BLOB_OPT` has no
  such rule and always stores.
- **`FIELD` and `VARINT_FIELD`.** `FIELD` writes an integer at fixed width. A
  *container* of unsigned integers wider than one byte writes varints even
  under `FIELD`.
- **`FIELD` and `CONTAINER_FIELD_CAPPED`.** Only the second has a cap of its
  own, and it applies the cap when writing too.
- **`BLOB_SERIALIZER` and `BLOB_SERIALIZER_FORCED`**, and the `_FORCE` form of
  `KV_SERIALIZE_VAL_POD_AS_BLOB`. The forced forms skip the trivially-copyable
  assertion. On a type that owns memory, they write and load raw pointers.
- **`TXN_PREFIX(flags)` and `TXN_BLOCK_PREFIX(flags)`** (`db_lmdb.cpp`). The
  first reuses the open write transaction only while a batch is active. The
  second also reuses `m_write_txn` outside a batch. In a function called
  during block add or remove, the first can begin a second write transaction.
- **`CURSOR(name)` and `RCURSOR(name)`.** The first opens on `*m_write_txn`
  and is for writers. The second opens or renews on `m_txn` and is for
  readers.
- **`CHECK_AND_ASSERT_MES` and `CHECK_AND_ASSERT_THROW_MES`.** One returns,
  one throws. The table under "Failure macros" has the rest.
- **`DISABLE_VS_WARNINGS(w)` expands to nothing on every compiler.**
  `DISABLE_GCC_WARNING` expands to nothing under clang. Only
  `DISABLE_GCC_AND_CLANG_WARNING` acts on both.

**Macro locals can capture the name you pass.**

- `FIELD(f)` declares `bool r` before it reads `f`. `FIELD(r)` on a member
  named `r` compiles, and serializes that uninitialised bool instead.
- The log macros and `ASSERT_MES_AND_THROW` declare a `stringstream` named
  `ss`. Logging a caller's own `ss.str()` prints the new, empty stream.

---

## The four serialization DSLs

They share no vocabulary, and **the one nearest a struct's definition is often
not the one that runs**.

### 1. `src/serialization/`: consensus binary

| macro | generates |
|---|---|
| `BEGIN_SERIALIZE_OBJECT()` | `member_do_serialize()`, **and then opens** `do_serialize_object()` |
| `BEGIN_SERIALIZE()` | only `member_do_serialize()`, with no object framing |
| `BEGIN_SERIALIZE_OBJECT_FN(stype)` | a **free** `do_serialize_object(Archive<W>&, stype& v)` |
| `BEGIN_SERIALIZE_FN(stype)` | a free `do_serialize(Archive<W>&, stype& v)` |

`VARIANT_TAG(Archive, Type, Tag)` binds a wire byte to a C++ type.

- **The format is positional.** `tag`, `begin_object` and `end_object` do
  nothing in `binary_archive`. Field names appear only in `json_archive` and
  `debug_archive`. When a member is added, check its position, not its name.
- **Every `FIELD` and `VARINT_FIELD` line can return false.**
- **`VERSION_FIELD(n)` declares a local `version` and never bounds it.** On
  load, a newer or absurd version passes unless the code below rejects it.
- **Allocation bounds.** A generic container fails when its count exceeds the
  cap or `ar.remaining_bytes()`. That assumes at least one byte per element.
- **`PREPARE_CUSTOM_VECTOR_SERIALIZATION(size, vec, min_wire)`** resizes on
  load, after it checks `remaining_bytes() / size >= min_wire`.
  - A `min_wire` of `0` skips the check. The v1 `signatures` vector does this,
    sized by `vin.size()`.
  - On save it does nothing and does not check that `vec.size() == size`.
- `tx_extra.h` holds the only hand-written `member_do_serialize` overloads
  outside `src/serialization/`.

### 2. `keyvalue_serialization.h` in epee: RPC and P2P

`BEGIN_KV_SERIALIZE_MAP()` injects `public:` and generates `store()`,
`_load()`, `load()` and `serialize_map<is_store>()`.

- **The wire key is the member's name.** Renaming a member that `KV_SERIALIZE`
  names renames the RPC or P2P field.
- **Line order does not matter**, unlike in system 1. A section is a
  `std::map`, so it is written in key order.
- **`KV_SERIALIZE` discards the load result**, so the handler must validate
  every field. The `_OPT` forms set the default instead.
  `errors-and-concurrency.md` lists which malformed values throw.
- **Only `load()` catches.** Nested objects and container elements use
  `_load()`, so a throw inside one fails the whole parse.
- `KV_SERIALIZE_PARENT` returns false when the parent's map does. A container
  still inserts an element whose `_load` returned false.
- **`COMMAND_X::request` and `COMMAND_X::request_t` are different types.** The
  first is `struct_init<request_t>`, which zero-initialises every field. The
  dispatch macros and the container loaders value-initialise too. A payload
  struct declared as a plain local (`T x;`) is not, so its scalars are
  uninitialised.

### 3. `serialization/wire/` in epee: write-only

The key of a `WIRE_FIELD(name)` exists only as the macro argument. The users
are `src/rpc/zmq_pub.cpp` and `src/cryptonote_core/cryptonote_tx_utils.cpp`.

**The read side does not exist on master.** `wire::reader` and
`wire::json_reader` are declared and never defined. `WIRE_DECLARE_OBJECT`
still declares a `read_bytes`, but `WIRE_DEFINE_OBJECT` defines only
`write_bytes`.

### 4. `boost::serialization`: persisted local state

Hand-written `serialize()` functions plus `BOOST_CLASS_VERSION`. The wallet,
peer list and ringct types use it, often beside another serializer.

### The multi-serializer trap

**Before you judge a change to a type that crosses a wire or a disk, list all
of its serializers.** `json_object.cpp` is a fifth place to look, for ZMQ.

- **`rct::rctSigBase` and `rct::rctSigPrunable`** each have an object block
  and a member template (`serialize_rctsig_base`,
  `serialize_rctsig_prunable`). Consensus uses only the templates.
- A `FIELD()` added to one of those object blocks changes no transaction. It
  does change the multisig transaction set: `wallet2::multisig_sig` contains
  `FIELD(sigs)`, and co-signers exchange those bytes.
- **`transfer_details`** has an object block in `wallet2_serialization.h` and
  a Boost hook in `wallet2_boost_serialization.h`, both in
  `src/wallet/wallet2_basic/`. Neither is next to the type.

---

## Dispatch tables: there is no runtime registration

| macro family | defined in | generates |
|---|---|---|
| `BEGIN_URI_MAP2`, `MAP_URI_AUTO_JON2[_IF]`, `MAP_URI_AUTO_BIN2` | `http_server_handlers_map2.h` | `handle_http_request_map()`, an `else if` chain |
| `BEGIN_JSON_RPC_MAP`, `MAP_JON_RPC`, `MAP_JON_RPC_WE[_IF]` | same | an `else if` chain on the method name |
| `BEGIN_INVOKE_MAP2`, `HANDLE_INVOKE_T2`, `HANDLE_NOTIFY_T2` | `levin_abstract_invoke2.h` | `handle_invoke_map()`, a run of `if (ID == command) return` |
| `BEGIN_RPC_MESSAGE_CLASS`, `_REQUEST`, `_RESPONSE` | `src/rpc/daemon_messages.h` | the ZMQ `Request` and `Response` classes |

- **A URI or JSON-RPC method name appears once on the server side**, in the
  table. To find it, grep for the handler in the `.h`. The `.cpp` does not
  have the name.
- **On the daemon, the `_IF` suffix is the restricted-mode gate for a whole
  method.** Dropping `_IF(..., !m_restricted)` from a line exposes the method.
- **`MAP_URI_AUTO_BIN2` and plain `MAP_JON_RPC` have no `_IF` form.** Every
  endpoint they register is public in restricted mode. Any limit is in the
  handler: `m_restricted && ctx`.
- **`MAP_URI_AUTO_BIN2` parses with no `limits_t`.** The Levin adapters and
  the HTTP client pass one.
- The first entry whose name **and condition** match wins. After an ungated
  entry, a second one with the same name is dead code. After an `_IF(...,
  !m_restricted)` entry, an ungated second one is live in restricted mode and
  exposes the method. Neither gives a warning.
- `node_server`'s map runs `is_filtered_command` first, then the P2P commands,
  then the protocol handler's map. The filter therefore covers both maps.
- **An unknown Levin notify is logged and ignored.** The peer stays connected.
  An unknown invoke returns `LEVIN_ERROR_CONNECTION_HANDLER_NOT_DEFINED`.
- Every protocol handler command is a notify. An invoke that carries one of
  their ids is unhandled.

---

## Failure macros: exits with no `return` or `throw` token

| macro | behaviour |
|---|---|
| `CHECK_AND_ASSERT_THROW_MES(expr, msg)` | logs, then **throws `std::runtime_error`** |
| `ASSERT_MES_AND_THROW(msg)` | the same, with no condition |
| `CHECK_AND_ASSERT_MES(expr, ret, msg)` | logs an error, then **returns `ret`** |
| `CHECK_AND_NO_ASSERT_MES*(expr, ret, msg)` | logs at a lower level, and **still returns** |
| `CHECK_AND_ASSERT(expr, ret)` | returns **silently** |
| `CHECK_AND_ASSERT_MES_NO_RET(expr, msg)` | logs, then **returns** from a `void` function |
| `CHECK_AND_ASSERT_MES2(expr, msg)` | logs and **continues** |
| `THROW_WALLET_EXCEPTION_IF(cond, type, …)` | throws when the condition is **true**, the opposite polarity |
| `MONERO_PRECOND`, `MONERO_CHECK` | return an `expect<T>` error |
| `MONERO_UNWRAP`, `MONERO_THROW` | throw |

**Read each of these, except `CHECK_AND_ASSERT_MES2`, as a `return` or a
`throw`.** When a refactor moves code across one, check that cleanup and
unlocking still happen.
`errors-and-concurrency.md` says which directory uses which.

- **`_NO_RET` means "no return value", not "does not return".**
- **`THROW_WALLET_EXCEPTION_IF` is a bare `if`**, unlike
  `THROW_WALLET_EXCEPTION`. An `else` after it does not compile when the line
  ends in `;`. Without the `;`, the `else` binds to the hidden `if`.
- **`src/crypto` uses none of the epee macros.** It has raw `assert`, which
  release builds drop, and `local_abort`.
- **The suffix of `CATCH_ENTRY_L0` to `_L4` controls nothing.** All five are
  `CATCH_ENTRY`: they log an error and return the given value.
  `CATCH_ENTRY_SWALLOW_EX` logs and continues.
- `TRY_ENTRY()` opens a brace that `CATCH_ENTRY` closes. A hunk that shows one
  of them is not a syntax error.

Local macros hide exits too:

- `CHECKED_GET_SPECIFIC_VARIANT(v, T, name, ret)` returns `ret` on a type
  mismatch **and declares `name`**. A grep for that declaration finds nothing.
- `SCOPED_WALLET_UNLOCK()` in `simplewallet.cpp` returns true on a bad
  password.
- `SCAN_TABLE_QUIT` in `blockchain.cpp` clears the scan table and returns
  false.
- `READ_VARINT`, `READ_BYTE` and `SKIP` in `cryptonote_format_utils.cpp`
  return false.

---

## Locking, logging and timing

**`CRITICAL_REGION_LOCAL(x)`** (`contrib/epee/include/syncobj.h`) declares
`boost::unique_lock critical_region_var(x)`.

- The `CRITICAL_REGION*` definitions have **two spaces** after `#define`, so
  `grep '#define CRITICAL_REGION'` finds none of them.
- **The lock variable always has the same name.** A grep for it is useless.
  `CRITICAL_REGION_LOCAL1` uses `critical_region_var1`, so a function can hold
  one of each.
- `CRITICAL_REGION_BEGIN(x)` opens a scope that `CRITICAL_REGION_END()`
  closes. The lock ends there, not at the end of the function.
- `RLOCK(x)` and `RWLOCK(x)` in the same file take `m_blockchain_lock` shared
  and exclusive until the end of the scope. `errors-and-concurrency.md` has
  the nesting rule.
- Not every acquisition is a macro. `blockchain.cpp` also calls
  `m_tx_pool.lock()`.

**Logging.** `MERROR`, `MWARNING`, `MINFO`, `MDEBUG` and `MTRACE` use the
category in `MONERO_DEFAULT_LOG_CATEGORY`.

- **The message is evaluated only when the category and level are enabled.** A
  side effect in a log statement disappears at the default level.
- **`LOG_PRINT_L0` is `MWARNING`.** `L1` is `MINFO`, `L2` is `MDEBUG`, `L3`
  and `L4` are `MTRACE`. A change from `L0` to `L1` makes the line quieter.
- **The category comes from the last `#define` before the line.** Many headers
  set their own and do not restore the old one. A `.cpp` without its own
  `#define` logs under the category of the last such header it includes. A new
  include can therefore move its lines to another category.
- `MGINFO` and its colour forms always log to `"global"`.
- `PERF_TIMER(name)` logs to `"perf."` plus the file's category.

---

## Small families that mislead

- **`CRYPTO_MAKE_COMPARABLE`, `CRYPTO_MAKE_HASHABLE`, their `_CONSTANT_TIME`
  forms and `CRYPTO_DEFINE_HASH_FUNCTIONS`** (`src/crypto/generic-ops.h`)
  generate `operator==`, `std::hash` and `hash_value` for the key types. None
  of those exists as text.
  - The plain form compares with `memcmp`. The `_CONSTANT_TIME` form uses
    libsodium's `crypto_verify_32`, for `secret_key`, `public_key_memsafe` and
    the X25519 secret types.
  - The hash is SipHash-2-4 with a random key per process
    (`get_static_siphash_key`). Hash flooding on these types is not a finding.
- **`init_random` and `init_sip` have no visible caller.** `CTHR_ONCE_CALL`
  runs them on first use. `FINALIZER` in `random.c` registers the functions
  that wipe their state at exit.
- **`m_cur_blocks` and its siblings are macros, not members.**
  `db_lmdb.h` defines each one as `m_cursors->m_txc_...`, and
  `TXN_PREFIX_RDONLY()` declares a local `m_cursors`. The same line therefore
  uses the write cursors in one function and a read cursor in another.
  `CURSOR`, `RCURSOR` and the `TXN_*` prefixes can all `throw0`.
- **`T x = AUTO_VAL_INIT(x);` does not read `x`.** The macro uses only its
  type.
- **`tests/core_tests/chaingen.h`**: the macro argument is the variable name.
  `MAKE_NEXT_BLOCK(events, blk_2, blk_1, miner)` declares `blk_2`.

---

## The checklist this file exists for

Before you say **"nothing calls this"**, search for the macro that would
generate the caller: `BEGIN_KV_SERIALIZE_MAP`, `BEGIN_SERIALIZE_OBJECT`,
`CRYPTO_MAKE_HASHABLE`, `HANDLE_NOTIFY_T2`, `BEGIN_URI_MAP2`,
`CTHR_ONCE_CALL`, `VARIANT_TAG`.

Before you say **"this field is validated"**, check which serializer runs and
whether its macro discards the result.

Before you say **"this returns"** or **"this cannot throw"**, expand the
assert macros.

**To expand a macro, preprocess a file that uses it**, not the one that defines
it, and grep the output for the member or name you care about:

```
g++ -E -P -I contrib/epee/include -I src -I external -I external/easylogging++ \
    src/rpc/core_rpc_server_commands_defs.h | grep -o '[^;{]*grace_blocks[^;}]*'
```

Keep the `-I` paths, and install the Boost headers. When a header is missing,
`g++` stops and the pipe shows nothing, which looks like "no match". If the
output is empty, run it once without the `grep` and look for `fatal error`.
