"""Write a native plugin's third-party notices into its payload, from its locked dependencies.

    python marketplace/notices.py plugins/<id>

Run it after every Cargo.lock change. `store.py build` stops when the file is out of date.
"""
import json
from pathlib import Path
import subprocess
import sys

NAME = "THIRD-PARTY.txt"
FILES = ("license", "licence", "notice", "copyright", "copying", "unlicense")


def package_dir(package):
    return Path(package["manifest_path"]).parent


def texts_of(package, standard):
    copies = ["\n".join(line.rstrip() for line in f.read_text(encoding="utf-8-sig").strip().splitlines())
              for f in sorted(package_dir(package).iterdir(), key=lambda f: f.name)
              if f.is_file() and f.name.lower().startswith(FILES)]
    if copies:
        return copies
    # Some crates omit the license file from their crates.io archive. Serde ships the
    # unmodified, generic Apache text.
    if "Apache-2.0" in (package["license"] or "").replace("/", " OR ").split(" OR "):
        return [standard]
    if (package["name"], package["version"]) == ("qrcodegen", "1.8.0"):
        # Its complete MIT notice is only in the Rust header.
        header, end, _ = (package_dir(package) / "src/lib.rs").read_text(encoding="utf8").partition("*/")
        if (header.startswith("/*") and end and "Copyright (c) Project Nayuki." in header
                and "Permission is hereby granted" in header and "without warranty" in header):
            return ["\n".join(line.removeprefix(" * ").rstrip() for line in header.splitlines()[1:]).strip()]
    raise ValueError(f"Check license manually: {package['id']}")


def render(folder, triple):
    metadata = json.loads(subprocess.check_output(
        ["cargo", "metadata", "--locked", "--format-version", "1", "--filter-platform", triple], cwd=folder))
    # Packages without a source are this repository's own code.
    packages = [p for p in metadata["packages"] if p["source"]]
    serde = next(p for p in packages if p["name"] == "serde")
    standard = (package_dir(serde) / "LICENSE-APACHE").read_text(encoding="utf8").strip()
    lines, texts = ["Third-party notices", "", "Rust dependencies, including build tools.", ""], {}
    for package in sorted(packages, key=lambda p: (p["name"], p["version"])):
        name, version = package["name"], package["version"]
        refs = [texts.setdefault(text, len(texts) + 1) for text in texts_of(package, standard)]
        lines += [f"{name} {version} - {package['license']} - " + ", ".join(f"[{r}]" for r in refs),
                  f"Source: https://crates.io/api/v1/crates/{name}/{version}/download", ""]
    for text, number in texts.items():
        lines += [f"===== [{number}] =====", text, ""]
    return "\n".join(lines)


if __name__ == "__main__":
    plugin = Path(sys.argv[1])
    text = render(plugin, sys.argv[2] if len(sys.argv) > 2 else "x86_64-pc-windows-msvc")
    (plugin / "payload").mkdir(exist_ok=True)
    (plugin / "payload" / NAME).write_bytes(text.encode("utf8"))
