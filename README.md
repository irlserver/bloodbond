# bloodbond

[![BloodPkg](https://bloodpkg.org/badge/irlserver/bloodbond.svg)](https://bloodpkg.org/pkg/irlserver/bloodbond/)

[![CI](https://github.com/irlserver/bloodbond/actions/workflows/ci.yml/badge.svg)](https://github.com/irlserver/bloodbond/actions/workflows/ci.yml)

An SRTLA bonding sender written in [Blood](https://github.com/anomalyco/blood). It takes an [SRT](https://github.com/Haivision/srt/) stream from your encoder and spreads it over several network links, usually mobile modems, to an SRTLA receiver that puts it back together.

It is a from-scratch rewrite of [srtla_send](https://github.com/irlserver/srtla_send) and a drop-in replacement for it: the binary is still called `srtla_send`, with the same options, config file, control protocol, metrics and bytes on the wire. The few differences are [listed below](#differences-from-the-rust-version).

> [!WARNING]
> Blood is pre-alpha and its toolchain changes quickly. Use the Rust version for a stream that matters.

## Install

Download the `.deb` for your device from the [releases](https://github.com/irlserver/bloodbond/releases): `arm64` for ARM boards, `amd64` for x86 machines.

```bash
sudo dpkg -i bloodbond_*_arm64.deb
```

It needs glibc 2.27 or newer, which includes Ubuntu 18.04 and Debian 10. It takes the place of the `srtla` package, because both install `/usr/bin/srtla_send`. On macOS, build it yourself.

## Build

You need the Blood toolchain, version 0.0.21, and a C compiler for linking.

```bash
blood pkg fetch
blood build srtla-send --release -o build/srtla_send
build/srtla_send -v
```

If linking fails on macOS with `library 'System' not found`, a Homebrew clang is probably picking the wrong SDK. Point Blood at Apple's instead:

```bash
export BLOOD_CC=/usr/bin/clang
```

By default the binary needs AVX2 on x86-64, or ARMv8.2 on Linux arm64. Older boards such as the Raspberry Pi 4 and Jetson Nano need a build made with `BLOOD_CPU=generic`.

## Run

```bash
srtla_send [OPTIONS] SRT_LISTEN_PORT SRTLA_HOST SRTLA_PORT BIND_IPS_FILE
```

Say the receiver listens on 10.0.0.1 port 5000, and you have two modems with the addresses 192.168.0.2 and 192.168.1.2:

```bash
printf '192.168.0.2\n192.168.1.2\n' > uplinks.txt
RUST_LOG=info build/srtla_send 6000 10.0.0.1 5000 uplinks.txt
```

Then point the encoder at `srt://127.0.0.1:6000` in caller mode.

Each uplink is chosen by its source address, so on Linux you need [source routing](https://tldp.org/HOWTO/Adv-Routing-HOWTO/lartc.rpdb.simple.html) for every modem. On macOS the sender binds each link to the interface that owns the address.

### The uplink list

One `<ip>[ <weight>]` per line. The weight is a whole number from 1 to 10 and gives a link a larger share. In enhanced mode a full link still overflows onto the others, whatever their weight.

Send SIGHUP to read the list again without interrupting the stream. A list with no valid address is refused, and so is one whose addresses cannot carry a single link. The links you have then stay up.

### Options

| Option | Meaning |
| --- | --- |
| `--mode <classic\|enhanced>` | How the link for each packet is picked. Default `enhanced`. |
| `--no-quality` | Enhanced mode without quality scoring. |
| `--no-stall-deselect` | Keep using links that show no sign of delivering. |
| `--stall-min-in-flight <N>` | Backlog that makes a link a stall candidate. Default 32 packets. |
| `--stall-ack-stale-ms <MS>` | Longest a link may go without proof of delivery. Default 3000. |
| `--conn-timeout-ms <MS>` | Silence after which a link is rebuilt. Default 5000, between 1000 and 60000. Before that, a link that has been silent for about 1.5 s registers again on the same socket every second, in case a carrier NAT gave it a new address. The same registration finds out within about two seconds that the receiver has restarted. |
| `--no-rehome` | Never follow the receiver's host name to another address. |
| `--listen-addr <IP>` | Address the encoder's port listens on. Default `::`, which is every interface. |
| `--control-socket <PATH>` | Unix socket for [remote control](docs/CONTROL_PROTOCOL.md). |
| `--priority-bind <ADDR:PORT>` | UDP port for [keyframe hints](docs/KEYFRAME_PRIORITY.md). |
| `--metrics-bind <ADDR:PORT>` | Prometheus metrics at `/metrics`. |
| `--config <PATH>` | TOML file with the same settings. The command line wins. |

`RUST_LOG` sets what is logged, as in the Rust version: `info`, `debug`, or per module such as `info,srtla_core::selection=trace`.

## How it picks a link

**Classic** is the original C sender's rule: the link with the highest `window / (packets in flight + 1)` gets the packet.

**Enhanced** starts from the same score and adjusts it for how the link has behaved:

- A recent loss halves the score. It recovers within about eight seconds, and a burst of losses costs more.
- A link that stops proving delivery is held out, tested with copies of real packets, and let back in once those arrive.
- A link that is far later than the rest, or losing a lot, is held out in the same way.
- A link holds at most about one and a half times what it delivers in a round trip. Above that it is full and the next link gets the packet. A late or lossy link only takes what the others have no room for.
- Keyframes and retransmissions go over the best link available. A retransmission never takes the link that lost the packet, if there is another.

If every link has been dead for ten seconds and the receiver's host name points somewhere new, the whole bond moves there and registers again. An address that has never answered, for example because DNS lists a dead one first, gives way to the next address of the name about every ten seconds.

## Differences from the Rust version

- The version number is its own. `UPSTREAM` names the commit of the Rust version that this one matches. Later changes there become [issues](https://github.com/irlserver/bloodbond/issues?q=label%3Aupstream) here.
- Some mistakes in the TOML file are described in other words. The same files are accepted and refused.
- A config file that can't be read because the operation is not permitted is reported as "Permission denied".
- `RUST_LOG` directives that select a span or a field are accepted but turn nothing on.
- There is no Windows build.

## Layout

| Folder | What it holds |
| --- | --- |
| `wire/` | SRT and SRTLA packet formats |
| `bond/` | Every scheduling decision. No sockets, clock or randomness: they are passed in |
| `srtla-send/` | The program: sockets, event loop, command line, control and metrics |
| `oracle/` | Compares `bond` with the Rust scheduler, decision by decision |
| `tests/` | End-to-end test with real SRT endpoints |

`wire` and `bond` declare `caps: []`, so the compiler refuses any code in them that touches the outside world.

## Test

```bash
blood check
blood test
tests/end_to_end.py build/srtla_send    # needs srt-live-transmit
```

CI also runs the Rust version's own end-to-end suite against this binary, with a real `srtla_rec` and links that lose, delay and drop packets. `oracle/README.md` explains how to compare the scheduler with the Rust one.

## Credits

The protocol and the original sender are [BELABOX's](https://github.com/BELABOX/srtla). Several of the scheduling ideas come from [Moblin](https://github.com/eerimoq/moblin).

MIT licensed. See [LICENSE](LICENSE).
