"""Find third-party plugins and keep the community directory.

Authors keep their code and their packages. A public repository tagged with TOPIC is read here:
its newest .fdplug files are downloaded, checked and listed by address and SHA-256. Packages are
data only; nothing in them is executed or extracted.

A failed read never removes anything. A plugin leaves the directory only when GitHub says its
repository, its tag or its release is gone, or when community/blocked.json says so.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import github
from github import Missing, Unavailable
from store import (ENTRY_BOUND, PACKAGE_BOUND, ROOT, b64, catalog, credentials, digest, encode, loads,
                   public_key, read_package, require, revocations, seal, validate_id, verify_index, version)
from validation import TARGETS, precedence

TOPIC = "cli-manager-plugin"
SEARCH_CAP = 1000  # GitHub gives one search no more results than this, whatever it counts
RECENT = 100  # releases read from each repository; the most GitHub gives in one answer
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
ASSET = re.compile(rf"(?P<id>[a-z0-9._-]+?)-(?P<version>[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+?)?)"
                   rf"-(?P<target>universal|{'|'.join(TARGETS)})\.fdplug")


class Rejected(Exception):
    """This package can't be listed as it is. The author has to change something."""


def settings(root=None):
    folder = (root or ROOT) / "community"
    approved = loads((folder / "approved.json").read_bytes())
    for name, entry in approved.items():
        github.repository(name)
        require(set(entry) <= {"id", "native", "plugins"} and type(entry.get("id")) is int
                and isinstance(entry.get("native", False), bool), f"approved.json: {name}")
        for plugin in entry.get("plugins", []):
            validate_id(plugin)
    blocked = loads((folder / "blocked.json").read_bytes())
    require(set(blocked) == {"repositories", "revoked"}, "blocked.json: unexpected fields")
    for name in blocked["repositories"]:
        github.repository(name)
    revocations(blocked["revoked"])
    return ({k.lower(): v for k, v in approved.items()},
            {"repositories": {n.lower() for n in blocked["repositories"]}, "revoked": blocked["revoked"]})


def tagged(repo):
    return TOPIC in repo.get("topics", []) and not (repo.get("archived") or repo.get("fork")
                                                    or repo.get("private"))


def search(api):
    """Every tagged repository, and whether that is all of them. A failed first page raises."""
    query = urllib.parse.quote(f"topic:{TOPIC} archived:false fork:false")
    found, page = {}, 1
    while True:
        try:
            answer = api(f"search/repositories?q={query}&sort=stars&per_page=100&page={page}")
        except Unavailable:
            if page == 1:
                raise
            return found, False
        for repo in answer["items"]:
            found.setdefault(repo["full_name"].lower(), repo)
        if page * 100 >= min(answer["total_count"], SEARCH_CAP) or not answer["items"]:
            return found, answer["total_count"] <= SEARCH_CAP and not answer.get("incomplete_results")
        page += 1


def newest(releases):
    """The highest version of each plugin and target among the published releases' files."""
    best = {}
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        for asset in release["assets"]:
            match = ASSET.fullmatch(asset["name"])
            if not match or asset.get("state", "uploaded") != "uploaded":
                continue
            key = match["id"], match["target"]
            rank = precedence(match["version"])
            if key not in best or rank > best[key][0]:
                best[key] = rank, release["tag_name"], asset, match
    return [item[1:] for _, item in sorted(best.items())]


class Scan:
    def __init__(self, api, fetch, attest, previous, approved, blocked, official):
        self.api, self.fetch, self.attest = api, fetch, attest
        self.previous = previous
        self.approved, self.blocked, self.official = approved, blocked, official
        revoked = {(r["id"], r["version"]): r for r in [*previous["revoked"], *blocked["revoked"]]}
        self.revoked = [revoked[k] for k in sorted(revoked)]
        # An ID stays with the repository that was listed with it first.
        self.owners = {e["manifest"]["id"]: e["repository"].lower() for e in previous["entries"]}
        # And with the account behind it: a deleted account's name can be registered again.
        self.accounts = {e["repository"].lower(): e["owner"] for e in previous["entries"]}
        self.published = {e["asset"]: e for e in previous["entries"]}
        self.entries, self.problems, self.pending = [], {}, {}

    def note(self, repo, text):
        self.problems.setdefault(repo, []).append(text)

    def run(self):
        found, complete = search(self.api)
        if not complete:
            self.note("GitHub", f"搜索结果不完整或超过 {SEARCH_CAP} 个，未列出的仓库保留原有记录")
        before = {}
        for entry in self.previous["entries"]:
            before.setdefault(entry["repository"].lower(), []).append(entry)
        for name, entries in before.items():
            if name in found or name in self.blocked["repositories"]:
                continue
            # The search index lags and may leave a repository out. Ask about it directly.
            try:
                repo = self.api(f"repos/{entries[0]['repository']}")
            except Missing:
                self.note(name, "仓库已不存在，移出目录")
                continue
            except Unavailable as error:
                self.note(name, f"暂时读不到，保留原有记录：{error}")
                self.entries += self.allowed(entries)
                continue
            if repo["full_name"].lower() != name or not tagged(repo):
                self.note(name, "仓库已改名、归档或去掉标签，移出目录")
                continue
            found[name] = repo
        # Listed repositories first, so a newcomer never takes an ID in the same run.
        for name in sorted(found, key=lambda n: (n not in before, -found[n].get("stargazers_count", 0), n)):
            if name in self.blocked["repositories"] or not tagged(found[name]):
                continue
            try:
                self.entries += self.read(name, found[name])
            except Missing:
                self.note(name, "读不到发布页，移出目录")
            except (Unavailable, KeyError, TypeError) as error:
                self.note(name, f"暂时读不到，保留原有记录：{error}")
                self.entries += self.allowed(before.get(name, []))
        self.entries.sort(key=lambda e: e["asset"])
        require(len(self.entries) <= ENTRY_BOUND, "the community directory is full")
        return self

    def allowed(self, entries):
        banned = {(r["id"], r["version"]) for r in self.revoked}
        return [e for e in entries if (e["manifest"]["id"], e["manifest"]["version"]) not in banned
                and e["manifest"]["id"] not in self.official]

    def releases(self, name, repo):
        """The latest releases, and any older one that something listed still comes from.

        One repository may hold several plugins, or an app that is released far more often.
        A plugin that rests while they move on must not slide off the end of the page.
        """
        path = f"repos/{repo['full_name']}/releases"
        found = self.api(f"{path}?per_page={RECENT}")
        listed = {e["tag"] for e in self.previous["entries"] if e["repository"].lower() == name}
        for tag in sorted(listed - {r["tag_name"] for r in found}):
            try:
                found.append(self.api(f"{path}/tags/{tag}"))
            except Missing:
                pass
        return found

    def read(self, name, repo):
        kept = []
        for tag, asset, match in newest(self.releases(name, repo)):
            try:
                entry = self.examine(name, repo, tag, asset, match)
            except Rejected as error:
                self.note(name, f"{asset['name']}：{error}")
                continue
            if entry:
                kept.append(entry)
                self.owners.setdefault(entry["manifest"]["id"], name)
        return self.allowed(kept)

    def examine(self, name, repo, tag, asset, match):
        plugin, login = match["id"], repo["owner"]["login"].lower()
        if self.accounts.get(name, repo["owner"]["id"]) != repo["owner"]["id"]:
            raise Rejected("仓库换了账号，请维护者确认")
        approval = self.approved.get(name, {})
        # The numeric ID keeps an approval from passing to whoever registers a freed name.
        approval = approval if approval.get("id") == repo["id"] else {}
        if plugin in self.official or plugin.startswith("cli-manager."):
            raise Rejected("这个 ID 属于官方插件")
        if not (plugin.startswith(login + ".") or plugin in approval.get("plugins", [])):
            raise Rejected(f"插件 ID 必须以 {login}. 开头")
        if self.owners.get(plugin, name) != name:
            raise Rejected(f"这个 ID 已属于 {self.owners[plugin]}")
        if not TAG.fullmatch(tag):
            raise Rejected("Release 标签只能用字母、数字和 . _ -")
        native = match["target"] != "universal"
        if native and not approval.get("native"):
            self.pending[name] = repo["html_url"]
            raise Rejected("原生插件等待维护者批准")
        claimed = (asset.get("digest") or "").removeprefix("sha256:")
        old = self.published.get(asset["name"])
        if old and old["tag"] == tag and old["size"] == asset["size"] and claimed == old["sha256"]:
            return old
        if asset["size"] > PACKAGE_BOUND:
            raise Rejected("超过 32 MiB")
        url = f"https://github.com/{repo['full_name']}/releases/download/{tag}/{asset['name']}"
        data = self.fetch(url, asset["size"])
        if old and digest(data) != old["sha256"]:
            raise Rejected("已发布的版本内容变了，请升级版本号")
        if old and old["tag"] == tag:
            return old
        try:
            manifest, raw, _ = read_package(data)
            version(manifest["version"])
            require("+" not in manifest["version"], "版本号不能带 + 构建信息")
            require((manifest["id"], manifest["version"], manifest["target"])
                    == (plugin, match["version"], match["target"]), "文件名与清单不一致")
        except Exception as error:  # Any malformed file is the author's to fix, never a reason to stop.
            raise Rejected(f"插件包无效：{error}") from error
        if native and not self.attest(data, repo["full_name"]):
            raise Rejected("没有通过 GitHub 构建证明，请用模板里的工作流发布")
        return {"manifest": manifest, "raw": b64(raw), "repository": repo["full_name"],
                "owner": repo["owner"]["id"], "tag": tag,
                "asset": asset["name"], "sha256": digest(data), "size": len(data)}


def seal_directory(doc, old, key):
    """Sign what a scan found. An entry the live directory lacks must carry the manifest bytes to sign."""
    known = {e["asset"]: e for e in old["entries"]} if old else {}
    entries = []
    for entry in doc["entries"]:
        entry = dict(entry)
        raw = entry.pop("raw", None)
        if raw is None:
            require(entry == known.get(entry["asset"]), "a listed entry changed without being read again")
        else:
            raw = base64.b64decode(raw, validate=True)
            require(encode(loads(raw)) == encode(entry["manifest"]), "manifest differs from its own bytes")
            entry["signature"] = b64(key.sign(raw))
        entries.append(entry)
    return seal("community", old["serial"] + 1 if old else 1, entries, doc["revoked"], key)


def download(url, size):
    """Fetch a release file without a token. GitHub redirects it to its own asset host."""
    request = urllib.request.Request(url, headers={"User-Agent": "cli-manager-plugins"})
    try:
        with urllib.request.urlopen(request, timeout=60) as reply:
            host = urllib.parse.urlsplit(reply.url).hostname or ""
            require(reply.url.startswith("https://") and host.endswith((".githubusercontent.com", "github.com")),
                    "unexpected redirect")
            data = reply.read(size + 1)
    except urllib.error.HTTPError as error:
        raise Unavailable(f"HTTP {error.code}") from error
    except (OSError, ValueError) as error:
        raise Unavailable(str(error)) from error
    if len(data) != size:
        raise Unavailable("下载不完整")
    return data


def attested(data, repo):
    """Whether GitHub Actions in this very repository built these bytes."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "package.fdplug"
        path.write_bytes(data)
        done = subprocess.run(["gh", "attestation", "verify", str(path), "--repo", repo,
                               "--deny-self-hosted-runners"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    error = done.stderr.decode("utf8", "replace")
    if done.returncode and re.search(r"HTTP (?:403|429|5\d\d)|timeout|connection|dial tcp", error, re.I):
        raise Unavailable(error[-200:])
    return done.returncode == 0


def live(path):
    return verify_index(path.read_bytes(), public_key("community"), "community") if path.exists() else None


def scan(args):
    old = live(args.previous)
    approved, blocked = settings()
    result = Scan(github.api, download, attested, old or {"entries": [], "revoked": []},
                  approved, blocked, set(catalog())).run()
    doc = {"entries": result.entries, "revoked": result.revoked}
    changed = not old or doc != {k: old[k] for k in doc}
    args.output.write_bytes(encode(doc))
    args.report.write_bytes(encode({"problems": result.problems, "pending": result.pending}))
    lines = [f"收录 {len(result.entries)} 个插件包，目录{'有' if changed else '没有'}变化", ""]
    lines += [f"- `{repo}`：{text}" for repo, texts in sorted(result.problems.items()) for text in texts]
    print("\n".join(lines))
    for variable, text in (("GITHUB_STEP_SUMMARY", "\n".join(lines) + "\n"),
                           ("GITHUB_OUTPUT", f"changed={str(changed).lower()}\n")):
        if os.environ.get(variable):
            with open(os.environ[variable], "a", encoding="utf8") as stream:
                stream.write(text)


def sign(args):
    old = live(args.previous)
    key = credentials("community")
    args.output.mkdir()
    raw = seal_directory(loads(args.input.read_bytes()), old, key)
    (args.output / "index.json").write_bytes(raw)


LABEL = "community-approval"


def ask(args):
    """Open one issue for each repository whose native plugin waits for a maintainer."""
    repo = github.repository(os.environ["GITHUB_REPOSITORY"])
    waiting = loads(args.report.read_bytes())["pending"]
    if not waiting:
        return
    known = {i["title"] for i in github.api(f"repos/{repo}/issues?labels={LABEL}&state=all&per_page=100")}
    for name, url in sorted(waiting.items()):
        title = f"待批准的原生插件：{name}"
        if title in known:
            continue
        number = github.api(f"repos/{name}")["id"]
        entry = json.dumps({name: {"id": number, "native": True}}, ensure_ascii=False, indent=2)
        github.api(f"repos/{repo}/issues", body={"title": title, "labels": [LABEL], "body": (
            f"{url} 发布了原生插件。它会以用户的权限运行，收录前请看一遍源码和发布工作流。\n\n"
            f"同意就把下面的内容加进 `community/approved.json`，之后的更新会自动收录：\n\n```json\n{entry}\n```\n\n"
            "不同意就关闭这个 Issue，不会再次提醒。")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="mode", required=True)
    one = cmd.add_parser("scan")
    one.add_argument("--previous", type=Path, required=True, help="the live directory; may be absent")
    one.add_argument("--output", type=Path, required=True)
    one.add_argument("--report", type=Path, required=True)
    two = cmd.add_parser("sign")
    two.add_argument("--previous", type=Path, required=True)
    two.add_argument("--input", type=Path, required=True)
    two.add_argument("--output", type=Path, required=True)
    three = cmd.add_parser("ask")
    three.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    {"scan": scan, "sign": sign, "ask": ask}[args.mode](args)


if __name__ == "__main__":
    main()
