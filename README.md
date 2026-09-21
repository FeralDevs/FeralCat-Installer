# FeralCat Installer

Browser-based firmware installer for **[FeralCat](https://github.com/FeralDevs/FeralCat)** —
the community custom firmware for the **MeowKit-S3** (ESP32-S3), by FeralDevs.

It uses [ESP Web Tools](https://esphome.github.io/esp-web-tools/) to flash the
complete merged image (`feralcat-OTA-merged-0x0.bin`) at offset `0x0` with erase,
so users get the correct, reliable flash path without the command line or
picking offsets by hand.

> ⚠️ FeralCat is **experimental, community firmware** — flash at your own risk,
> no warranty. Its WiFi/BLE tools are **authorized-use only**. This project is
> **not affiliated with or endorsed by MeowKit**. Factory recovery: the
> [official MeowKit installer](https://meowkit.cc/pages/download).

## Hosting (GitHub Pages)

Served from the repository root on GitHub Pages:
`https://feraldevs.github.io/FeralCat-Installer/`

Requirements ESP Web Tools enforces: a **desktop Chrome/Edge** browser, an
**HTTPS** origin (Pages provides it), and a **USB data cable**.

## Layout

```
index.html                     ← the installer page (branding + safety gate)
stable/manifest.json           ← ESP Web Tools manifest (points at the .bin)
firmware/v<version>/            ← merged image + checksum (served same-origin)
  feralcat-OTA-merged-0x0.bin
  SHA256SUMS.txt
.nojekyll                      ← serve files as-is (no Jekyll)
```

The manifest references the `.bin` by relative path so it loads from the same
origin as the page (no CORS surprises).

## Updating for a new FeralCat release

Automated — run the **Update firmware** workflow (Actions ▸ *Update firmware* ▸
Run workflow ▸ enter the tag, e.g. `v0.11.3`). It downloads that release's merged
image from the FeralCat repo, drops it under `firmware/<tag>/`, refreshes
`stable/manifest.json` and the version text in `index.html`, and commits.

Manual equivalent:
1. `mkdir -p firmware/<tag>` and copy `feralcat-OTA-merged-0x0.bin` into it.
2. Update the `version` and `parts[0].path` in `stable/manifest.json`.
3. Update the two `v<version>` mentions in `index.html`.
4. Regenerate `firmware/<tag>/SHA256SUMS.txt`.

Old versions are kept under `firmware/` so previous manifests still resolve.
