# Extended keepalives

An SRTLA keepalive is ten bytes: the packet type and the sender's clock. `srtla_send` always sends a longer one that also carries what it knows about the link. No negotiation is involved, and a receiver that doesn't know the extension just echoes the packet.

All fields are big-endian.

| Offset | Size | Field |
| --- | --- | --- |
| 0 | 2 | Packet type, `0x9000` |
| 2 | 8 | Timestamp (u64, milliseconds) |
| 10 | 2 | Magic, `0xC01F` |
| 12 | 2 | Version, `0x0001` |
| 14 | 4 | Connection id (u32) |
| 18 | 4 | Window (i32), in packets times 1000 |
| 22 | 4 | Packets in flight (i32) |
| 26 | 4 | Smoothed round trip (u32, milliseconds) |
| 30 | 4 | NAKs charged since the link last registered (u32) |
| 34 | 4 | Bitrate (u32, bytes per second) |

## Reading one

Take the timestamp from every keepalive of ten bytes or more. Take the rest only when the packet is at least 38 bytes long and both the magic and the version match. The fields are not authenticated, so use them for display and statistics, not for decisions that matter.

`wire.keepalive_ext` builds the packet and `wire.keepalive_report` reads it (`wire/srtla.blood`).

## Adding fields

Raise the version and append the new fields after byte 37. A receiver ignores a version it doesn't know and still gets the timestamp.
