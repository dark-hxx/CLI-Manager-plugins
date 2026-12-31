"""Build, sign and verify the store's packages and its two signed directories.

Building needs no key. In the signing job, read only reviewed sources and ZIP data.
"""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from validation import TARGETS, merge_locales, loads, require, validate_id, validate_manifest, version

MIB = 1024 * 1024
PACKAGE_BOUND = 32 * MIB
INDEX_BOUND = 4 * MIB
ENTRY_BOUND = 2048
SCHEMA = 3
# Each directory has its own key and its own fixed Release. Desktop builds
# before v3 keep reading plugin-store-v2, which this repository never writes.
CHANNELS = {"official": "plugin-store-v3", "community": "plugin-community-v3"}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def regular(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "expected regular unlinked file")
    return info.st_size


def revocations(items):
    require(isinstance(items, list) and len(items) <= 4096, "invalid revocation list")
    seen = set()
    for item in items:
        require(set(item) == {"id", "version"}, "invalid revocation record")
        validate_id(item["id"])
        version(item["version"])
        key = item["id"], item["version"]
        require("+" not in key[1] and key not in seen, "invalid or duplicate revoked version")
        seen.add(key)
    return seen


def catalog():
    entries = loads((ROOT / "marketplace" / "catalog.json").read_bytes())
    require(isinstance(entries, dict) and entries, "invalid or empty plugin catalog")
    return entries


def public_key(channel):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    require(channel in CHANNELS, "unknown channel")
    text = (ROOT / "marketplace" / f"{channel}.pub").read_text(encoding="ascii").strip()
    require(text, f"marketplace/{channel}.pub is empty: generate the signing key first")
    return Ed25519PublicKey.from_public_bytes(base64.b64decode(text, validate=True))


def source_folder(pid, entry):
    validate_id(pid)
    require(isinstance(entry, dict) and not entry, "plugin catalog entries must be empty objects")
    return ROOT / "plugins" / pid


def sources():
    banned = revocations(loads((ROOT / "marketplace" / "revoked.json").read_bytes()))
    expected = {}
    for declared, entry in sorted(catalog().items()):
        folder = source_folder(declared, entry)
        require(folder.is_dir() and not folder.is_symlink(), "invalid plugin folder")
        path = folder / "plugin.json"
        require(regular(path) <= 256 * 1024, "oversized manifest")
        template = loads(path.read_bytes())
        merge_locales(folder, template)
        pid, ver = template["id"], template["version"]
        validate_id(pid)
        version(ver)
        require(declared == pid and "+" not in ver, "wrong plugin id or build metadata")
        require((pid, ver) not in banned, "cannot publish revoked version")
        native = template["type"] == "native"
        require(not native, "this store publishes data-only universal plugins")
        require(not ({"files", "target"} & template.keys()) and not (native and "entry" in template),
                "generated fields must not be set in the template")
        allowed = TARGETS if native else ("universal",)
        targets = entry.get("targets", list(allowed))
        require(isinstance(targets, list) and targets and
                all(isinstance(t, str) and t in allowed for t in targets) and
                len(set(targets)) == len(targets), "invalid or duplicate targets")
        for target in targets:
            meta = dict(template, target=target)
            if native:
                meta["entry"] = "bin/plugin.exe" if target == "windows-x64" else "bin/plugin"
            name = f"{pid}-{ver}-{target}.fdplug"
            require(name not in expected, "asset name collision")
            expected[name] = meta
    require(len(expected) <= 256, "catalog too large")
    return expected


def build(target, output):
    require(target == "universal", "this store contains data-only universal plugins")
    output.mkdir(parents=True, exist_ok=False)
    for name, meta in sources().items():
        require(meta["target"] == target, "catalog target mismatch")
        folder = source_folder(meta["id"], catalog()[meta["id"]])
        payload = source_payload(folder)
        manifest = dict(meta, files={path: digest(data) for path, data in payload.items()})
        validate_manifest(manifest)
        raw = encode(manifest)
        require(len(raw) <= 256 * 1024 and len(payload[manifest["entry"]]) <= MIB,
                "manifest or entry too large")
        require(isinstance(loads(payload[manifest["entry"]]), dict), "expected JSON object entry")
        with zipfile.ZipFile(output / name, "x", allowZip64=False) as archive:
            for path, data in sorted({"manifest.json": raw, **payload}.items()):
                info = zipfile.ZipInfo(path)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
        inspect(output / name, meta)


def source_payload(folder):
    root = folder / "payload"
    require(not root.is_symlink() and root.is_dir(), "invalid payload directory")
    files = {}
    for path in root.rglob("*"):
        require(not path.is_symlink(), "linked payload")
        if path.is_dir():
            continue
        require(regular(path) <= 128 * MIB, "oversized payload")
        files[path.relative_to(root).as_posix()] = path.read_bytes()
    require(files, "empty plugin payload")
    return files


def static_files(pid):
    return {name: digest(data) for name, data in
            source_payload(source_folder(pid, catalog()[pid])).items()}


def check_program(raw, target):
    if target == "windows-x64":
        offset = int.from_bytes(raw[60:64], "little")
        header = raw[offset:offset + 26]
        require(raw[:2] == b"MZ" and offset >= 64 and header[:6] == b"PE\0\0\x64\x86"
                and int.from_bytes(header[22:24], "little") & 0x2002 == 2
                and header[24:26] == b"\x0b\x02", "invalid x64 executable")
    else:
        cpu = 0x0100000C if target == "darwin-arm64" else 0x01000007
        require(raw[:4] == b"\xcf\xfa\xed\xfe" and int.from_bytes(raw[4:8], "little") == cpu
                and raw[12:16] == b"\x02\0\0\0", "invalid Mach-O executable")


def read_package(data):
    """Read an untrusted, unsigned package in memory. Nothing is ever extracted."""
    require(len(data) <= PACKAGE_BOUND, "oversized package")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        require(2 <= len(infos) <= 511 and len(set(z.namelist())) == len(infos)
                and sum(i.file_size for i in infos) <= 128 * MIB - 4096, "invalid ZIP limits")
        for item in infos:
            mode = stat.S_IFMT(item.external_attr >> 16)
            require(mode in (0, stat.S_IFREG) and item.orig_filename == item.filename
                    and not item.flag_bits & 1 and not item.is_dir()
                    and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                    "unsafe ZIP entry")
        require("manifest.json" in z.namelist() and z.getinfo("manifest.json").file_size <= 256 * 1024,
                "missing or oversized manifest")
        raw = z.read("manifest.json")
        m = loads(raw)
        validate_manifest(m)
        hashes = m["files"]
        require(set(z.namelist()) == {"manifest.json", *hashes}, "unexpected archive content")
        payload = {name: z.read(name) for name in hashes}
    require({k: digest(v) for k, v in payload.items()} == hashes, "invalid payload checksum")
    entry = payload[m["entry"]]
    if m["type"] == "native":
        check_program(entry, m["target"])
    else:
        require(len(entry) <= MIB and isinstance(loads(entry), dict), "invalid data entry")
    return m, raw, payload


def inspect(path, template):
    """Treat build artifacts as untrusted. Sign only what the reviewed source declares."""
    require(regular(path) <= PACKAGE_BOUND, "oversized package")
    m, raw, payload = read_package(path.read_bytes())
    require(encode(m) == encode(dict(template, files=m["files"])), "unreviewed manifest")
    require(m["files"] == static_files(m["id"]), "payload differs from reviewed source")
    return m, raw, payload


def write_package(path, raw, payload, key):
    signature = encode({"signature": b64(key.sign(raw))})
    with zipfile.ZipFile(path, "x", allowZip64=False) as z:
        files = {"manifest.json": raw, "signature.json": signature, **payload}
        for name, content in sorted(files.items()):
            z.writestr(zipfile.ZipInfo(name), content, compress_type=zipfile.ZIP_DEFLATED)
    require(path.stat().st_size <= PACKAGE_BOUND, "signed archive too large")


def seal(channel, serial, entries, revoked, key):
    require(channel in CHANNELS and 0 < serial < 2**63, "invalid channel or serial")
    require(len(entries) <= ENTRY_BOUND, "too many entries")
    payload = encode({"schema": SCHEMA, "channel": channel, "serial": serial,
                      "entries": entries, "revoked": revoked})
    raw = encode({"payload": b64(payload), "signature": b64(key.sign(payload))})
    require(len(raw) <= INDEX_BOUND, "index too large")
    return raw


def verify_index(raw, public, channel):
    require(len(raw) <= INDEX_BOUND, "oversized index")
    envelope = loads(raw)
    require(set(envelope) == {"payload", "signature"}, "invalid index envelope")
    payload = base64.b64decode(envelope["payload"], validate=True)
    public.verify(base64.b64decode(envelope["signature"], validate=True), payload)
    doc = loads(payload)
    require(set(doc) == {"schema", "channel", "serial", "entries", "revoked"}
            and doc["schema"] == SCHEMA and doc["channel"] == channel
            and isinstance(doc["entries"], list) and len(doc["entries"]) <= ENTRY_BOUND
            and type(doc["serial"]) is int and 0 < doc["serial"] < 2**63,
            "unsupported directory")
    revocations(doc["revoked"])
    return doc


def pending(old):
    """What the reviewed sources add to the verified current directory: package names, and withdrawals."""
    published = {e["asset"]: e["manifest"] for e in old["entries"]} if old else {}
    fresh = []
    for name, template in sources().items():
        if name not in published:
            fresh.append(name)
            continue
        built = dict(template, files=static_files(template["id"]))
        require(encode(built) == encode(published[name]),
                f"{name}: published plugin changed without a version bump")
    banned = revocations(loads((ROOT / "marketplace" / "revoked.json").read_bytes()))
    known = revocations(old["revoked"]) if old else set()
    require(known <= banned, "current revocations must be retained")
    return fresh, banned != known


def sign(inputs, output, key, tag, old=None):
    """Sign only packages the current directory lacks; everything it lists stays as published."""
    expected = sources()
    require(set(p.name for p in inputs.iterdir()) == set(expected), "missing or extra build artifacts")
    fresh, _ = pending(old)
    output.mkdir(parents=True, exist_ok=False)
    revoked = loads((ROOT / "marketplace" / "revoked.json").read_bytes())
    banned = revocations(revoked)
    entries = []
    for name in fresh:
        m, raw, payload = inspect(inputs / name, expected[name])
        path = output / name
        write_package(path, raw, payload, key)
        entries.append({"manifest": m, "sha256": digest(path.read_bytes()), "size": path.stat().st_size,
                        "tag": tag, "asset": name})
    if old:
        entries += [e for e in old["entries"]
                    if (e["manifest"]["id"], e["manifest"]["version"]) not in banned]
    raw = seal("official", old["serial"] + 1 if old else 1, entries, revoked, key)
    (output / "index.json").write_bytes(raw)


def credentials(channel, demo=False):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if demo:
        require(not os.getenv("PLUGIN_STORE_PRIVATE_KEY"), "do not use --demo with signing credentials")
        return Ed25519PrivateKey.generate()
    seed = base64.b64decode(os.environ["PLUGIN_STORE_PRIVATE_KEY"].strip(), validate=True)
    key = Ed25519PrivateKey.from_private_bytes(seed)
    require(key.public_key().public_bytes_raw() == public_key(channel).public_bytes_raw(),
            f"the private key does not match marketplace/{channel}.pub")
    return key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="mode", required=True)
    compile_cmd = cmd.add_parser("build")
    compile_cmd.add_argument("--target", default="universal", choices=["universal"])
    compile_cmd.add_argument("--output", required=True, type=Path)
    signer = cmd.add_parser("sign")
    signer.add_argument("--input", type=Path, required=True)
    signer.add_argument("--output", type=Path, required=True)
    signer.add_argument("--run-id", type=int, required=True)
    signer.add_argument("--attempt", type=int, required=True)
    signer.add_argument("--previous-index", type=Path)
    signer.add_argument("--demo", action="store_true", help="throwaway key; ignores the live directory")
    planner = cmd.add_parser("plan", help="say whether the sources add anything to the live directory")
    planner.add_argument("--previous-index", type=Path, required=True, help="may be absent before the first release")
    args = parser.parse_args()
    if args.mode == "build":
        build(args.target, args.output)
        return
    if args.mode == "plan":
        path = args.previous_index
        old = verify_index(path.read_bytes(), public_key("official"), "official") if path.exists() else None
        fresh, withdrawn = pending(old)
        changed = str(bool(fresh or withdrawn)).lower()
        print(f"changed={changed}", *fresh)
        if os.getenv("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as stream:
                stream.write(f"changed={changed}\n")
        return
    require(args.run_id > 0 and 0 < args.attempt < 1000, "invalid workflow run")
    require(not (args.demo and args.previous_index), "a demo never extends the live directory")
    key = credentials("official", args.demo)
    old = None
    if args.previous_index:
        old = verify_index(args.previous_index.read_bytes(), public_key("official"), "official")
    sign(args.input, args.output, key, f"plugins-{args.run_id}-{args.attempt}", old)
    if args.demo:
        (args.output / "demo.pub").write_text(b64(key.public_key().public_bytes_raw()), encoding="ascii")


if __name__ == "__main__":
    main()
