> [!WARNING]
> Blood is pre-alpha. For a stream that matters, use the [Rust version](https://github.com/irlserver/srtla_send).

## Installation

Download the `.deb` for your device: `arm64` for ARM boards (Jetson, Orange Pi, Raspberry Pi and similar), `amd64` for x86 machines. Then install it:

```
sudo dpkg -i bloodbond_*_arm64.deb
```

It installs `/usr/bin/srtla_send` and needs glibc 2.27 or newer, which includes Ubuntu 18.04 and Debian 10 and later. The `srtla` package holds the Rust version of the same program, so you can have only one of the two installed.

Check the download against `sha256sums.txt`:

```
sha256sum --check --ignore-missing sha256sums.txt
```

---

