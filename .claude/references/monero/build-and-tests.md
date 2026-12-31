# Build and tests

What decides whether a build, CI or test change is a security finding, and
which tests do not run where you would expect.

Checked against master `a9f6afe1d` (2026-12-30).

# The build

An unset `CMAKE_BUILD_TYPE` becomes `Release`. Release always defines
`NDEBUG`, so a plain `assert` guards nothing in shipped code.

**Release also compiles with `-ffast-math`** (not on Windows, ARM or POWER).
The compiler may then fold `std::isfinite` and NaN checks to a constant. Do
not accept such a check as the guard for a bad floating-point value.

## Options that change behaviour

| option | default | why it matters |
|---|---|---|
| `USE_HARDENING` | **ON** | `OFF` removes every flag of the next section, except `-fno-strict-aliasing` and the Android and iOS `-fPIE -pie`, with one status message |
| `PER_BLOCK_CHECKPOINT` | **ON** | compiles in the fast-sync path that skips PoW and input checks (`trust-boundaries.md`, boundary 9) |
| `ENABLE_FCMP_INTEGRATION` | OFF | changes the LMDB `VERSION` and grows the curve tree on every block. Releases leave it off (`subsystems-fcmp-carrot.md`, "On master") |
| `USE_DEVICE_TREZOR` | ON | without protobuf it turns itself **off with only a warning**, unless `USE_DEVICE_TREZOR_MANDATORY` is set (CI and Guix set it) |
| `NO_AES` | OFF | selects another `cn_slow_hash` implementation, which must give the same hash |
| `MX25519_COPYLEFT` | ON for a top-level build | `OFF` leaves only mx25519's portable C backend |
| `SANITIZE` | OFF | also turns PIE off. `crypto-ops.c` gets `-fno-sanitize=shift-base`, so UBSan is silent about those shifts |
| `MANUAL_SUBMODULES` | OFF | skips `check_submodule`, the test that submodules match the commit. Guix sets it |

`check_submodule` never covers `gtest`. `MONERO_WALLET_CRYPTO_LIBRARY` picks
the wallet's Ed25519 code; `subsystems-crypto.md` has it.

## Hardening flags

All are in the top-level `CMakeLists.txt`, inside `if(USE_HARDENING)`, except
`-fno-strict-aliasing` and the Android and iOS `-fPIE -pie`, which are set
regardless. Removing one is a finding even though it is not a memory-safety
bug. So is a change that only narrows the condition around it.

- **`_FORTIFY_SOURCE=2` needs `CMAKE_BUILD_TYPE STREQUAL "Release"`.** The
  comparison is case-sensitive, so `release` gets no FORTIFY.
  `contrib/depends/toolchain.cmake.in` sets lowercase `release` for armv7, so
  that build already lacks it. The Guix hosts are all 64-bit and keep it.
- **Every other flag is added only if the compiler accepts it.**
  `add_c_flag_if_supported`, `add_cxx_flag_if_supported` and
  `add_linker_flag_if_supported` drop a rejected flag silently. "The flag is
  in CMakeLists" does not prove "the flag is in the build".
- **Documented exclusions are not findings.** Stack protector and
  `-fcf-protection` skip OpenBSD and Windows with GCC below 9.1.
  `-fstack-clash-protection` skips Windows and OpenBSD. PIE skips
  `SANITIZE`, `OSSFUZZ`, and Windows builds that are dynamic or use GCC
  below 9.1.
- **`external/` compiles without these flags.** `add_subdirectory(external)`
  runs before the block, so LMDB, RandomX, easylogging++, qrcodegen and
  mx25519 get none. Only `polyseed_static`, `utf8proc` and `linenoise` get
  `C_SECURITY_FLAGS`, by an explicit `set_property`. Linker flags still apply
  to the final executable. `contrib/epee` and `external/supercop` are added
  after the block and get everything.
- **`-fno-strict-aliasing` follows the same order.** `src/` and
  `contrib/epee` have it, so a type-punning cast there is not a miscompile.
  `external/` targets do not have it.

## `contrib/depends`: the cross-build dependencies

Each `packages/*.mk` pins a URL and a SHA-256. `funcs.mk` checks the hash
after the download and again before extraction.

- **The hash is the pin, not the URL.** A new URL with the same hash cannot
  change the content. A failed download already falls back to
  `FALLBACK_DOWNLOAD_PATH` under the same hash, and a hash mismatch counts as
  a failure. So a passing build does not show that a new hash matches the
  upstream file. Check it against upstream's own published checksum.
- **The hash does not cover everything that ships.** `config_opts` and the
  files under `patches/` change boost, openssl, unbound and protobuf without
  touching a hash. Review a removed `no-*` or `--disable-*` option.
- **A package that overrides `_extract_cmds` loses the second check** unless
  it repeats it, as `android_ndk.mk` does.

## `contrib/guix`: the release build

This produces the binaries that people download. Everything in `build/bin`
goes into the archive, offline tools included.

- **The Rust crates are pinned by `RUST_DEPS_HASH`** in `guix-build`. A
  `Cargo.lock` change must move it, and `rust/config.toml` too if a git source
  changes.
- **A warm store hides a stale pin.** `cargo vendor --locked` and the
  `config.toml` comparison in `rust/cargo.sh` run only when
  `/gnu/store/$RUST_DEPS_HASH-...` is absent. A local success therefore does
  not prove that `Cargo.lock` and the hash agree. A fresh store, as in CI,
  fails.
- **The release compiler is not CI's.** It comes from the Guix commit in
  `libexec/prelude.bash`, and `std` is rebuilt with `-Zbuild-std`. A green
  `build.yml` does not test the release toolchain. Changing that commit
  changes the Guix toolchains. `contrib/depends` pins the linked libraries and
  the Android compiler (NDK), and `manifest.scm` pins glibc.

## CI

`build.yml` shares its steps through YAML anchors (`&build`, `&install-rust`,
`&reduced-tests`). A change to an anchored step changes every job that uses
the alias.

**What the workflows already do.** A diff that drops one of these is a
finding:

- `permissions: contents: read`, `persist-credentials: false` on checkout, no
  secrets, and `pull_request` rather than `pull_request_target`;
- caches are saved only when the event is not a pull request, so a PR cannot
  poison the cache that master uses;
- `rustup-init` and the Guix binary are checked against a SHA-256 written in
  the workflow. macOS, MSYS2 and Arch use the platform's own Rust instead.

**Existing state, not a finding in an unrelated diff:** actions are pinned by
major tag, not by commit. `guix.yml` pulls Guix from a Monero mirror with
`--disable-authentication`, so only the commit pinned in
`libexec/prelude.bash` identifies it.

**A green CI run does not mean the tests ran:**

- **Only `test-ubuntu` runs `core_tests` and the functional tests.** macOS and
  Windows run a reduced set without them. Arch, Debian and Ubuntu 22.04 only
  compile, and `depends.yml` only cross-compiles.
- **`test-ubuntu` builds with `ENABLE_FCMP_INTEGRATION=ON`.** The release
  configuration has it off, and CI never runs `core_tests` or the functional
  tests in that configuration.
- **On pull requests `core_tests` uses a weakened slow hash**
  (`MONERO_CRYPTO_SLOW_HASH_ITER=20`). It says nothing about CryptoNight
  correctness. The `hash-*` vectors do.
- **`guix.yml` runs only when its listed paths change**: `contrib/depends`,
  `contrib/guix`, `contrib/shell`, `external/`, `Cargo.lock` or itself. A
  `CMakeLists.txt` change that breaks the release build stays green.

# The tests

## `core_tests` is the consensus suite

Each test class generates a list of blocks, transactions and callbacks, and
replays it through a real `cryptonote::core` on a `FAKECHAIN` database. It
covers reorgs, double spends, fork gating and ring rejection. **If a diff
changes an accept or reject verdict, the test that should move is here.**

- By default `check_block_verification_context` and
  `check_tx_verification_context` require that nothing fails. A test that
  expects a rejection must override them, so a test without an override does
  not prove a rejection.
- A class runs only if `chaingen_main.cpp` names it in `GENERATE_AND_PLAY`. A
  generator that is only defined never runs.
- `architecture.md`, "The networks", lists what `FAKECHAIN` never exercises.

`tests/difficulty/gen_wide_data.py` and `tests/block_weight/block_weight.py`
are independent Python versions of consensus rules. If a diff edits the C++
rule and the Python in the same way, the comparison proves nothing.

## What never runs

- **Not in CTest at all:** every fuzz target, `performance_tests`,
  `net_load_tests`, and the C++ binary `functional_tests`. `cpu_power_test` is
  a helper that the `mining` functional test runs.
- **Skipped with a warning:** `functional_tests_rpc` and
  `check_missing_rpc_methods` when Python lacks `requests`, `zmq` or
  `deepdiff`. `EXPECT_FUNCTIONAL_TESTS`, set in CI, makes that fatal.
- **Conditional:** `libwallet_api_tests` needs `BUILD_GUI_DEPS`, and
  `trezor_tests` needs `TREZOR_DEBUG`.
- **Unlisted sources:** test binaries name their sources by hand. A new
  `tests/unit_tests/*.cpp` missing from `unit_tests_sources` never runs.

**FCMP++ coverage** is `curve_trees.cpp`, `fcmp_pp.cpp` (fixed proof vectors)
and `crypto.cpp` in `tests/unit_tests/`, plus the `point_to_wei_x_y` vectors
of `cncrypto`. The tree code in the database runs only with
`ENABLE_FCMP_INTEGRATION`.

## The fuzz target list is a map

A surface with a target in `tests/fuzz/` is one that upstream already treats
as attacker-reachable. `tests/fuzz/CMakeLists.txt` decides what is built. CI
compiles the ordinary targets with `ENABLE_FUZZ_TEST` and never runs them.

- **Targets inside `if(OSSFUZZ)` are not even compiled by CI**: `fuzz_rpc*`,
  `fuzz_zmq`, `wallet-scan`, `wallet-refresh`, `wallet-proof-uri`,
  `p2p-peerlist`, `p2p-commands`, `pending-tx-sanity` and
  `fcmp-pp-curve-trees`. A change to an API they use breaks them unseen.
- **A target needs only its CMake entry.** Seeds under `tests/data/fuzz/` and
  the list in `contrib/fuzz_testing/fuzz.sh` are optional; several targets
  have neither.
- **`BEGIN_SIMPLE_FUZZER` has two expansions:** `LLVMFuzzerTestOneInput` under
  OSS-Fuzz, and `SimpleFuzzer::run(filename)` otherwise.

A PR that weakens a harness deserves a note although it ships nothing.

## Traps in the test tree

- **`tests/data` is copied when CMake configures.** After a fixture edit,
  `make` and `ctest` still use the old copy in `build/tests/data`.
- **`tests/crypto` compiles its own copy of some crypto files**:
  `crypto.cpp`, `hash.c`, `keccak.c`, `random.c`, `crypto-ops-data.c` and
  `fcmp_pp_crypto.cpp`, each by `#include`. A flag or define set on `cncrypto`
  does not reach these copies, so a pass here does not test the shipped
  object.
- **Some tests open private state.** `wallet2.h` befriends
  `Serialization_portability_wallet_Test`, `wallet_accessor_test` and
  `wallet_pool_test`. `IN_UNIT_TESTS` makes private `Blockchain` members
  public. A call from a test does not prove a public path exists.

Run one consensus test with
`./core_tests --generate_and_play_test_data --filter 'gen_bpp_*'`. The filter
is a glob, although the help text says "Regular expression".
