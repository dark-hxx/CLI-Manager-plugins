"""Offline scanner tests against an in-memory GitHub."""
import base64
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import zipfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent))
import github
from github import Missing, Unavailable
import scan
import store

EXE = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86" + bytes(16) + b"\x02\x00" + b"\x0b\x02"


def package(plugin, version="1.0.0", target="universal", data=b"{}", **changes):
    native = target != "universal"
    entry = "bin/plugin.exe" if native else "main.json"
    data = EXE + data if native else data
    m = {"id": plugin, "name": "Plugin", "version": version, "type": "native" if native else "resource",
         "apiVersion": 1, "target": target, "entry": entry, "files": {entry: store.digest(data)}, **changes}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr("manifest.json", store.encode(m))
        z.writestr(entry, data)
    return f"{plugin}-{version}-{target}.fdplug", stream.getvalue()


class Hub:
    def __init__(self):
        self.repos, self.releases, self.files = {}, {}, {}
        self.hidden, self.down, self.fetched, self.total = set(), set(), [], None
        self.proven = set()

    def add(self, name, *packages, tag="v1.0.0", number=None, **changes):
        owner = name.split("/")[0]
        self.repos[name] = {"full_name": name, "id": number or len(self.repos) + 1,
                            "owner": {"login": owner, "id": sum(owner.encode())}, "topics": [scan.TOPIC],
                            "html_url": f"https://github.com/{name}", "stargazers_count": 0, **changes}
        self.releases[name] = []
        self.release(name, tag, *packages)

    def release(self, name, tag, *packages, digests=True, **changes):
        assets = []
        for file, data in packages:
            self.files[f"https://github.com/{name}/releases/download/{tag}/{file}"] = data
            assets.append({"name": file, "size": len(data), "state": "uploaded",
                           "digest": "sha256:" + store.digest(data) if digests else None})
        self.releases[name].insert(0, {"tag_name": tag, "draft": False, "prerelease": False,
                                       "assets": assets, **changes})

    def api(self, path):
        url = urlsplit(path)
        if url.path == "search/repositories":
            if "search" in self.down:
                raise Unavailable("rate limited")
            page = int(parse_qs(url.query)["page"][0])
            shown = [r for n, r in self.repos.items() if n not in self.hidden and scan.TOPIC in r["topics"]]
            return {"total_count": self.total or len(shown), "items": shown[(page - 1) * 100:page * 100]}
        name = "/".join(url.path.split("/")[1:3])
        if name in self.down:
            raise Unavailable("HTTP 502")
        if name not in self.repos:
            raise Missing("HTTP 404")
        return self.releases[name] if url.path.endswith("/releases") else self.repos[name]

    def fetch(self, url, size):
        self.fetched.append(url)
        if url not in self.files:
            raise Unavailable("HTTP 404")
        return self.files[url]

    def attest(self, data, repo):
        return repo in self.proven


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.hub, self.key = Hub(), Ed25519PrivateKey.generate()
        self.approved, self.blocked = {}, {"repositories": set(), "revoked": []}
        self.live = None

    def scan(self):
        """One scheduled run: scan, sign, and make the result the live directory."""
        self.hub.fetched.clear()
        result = scan.Scan(self.hub.api, self.hub.fetch, self.hub.attest,
                           self.live or {"entries": [], "revoked": []}, self.approved, self.blocked,
                           {"cli-manager.themes"}).run()
        doc = {"entries": result.entries, "revoked": result.revoked}
        raw = scan.seal_directory(doc, self.live, self.key)
        self.live = store.verify_index(raw, self.key.public_key(), "community")
        return result

    def listed(self):
        return {(e["manifest"]["id"], e["manifest"]["version"]): e for e in self.live["entries"]}

    def test_a_tagged_repository_is_listed_and_its_manifest_signed(self):
        file, data = package("alice.nord")
        self.hub.add("Alice/nord", (file, data))
        self.hub.add("bob/untagged", package("bob.x"), topics=[])
        result = self.scan()
        self.assertEqual(result.problems, {})
        entry = self.listed()["alice.nord", "1.0.0"]
        self.assertEqual((entry["repository"], entry["tag"], entry["asset"]), ("Alice/nord", "v1.0.0", file))
        self.assertEqual((entry["sha256"], entry["size"]), (store.digest(data), len(data)))
        self.assertNotIn("raw", entry)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.key.public_key().verify(base64.b64decode(entry["signature"]), z.read("manifest.json"))
        self.assertEqual(len(self.live["entries"]), 1)

    def test_an_unchanged_repository_is_not_downloaded_again(self):
        self.hub.add("alice/nord", package("alice.nord"))
        self.scan()
        before = self.live["entries"]
        self.scan()
        self.assertEqual((self.hub.fetched, self.live["entries"]), ([], before))

    def test_a_new_release_replaces_the_old_and_drafts_are_ignored(self):
        self.hub.add("alice/nord", package("alice.nord"))
        self.scan()
        self.hub.release("alice/nord", "v2.0.0", package("alice.nord", "2.0.0"), prerelease=True)
        self.hub.release("alice/nord", "v3.0.0", package("alice.nord", "3.0.0"), draft=True)
        self.scan()
        self.assertEqual(set(self.listed()), {("alice.nord", "1.0.0")})
        self.hub.release("alice/nord", "v1.10.0", package("alice.nord", "1.10.0"))
        self.hub.release("alice/nord", "v1.9.0", package("alice.nord", "1.9.0"))
        self.scan()
        self.assertEqual(set(self.listed()), {("alice.nord", "1.10.0")})

    def test_a_failed_read_keeps_what_is_listed(self):
        self.hub.add("alice/nord", package("alice.nord"))
        self.hub.add("bob/dusk", package("bob.dusk"))
        self.scan()
        self.hub.down = {"alice/nord"}
        self.hub.hidden = {"bob/dusk"}  # the search index lost it; the repository is still there
        self.scan()
        self.assertEqual(len(self.listed()), 2)
        # A new release whose download breaks keeps the previous one.
        self.hub.down.clear()
        file, data = package("alice.nord", "2.0.0")
        self.hub.release("alice/nord", "v2.0.0", (file, data))
        del self.hub.files[f"https://github.com/alice/nord/releases/download/v2.0.0/{file}"]
        self.scan()
        self.assertIn(("alice.nord", "1.0.0"), self.listed())
        self.hub.down = {"search"}
        with self.assertRaises(Unavailable):
            self.scan()
        self.assertEqual(len(self.listed()), 2)

    def test_authors_and_maintainers_can_remove_a_plugin(self):
        for name in ("alice/a", "bob/b", "carol/c", "dave/d", "erin/e"):
            self.hub.add(name, package(name.replace("/", ".")))
        self.scan()
        self.hub.repos["alice/a"]["topics"] = []
        del self.hub.repos["bob/b"]
        self.hub.releases["carol/c"] = []
        self.blocked["repositories"] = {"dave/d"}
        self.scan()
        self.assertEqual({k[0] for k in self.listed()}, {"erin.e"})
        self.blocked["revoked"] = [{"id": "erin.e", "version": "1.0.0"}]
        self.scan()
        self.assertEqual(self.listed(), {})
        self.blocked["revoked"] = []
        self.scan()  # a withdrawal stays even if someone deletes the line
        self.assertEqual(self.live["revoked"], [{"id": "erin.e", "version": "1.0.0"}])

    def test_ids_belong_to_their_account(self):
        self.hub.add("mallory/x", package("cli-manager.themes"), package("cli-manager.extra"),
                     package("alice.nord"), package("mallory.ok"))
        result = self.scan()
        self.assertEqual({k[0] for k in self.listed()}, {"mallory.ok"})
        self.assertEqual(len(result.problems["mallory/x"]), 3)
        # A second repository of the same account can't take the ID over.
        self.hub.add("mallory/y", package("mallory.ok", "9.0.0"), stargazers_count=99)
        self.scan()
        self.assertEqual(set(self.listed()), {("mallory.ok", "1.0.0")})
        # Nor can a new account that registered the freed name.
        self.hub.repos["mallory/x"]["owner"]["id"] = 7
        self.hub.release("mallory/x", "v2", package("mallory.ok", "2.0.0"))
        result = self.scan()
        self.assertEqual(self.listed(), {})
        self.assertIn("换了账号", result.problems["mallory/x"][0])

    def test_native_plugins_need_approval_and_provenance(self):
        native = package("fardock.tap", target="windows-x64")
        self.hub.add("GAMPA/FarDock", native, package("gampa.theme"), number=42)
        result = self.scan()
        self.assertEqual({k[0] for k in self.listed()}, {"gampa.theme"})
        self.assertEqual(result.pending, {})  # its ID is not theirs to use yet
        self.approved["gampa/fardock"] = {"id": 41, "native": True, "plugins": ["fardock.tap"]}
        self.assertNotIn(("fardock.tap", "1.0.0"), (self.scan(), self.listed())[1])
        self.approved["gampa/fardock"]["id"] = 42
        self.assertIn("构建证明", self.scan().problems["gampa/fardock"][0])
        self.hub.proven.add("GAMPA/FarDock")
        self.assertEqual(self.scan().problems, {})
        self.assertIn(("fardock.tap", "1.0.0"), self.listed())
        self.hub.add("alice/tool", package("alice.tool", target="windows-x64"))
        self.assertEqual(self.scan().pending, {"alice/tool": "https://github.com/alice/tool"})

    def test_a_published_version_can_not_change(self):
        for digests in (True, False):
            with self.subTest(digests=digests):
                self.live, self.hub = None, Hub()
                self.hub.add("alice/nord", package("alice.nord"))
                self.scan()
                self.hub.releases["alice/nord"].clear()
                self.hub.release("alice/nord", "v1.0.0", package("alice.nord", data=b'{"a":1}'), digests=digests)
                self.assertIn("升级版本号", self.scan().problems["alice/nord"][0])
                self.assertEqual(self.listed(), {})

    def test_broken_packages_are_reported_not_fatal(self):
        good = package("alice.good")
        renamed = ("alice.other-1.0.0-universal.fdplug", package("alice.nord")[1])
        huge = ("alice.huge-1.0.0-universal.fdplug", b"")
        self.hub.add("alice/nord", good, renamed, huge, ("alice.junk-1.0.0-universal.fdplug", b"not a zip"),
                     ("notes.txt", b"hi"), ("alice.signed-1.0.0-universal.fdplug", self.signed("alice.signed")))
        self.hub.releases["alice/nord"][0]["assets"][2]["size"] = store.PACKAGE_BOUND + 1
        self.hub.add("bob/tag", package("bob.x"), tag="release/1")
        result = self.scan()
        self.assertEqual({k[0] for k in self.listed()}, {"alice.good"})
        self.assertEqual(len(result.problems["alice/nord"]), 4)
        self.assertIn("标签", result.problems["bob/tag"][0])

    def signed(self, plugin):
        stream = io.BytesIO(package(plugin)[1])
        with zipfile.ZipFile(stream, "a") as z:
            z.writestr("signature.json", b"{}")
        return stream.getvalue()

    def test_an_overfull_search_never_drops_anyone(self):
        self.hub.add("alice/nord", package("alice.nord"))
        self.scan()
        self.hub.total, self.hub.hidden = 1409, {"alice/nord"}
        result = self.scan()
        self.assertIn("alice.nord", {k[0] for k in self.listed()})
        self.assertIn("GitHub", result.problems)

    def test_the_signer_only_accepts_what_the_live_directory_already_had(self):
        self.hub.add("alice/nord", package("alice.nord"))
        self.scan()
        entry = dict(self.live["entries"][0], sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "without being read"):
            scan.seal_directory({"entries": [entry], "revoked": []}, self.live, self.key)
        forged = dict(self.live["entries"][0], raw=store.b64(b'{"id":"other"}'))
        with self.assertRaisesRegex(ValueError, "own bytes"):
            scan.seal_directory({"entries": [forged], "revoked": []}, self.live, self.key)

    def test_the_lists_in_this_repository_are_valid(self):
        approved, blocked = scan.settings()
        self.assertTrue(all(name == name.lower() for name in approved))
        self.assertIsInstance(blocked["revoked"], list)

    def test_each_waiting_repository_is_asked_about_once(self):
        sent = []

        def api(path, *_, body=None):
            if body:
                sent.append(body)
                return {}
            if path.startswith("repos/demo/store/issues"):
                return [{"title": "待批准的原生插件：bob/old"}]
            return {"id": 77}

        with tempfile.TemporaryDirectory() as tmp, patch.object(github, "api", api), \
                patch.dict("os.environ", GITHUB_REPOSITORY="demo/store"):
            report = Path(tmp) / "report.json"
            report.write_bytes(store.encode({"problems": {}, "pending": {
                "bob/old": "https://github.com/bob/old", "alice/tool": "https://github.com/alice/tool"}}))
            scan.ask(type("Args", (), {"report": report}))
        self.assertEqual([b["title"] for b in sent], ["待批准的原生插件：alice/tool"])
        self.assertIn('"id": 77', sent[0]["body"])


if __name__ == "__main__":
    unittest.main()
