"""Publish a signed directory, and the official packages it adds, to this repository's Releases.

Each directory is kept twice: on its fixed Release, which the desktop asks first, and on the
`dist` branch, which raw.githubusercontent.com and jsDelivr serve when the Release can't be reached.
"""
import argparse
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import github
from store import CHANNELS, PACKAGE_BOUND, digest, public_key, regular, require, revocations, verify_index

MIRROR = "dist"


def compare(old, new):
    require(new["serial"] > old["serial"], "refusing directory rollback or replay")
    require(revocations(old["revoked"]) <= revocations(new["revoked"]), "lost revocation")
    published = {e["asset"]: e for e in old["entries"]}
    for entry in new["entries"]:
        before = published.get(entry["asset"])
        require(before is None or before["sha256"] == entry["sha256"],
                f"{entry['asset']}: release contents changed; bump the plugin version")


def current(repo, channel, public):
    """The live directory as verified bytes, or None only when this channel was never published.

    A replacement cut off half way leaves the Release without its file. The branch copy
    then stands in, so the serial never starts over.
    """
    tag = CHANNELS[channel]
    assets = github.release_assets(repo, tag)
    if assets and "index.json" in assets:
        raw = github.asset(repo, tag, "index.json")
    else:
        raw = github.branch_file(repo, MIRROR, f"{channel}/index.json")
        require(raw is not None or assets is None,
                f"{tag} has no index.json and {MIRROR} has no copy: restore one by hand")
    if raw is not None:
        verify_index(raw, public, channel)
    return raw


def advance(repo, channel, path, public, target):
    """Point the fixed Release, then the branch, at a newer directory. Returns nothing on success."""
    tag = CHANNELS[channel]
    raw = path.read_bytes()
    new = verify_index(raw, public, channel)
    previous = current(repo, channel, public)
    if previous is not None:
        compare(verify_index(previous, public, channel), new)
    if github.release_assets(repo, tag) is None:
        github.run("release", "create", tag, "--repo", repo, "--target", target, "--prerelease",
                   "--latest=false", "--title", tag, "--notes",
                   f"The signed {channel} plugin directory. Desktop builds read this file; do not edit it.",
                   str(path))
    else:
        # --clobber deletes before it uploads. The branch still holds the previous copy meanwhile.
        github.run("release", "upload", tag, "--repo", repo, str(path), "--clobber")
    require(github.asset(repo, tag, "index.json") == raw, "index readback failed: inspect the Release")
    mirror(repo, channel, raw, new["serial"])


def mirror(repo, channel, raw, serial):
    path = f"{channel}/index.json"
    if github.branch_file(repo, MIRROR, path) == raw:
        return
    github.commit_files(repo, MIRROR, {path: raw}, f"{channel}: #{serial}")
    require(github.branch_file(repo, MIRROR, path) == raw, "branch readback failed")


def official(repo, directory, tag, sha, public):
    index = directory / "index.json"
    doc = verify_index(index.read_bytes(), public, "official")
    require(re.fullmatch(r"plugins-[0-9]{1,20}-[0-9]{1,3}", tag), "invalid snapshot tag")
    files = []
    for entry in doc["entries"]:
        if entry["tag"] != tag:
            continue
        path = directory / entry["asset"]
        require(regular(path) == entry["size"] <= PACKAGE_BOUND
                and digest(path.read_bytes()) == entry["sha256"], "snapshot mismatch")
        files.append(path)
    require({p.name for p in directory.iterdir()} == {"index.json", *(p.name for p in files)},
            "unexpected file in the signed output")
    if files:
        github.run("release", "create", tag, "--repo", repo, "--target", sha, "--prerelease", "--latest=false",
                   "--title", tag, "--notes", f"Plugin packages built from {repo}@{sha}", *map(str, files))
        for path in files:
            require(github.asset(repo, tag, path.name) == path.read_bytes(), "published bytes differ")
    advance(repo, "official", index, public, sha)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["fetch", "official", "community"])
    parser.add_argument("--channel", choices=list(CHANNELS), help="for fetch")
    parser.add_argument("--directory", type=Path, default=Path("signed"))
    parser.add_argument("--output", type=Path, help="for fetch: where to put the live directory, if there is one")
    parser.add_argument("--tag")
    args = parser.parse_args()
    repo = github.repository(os.environ["GITHUB_REPOSITORY"])
    if args.action == "fetch":
        raw = current(repo, args.channel, public_key(args.channel))
        stale = raw is not None and github.branch_file(repo, MIRROR, f"{args.channel}/index.json") != raw
        if raw is not None:
            args.output.write_bytes(raw)
        print(f"{args.channel}: {'none yet' if raw is None else 'verified'}{', branch copy behind' if stale else ''}")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as stream:
                stream.write(f"stale={str(stale).lower()}\n")
        return
    require(os.environ.get("GITHUB_REF") == "refs/heads/main", "publish from main only")
    sha = os.environ["GITHUB_SHA"]
    public = public_key(args.action)
    if args.action == "official":
        official(repo, args.directory, args.tag, sha, public)
    else:
        advance(repo, "community", args.directory / "index.json", public, sha)


if __name__ == "__main__":
    main()
