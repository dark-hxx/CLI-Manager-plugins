"""Build outside the signing job. In the signing job read only reviewed sources and ZIP data."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from validation import TARGETS, merge_locales, loads, require, validate_id, validate_manifest, version

MIB = 1024 * 1024
PACKAGE_BOUND = 32 * MIB
INDEX_BOUND = 4 * MIB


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


def inspect(path, template):
    """Treat build artifacts as untrusted. Do not extract; sign only reconstructed archives."""
    require(regular(path) <= PACKAGE_BOUND, "oversized package")
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        require(2 <= len(infos) <= 511 and len(set(z.namelist())) == len(infos)
                and sum(i.file_size for i in infos) <= 128 * MIB - 4096, "invalid ZIP limits")
        for item in infos:
            mode = stat.S_IFMT(item.external_attr >> 16)
            require(mode in (0, stat.S_IFREG) and item.orig_filename == item.filename
                    and not item.flag_bits & 1 and not item.is_dir()
                    and item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                    "unsafe ZIP entry")
        require(z.getinfo("manifest.json").file_size <= 256 * 1024, "oversized manifest")
        raw = z.read("manifest.json")
        m = loads(raw)
        validate_manifest(m)
        hashes = m["files"]
        require(encode(m) == encode(dict(template, files=hashes)), "unreviewed manifest")
        require(set(z.namelist()) == {"manifest.json", *hashes}, "unexpected archive content")
        payload = {name: z.read(name) for name in hashes}
    require({k: digest(v) for k, v in payload.items()} == hashes, "invalid payload checksum")
    entry = m["entry"]
    expected = static_files(m["id"])
    if m["type"] == "native":
        require(entry not in expected, "entry collides with payload")
        check_program(payload[entry], m["target"])
        expected[entry] = hashes[entry]
    else:
        require(len(payload[entry]) <= MIB and isinstance(loads(payload[entry]), dict),
                "invalid data entry")
    require(hashes == expected, "payload differs from reviewed source")
    return m, raw, payload


def write_package(path, raw, payload, key):
    signature = encode({"signature": b64(key.sign(raw))})
    with zipfile.ZipFile(path, "x", allowZip64=False) as z:
        files = {"manifest.json": raw, "signature.json": signature, **payload}
        for name, content in sorted(files.items()):
            z.writestr(zipfile.ZipInfo(name), content, compress_type=zipfile.ZIP_DEFLATED)
    require(path.stat().st_size <= PACKAGE_BOUND, "signed archive too large")


def sign(inputs, output, key, tag, serial, previous=None, previous_public=None):
    require(0 < serial < 2**63, "invalid serial")
    expected = sources()
    require(set(p.name for p in inputs.iterdir()) == set(expected), "missing or extra build artifacts")
    output.mkdir(parents=True, exist_ok=False)
    entries = []
    for name, template in expected.items():
        m, raw, payload = inspect(inputs / name, template)
        path = output / name
        write_package(path, raw, payload, key)
        entries.append({"manifest": m, "sha256": digest(path.read_bytes()), "size": path.stat().st_size,
                        "tag": tag, "asset": name})
    revoked = loads((ROOT / "marketplace" / "revoked.json").read_bytes())
    if previous is not None:
        require(previous_public is not None, "previous index public key is required")
        old = verify_index(previous, previous_public)
        require(serial > old["serial"], "serial must increase beyond the current index")
        require(revocations(old["revoked"]) <= revocations(revoked), "current revocations must be retained")
        current_assets = {item["asset"] for item in entries}
        preserved = []
        for entry in old["entries"]:
            if entry["asset"] in current_assets:
                require(any(new["asset"] == entry["asset"] and new["manifest"] == entry["manifest"]
                            for new in entries), "published plugin changed without a version bump")
                continue
            preserved.append(entry)
        entries.extend(preserved)
    catalog = encode({"schema": 1, "serial": serial, "entries": entries, "revoked": revoked})
    index = encode({"payload": b64(catalog), "signature": b64(key.sign(catalog))})
    require(len(index) <= INDEX_BOUND, "index too large")
    (output / "index.json").write_bytes(index)


def verify_index(raw, public):
    require(len(raw) <= INDEX_BOUND, "oversized index")
    envelope = loads(raw)
    require(set(envelope) == {"payload", "signature"}, "invalid index envelope")
    payload = base64.b64decode(envelope["payload"], validate=True)
    public.verify(base64.b64decode(envelope["signature"], validate=True), payload)
    doc = loads(payload)
    require(set(doc) == {"schema", "serial", "entries", "revoked"} and doc["schema"] == 1
            and isinstance(doc["entries"], list) and len(doc["entries"]) <= 256
            and type(doc["serial"]) is int and 0 < doc["serial"] < 2**63,
            "unsupported catalog")
    revocations(doc["revoked"])
    return doc


def credentials(demo):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if demo:
        require(not os.getenv("PLUGIN_STORE_PRIVATE_KEY"), "do not use --demo with signing credentials")
        return Ed25519PrivateKey.generate()
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(os.environ["PLUGIN_STORE_PRIVATE_KEY"], validate=True))
    require(b64(key.public_key().public_bytes_raw()) == os.environ["CLI_MANAGER_PLUGIN_PUBLIC_KEY"],
            "host and signer keys do not match")
    return key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="mode", required=True)
    compile_cmd = cmd.add_parser("build")
    compile_cmd.add_argument("--target", required=True, choices=["universal", *TARGETS])
    compile_cmd.add_argument("--output", required=True, type=Path)
    signer = cmd.add_parser("sign")
    signer.add_argument("--input", type=Path, required=True)
    signer.add_argument("--output", type=Path, required=True)
    signer.add_argument("--run-id", type=int, required=True)
    signer.add_argument("--attempt", type=int, required=True)
    signer.add_argument("--serial", type=int, required=True)
    signer.add_argument("--previous-index", type=Path)
    signer.add_argument("--previous-public-key", type=Path)
    signer.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    if args.mode == "build":
        build(args.target, args.output)
        return
    require(args.run_id > 0 and 0 < args.attempt < 1000, "invalid workflow run")
    require((args.previous_index is None) == (args.previous_public_key is None),
            "previous index and public key must be supplied together")
    key = credentials(args.demo)
    previous_public = None
    if args.previous_public_key:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        previous_public = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(args.previous_public_key.read_text(encoding="ascii").strip(), validate=True))
    sign(args.input, args.output, key, f"plugins-{args.run_id}-{args.attempt}", args.serial,
         args.previous_index.read_bytes() if args.previous_index else None, previous_public)
    if args.demo:
        (args.output / "demo.pub").write_text(b64(key.public_key().public_bytes_raw()), encoding="ascii")


if __name__ == "__main__":
    main()
