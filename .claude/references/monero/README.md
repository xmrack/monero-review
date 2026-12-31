# Monero codebase reference

Notes for reviewing `monero-project/monero`, shared by every skill in this
repository. Each file holds what a reviewer would otherwise get wrong: traps,
contracts, limits, and settled questions. What a file search shows in a
minute is left out.

Written against master `e76db0053` (2026-12-29). Statements about FCMP++ and
Carrot were checked against `fcmp++-stage` `01a30a80a` (2026-12-12), and
against monero-oxide at the two commits those trees pin: `77788c36` (master)
and `31c26d96e` (the branch). When a file and the tree disagree, **the tree
wins**. Report the correction.

## Read before you form a theory

| file | what it holds |
|---|---|
| `lenses.md` | each weakness class: where it lives, what to ask, and the parallel implementations a guard must cover |
| `refutations.md` | claims that keep turning out wrong, and why. Also what is *not* a refutation |
| `trust-boundaries.md` | who the attackers are, where their data enters, and how to rate a finding |

Then read the subsystem file for your paths:

| file | paths |
|---|---|
| `subsystems-node.md` | epee, `src/serialization`, `src/cryptonote_*`, `src/blockchain_db`, `src/p2p`, `src/net`, `src/rpc`, `src/daemon`, `src/common` |
| `subsystems-wallet.md` | `src/wallet`, `src/simplewallet`, `src/device*` |
| `subsystems-crypto.md` | `src/crypto`, `src/ringct`, `src/multisig`, proof of work |
| `subsystems-fcmp-carrot.md` | `src/fcmp_pp`, `src/carrot_*`, the curve tree in the DB, `external/mx25519`, and what of this is live on master |

## Read when you need it

| file | read it |
|---|---|
| `macros.md` | **before you trust a grep**, or say "nothing calls this" or "this field is not validated" |
| `errors-and-concurrency.md` | before you call a failure unhandled, or an access a race |
| `flows.md` | to see what runs before and after the changed code: sync, transaction relay, wallet refresh and spend, RPC, start-up |
| `navigation.md` | when a search finds nothing, or two copies |
| `architecture.md` | to see what ships, which parser reads which bytes, what is vendored or Rust, and where consensus code ends |
| `build-and-tests.md` | when the change touches CMake, `contrib/depends`, `contrib/guix`, CI or `tests/` |
| `privacy-and-network.md` | for every privacy finding, and for decoys, relay, Tor and I2P, peer selection and wallet-to-daemon leaks |

## Known bugs and audits

Use these to recognise a repeat of a known bug.

| file | read it when the change touches |
|---|---|
| `past-vulnerabilities.md` | wallet scanning, `tx_extra`, deserialization, RPC or P2P handlers, hardware wallets, decoys, or P2Pool-facing code |
| `audits-crypto.md` | key images, ring signatures, Bulletproofs, multi-exponentiation, amounts, hashing, RandomX or multisig |
| `audits-fcmp-carrot.md` | FCMP++, SA/L, Generalized Bulletproofs, divisors, curve trees, Helios and Selene, monero-oxide or Carrot |

## Adding or correcting an entry

An entry belongs here if a careful reviewer, reading only the code in front of
them, would still reach the wrong conclusion. Then:

- State the fact, the symbol that shows it, and the mistake it prevents.
- Name symbols, not line numbers or counts.
- Put it in one file, and point to it from the others.
- Check it against the code. For an audit or paper, name the source.
- Replace a wrong entry. Do not add a second one that corrects it.
- Do not describe a live vulnerability that is not public.
