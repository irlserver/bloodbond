# Comparing the scheduler with the Rust version

The same script runs twice, once with `bond` and once with the Rust sender's own scheduler. It simulates two to four links with random delay, loss, capacity and outages, sockets that refuse packets for a while, a receiver that sends ACKs and NAKs, and an encoder that resends. Both print every link's state once a second and a hash of every choice made. The outputs have to match.

You need a checkout of [srtla_send](https://github.com/irlserver/srtla_send). `rust/Cargo.toml` expects it next to this repository.

```bash
blood pkg fetch
blood build oracle --release -o /tmp/oracle-blood
cargo build --release --manifest-path oracle/rust/Cargo.toml --target-dir /tmp/oracle-rust

/tmp/oracle-blood 1 40 60 > /tmp/blood.txt     # seeds 1 to 39, 60 simulated seconds each
/tmp/oracle-rust/release/oracle 1 40 60 > /tmp/rust.txt
oracle/compare.py /tmp/rust.txt /tmp/blood.txt
```

`exp()` is not exact to the last bit, and Blood's result differs from macOS's in about one of ten values. `compare.py` allows for that in the printed numbers. Very rarely it can also decide a tie between two links, and the runs part from there. No seed from 1 to 99 does so on macOS. Given the same `exp()`, both produce identical bytes.

To find where two runs part, add the millisecond to start tracing from as a fourth argument.
