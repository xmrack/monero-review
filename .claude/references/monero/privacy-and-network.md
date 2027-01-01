# Privacy and the P2P network: what the research shows, and what to check

> Nothing in this resource is intended to express any opinions for any audit firms. Please review their source documents for their own words. Summaries here may not fully cover the nuances of their opinions and observations.

Who can observe a Monero user, how much each observer gains today, and which
code limits it. Read the `privacy` section of `lenses.md` and the adversary
table in `trust-boundaries.md` first.

Checked against master `a9f6afe1d` (2026-12-30). When the tree disagrees, the
tree wins. Paper numbers are the authors' own and describe the release they
studied. Where master differs, this file says so.

Rating rule: a protocol-level privacy break is HIGH at least, from any
observer position. Rate everything else with `trust-boundaries.md`.

## 1. Observers, and what each already gains

Name one of these in every privacy finding. The gain listed here is the
baseline: a finding must show more than this.

### Passive spy nodes

A spy runs ordinary software, accepts connections and logs the first peer that
sends it each transaction. It learns a likely origin IP and partial topology.

- **Gain.** With share p of a node's peers, first-spy recall is about p and
  precision about p squared. Rucknium's `monerosim` runs (2026) on real
  `monerod` networks gave recall 0.30 with 30% spies and 0.35 with 35%.
- **p is already large.** Kopyciok, Schmid and Victor (2025, 2026) classified
  about 14% of observed peers as non-standard. They tie at least 1,582 nodes
  to one entity. Rucknium measured about 15% of a default node's outbound
  connections going to ban-listed spy IPs.
- **So a change matters** if it lifts recall above p, or if it gives spies a
  larger share of outbound slots.

### Topology learners

- Shared `last_seen` values once exposed live connections. Kopyciok et al. put
  the recall of that method (Cao et al.) at 97.98%. Master zeroes the field
  when it sends and when it receives.
- Without timestamps, Gao et al. (2025) inferred neighbours from how often an
  address recurs in a peer's lists. Precision was 69% to 79% on one week of
  data and 73% to 83% on three weeks.
- Topology is an input to origin inference, not a break on its own.

### Eclipse attackers (active Sybil)

An eclipse attacker holds every connection of the victim. It learns each
transaction the victim originates with certainty. It can also censor, or feed
a chosen chain within proof of work.

- **Reachable node** (Shi et al., NDSS 2025): 1,020 IPs, a few minutes. They
  flood the gray list through timed-sync responses and the white list through
  inbound handshakes. A "connection reset" then makes the victim drop honest
  peers over conflicting double spends. Master no longer drops a peer when the
  conflict is with a transaction in the pool (section 3).
- **Unreachable node** (Shi et al., CCS 2026, "Nyx"): all 12 outbound slots in
  about 27 minutes in a 1,200-node emulation, with no reset. It poisons
  reachable nodes' lists and waits for `update_sync_search` to rotate peers.
- **New node** (same paper, "Moros"): poisoned seed nodes eclipse a
  first-start node within seconds.

### Tor and I2P adversaries

Shi et al. (ProxyMark, 2026) run malicious hidden services plus malicious Tor
relays. The attack has three steps:

1. Tell a hidden service from a client by how it behaves on the wire.
2. Take the outbound slots, so the node hands over its own transactions.
3. Watermark the circuit by message timing and link it to an IP. This step
   also needs a malicious entry guard.

### Passive chain analyst

- **Ring guessing from features alone is near random** on modern rings (ACK-J
  2022; Yang, Xu and Zhu's MWM). Random is 6.25% at ring size 16.
- **Age mismatch gives the most.** Rucknium's OSPEAD (2025) puts average
  success since the August 2022 fork at 23.5%. That is an effective ring size
  of 4.2. A fitted decoy distribution would give 7.6%, an effective size of
  13.2.
- **Output flooding.** An attacker who owns many outputs removes them from
  other users' rings. If the 2024 transaction surge was one entity, mean
  effective ring size fell to about 5.5 (Rucknium). MRL-0001 shows the chain
  reactions that follow when rings are small.
- **Fingerprints survive any ring size.** Fee, input and output count,
  `tx_extra` and broadcast timing classify or link transactions (Venturi et
  al., ART 2025). Kopyciok et al. (2025) matched Haveno trades to Bitcoin
  transactions from shape, fee and timing.
- **History.** Kumar et al. (2017) traced most early inputs because users
  chose their own ring sizes and samplers. Uniform choices are the defence.

### Other observers

- **Miner or pool.** It is identifiable by its coinbase extra nonce (Lee and
  Kim 2025). A reorg can force a spend to be rebuilt (section 2, ring reuse).
- **Network observer** (an ISP). Noise and padding target it. Message sizes
  and timing are otherwise visible.
- **Restricted-RPC client.** It may see broadcast transactions only.
  `get_peer_list`, `get_connections` and `sync_info` are registered with
  `!m_restricted`.
- **Remote node and address holders.** See sections 5 and 6.
- **Whoever supplies signing randomness.** Cinal et al. (2025) hide data in
  the random decoy scalars of a CLSAG, undetectable even with the view key. A
  device or library that picks those scalars, or the decoys, can exfiltrate
  keys. Give it the scrutiny of code that holds keys.

## 2. Decoy selection

### Properties the code must keep

`gamma_picker` and `wallet2::get_outs` (`src/wallet/wallet2.cpp`):

1. **Distribution.** `pick` samples the log of an age in seconds. It maps the
   age to an output index with `average_output_time`, over at most a year of
   `rct_offsets`. It then picks uniformly inside the block it hits. A change
   to any of these changes every reference-wallet ring, so ask for the
   analysis.
2. **Unlock window.** Every age a real input can have, a decoy must be able to
   have. Ages at or below `DEFAULT_UNLOCK_TIME` are redrawn uniformly within
   `RECENT_SPEND_WINDOW`; larger ages shift down by `DEFAULT_UNLOCK_TIME`.
   `end` excludes only the youngest `CRYPTONOTE_DEFAULT_TX_SPENDABLE_AGE - 1`
   blocks, because the transaction lands in the next block. It must match
   `wallet2::is_transfer_unlocked` and the age rule in
   `Blockchain::check_tx_inputs`. Guard test:
   `select_outputs.exact_unlock_block`.
3. **Daemon data is checked.** `get_outs` rejects a distribution that is too
   short, non-monotonic, or does not cover the wallet's own highest index. It
   throws unless the daemon returns the real output with its key, mask and
   `unlocked`. Without that check, a node could serve dummy data and see which
   entry the wallet corrects.
4. **The daemon does not learn the real position.** Each ring's request
   section is sorted, and `secret_picking_order` stays local. Finished rings
   are sorted by global index.
5. **Same ring across forks.** Two different rings for one key image on two
   branches reveal the spend in their intersection (MRL-0007). `get_outs`
   stores rings with `set_rings` and starts from the stored ring when `ringdb`
   has one.
6. **Sanity floor.** `tx_sanity_check` wants at least 80% unique indices and a
   median index at least 60% of the way up. It catches a daemon that skews
   decoys old. It passes everything with 10 or fewer ring members, or below
   10,000 outputs. The outer `get_outs` overload tries three times, unsets the
   stored rings after each failure, then throws. The daemon runs the check on
   `/send_raw_transaction` unless the sender sets `do_sanity_checks` to false.
   It never runs for a ZMQ submission.
7. **Consensus fixes shape.** `Blockchain::check_tx_inputs` requires one ring
   size per transaction and at least two outputs. That size must be the fork's
   size, unless an input spends a pre-RingCT amount with too few outputs to
   mix.
8. **Relay policy fixes the rest.** `tx_memory_pool::add_tx` refuses a nonzero
   `unlock_time` and `tx_extra` above `MAX_TX_EXTRA_SIZE`. On the FCMP++
   branch (`01a30a80a`, 2026-12-12) both become consensus rules at v17. The
   minimum fee is relay policy only. A miner can include what the pool
   refuses.
9. **Joint spending is discouraged.** Spending two outputs together links
   them. `wallet2::get_output_relatedness` ranks pairs by shared transaction
   and nearby block, and input selection prefers unrelated outputs.

### Regression shapes

- **Off-by-one in the unlock window.** This has shipped: jeffro256's 2023
  post-mortem (HIGH) covers wallets v0.13.0.2 to v0.18.2.1. They could spend
  10-block-old outputs but never picked 10-block-old decoys. Compare the
  youngest spendable and youngest pickable ages, counted from the next block.
  Do so for any edit to `end`, the window constants, the unlock rule or
  `CRYPTONOTE_DEFAULT_TX_SPENDABLE_AGE`.
- **Distribution change.** A new sampler, parameter, averaging window,
  coinbase special case or binning changes every ring. It also makes updated
  wallets distinguishable from old ones until most users upgrade.
- **Fingerprintable choices.** The ring size, sampler, fee multiplier, output
  count, unlock time or `tx_extra` pattern differs by feature, user or address
  type. Or the wallet behaves differently with few outputs.
- **Order leaks.** The real output sits at a fixed place in a request, or a
  ring is unsorted. A default-level log prints the real index.
- **Ring reuse lost.** A path builds a fresh ring for a key image already in
  `ringdb`, or clears rings without cause. Check retries after a reorg,
  multisig, and paths around `get_outs`.
- **Trusting the daemon more.** A change removes a distribution or real-output
  check, or a path builds rings without `tx_sanity_check`.

Rings and the gamma picker are the live defence on master. FCMP++ code is
present but not active (`subsystems-fcmp-carrot.md`, "On master"). FCMP++
removes ring statistics, but not fee, shape, `tx_extra` or network leaks.

## 3. Transaction relay: Dandelion++ and anonymity networks

### What leaks origin

- **Being first.** The first node to send a transaction is its likely origin.
- **Asymmetric forwarding over Tor and I2P.** A node sends its own
  transactions to outbound anonymity peers and relays others' over the public
  network. So a hidden service knows that a transaction from an inbound peer
  is that peer's own. This is ProxyMark's root cause, and it is by design.
- **Eligibility an attacker can claim.** Stems and noise channels use
  `get_out_connections`: outbound peers that claim a height no more than 2
  below ours. Hidden peers never sync blocks, so their height is an unverified
  claim. On the public zone, `process_payload_sync_data` penalises and drops a
  peer whose height contradicts a top block we know.
- **Sync data on a hidden service.** `handle_handshake` sends real
  `CORE_SYNC_DATA` to every peer that dials in, over Tor and I2P too. So do
  later timed syncs on that connection. It has to: a client skips a peer that
  claims to be behind. That data can link a hidden service to its clearnet
  connections.
- **Own hidden address.** `handle_timed_sync` shares it only on an outbound
  connection in the same zone, only once the node is synchronized
  (`delay_peerlist`; `--no-sync` skips that wait), and only in a reply that
  already holds an entry for a third host. It goes in at a random position
  with `last_seen` and `pruning_seed` 0, once per connection.
  `docs/ANONYMITY_NETWORKS.md` documents this under "Inbound Connections", so
  the sharing itself is not a finding.
- **Message timing as a covert channel.** ProxyMark watermarks circuits with
  the rate of timed syncs and other requests. The handlers do not limit it.
- **Stem transactions seen where they should not be**: a pool listing, a ZMQ
  feed, a block template, or a reply that differs when one is held.
- **Blackholing.** A stem node can drop a transaction. On Beam, 10% malicious
  nodes kept over 45% of transactions out of blocks (Tabatabaee et al. 2021).
  Monero's defence is the embargo timer.

Trap: the "Timestamps" section of `docs/ANONYMITY_NETWORKS.md` says timed sync
sends the current time. The message no longer has a time field.

### What code guards it

`levin_notify.cpp`, `tx_pool.cpp`, `node_server::send_txs` in `net_node.inl`,
and `handle_notify_new_transactions` in `cryptonote_protocol_handler.inl`.

- **Local transactions stem.** `dandelionpp_notify` stems when the epoch is
  not fluffing or when `tx_relay == relay_method::local`. If no stem peer
  accepts the transaction, it fluffs, even a local one.
- **Embargo.** A stem transaction gets a Poisson timer averaging
  `CRYPTONOTE_DANDELIONPP_EMBARGO_AVERAGE`. When it expires,
  `core::relay_txpool_transactions` fluffs the transaction.
- **Fluff timing and order.** `fluff_notify` queues per connection with
  Poisson delays, half as long for outbound peers. `fluff_flush` sorts and
  de-duplicates each batch so it does not leak receive order.
  `--pad-transactions` rounds transaction messages up to 1,024 bytes.
- **Public arrivals follow the sender's flag.** `dandelionpp_fluff` makes the
  transaction `fluff`, otherwise it is `stem`. A missing field reads as true.
  In `add_tx`, a stem that arrives again while held as a stem becomes `fluff`.
- **Tor and I2P arrivals are always `forward`.** The handler ignores the
  sender's fluff flag there. After a random delay averaging
  `CRYPTONOTE_FORWARD_DELAY_AVERAGE`, the transaction enters Dandelion++ on
  the public zone: a stem, or a fluff in a fluff epoch. `add_tx` leaves
  `tvc.m_relay` at `none` for it, so nothing relays it sooner.
- **Tor and I2P transactions flow one way.** A node sends them only on its
  outbound connections, and ignores any that arrive on one.
- **Hidden services wait for sync.** `is_host_limit` refuses inbound Tor and
  I2P connections until `is_synchronized()`. An unsynced node would ignore the
  dialler's transactions.
- **Zone routing.** `node_server::send_txs` relays a peer's transaction over
  the public zone. If an anonymity zone is configured, a local transaction
  goes there and never falls back to the public zone. With no outgoing hidden
  peer, `send_txs` returns `zone::invalid` and sends nothing. The transaction
  stays `local`, is not marked relayed, and is retried. `on_relay_tx` reports
  the failure. `on_send_raw_tx` and the ZMQ RPC handler do not.
- **Proxy hostname.** `--tx-proxy` accepts a hostname and resolves it once at
  startup with local DNS. It refuses `.onion` and `.i2p` names, and names with
  several addresses.
- **Noise.** `send_noise` sends fixed-size packets at random intervals on
  `CRYPTONOTE_NOISE_CHANNELS` outbound links, and real transactions replace
  dummy packets. `notify::send_txs` downgrades `stem` to `local` there; its
  comment says I2P and Tor take the place of Dandelion++. It also calls
  `on_transactions_relayed` before the size check. So a message over
  `CRYPTONOTE_MAX_FRAGMENTS` packets is marked relayed but never queued, and
  the call returns false.
- **Visibility gates.** ZMQ shows only `relay_category::legacy`.
  `core::add_new_tx` tests the stored entry with `have_tx` and that category.
  It must not test `tvc.m_relay`. That field is `none` for a `forward`
  arrival, and `none` counts as `legacy`, so it would publish hidden arrivals.
- **RPC gates.** Pool queries show stem and local transactions only to an
  unrestricted or in-process caller (`allow_sensitive`). `get_txpool_backlog`
  defaults to broadcast transactions. Miner data always passes
  `include_sensitive` false. In a block template, `include_sensitive` widens
  the set to `legacy` only, which still excludes stem and local ones. Regtest
  is the exception: it mines stem transactions (`m_mine_stem_txes`).
- **No disconnect on some relayed offences.** `add_tx` sets
  `m_no_drop_offense` for a transaction that already timed out of the pool, a
  conflict with a pool transaction, low fees, oversize extra and nonzero
  unlock time. Pool conflicts can still map topology, which was accepted.
  Every other failure drops the peer.
- **Cross-zone separation.** Off the public zone, `is_filtered_command` allows
  only handshake, timed sync and `NOTIFY_NEW_TRANSACTIONS`, both ways.
  `handle_handshake` tests for self-connection only on the public zone, so a
  clearnet peer cannot test a Tor peer id. Hidden zones use peer id 1. They
  advertise no `my_port`, no `rpc_port` and no support flags.
- **No sync data outbound over Tor or I2P.** `do_handshake_with_peer`,
  `do_peer_timed_sync` and `handle_timed_sync` send all-zero `CORE_SYNC_DATA`
  when `is_anonymous_outbound` is true.
- **Separate timed-sync schedule.** `schedule_anonymous_peer_sync` draws a
  random delay per hidden zone, so hidden and public syncs do not coincide.

### Tx relay v2

Public peers that set `P2P_SUPPORT_FLAG_TX_RELAY_V2` get fluffed transactions
as hashes (`NOTIFY_TX_POOL_HASH`) and request the bodies. Stems and older
peers still get full transactions. What the node asks for, or declines to
send, can reveal a stem it holds. These rules prevent that:

- `handle_notify_tx_pool_hash` requests a hash even when the node holds the
  transaction privately. It skips only `broadcasted` or mined ones.
- `handle_request_tx_pool_txs` serves only `relay_category::broadcasted`. It
  omits a private transaction exactly as it omits an unknown one. It always
  pads and always echoes the nonce.
- `tx_memory_pool::get_complement` lists only `fluff` and `block` entries. The
  node's own complement request leaves out sensitive hashes.
- A stem delivery does not cancel a pending public request, unless `add_tx`
  turned it into `fluff`. `remove_request` runs once the transaction is
  public: a fluff delivery, or a hash already broadcast or in a block.

### What a PR could break

- On the public zone, a path relays a `local` or `stem` transaction with the
  fluff flag, or sends one to several peers or to an inbound peer. Four cases
  are normal: embargo expiry and no available stem peer for both, and for
  `stem` also a fluff epoch (`CRYPTONOTE_DANDELIONPP_FLUFF_PROBABILITY`, 20%)
  and a stem that arrives twice. Over Tor and I2P, a local transaction goes to
  every outbound peer, or to every noise channel.
- The source-to-stem mapping (`connection_map`), epoch length, fluff
  probability or embargo changes. Each is a protocol parameter, so ask for the
  analysis.
- The receive-order sort, padding or Poisson draws go, or become fixed delays.
- Stem transactions get out through a new RPC, ZMQ topic, default-level log or
  miner-data field without the sensitive gate.
- A lookup of a pool hash behaves differently for a privately held
  transaction: a different reply, error, delay or missing request.
- P2Pool loses a contract. It needs `get_miner_data` and the ZMQ topics
  `json-full-miner_data`, `json-full-chain_main` and
  `json-minimal-txpool_add`. Miner data for N+1 comes before chain data for N.
- Anonymity zones gain a command or block sync, or a hidden service and a
  client start to behave differently on the wire.
- Heights from hidden peers are trusted more.
- A path fills `payload_data` on an outbound Tor or I2P connection without the
  `is_anonymous_outbound` check.
- A disconnect returns for something a third party can trigger through relayed
  content.

A relay change can be measured with Rucknium's `monerosim` method. First-spy
recall above the spy share is a regression. `tests/unit_tests/levin.cpp`
covers each relay method for public and private zones.

## 4. P2P topology and eclipse resistance

### How master selects and keeps peers

- **Counts.** 12 outbound. Some papers report 8, an older default. Inbound is
  unlimited by default, and there is no inbound eviction. Shi et al. (2025)
  call that protective.
- **Inbound per host.** `--max-connections-per-ip` defaults to 1 on the public
  zone and groups IPv6 by /64 (`is_same_p2p_connection_limit_host`).
- **Lists.** White holds one entry per host. Gray is keyed by address and
  port, so one IP can fill many gray slots. Anchors are past outbound peers,
  used first after a restart.
- **Filling.** While fewer than `P2P_DEFAULT_WHITELIST_CONNECTIONS_PERCENT` of
  outbound slots are in use, `connections_maker` tries anchors, then white,
  then gray. Above that share it tries gray before white. While a pruning
  stripe is needed, the first order applies to every slot, in every zone.
- **Seeds.** `get_seed_nodes` returns hardcoded addresses per zone, and there
  is no DNS seed discovery. Seeds are used when the white list is empty or
  nothing connects. `connect_to_seed` skips banned and recently failed seeds.
  `--add-exclusive-node` stops the hardcoded seeds from loading.
- **Candidate filtering.** `make_new_connection_from_peerlist` keeps one entry
  per host. On the public zone it then shuffles and keeps one per IPv4 /24 or
  IPv6 /32. It skips groups that any current connection uses, inbound ones
  included. If nothing remains, it retries without the subnet filter.
- **Stripe filter, public zone only.** It skips an entry whose nonzero
  `pruning_seed` is not on the stripe from `get_next_needed_pruning_stripe`.
  That function counts connected public peers, inbound ones included, by the
  seed and the height they claim. Neither is verified.
- **Final pick.** White candidates are sorted by our own `last_seen`, cut to
  the newest 20, and picked with a bias to the newest. Gray is uniform. While
  a pruning stripe is needed, white peers on it go in front in reverse order,
  so the bias is to the oldest match. An address in `m_used_stripe_peers`
  overrides the pick.
- **Churn.** `update_sync_search` runs every 101 s and does nothing until the
  node is synced. When a zone's outbound slots are full and fewer than
  `P2P_DEFAULT_SYNC_SEARCH_CONNECTIONS_COUNT` of its peers are syncing, it
  drops one synced outbound peer that is not an anchor. Tor and I2P peers
  never count as syncing. Their zones are full only if the operator set an
  outbound limit: the default of -1 reaches the protocol handler as a huge
  unsigned number. A peer that reports `peer_id` 0 is not counted, so one of
  them keeps the zone below full and stops the drop.
- **Promotion.** `gray_peerlist_housekeeping` tests one random gray entry a
  minute per zone. It takes the peer id from that handshake, but copies
  `pruning_seed` and the RPC fields from the gossiped entry. An inbound peer
  that advertises `my_port` enters the white
  list if it answers a ping-back. `pending_pingbacks` caps those in flight per
  host, per IPv4 /24 or IPv6 /32, and in total. There are none behind
  `--proxy`.
- **Sharing.** `get_peerlist_head` shuffles the whole white list, keeps
  `P2P_DEFAULT_PEERS_IN_HANDSHAKE`, and zeroes `last_seen`. `sent_addresses`
  stops repeats on a connection.
- **Receiving.** `handle_remote_peerlist` rejects a list over
  `P2P_MAX_PEERS_IN_HANDSHAKE`, or one with an entry from another zone.
  `sanitize_peerlist` drops local, loopback, IPv4-mapped and unspecified
  addresses, and bad pruning seeds. Its only port check drops an IPv4 entry
  whose port equals its `rpc_port`. `is_local` for an IPv6 address covers
  link-local, site-local and unique-local. Multicast passes. The rest enter
  gray, unless blocked or recently failed. Timed-sync responses from inbound
  peers take this path too.
- **Bans.** `add_host_fail` adds a weighted score, and never decays it. It
  blocks only when the total exceeds `P2P_IP_FAILS_BEFORE_BLOCK`. A bad-PoW
  drop adds exactly that number, so one does not block by itself.

### What the research shows still works

- **White-list filling through inbound handshakes**, one IP per entry (Shi et
  al. 2025). Their fixes, no white entry from inbound peers and a larger white
  list, are not on master.
- **Gray-list flooding through inbound timed-sync responses.** Twenty
  connections with 250 entries each fill all 5,000 slots (both Shi papers).
- **Port diversity.** One IP under many ports gives many gray entries (Nyx).
- **Autonomous churn.** `update_sync_search` replaces honest outbound peers
  without any reset. Nyx peers advertise the genesis block as their top, so
  they stay `state_normal` and never count as syncing. That claimed height
  does fail the `get_out_connections` test, so such a peer gets no stems.
- **Bootstrap.** A new node's first gray list is whatever the seeds answer
  (Moros).
- **The /24 filter** raises attack cost only by a constant factor (Shi et al.
  2026). A reset also empties the anchor list, because dropped outbound peers
  leave it.

### What a PR could weaken

- Fewer outbound slots, a lower white share, fewer anchors, or anchors lost on
  restart.
- Weaker de-duplication per host or subnet, or de-duplication after the
  `last_seen` sort instead of after the shuffle.
- Trust in a remote `last_seen`, or lists that are shared in order, with
  timestamps, or repeatedly.
- A looser `P2P_MAX_PEERS_IN_HANDSHAKE` cap, or a path around
  `sanitize_peerlist`.
- Inbound eviction, or a default inbound cap without it.
- A drop or ban that relayed content or a cheap state can trigger. Lasting
  bans let an attacker get honest peers banned.
- A more aggressive `update_sync_search`, or a looser "synced" test.
- Fewer seeds, peer addresses taken from unsigned DNS, or seeds consulted when
  the node already has peers.

## 5. Wallet-to-daemon leaks

Observer: the remote node operator (integrity is `trust-boundaries.md` section
4). If it is also a spy, the wallet's IP is the origin whatever Dandelion++
does. Eclipsing a public RPC node exposes every wallet behind it.

What the daemon learns, and from which call:

- **Timing**, and the IP unless the wallet uses `--proxy`.
- **The submitted transaction.** The daemon's `do_not_relay` field keeps it in
  that node's pool. The wallet option of the same name does not submit it.
- **The candidate set behind each ring**, via `get_outs.bin`. The node cannot
  tell which is real. It can recognise the resulting rings on chain, and so
  tie a transaction relayed elsewhere to the requesting IP.
- **Key images.** `wallet2::rescan_spent`, and `import_key_images` with
  `check_spent`, send them to `/is_key_image_spent`. The CLI, wallet RPC and
  `src/wallet/api` callers each refuse without a trusted daemon.
  `check_reserve_proof` sends the prover's key images, not the verifier's.
- **Specific transaction ids.** `/gettransactions` with a wallet's own ids
  links the wallet to its receivers. `find_and_save_rings` did this on wallet
  load without a trust check, in v0.12.0.0 to v0.18.4.1. jeffro256's 2025
  post-mortem rates it HIGH with an untrusted daemon. The function is now
  deprecated and `m_ring_history_saved` defaults to true.
- **`scan_tx`** sends the ids the user typed, and the CLI warns first. With an
  untrusted daemon it is meant to throw rather than re-request other wallet
  transactions (`wont_reprocess_recent_txs_via_untrusted_daemon`). **The guard
  assumes `m_transfers` is in height order.** It tests each transfer's height
  (`has_nonrequested_tx_at_height_or_above_requested`), but
  `wallet2::detach_blockchain` erases every transfer after the first match
  (the `find_if`, then the erase to `m_transfers.end()`). Out of order,
  `scan_tx` still re-requests transactions the user did not name.
  `wallet2::process_new_transaction` creates that order when a larger output
  replaces a smaller one with the same key (its "replacing with new output"
  branch). All of this is in `src/wallet/wallet2.cpp`.
- **What it can make distinctive.** A skewed output distribution shapes this
  wallet's rings. `get_base_fee` and `adjust_priority` use the daemon's fee
  estimate and backlog, so lies can give the wallet a fee nobody else pays.
- **Public nodes.** `get_public_nodes` returns RPC nodes learned from peers,
  so a Sybil-heavy list sends wallets to spy nodes.

Rules for review:

- If a request's content depends on what the wallet owns, gate it on
  `is_trusted_daemon()`. Otherwise hide it in a request that does not depend
  on ownership. The daemon offers `get_txids_loose` for lookups by hash
  prefix, but no wallet code calls it.
- Block refresh fetches every block. Pool scanning must be as uniform.
- A call that runs automatically (load, refresh, background sync) leaks more
  than one the user types.
- A new path to a trusted-only operation needs its own check. For key images
  the gate is in each front end (`simplewallet.cpp`, `wallet_rpc_server.cpp`,
  `src/wallet/api/wallet.cpp`), not in `wallet2`. The exception is
  `wallet2::cold_key_image_sync`, which has its own.

## 6. Recipient and address privacy

- **Subaddresses** (MRL-0006) are unlinkable to each other and to the main
  address without the private view key. A view-key holder who learns one
  subaddress and its index recovers the main spend public key, and can derive
  the others. So view access cannot be limited to some subaddresses. A sender
  who proves payment to a subaddress must reveal it.
- **Janus.** A sender who knows two of a recipient's addresses can test
  whether they share a wallet. Master has no check for it. Carrot is designed
  to prevent it (`subsystems-fcmp-carrot.md`).
- **View-only wallets** cannot see spends without imported key images. Asking
  for those can break the user's privacy model (kayabaNerve, Guaranteed
  Addresses). `wallet2` itself credits a repeated one-time key once, at its
  largest amount, in view-only wallets too.
- **Distinctive address types** can reveal which wallet an organisation
  receives with (same source).

What a PR could weaken: a sender, recipient or view-key holder learns another
subaddress, the main address or outgoing activity. A proof discloses more than
it needs. A new address or output format is visible in use.

## 7. Checklist for a candidate privacy finding

1. **Name the observer** from section 1 or `trust-boundaries.md`.
2. **State what it learns** that it could not learn on master, and the symbol
   that releases it.
3. **Check whether it already had it**, from section 1 and the list below. A
   known leak is new only if the change reaches more users, costs the attacker
   less, raises accuracy, or writes the leak on chain.
4. **Decide whether it is protocol-level**, using "Severity" in
   `trust-boundaries.md`. If so, it is HIGH at least.
5. **Ask whether it is written on chain.** That cannot be fixed later.

Already true on master, so not new findings by themselves:

- A spy with share p of nodes guesses origins at about rate p.
- Neighbours are inferable from peer-list frequency over days.
- Conflicts with a pool transaction do not disconnect, so they can probe
  topology.
- Inbound peers can enter the white list, and their timed-sync responses feed
  the gray list.
- Hidden-network peers' heights are unverified claims.
- A hidden service sends real sync data to peers that dial it.
- Message rates (timed sync, ping, support flags) are not limited.
- The decoy distribution diverges from real spend ages (OSPEAD).
