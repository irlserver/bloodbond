#!/usr/bin/env python3
"""Runs an srtla_send binary between two real SRT endpoints and a stand-in SRTLA receiver.

    tests/end_to_end.py <srtla_send binary> [scenario ...]

Needs `srt-live-transmit`. Everything stays on 127.0.0.1, with every uplink bound to that address.
The receiver speaks the wire protocol of srtla_rec: REG1/REG2/REG3, keepalive echoes and an SRTLA ACK
for every ten data packets, on the link they arrived on.
"""
import collections
import itertools
import json
import os
import random
import selectors
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

REG1, REG2, REG3, NGP = 0x9200, 0x9201, 0x9202, 0x9211
KEEPALIVE, SRTLA_ACK = 0x9000, 0x9100


# srt-live-transmit writes through stdio, so the end of the stream stays in its buffer.
STDIO_BUFFER = 8192


# Below the range the system hands out by itself, or another scenario's uplink could take a port before
# its owner opens it. Each run starts at its own hundred, so that several can run at once.
PORTS = itertools.count(20_000 + os.getpid() % 100 * 100)


def free_port(kind=socket.SOCK_DGRAM):
    for port in PORTS:
        with socket.socket(socket.AF_INET, kind) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                pass


class Receiver(threading.Thread):
    """One bond, forwarded to one SRT listener."""

    def __init__(self, srt_port, loss=0.0):
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.srt = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.srt.connect(("127.0.0.1", srt_port))
        self.id = None
        self.links = []
        self.muted = set()
        self.forget = False
        self.data = collections.Counter()
        self.seen = []
        self.pending = collections.defaultdict(list)
        self.loss = loss
        self.random = random.Random(7)
        self.running = True

    def run(self):
        sel = selectors.DefaultSelector()
        sel.register(self.sock, selectors.EVENT_READ, self.from_sender)
        sel.register(self.srt, selectors.EVENT_READ, self.from_srt)
        while self.running:
            for key, _ in sel.select(0.1):
                key.data()

    def from_srt(self):
        try:
            data = self.srt.recv(2048)
        except ConnectionRefusedError:
            return
        kind = struct.unpack(">H", data[:2])[0]
        live = [a for a in self.links if a not in self.muted]
        # srtla_rec sends ACKs down every link, and anything else down the last one heard from.
        for addr in live if kind in (0x8002, 0x8003) else live[-1:]:
            self.sock.sendto(data, addr)

    def from_sender(self):
        data, addr = self.sock.recvfrom(2048)
        if addr in self.muted:
            return
        if self.forget:
            self.links, self.forget = [], False
        kind = struct.unpack(">H", data[:2])[0]
        # srtla_rec drops everything else from an address that has not registered.
        if kind not in (REG1, REG2) and addr not in self.links:
            return
        if not kind & 0x8000:
            if self.random.random() < self.loss:
                return
            self.data[addr] += 1
            self.pending[addr].append(data[:4])
            if len(self.pending[addr]) == 10:
                self.sock.sendto(struct.pack(">HH", SRTLA_ACK, 0) + b"".join(self.pending.pop(addr)), addr)
        elif kind == REG1:
            self.seen.append(("REG1", len(data)))
            self.id = data[2:130] + bytes(range(128))
            self.sock.sendto(struct.pack(">H", REG2) + self.id, addr)
            return
        elif kind == REG2:
            if data[2:] != self.id:
                self.sock.sendto(struct.pack(">H", NGP), addr)
                return
            self.seen.append(("REG2", len(data)))
            if addr not in self.links:
                self.links.append(addr)
            self.sock.sendto(struct.pack(">H", REG3), addr)
            return
        elif kind == KEEPALIVE:
            self.seen.append(("KEEPALIVE", len(data)))
            self.sock.sendto(data, addr)
            return
        if addr in self.links:
            self.links.remove(addr)
            self.links.append(addr)
            try:
                self.srt.send(data)
            except ConnectionRefusedError:
                pass


class Bench:
    def __init__(self, binary, links=3, loss=0.0, latency=400, args=(), env=None):
        self.dir = tempfile.TemporaryDirectory()
        self.latency = latency
        self.local, self.srt = free_port(), free_port()
        self.metrics = free_port(socket.SOCK_STREAM)
        self.control = os.path.join(self.dir.name, "c.sock")
        self.ips = os.path.join(self.dir.name, "ips")
        self.write_ips(links)
        self.children = []
        self.received = open(os.path.join(self.dir.name, "out"), "w+b")
        self.log = open(os.path.join(self.dir.name, "log"), "w+")
        self.sink = subprocess.Popen(
            ["srt-live-transmit", "-q", "-chunk:1316", f"srt://127.0.0.1:{self.srt}?mode=listener&latency={latency}", "file://con"],
            stdout=self.received, stderr=subprocess.DEVNULL)
        time.sleep(0.3)
        self.receiver = Receiver(self.srt, loss)
        self.receiver.start()
        self.sender = subprocess.Popen(
            [binary, "--control-socket", self.control, "--metrics-bind", f"127.0.0.1:{self.metrics}", *args,
             str(self.local), "127.0.0.1", str(self.receiver.port), self.ips],
            stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT,
            env={**os.environ, "NO_COLOR": "1", "RUST_LOG": "info", **(env or {})})

    def write_ips(self, links):
        with open(self.ips, "w", encoding="ascii") as f:
            f.write("127.0.0.1\n" * links)

    def logs(self):
        with open(self.log.name, encoding="utf-8") as f:
            return f.read()

    def wait(self, what, check, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            if check():
                return
            if self.sender.poll() is not None:
                break
            time.sleep(0.02)
        raise AssertionError(f"timed out waiting for {what}; exit {self.sender.poll()}\n{self.logs()[-3000:]}")

    def stream(self, seconds, mbps, during=None):
        """Sends a live stream through the bond and returns what went in and what came out."""
        before = os.path.getsize(self.received.name)
        feed = free_port()
        source = subprocess.Popen(
            ["srt-live-transmit", "-q", "-chunk:1316", f"udp://127.0.0.1:{feed}?mode=listener",
             f"srt://127.0.0.1:{self.local}?mode=caller&latency={self.latency}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.children.append(source)
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        time.sleep(1.5)
        rng = random.Random(1)
        sent = bytearray()
        packets = int(seconds * mbps * 1e6 / 8 / 1316)
        start = time.time()
        for i in range(packets):
            chunk = rng.randbytes(1316)
            sent += chunk
            udp.sendto(chunk, ("127.0.0.1", feed))
            if during and i == packets // 3:
                during()
            ahead = start + (i + 1) * seconds / packets - time.time()
            if ahead > 0:
                time.sleep(ahead)
        total = packets * 1316
        end = time.time() + 5
        while os.path.getsize(self.received.name) - before < total - STDIO_BUFFER and time.time() < end:
            time.sleep(0.05)
        source.kill()
        source.wait()
        udp.close()
        with open(self.received.name, "rb") as f:
            f.seek(before)
            got = f.read()
        return total, len(got), len(got) >= total - STDIO_BUFFER and sent.startswith(got)

    def call(self, method, params=None):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(self.control)
            s.sendall(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode() + b"\n")
            return json.loads(s.makefile().readline())

    def close(self):
        self.receiver.running = False
        for p in (self.sender, self.sink, *self.children):
            if p.poll() is None:
                p.kill()
            p.wait()
        self.received.close()
        self.log.close()
        self.dir.cleanup()


def registered(b, links=3):
    return lambda: len(b.receiver.links) >= links


def clean_stream(binary, mode="enhanced"):
    b = Bench(binary, args=("--mode", mode))
    try:
        b.wait("registration", registered(b))
        sent, got, equal = b.stream(4, 8)
        assert equal, f"stream damaged: sent {sent} got {got}"
        used = [n for n in b.receiver.data.values() if n > 20]
        assert len(used) == 3, f"traffic did not spread: {b.receiver.data}"
        assert dict(b.receiver.seen) == {"REG1": 258, "REG2": 258, "KEEPALIVE": 38}, set(b.receiver.seen)
        stats = b.call("get_stats")["result"]
        text = urllib.request.urlopen(f"http://127.0.0.1:{b.metrics}/metrics", timeout=5).read().decode()
        assert len(stats["links"]) == 3, stats
        assert text.startswith("# HELP"), text[:200]
        b.sender.send_signal(signal.SIGTERM)
        assert b.sender.wait(3) == 0, "SIGTERM must exit 0"
        return f"{got} bytes intact over {sorted(b.receiver.data.values())} packets per link"
    finally:
        b.close()


def classic_mode(binary):
    return clean_stream(binary, "classic")


def lossy_stream(binary):
    b = Bench(binary, loss=0.03)
    try:
        b.wait("registration", registered(b))
        sent, got, equal = b.stream(4, 6)
        assert equal, f"3% loss was not repaired: sent {sent} got {got}"
        return f"{got} bytes intact with 3% loss"
    finally:
        b.close()


def link_dies(binary):
    b = Bench(binary)
    try:
        b.wait("registration", registered(b))
        victim = []

        def mute():
            victim.append(b.receiver.links[0])
            b.receiver.muted.add(victim[0])

        sent, got, equal = b.stream(8, 6, during=mute)
        assert equal, f"a dead link damaged the stream: sent {sent} got {got}"
        b.wait("the dead link to register again on a new socket", lambda: len(b.receiver.links) >= 4, 12)
        return f"{got} bytes intact, link re-registered"
    finally:
        b.close()


def nat_rebind(binary):
    """A NAT gives every link a new outside address, so the receiver knows none of them any more."""
    # Longer than the links need to come back, so SRT can repair the gap if the session survives.
    b = Bench(binary, latency=3500)
    try:
        b.wait("registration", registered(b))
        before = set(b.receiver.links)

        def forget():
            b.receiver.forget = True

        sent, got, equal = b.stream(9, 3, during=forget)
        assert equal, f"new addresses damaged the stream: sent {sent} got {got}"
        assert set(b.receiver.links) == before, "the links must keep their sockets"
        assert [kind for kind, _ in b.receiver.seen].count("REG1") == 1, "the bond must keep its id"
        return f"{got} bytes intact, links registered again in place"
    finally:
        b.close()


def reload_ips(binary):
    b = Bench(binary, links=1)
    try:
        b.wait("registration", registered(b, 1))
        with open(b.ips, "w", encoding="ascii") as f:
            f.write("not an address\n")
        b.sender.send_signal(signal.SIGHUP)
        b.wait("the reload to be refused", lambda: "refusing SIGHUP reload" in b.logs())
        with open(b.ips, "w", encoding="ascii") as f:
            f.write("127.0.0.1 5\n")
        b.sender.send_signal(signal.SIGHUP)
        b.wait("the reload to be applied", lambda: "connection changes applied successfully" in b.logs())
        b.sender.send_signal(signal.SIGINT)
        assert b.sender.wait(3) == 0, "SIGINT must exit 0"
        return "refused a bad list, applied a good one"
    finally:
        b.close()


def startup(binary):
    """The encoder's port opens before any uplink, and a startup that cannot work says why."""
    b = Bench(binary, links=3)
    try:
        b.wait("three uplinks", lambda: b.logs().count("added uplink") == 3)
        log = b.logs()
        assert log.index("listening for SRT on") < log.index("added uplink"), log
        run = lambda *args: subprocess.run([binary, *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
        taken = run(b.local, "127.0.0.1", 9, b.ips)
        assert taken.returncode == 1, taken
        assert taken.stderr.startswith("Error: srtla_send failed\n\nCaused by:\n    0: bind local SRT UDP listener\n    1: Address already in use"), taken.stderr
        missing = run(free_port(), "127.0.0.1", 9, b.ips + ".missing")
        assert missing.returncode == 1 and "0: read IPs file\n    1: No such file or directory (os error 2)" in missing.stderr, missing.stderr
        # Whoever starts the sender may send a SIGHUP as soon as the port is open.
        with subprocess.Popen([binary, str(free_port()), "127.0.0.1", "9", b.ips], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, env={**os.environ, "RUST_LOG": "info"}) as early:
            stuck = threading.Timer(5, early.kill)
            stuck.start()
            for wanted, then in (("listening for SRT on", signal.SIGHUP), ("connection changes applied successfully", signal.SIGTERM)):
                assert any(wanted in line for line in early.stdout), f"never logged {wanted!r}"
                early.send_signal(then)
            assert early.wait() == 0, "a SIGHUP during startup must reload the list"
            stuck.cancel()
        b.sender.send_signal(signal.SIGINT)
        assert b.sender.wait(2) == 0, "SIGINT must exit 0, promptly"
        assert "received SIGINT - shutting down" in b.logs()
        return "port first, uplinks after, clear errors"
    finally:
        b.close()


SCENARIOS = [clean_stream, classic_mode, lossy_stream, link_dies, nat_rebind, reload_ips, startup]


def main():
    binary = os.path.abspath(sys.argv[1])
    chosen = [s for s in SCENARIOS if len(sys.argv) == 2 or s.__name__ in sys.argv[2:]]
    failures = []

    def attempt(scenario):
        started = time.time()
        try:
            result = f"ok    {scenario.__name__}: {scenario(binary)}"
        except Exception as e:  # noqa: BLE001 - every failure is reported
            failures.append(scenario)
            result = f"FAIL  {scenario.__name__}: {e!r}"
        print(f"{result} ({time.time() - started:.1f}s)", flush=True)

    threads = [threading.Thread(target=attempt, args=(s,)) for s in chosen]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
