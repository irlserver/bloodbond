//! Drives the Rust scheduler core through a deterministic simulated network and prints its state.
//! The Blood oracle (tests/oracle) runs the same script; the two outputs must match.
use srtla_core::config_snapshot::ConfigSnapshot;
use srtla_core::connection::{SrtlaConnection, TickSignals};
use srtla_core::mode::SchedulingMode;
use srtla_core::selection::{classifier::WeakLinkFilter, link_cc::*, select_connection_idx};
use srtla_core::seq::srt_ack_last_acked;
use srtla_send::sender::SequenceTracker;
use std::collections::HashMap;

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.0 = x;
        x
    }
    fn below(&mut self, n: u64) -> u64 { self.next() % n }
}
#[derive(Clone)]
enum Ev {
    Arrive { link: usize, seq: u32 },
    SrtlaAck { link: usize, seqs: Vec<u32> },
    SrtAck { link: usize, field: u32 },
    Nak { link: usize, seq: u32, first: bool },
    Echo { link: usize, data: Vec<u8> },
    Reg3 { link: usize },
}
struct Path { rtt: u64, loss: u64, us_per_packet: u64, next_free_us: u64, dead_from: u64, dead_to: u64, jitter: u64, full_from: u64, full_to: u64 }
impl Path {
    fn dead(&self, now: u64) -> bool { now >= self.dead_from && now < self.dead_to }
    fn full(&self, now: u64) -> bool { now >= self.full_from && now < self.full_to }
}
const RING: usize = 8192;
const T0: u64 = 1_000_000;

struct Sim {
    rng: Rng, conns: Vec<SrtlaConnection>, paths: Vec<Path>, ring: Vec<Vec<Ev>>, tracker: SequenceTracker,
    last: Option<usize>, cfg: ConfigSnapshot, hash: u64, counts: Vec<u64>, dropped: u64, probes: u64,
    acks: Vec<Vec<u32>>,
}
impl Sim {
    fn at(&mut self, due: u64, e: Ev) { self.ring[(due % RING as u64) as usize].push(e) }
    fn flush(&mut self, i: usize, now: u64) {
        let mut seqs = vec![];
        let (full, rng) = (self.paths[i].full(now), &mut self.rng);
        let flushed = self.conns[i].flush_batch(now, |packets| {
            let taken = if full { packets.len().min(rng.below(3) as usize) } else { packets.len() };
            seqs.extend(packets[..taken].iter().map(|d| u32::from_be_bytes([d[0], d[1], d[2], d[3]])));
            Ok::<_, std::convert::Infallible>(taken)
        });
        let Ok(()) = flushed;
        for seq in seqs {
            let lost = self.rng.below(1000) < self.paths[i].loss;
            let jit = self.rng.below(self.paths[i].jitter + 1);
            let p = &mut self.paths[i];
            let start = p.next_free_us.max(now * 1000);
            if start - now * 1000 > 800_000 { continue }
            p.next_free_us = start + p.us_per_packet;
            if lost || p.dead(now) { continue }
            let due = p.next_free_us / 1000 + p.rtt / 2 + 1 + jit;
            self.at(due, Ev::Arrive { link: i, seq });
        }
    }
    fn forward(&mut self, seq: u32, retransmit: bool, now: u64) {
        let mut pkt = [0u8; 1316];
        pkt[..4].copy_from_slice(&seq.to_be_bytes());
        if retransmit { pkt[4] |= 4 }
        let mut sel = select_connection_idx(&mut self.conns, self.last, now, &self.cfg);
        if retransmit
            && let Some(b) = srtla_core::priority::select_best_path_override_idx(&self.conns, now, self.cfg.effective_quality_enabled())
        { sel = Some(b) }
        if retransmit && !self.cfg.mode.is_classic()
            && let Some(i) = sel
            && self.tracker.get(seq, now) == Some(self.conns[i].conn_id)
            && let Some(other) = srtla_core::priority::select_resend_idx(&self.conns, i, now)
        { sel = Some(other) }
        self.hash = (self.hash ^ sel.map_or(255, |i| i as u64)).wrapping_mul(0x100000001b3);
        let Some(s) = sel else { self.dropped += 1; return };
        self.counts[s] += 1;
        self.last = Some(s);
        let full = self.conns[s].queue_data_packet(&pkt, Some(seq), now);
        self.tracker.insert(seq, self.conns[s].conn_id, now);
        if full {
            for i in 0..self.conns.len() { if i != s && self.conns[i].has_queued_packets() { self.flush(i, now) } }
            self.flush(s, now);
        }
        for i in 0..self.conns.len() {
            if i == s { continue }
            if let Some(full) = self.conns[i].maybe_queue_probe_packet(&pkt, seq, now) {
                self.probes += 1;
                if full { self.flush(i, now) }
            }
        }
    }
    fn nak(&mut self, nak: u32, classic: bool, now: u64) {
        if let Some(id) = self.tracker.get(nak, now) && let Some(p) = self.conns.iter().position(|c| c.conn_id == id) {
            self.conns[p].handle_nak(nak as i32, classic, now);
            return;
        }
        for c in self.conns.iter_mut() { if c.handle_nak(nak as i32, classic, now) { return } }
    }
}

fn run(seed: u64, secs: u64, trace_from: u64) {
    let mut rng = Rng(seed.wrapping_mul(0x9e3779b97f4a7c15) | 1);
    for _ in 0..8 { rng.next(); }
    let n = 2 + rng.below(3) as usize;
    let mut conns = vec![];
    let mut paths = vec![];
    for i in 0..n {
        let mut c = SrtlaConnection::new_registering(100 + i as u64, format!("link{i}"), "10.0.0.1".parse().unwrap(), T0);
        c.set_link_weight(if rng.below(2) == 0 { 1 } else { 1 + rng.below(10) as u8 });
        c.on_registered(T0);
        conns.push(c);
        let dead = rng.below(3) == 0;
        let from = T0 + 5000 + rng.below(20_000);
        let to = from + 300 + rng.below(12_000);
        let fills = rng.below(3) == 0;
        let full_from = T0 + 5000 + rng.below(40_000);
        let full_to = full_from + 300 + rng.below(6_000);
        paths.push(Path {
            rtt: 10 + rng.below(if i % 2 == 0 { 120 } else { 900 }),
            loss: if rng.below(2) == 0 { 0 } else { rng.below(120) },
            us_per_packet: 1_000_000 / (60 + rng.below(900)),
            next_free_us: 0,
            dead_from: if dead { from } else { u64::MAX }, dead_to: if dead { to } else { 0 },
            jitter: rng.below(30),
            full_from: if fills { full_from } else { u64::MAX }, full_to: if fills { full_to } else { 0 },
        });
    }
    let cfg = ConfigSnapshot {
        mode: if seed % 4 == 0 { SchedulingMode::Classic } else { SchedulingMode::Enhanced },
        quality_enabled: seed % 7 != 3,
        stall_deselect: seed % 11 != 5,
        negotiated_latency_ms: [0, 500, 2000][(seed % 3) as usize],
        ..Default::default()
    };
    let pps = 100 + rng.below(1200);
    let first = if seed % 5 == 0 { 0x7fff_ffff - 3000 } else { 1000 };
    println!("seed {seed} links {n} pps {pps} classic {} quality {}", cfg.mode.is_classic(), cfg.quality_enabled);
    let mut s = Sim { rng, conns, paths, ring: vec![vec![]; RING], tracker: SequenceTracker::new(), last: None, cfg,
        hash: 0xcbf29ce484222325, counts: vec![0; n], dropped: 0, probes: 0, acks: vec![vec![]; n] };
    let classic = s.cfg.mode.is_classic();
    let mut weak = WeakLinkFilter::new();
    let mut cc = LinkCcController::new();
    let (mut acc, mut next_seq, mut flush_at) = (0u64, first as u32, 0u64);
    // Receiver: `got[i]` for the i-th packet of the stream, cumulative index, highest index seen.
    let mut got: Vec<bool> = vec![];
    let mut nak_at: Vec<u64> = vec![];
    let (mut cum, mut high) = (0usize, 0usize);
    let idx_of = |seq: u32| (seq.wrapping_sub(first as u32) & 0x7fff_ffff) as usize;
    let seq_of = |i: usize| (first as u32).wrapping_add(i as u32) & 0x7fff_ffff;
    for step in 0..secs * 1000 {
        let now = T0 + step;
        let evs = std::mem::take(&mut s.ring[(now % RING as u64) as usize]);
        for e in evs {
            match e {
                Ev::Arrive { link, seq } => {
                    s.acks[link].push(seq);
                    if s.acks[link].len() == 10 {
                        let seqs = std::mem::take(&mut s.acks[link]);
                        let due = now + s.paths[link].rtt / 2 + 1;
                        if !s.paths[link].dead(now) { s.at(due, Ev::SrtlaAck { link, seqs }) }
                    }
                    let i = idx_of(seq);
                    got[i] = true;
                    if i + 1 > high {
                        for m in high..i {
                            if !got[m] {
                                nak_at[m] = now + 400;
                                for l in 0..n { if !s.paths[l].dead(now) {
                                    let due = now + s.paths[l].rtt / 2 + 1;
                                    s.at(due, Ev::Nak { link: l, seq: seq_of(m), first: l == 0 });
                                } }
                            }
                        }
                        high = i + 1;
                    }
                }
                Ev::SrtlaAck { link, seqs } => {
                    let c = &mut s.conns[link];
                    c.note_packet_received(now);
                    c.note_srtla_ack_arrival(&seqs, now);
                    for q in seqs {
                        if !s.conns[link].handle_srtla_ack_specific(q as i32, classic, now) {
                            for i in 0..n { if i != link && s.conns[i].handle_srtla_ack_foreign(q as i32) { break } }
                        }
                        for c in s.conns.iter_mut() { c.handle_srtla_ack_global() }
                    }
                }
                Ev::SrtAck { link, field } => {
                    s.conns[link].note_packet_received(now);
                    let acked = srt_ack_last_acked(field);
                    let owner = s.tracker.get(acked as u32, now);
                    for i in 0..n {
                        let owns = i == link && owner == Some(s.conns[i].conn_id);
                        s.conns[i].handle_srt_ack(acked, now, owns);
                    }
                }
                Ev::Nak { link, seq, first } => {
                    s.conns[link].note_packet_received(now);
                    s.nak(seq, classic, now);
                    if first { s.forward(seq, true, now) }
                }
                Ev::Echo { link, data } => {
                    s.conns[link].note_packet_received(now);
                    s.conns[link].handle_keepalive_echo(&data, now);
                }
                Ev::Reg3 { link } => s.conns[link].on_registered(now),
            }
        }
        acc += pps;
        while acc >= 1000 {
            acc -= 1000;
            got.push(false);
            nak_at.push(0);
            let q = next_seq;
            next_seq = next_seq.wrapping_add(1) & 0x7fff_ffff;
            s.forward(q, false, now);
        }
        if step % 10 == 0 {
            // Skip holes older than what a receiver would wait for, and ask again for the rest.
            while cum < high && (got[cum] || (nak_at[cum] != 0 && now > nak_at[cum] + 2600)) { cum += 1 }
            for l in 0..n { if cum > 0 && !s.paths[l].dead(now) {
                let due = now + s.paths[l].rtt / 2 + 1;
                s.at(due, Ev::SrtAck { link: l, field: seq_of(cum) });
            } }
            if step % 400 == 0 {
                for m in cum..high.min(cum + 40) { if !got[m] && nak_at[m] != 0 && now >= nak_at[m] {
                    for l in 0..n { if !s.paths[l].dead(now) {
                        let due = now + s.paths[l].rtt / 2 + 1;
                        s.at(due, Ev::Nak { link: l, seq: seq_of(m), first: l == 0 });
                    } }
                } }
            }
        }
        if flush_at == 0 && s.conns.iter().any(|c| c.needs_flush_timer()) { flush_at = now + 15 }
        if flush_at != 0 && now >= flush_at {
            flush_at = 0;
            for i in 0..n { if s.conns[i].has_queued_packets() { s.flush(i, now) } }
            for c in s.conns.iter_mut() { c.expire_pending_naks(now) }
        }
        if step >= trace_from {
            print!("ms {step} hash {:016x}", s.hash);
            for (i, c) in s.conns.iter().enumerate() {
                print!(" | {i} n {} win {} fl {} log {} probes {} naks {} rtt {:?} q {:?} path {}", s.counts[i], c.window, c.in_flight_packets,
                    c.packet_log.len(), c.probe_log.len(), c.pending_naks.len(), c.telemetry(now).rtt_ms, c.telemetry(now).bytes_sent_total, c.packets_on_path());
            }
            println!();
        }
        if step % 1000 == 999 {
            for i in 0..n {
                let up = !s.paths[i].dead(now);
                let rtt = s.paths[i].rtt;
                let timed_out = s.conns[i].check_timeout(s.cfg.conn_timeout_ms, now);
                if timed_out && s.conns[i].try_begin_reconnect(now) {
                    s.conns[i].reset_for_reconnect(now);
                    let id = s.conns[i].conn_id;
                    s.tracker.remove_connection(id);
                    println!("  reconnect {i}");
                }
                if !s.conns[i].is_answered(now) {
                    if up { s.at(now + rtt, Ev::Reg3 { link: i }) }
                    println!("  register {i}");
                }
                if timed_out { continue }
                if let Some(k) = s.conns[i].housekeeping_tick(classic, now) {
                    if up { s.at(now + rtt, Ev::Echo { link: i, data: k.to_vec() }) }
                    println!("  keepalive {i} {}", k.iter().skip(10).map(|b| format!("{b:02x}")).collect::<String>());
                }
            }
            let cl = weak.classify(&s.conns, s.cfg.negotiated_latency_ms);
            let snaps: HashMap<u64, LinkCcSnapshot> = cc.tick_all(&s.conns, now);
            for c in s.conns.iter_mut() {
                let e = cl.per_link.iter().find(|e| e.conn_id == c.conn_id);
                let k = snaps.get(&c.conn_id);
                c.apply_tick_signals(TickSignals {
                    weak: e.map(|e| e.weak).unwrap_or(false),
                    weak_for_delay: e.is_some_and(|e| e.reason.is_delay()),
                    cc_backing_off: k.is_some_and(|k| k.state == CcState::BackingOff),
                    cc_target_bps: k.map(|k| k.target_bps).unwrap_or(0),
                    loss_degraded: k.map(|k| k.loss_degraded).unwrap_or(false),
                });
            }
            println!("t {} hash {:016x} dropped {} probes {} cum {cum} delay {} {}", step + 1, s.hash, s.dropped, s.probes, cl.selected_delay_ms, cl.estimated_max_delay_ms);
            for (i, c) in s.conns.iter().enumerate() {
                let t = c.telemetry(now);
                let k = &snaps[&c.conn_id];
                let e = &cl.per_link.iter().find(|e| e.conn_id == c.conn_id);
                println!("  {i} n {} win {} fl {} up {} rtt {:?} min {:?} vel {:?} jit {:?} stable {} est {:?} at {} qb {} nak {} burst {} since {} bps {:?} bytes {} score {} regime {} stall {} {} sil {} sole {} {} {} q {} a {} age {} w {:?} cc {} {} {} {:?} {:?} {:?} {} {:?} {} path {} cap {} due {} weak {}",
                    s.counts[i], c.window, c.in_flight_packets, c.connected, t.rtt_ms, t.rtt_min_ms, t.rtt_velocity, t.rtt_jitter_ms, t.rtt_stable,
                    t.estimated_rtt_ms, t.last_rtt_measurement_ms, t.queue_building_suspected, t.nak_count, t.nak_burst_count,
                    t.time_since_last_nak_ms.map_or(-1, |x| x as i64), t.bitrate_bps, t.bytes_sent_total, t.base_score, t.batch_regime,
                    t.stall_latched, t.stall_gate_events, t.silence_pulls, t.sole_carrier, t.sole_carrier_excluded, t.sole_carrier_elections,
                    t.data_packets_queued_total, t.srtla_ack_entries_total, t.last_srtla_ack_age_ms.map_or(-1, |x| x as i64),
                    c.phase_weight(), k.state.as_str(), k.climb_mode.as_str(), k.target_bps, k.rtt_ewma_ms, k.rtt_var_ms, k.rtt_min_ms, k.loss_permille,
                    k.loss_ewma, k.loss_degraded, c.packets_on_path(), c.in_flight_cap(), c.unproven_sends, e.map_or("-".into(), |e| format!("{} {} {} {}", e.weak, e.reason.is_delay(), e.share_permille, e.threshold_permille)));
            }
        }
    }
}

fn main() {
    let a: Vec<u64> = std::env::args().skip(1).map(|x| x.parse().unwrap()).collect();
    for seed in a[0]..a[1] { run(seed, a[2], a.get(3).copied().unwrap_or(u64::MAX)) }
}
