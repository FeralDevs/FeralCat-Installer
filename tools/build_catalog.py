#!/usr/bin/env python3
"""Build, sign and check the App Store catalog (apps/catalog.json).

The firmware only trusts a catalog whose detached Ed25519 signature
(apps/catalog.json.sig) verifies against the FeralCat release key, and it then
trusts each file only if its size and SHA-256 match what the catalog says.
This script is the one place those numbers are produced.

  # rebuild + sign after adding/updating an app under apps/<id>/
  tools/build_catalog.py sign --seed ~/keys/app_signing_seed.bin \\
                              --meowsign ../FeralCat/tools/app_signing/meowsign

  # check what is committed (no secret needed); this is what CI runs
  tools/build_catalog.py check --meowsign ../FeralCat/tools/app_signing/meowsign \\
                               [--out regenerated.json] [--feralcat ../FeralCat]

Metadata (name, author, version, icon, description, min_fw) is edited by hand
in apps/catalog.json; sizes, hashes, file paths, schema and seq are generated.
"seq" goes up by one on every signed build: devices refuse a catalog whose seq
is lower than the newest one they have seen, so never hand-edit it downwards.

The signing seed must live OUTSIDE this repository; the script refuses a seed
path inside it.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(ROOT, "apps", "catalog.json")
CATALOG_SIG = CATALOG + ".sig"

# FeralCat release key (APP_SIGN_PUBKEY in FeralCat src/system/app_sign.cpp).
RELEASE_PUBKEY = "0b1311667471025268da14770a39d1b93cc930be50b0333daec50a05011fe97e"

# Device-side limits (FeralCat src/system/app_store_catalog.h).
SCHEMA = 2
MAX_APPS = 16
MAX_CATALOG_BYTES = 16384
MAX_ELF_BYTES = 512 * 1024
MAX_MANIFEST_BYTES = 4096
FIELD_LIMITS = {"id": 31, "version": 15, "min_fw": 15}   # device buffers, minus NUL
DISPLAY_FIELDS = {"name": 47, "author": 39, "icon": 23}  # longer is cut on-device

ID_RE = re.compile(r"^[a-z0-9_-]{1,31}$")
VERSION_RE = re.compile(r"^[vV]?\d{1,9}\.\d{1,9}\.\d{1,9}([-+].*)?$")


class CatalogError(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def read_manifest(path):
    fields = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if "=" in line:
                k, v = line.rstrip("\r\n").split("=", 1)
                fields[k.strip()] = v.strip()
    return fields


def meowsign_verify(meowsign, data_path, sig_path):
    r = subprocess.run([meowsign, "verify", RELEASE_PUBKEY, data_path, sig_path],
                       capture_output=True, text=True)
    return r.returncode == 0


def build_entry(app, meowsign):
    """Validate one hand-edited entry and return it with generated fields."""
    app_id = app.get("id", "")
    if not ID_RE.match(app_id):
        raise CatalogError(f"bad id {app_id!r}: must match [a-z0-9_-]{{1,31}}")
    for key in ("name", "version", "min_fw"):
        if not isinstance(app.get(key), str) or not app[key]:
            raise CatalogError(f"{app_id}: missing {key}")
    for key, limit in FIELD_LIMITS.items():
        if len(app[key].encode()) > limit:
            raise CatalogError(f"{app_id}: {key} longer than {limit} bytes")
    for key, limit in DISPLAY_FIELDS.items():
        if len(app.get(key, "").encode()) > limit:
            print(f"warning: {app_id}: {key} will be cut to {limit} bytes on-device", file=sys.stderr)
    for key in ("version", "min_fw"):
        if not VERSION_RE.match(app[key]):
            raise CatalogError(f"{app_id}: {key} {app[key]!r} is not MAJOR.MINOR.PATCH")

    rel = {"elf": f"apps/{app_id}/app.elf", "sig": f"apps/{app_id}/app.elf.sig",
           "manifest": f"apps/{app_id}/manifest.ini"}
    path = {k: os.path.join(ROOT, v) for k, v in rel.items()}
    for k, p in path.items():
        if not os.path.isfile(p):
            raise CatalogError(f"{app_id}: missing {rel[k]}")

    elf_size = os.path.getsize(path["elf"])
    man_size = os.path.getsize(path["manifest"])
    if not 0 < elf_size <= MAX_ELF_BYTES:
        raise CatalogError(f"{app_id}: app.elf is {elf_size} bytes (limit {MAX_ELF_BYTES})")
    if not 0 < man_size <= MAX_MANIFEST_BYTES:
        raise CatalogError(f"{app_id}: manifest.ini is {man_size} bytes (limit {MAX_MANIFEST_BYTES})")
    if os.path.getsize(path["sig"]) != 64:
        raise CatalogError(f"{app_id}: app.elf.sig must be 64 bytes")
    if not meowsign_verify(meowsign, path["elf"], path["sig"]):
        raise CatalogError(f"{app_id}: app.elf.sig does not verify with the release key")

    manifest = read_manifest(path["manifest"])
    if manifest.get("id") != app_id:
        raise CatalogError(f"{app_id}: manifest.ini id={manifest.get('id')!r} does not match")
    if manifest.get("version") != app["version"]:
        raise CatalogError(f"{app_id}: manifest.ini version={manifest.get('version')!r} "
                           f"but catalog says {app['version']!r}")

    out = {k: app[k] for k in ("id", "name", "author", "version", "icon", "description", "min_fw") if k in app}
    out.update({
        "size": elf_size,
        "sha256": sha256_file(path["elf"]),
        "manifest_size": man_size,
        "manifest_sha256": sha256_file(path["manifest"]),
        "files": rel,
    })
    return out


def render(catalog):
    return (json.dumps(catalog, indent=2, ensure_ascii=True) + "\n").encode()


def build(current, meowsign, seq):
    apps = current.get("apps", [])
    if len(apps) > MAX_APPS:
        raise CatalogError(f"{len(apps)} apps; the device lists at most {MAX_APPS}")
    ids = [a.get("id") for a in apps]
    if len(set(ids)) != len(ids):
        raise CatalogError("duplicate app id")
    catalog = {"schema": SCHEMA, "seq": seq, "apps": [build_entry(a, meowsign) for a in apps]}
    data = render(catalog)
    if len(data) > MAX_CATALOG_BYTES:
        raise CatalogError(f"catalog is {len(data)} bytes; the device accepts at most {MAX_CATALOG_BYTES}")
    return catalog, data


def cmd_sign(args):
    seed = os.path.realpath(os.path.expanduser(args.seed))
    if os.path.commonpath([seed, os.path.realpath(ROOT)]) == os.path.realpath(ROOT):
        raise CatalogError("refusing a signing seed inside the repository; keep it outside")
    with open(CATALOG, encoding="utf-8") as f:
        current = json.load(f)
    seq = int(current.get("seq", 0)) + 1
    _, data = build(current, args.meowsign, seq)

    with open(CATALOG, "wb") as f:
        f.write(data)
    r = subprocess.run([args.meowsign, "sign", seed, CATALOG, CATALOG_SIG], capture_output=True, text=True)
    if r.returncode != 0:
        raise CatalogError("meowsign sign failed: " + r.stderr.strip())
    if not meowsign_verify(args.meowsign, CATALOG, CATALOG_SIG):
        raise CatalogError("signature does not verify with the release key (wrong seed?)")
    print(f"catalog.json: seq {seq}, {len(data)} bytes, signed -> apps/catalog.json.sig")


def cmd_check(args):
    with open(CATALOG, "rb") as f:
        raw = f.read()
    current = json.loads(raw)
    if current.get("schema") != SCHEMA:
        raise CatalogError(f"schema is {current.get('schema')!r}, expected {SCHEMA}")
    if not isinstance(current.get("seq"), int) or current["seq"] < 1:
        raise CatalogError("seq must be a positive integer")
    _, data = build(current, args.meowsign, current["seq"])
    if args.feralcat:
        compare_with_feralcat(current["apps"], args.feralcat)
    if data != raw:
        if args.out:
            out = args.out
            with open(out, "wb") as f:
                f.write(data)
        else:
            with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as t:
                t.write(data)
            out = t.name
        raise CatalogError(f"catalog.json is stale (sizes/hashes/format); regenerated copy: {out} "
                           "(review it, then re-sign with `sign`)")
    if not os.path.isfile(CATALOG_SIG) or not meowsign_verify(args.meowsign, CATALOG, CATALOG_SIG):
        raise CatalogError("apps/catalog.json.sig missing or not valid for catalog.json")
    print(f"catalog.json OK: seq {current['seq']}, {len(current['apps'])} apps, {len(raw)} bytes, signature valid")


def compare_with_feralcat(apps, feralcat):
    """Warn (not fail) where an app differs from the FeralCat checkout: the
    catalog may lag on purpose, but drift should be a visible decision."""
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") else "warning: "
    for app in apps:
        src = os.path.join(feralcat, "sd files", "apps", app["id"])
        if not os.path.isdir(src):
            print(f"{prefix}{app['id']}: not in FeralCat 'sd files/apps'", file=sys.stderr)
            continue
        for name in ("app.elf", "app.elf.sig", "manifest.ini"):
            ours = os.path.join(ROOT, "apps", app["id"], name)
            theirs = os.path.join(src, name)
            if not os.path.isfile(theirs) or sha256_file(ours) != sha256_file(theirs):
                print(f"{prefix}{app['id']}/{name} differs from FeralCat; "
                      "update the app here and re-sign the catalog", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("sign", "check"):
        p = sub.add_parser(name)
        p.add_argument("--meowsign", default=os.environ.get("MEOWSIGN", "meowsign"),
                       help="path to the meowsign tool (FeralCat tools/app_signing)")
        if name == "check":
            p.add_argument("--out", help="where to write the regenerated catalog if stale")
            p.add_argument("--feralcat", help="FeralCat checkout to compare apps with (warnings only)")
        if name == "sign":
            p.add_argument("--seed", default=os.environ.get("FERALCAT_SIGNING_SEED"),
                           required="FERALCAT_SIGNING_SEED" not in os.environ,
                           help="release signing seed (32 bytes, kept outside the repo)")
    args = ap.parse_args()
    try:
        (cmd_sign if args.cmd == "sign" else cmd_check)(args)
    except (CatalogError, OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
