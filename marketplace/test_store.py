"""Offline release tests; no GitHub credentials or API calls."""
import base64
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent))
import github
import page
import publish
import store

REPO = "demo/store"


class FakeGitHub:
    """Releases and one branch in memory, behind the same calls publish.py makes."""

    def __init__(self):
        self.releases, self.branch, self.log = {}, {}, []
        self.break_upload = self.break_branch = False

    def run(self, *args, stdin=None):
        assert args[args.index("--repo") + 1] == REPO
        verb, tag = args[1], args[2]
        files = {Path(a).name: Path(a).read_bytes() for a in args[3:] if Path(a).is_file()}
        self.log.append((verb, tag, sorted(files)))
        if verb == "create":
            assert tag not in self.releases and "--prerelease" in args and "--latest=false" in args
            self.releases[tag] = files
        elif verb == "upload":
            assert "--clobber" in args
            self.releases[tag].pop("index.json", None)
            if self.break_upload:
                raise github.Unavailable("cut off")
            self.releases[tag].update(files)
        else:
            raise AssertionError(args)

    def release_assets(self, repo, tag):
        return set(self.releases[tag]) if tag in self.releases else None

    def asset(self, repo, tag, name):
        return self.releases[tag][name]

    def branch_file(self, repo, branch, path):
        assert branch == "dist"
        return self.branch.get(path)

    def commit_files(self, repo, branch, files, message):
        if self.break_branch:
            raise github.Unavailable("cut off")
        self.branch.update(files)

    def patch(self, case):
        for name in ("run", "release_assets", "asset", "branch_file", "commit_files"):
            override = patch.object(github, name, getattr(self, name))
            override.start()
            case.addCleanup(override.stop)
        return self


def program(tail):
    """The smallest header that passes for a Windows x64 program."""
    raw = bytearray(128)
    raw[:2], raw[60], raw[64:70] = b"MZ", 64, b"PE\0\0\x64\x86"
    raw[86], raw[88:90] = 2, b"\x0b\x02"
    return bytes(raw) + tail


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        (root / "marketplace").mkdir()
        override = patch.object(store, "ROOT", root)
        override.start()
        self.addCleanup(override.stop)
        self.template = {"id": "demo.cards", "version": "1.0.0", "type": "declarative", "name": "Cards",
                         "apiVersion": 1, "entry": "cards.json"}
        self.write(self.template)
        (root / "marketplace/revoked.json").write_bytes(b"[]")
        (root / "marketplace/catalog.json").write_bytes(store.encode({"demo.cards": {}}))
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key()
        self.runs = 0

    def write(self, template, data=b"{}"):
        plugin = self.root / "plugins" / template["id"]
        (plugin / "payload").mkdir(parents=True, exist_ok=True)
        (plugin / "payload/cards.json").write_bytes(data)
        (plugin / "plugin.json").write_bytes(store.encode(template))

    def revoke(self, *versions):
        (self.root / "marketplace/revoked.json").write_bytes(
            store.encode([{"id": "demo.cards", "version": v} for v in versions]))

    def release(self, old=None):
        """Build and sign what the sources hold now. Returns the output folder, its tag and directory."""
        self.runs += 1
        inputs, outputs = self.root / f"in{self.runs}", self.root / f"out{self.runs}"
        store.build("universal", inputs)
        tag = f"plugins-{self.runs}-1"
        store.sign(inputs, outputs, self.key, tag, old)
        return outputs, tag, store.verify_index((outputs / "index.json").read_bytes(), self.public, "official")

    def test_first_directory_and_package_are_signed(self):
        outputs, tag, doc = self.release()
        self.assertEqual((doc["schema"], doc["channel"], doc["serial"]), (3, "official", 1))
        item, = doc["entries"]
        path = outputs / item["asset"]
        self.assertEqual((item["tag"], item["sha256"]), (tag, store.digest(path.read_bytes())))
        with zipfile.ZipFile(path) as z:
            proof = store.loads(z.read("signature.json"))
            self.public.verify(base64.b64decode(proof["signature"]), z.read("manifest.json"))
        raw = (outputs / "index.json").read_bytes()
        with self.assertRaises(InvalidSignature):
            store.verify_index(raw, Ed25519PrivateKey.generate().public_key(), "official")
        with self.assertRaisesRegex(ValueError, "unsupported directory"):
            store.verify_index(raw, self.public, "community")

    def test_only_new_versions_are_released_and_old_ones_stay_as_published(self):
        _, _, first = self.release()
        self.assertEqual(store.pending(first), ([], False))
        outputs, _, same = self.release(first)
        self.assertEqual([p.name for p in outputs.iterdir()], ["index.json"])
        self.assertEqual(same["entries"], first["entries"])
        self.write(dict(self.template, version="1.1.0"), b'{"new":true}')
        self.assertEqual(store.pending(first), (["demo.cards-1.1.0-universal.fdplug"], False))
        outputs, _, second = self.release(first)
        self.assertEqual(second["serial"], 2)
        self.assertEqual([e["manifest"]["version"] for e in second["entries"]], ["1.1.0", "1.0.0"])
        self.assertEqual(second["entries"][1], first["entries"][0])

    def test_changed_plugin_needs_a_new_version(self):
        _, _, first = self.release()
        self.write(self.template, b'{"edited":true}')
        with self.assertRaisesRegex(ValueError, "without a version bump"):
            store.pending(first)
        self.write(dict(self.template, name="Renamed"))
        with self.assertRaisesRegex(ValueError, "without a version bump"):
            self.release(first)

    def test_revoked_versions_leave_and_are_never_forgotten(self):
        _, _, first = self.release()
        self.revoke("1.0.0")
        with self.assertRaisesRegex(ValueError, "revoked"):
            store.sources()
        self.write(dict(self.template, version="1.0.1"))
        self.assertTrue(store.pending(first)[1])
        _, _, second = self.release(first)
        self.assertEqual([e["manifest"]["version"] for e in second["entries"]], ["1.0.1"])
        self.revoke()
        with self.assertRaisesRegex(ValueError, "must be retained"):
            self.release(second)

    def catalog(self, entries):
        (self.root / "marketplace/catalog.json").write_bytes(store.encode(entries))

    def native(self, version="1.0.0"):
        """Add a native plugin next to the data plugin, with a stand-in for the compiler."""
        folder = self.root / "plugins/demo.native"
        (folder / "src").mkdir(parents=True, exist_ok=True)
        (folder / "plugin.json").write_bytes(store.encode(
            {"id": "demo.native", "version": version, "type": "native", "name": "Sample", "apiVersion": 1}))
        (folder / "src/main.rs").write_bytes(b"fn main() {}")
        self.catalog({"demo.cards": {}, "demo.native": {"targets": ["windows-x64"]}})
        self.compiled = 0

        def compile_program(source, target):
            # Like a real compiler, never the same bytes twice.
            self.compiled += 1
            return program(str(self.compiled).encode())
        override = patch.object(store, "compile_program", compile_program)
        override.start()
        self.addCleanup(override.stop)
        return folder

    def release_all(self, old=None):
        self.runs += 1
        inputs, outputs = self.root / f"in{self.runs}", self.root / f"out{self.runs}"
        store.build("universal", inputs)
        store.build("windows-x64", self.root / f"win{self.runs}")
        for path in (self.root / f"win{self.runs}").iterdir():
            path.rename(inputs / path.name)
        store.sign(inputs, outputs, self.key, f"plugins-{self.runs}-1", old)
        return outputs, store.verify_index((outputs / "index.json").read_bytes(), self.public, "official")

    def test_native_plugins_are_built_apart_and_signed_together(self):
        folder = self.native()
        name = "demo.native-1.0.0-windows-x64.fdplug"
        outputs, first = self.release_all()
        self.assertEqual({e["asset"] for e in first["entries"]}, {"demo.cards-1.0.0-universal.fdplug", name})
        with zipfile.ZipFile(outputs / name) as z:
            self.assertEqual(set(z.namelist()),
                             {"manifest.json", "signature.json", "bin/plugin.exe", store.SOURCE})
        # Rebuilding gives another program, which is neither a change nor a new release.
        self.assertEqual(store.pending(first), ([], False))
        outputs, same = self.release_all(first)
        self.assertEqual(same["entries"], first["entries"])
        # Cargo's local output is not source. A source change needs a new version.
        (folder / "target").mkdir()
        (folder / "target/junk").write_bytes(b"x")
        self.assertEqual(store.pending(first), ([], False))
        (folder / "src/main.rs").write_bytes(b"fn main() { work() }")
        with self.assertRaisesRegex(ValueError, "without a version bump"):
            store.pending(first)
        self.native("1.1.0")
        self.assertEqual(store.pending(first), (["demo.native-1.1.0-windows-x64.fdplug"], False))

    def test_native_packages_must_hold_a_program_and_the_reviewed_source(self):
        self.native()
        template = store.sources()["demo.native-1.0.0-windows-x64.fdplug"]

        def package(**changes):
            files = {**store.reviewed_files(template), "bin/plugin.exe": program(b"ok"), **changes}
            path = self.root / "native.fdplug"
            with zipfile.ZipFile(path, "w") as z:
                hashes = {k: store.digest(v) for k, v in files.items()}
                z.writestr("manifest.json", store.encode(dict(template, files=hashes)))
                for key, data in files.items():
                    z.writestr(key, data)
            return path
        store.inspect(package(), template)
        for changes, message in (({"bin/plugin.exe": b"MZ" + bytes(200)}, "invalid x64"),
                                 ({store.SOURCE: b"other"}, "reviewed source"),
                                 ({"extra.txt": b"x"}, "reviewed source")):
            with self.assertRaisesRegex(ValueError, message):
                store.inspect(package(**changes), template)

    def test_only_native_plugins_list_targets(self):
        self.native()
        for entries, message in (({"demo.native": {}}, "only for them"),
                                 ({"demo.cards": {"targets": ["windows-x64"]}}, "only for them"),
                                 ({"demo.native": {"targets": ["universal"]}}, "duplicate targets"),
                                 ({"demo.native": {"targets": []}}, "duplicate targets"),
                                 ({"demo.native": {"path": ".."}}, "unknown plugin catalog option")):
            self.catalog(entries)
            with self.assertRaisesRegex(ValueError, message):
                store.sources()

    def test_locales_are_part_of_the_reviewed_source(self):
        folder = self.root / "plugins/demo.cards/locales"
        folder.mkdir()
        (folder / "zh-CN.json").write_bytes(store.encode({"name": "卡片"}))
        store.build("universal", self.root / "localized")
        template = next(iter(store.sources().values()))
        self.assertEqual(template["meta"]["locales"]["zh-CN"]["name"], "卡片")
        package = next((self.root / "localized").iterdir())
        store.inspect(package, template)
        (folder / "zh-CN.json").write_bytes(store.encode({"name": "修改"}))
        with self.assertRaises(ValueError):
            store.inspect(package, next(iter(store.sources().values())))

    def test_tampered_builds_are_never_signed(self):
        def rebuild(change):
            self.runs += 1
            inputs = self.root / f"bad{self.runs}"
            store.build("universal", inputs)
            path = next(inputs.iterdir())
            with zipfile.ZipFile(path) as z:
                m, data = store.loads(z.read("manifest.json")), z.read("cards.json")
            path.unlink()
            with zipfile.ZipFile(path, "w") as z:
                change(z, m, data)
            return inputs

        def extra(z, m, _):
            data = b'{"extra":true}'
            m["files"]["cards.json"] = store.digest(data)
            z.writestr("manifest.json", store.encode(m))
            z.writestr("cards.json", data)

        def renamed(z, m, data):
            z.writestr("manifest.json", store.encode(dict(m, name="Other")))
            z.writestr("cards.json", data)

        def escape(z, m, data):
            z.writestr("manifest.json", store.encode(m))
            z.writestr("cards.json", data)
            z.writestr("../escape", b"")

        for change, message in ((extra, "reviewed source"), (renamed, "unreviewed manifest"),
                                (escape, "unexpected archive")):
            with self.assertRaisesRegex(ValueError, message):
                store.sign(rebuild(change), self.root / f"no{self.runs}", self.key, "plugins-9-1")
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaisesRegex(ValueError, "missing or extra"):
            store.sign(empty, self.root / "none", self.key, "plugins-9-1")

    def test_publishing_twice_keeps_both_copies_in_step(self):
        hub = FakeGitHub().patch(self)
        self.assertIsNone(publish.current(REPO, "official", self.public))
        outputs, tag, first = self.release()
        publish.official(REPO, outputs, tag, "a" * 40, self.public)
        raw = (outputs / "index.json").read_bytes()
        self.assertEqual(hub.releases["plugin-store-v3"]["index.json"], raw)
        self.assertEqual(hub.branch["official/index.json"], raw)
        self.assertEqual(set(hub.releases[tag]), {"demo.cards-1.0.0-universal.fdplug"})
        self.write(dict(self.template, version="1.1.0"))
        outputs, tag, _ = self.release(first)
        publish.official(REPO, outputs, tag, "b" * 40, self.public)
        self.assertEqual(set(hub.releases[tag]), {"demo.cards-1.1.0-universal.fdplug"})
        self.assertEqual(publish.current(REPO, "official", self.public), (outputs / "index.json").read_bytes())
        # Replaying the earlier directory must not work.
        with self.assertRaisesRegex(ValueError, "rollback"):
            publish.advance(REPO, "official", self.root / "out1/index.json", self.public, "c" * 40)

    def test_an_interrupted_update_recovers_without_starting_over(self):
        hub = FakeGitHub().patch(self)
        outputs, tag, first = self.release()
        publish.official(REPO, outputs, tag, "a" * 40, self.public)
        self.write(dict(self.template, version="1.1.0"))
        outputs, tag, _ = self.release(first)
        hub.break_upload = True
        with self.assertRaises(github.Unavailable):
            publish.official(REPO, outputs, tag, "b" * 40, self.public)
        self.assertNotIn("index.json", hub.releases["plugin-store-v3"])
        live = store.verify_index(publish.current(REPO, "official", self.public), self.public, "official")
        self.assertEqual(live, first)
        hub.break_upload = False
        outputs, tag, _ = self.release(live)
        hub.break_branch = True
        with self.assertRaises(github.Unavailable):
            publish.official(REPO, outputs, tag, "b" * 40, self.public)
        self.assertNotEqual(hub.branch["official/index.json"], hub.releases["plugin-store-v3"]["index.json"])
        # With both copies lost, a person decides; the serial never silently restarts.
        hub.releases["plugin-store-v3"].clear()
        hub.branch.clear()
        with self.assertRaisesRegex(ValueError, "restore one by hand"):
            publish.current(REPO, "official", self.public)

    def test_published_packages_can_not_be_replaced(self):
        _, _, first = self.release()
        changed = deepcopy(first)
        changed["serial"] = 2
        publish.compare(first, changed)
        changed["entries"][0]["sha256"] = "c" * 64
        with self.assertRaisesRegex(ValueError, "bump the plugin version"):
            publish.compare(first, changed)
        with self.assertRaisesRegex(ValueError, "lost revocation"):
            publish.compare(dict(first, revoked=[{"id": "demo.foo", "version": "1.0.0"}]), dict(first, serial=2))

    def test_unexpected_files_and_names_stop_a_release(self):
        FakeGitHub().patch(self)
        outputs, tag, _ = self.release()
        (outputs / "notes.txt").write_text("x")
        with self.assertRaisesRegex(ValueError, "unexpected file"):
            publish.official(REPO, outputs, tag, "a" * 40, self.public)
        for name in ("", "owner/repo.git", "host/owner/repo", "../repo", "owner/..", "owner/repo?q=1", "-owner/repo"):
            with self.assertRaisesRegex(ValueError, "owner/name"):
                github.repository(name)

    def test_the_page_escapes_what_authors_write(self):
        _, _, official = self.release()
        entry = deepcopy(official["entries"][0])
        entry.update(repository="mallory/x", tag="v1")
        entry["manifest"].update(id="mallory.x", name="<script>alert(1)</script>", meta={"author": '"><img src=x>'})
        html = page.page(official, {"entries": [entry], "revoked": []}, REPO)
        self.assertIn("Cards", html)
        self.assertIn("&lt;script&gt;alert(1)", html)
        self.assertNotIn("<img", html)
        self.assertIn("https://github.com/mallory/x/releases/download/v1/", html)
        self.assertNotIn("mallory", page.page(official, None, REPO))


class ExampleTests(unittest.TestCase):
    def test_the_examples_are_valid_and_never_published(self):
        folders = sorted(p.parent for p in (store.ROOT / "examples").glob("*/plugin.json"))
        self.assertTrue(folders)
        for folder in folders:
            with self.subTest(example=folder.name):
                manifest = store.loads((folder / "plugin.json").read_bytes())
                store.merge_locales(folder, manifest)
                payload = store.source_payload(folder)
                manifest.update(target="universal", files={k: store.digest(v) for k, v in payload.items()})
                store.validate_manifest(manifest)
                self.assertTrue(manifest["id"].startswith("example."))
                self.assertNotIn(manifest["id"], store.catalog())


if __name__ == "__main__":
    unittest.main()
