"""Offline release tests; no GitHub credentials or API calls."""
import base64
from copy import deepcopy
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent))
import store
import publish


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        (root / "marketplace").mkdir()
        override = patch.object(store, "ROOT", root)
        override.start()
        self.addCleanup(override.stop)
        plugin = root / "plugins" / "demo.cards"
        (plugin / "payload").mkdir(parents=True)
        (plugin / "payload/cards.json").write_bytes(b"{}")
        template = {"id": "demo.cards", "version": "1.0.0", "type": "declarative", "name": "Cards",
                    "apiVersion": 1, "entry": "cards.json"}
        (plugin / "plugin.json").write_bytes(store.encode(template))
        (root / "marketplace/revoked.json").write_bytes(b"[]")
        (root / "marketplace/catalog.json").write_bytes(store.encode({"demo.cards": {}}))
        self.inputs = root / "inputs"
        self.outputs = root / "signed"
        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key()
        store.build("universal", self.inputs)
        self.asset = next(self.inputs.iterdir())
        self.tag = "plugins-123-1"
        self.previous_key = self.key
        self.previous_public = self.public

    def sign(self, previous=None):
        store.sign(self.inputs, self.outputs, self.key, self.tag, 1001,
                   previous, self.previous_public if previous is not None else None)

    def previous_index(self, revoked=()):
        payload = store.encode({"schema": 1, "serial": 8000, "entries": [
            {"asset": "fardock.tap-code-0.11.1-windows-x64.fdplug", "tag": "plugins-52274029100-1",
             "size": 1234, "sha256": "a" * 64,
             "manifest": {"id": "fardock.tap-code", "version": "0.11.1", "type": "native",
                          "files": {"bin/plugin.exe": "b" * 64}}}
        ], "revoked": list(revoked)})
        return store.encode({"payload": store.b64(payload),
                             "signature": store.b64(self.previous_key.sign(payload))})

    def test_bootstrap_is_disabled_for_existing_market(self):
        self.sign()
        with patch.object(publish, "gh") as gh, self.assertRaisesRegex(ValueError, "bootstrap is disabled"):
            publish.publish(self.outputs, "local", self.tag, 1001, True, self.public,
                            repository=publish.SOURCE_REPOSITORY)
        gh.assert_not_called()

    def test_store_rejects_native_plugins_and_nonempty_catalog_options(self):
        native = self.root / "plugins" / "demo.native"
        (native / "payload").mkdir(parents=True)
        (native / "payload/plugin.json").write_bytes(b"{}")
        (native / "plugin.json").write_bytes(store.encode({
            "id": "demo.native", "version": "1.0.0", "type": "native", "name": "Sample", "apiVersion": 1
        }))
        path = self.root / "marketplace/catalog.json"
        path.write_bytes(store.encode({"demo.native": {}}))
        with self.assertRaisesRegex(ValueError, "data-only"):
            store.build("universal", self.root / "native-output")
        with self.assertRaisesRegex(ValueError, "empty objects"):
            store.source_folder("demo.native", {"targets": ["windows-x64"]})

    def test_locale_inputs_are_reviewed_before_signing(self):
        folder = self.root / "plugins" / "demo.cards" / "locales"
        folder.mkdir()
        path = folder / "zh-CN.json"
        path.write_bytes(store.encode({"name": "卡片"}))
        self.inputs = self.root / "localized"
        store.build("universal", self.inputs)
        template = next(iter(store.sources().values()))
        self.assertEqual(template["meta"]["locales"]["zh-CN"]["name"], "卡片")
        package = next(self.inputs.iterdir())
        store.inspect(package, template)
        path.write_bytes(store.encode({"name": "修改"}))
        with self.assertRaises(ValueError):
            store.inspect(package, next(iter(store.sources().values())))

    def test_signed_snapshot_and_serial(self):
        self.sign()
        raw = (self.outputs / "index.json").read_bytes()
        doc = publish.verify(raw, self.public)
        path = self.outputs / self.asset.name
        item, = doc["entries"]
        self.assertEqual(item["sha256"], store.digest(path.read_bytes()))
        with zipfile.ZipFile(path) as z:
            proof = store.loads(z.read("signature.json"))
            self.public.verify(base64.b64decode(proof["signature"]), z.read("manifest.json"))
        with self.assertRaises(InvalidSignature):
            publish.verify(raw, Ed25519PrivateKey.generate().public_key())
        with self.assertRaisesRegex(ValueError, "rollback"):
            publish.compare(doc, doc)
        newer = dict(doc, serial=2001)
        publish.compare(doc, newer)
        with self.assertRaisesRegex(ValueError, "lost revocation"):
            publish.compare(dict(doc, revoked=[{"id": "demo.foo", "version": "1.0.0"}]), newer)
        changed = deepcopy(newer)
        changed["entries"][0]["manifest"]["name"] = "Changed"
        with self.assertRaisesRegex(ValueError, "bump"):
            publish.compare(doc, changed)

    def test_refuse_unreviewed_content_even_with_valid_hash(self):
        with zipfile.ZipFile(self.asset) as z:
            m = store.loads(z.read("manifest.json"))
        m["files"]["cards.json"] = store.digest(b'{"extra":true}')
        with zipfile.ZipFile(self.asset, "w") as z:
            z.writestr("manifest.json", store.encode(m))
            z.writestr("cards.json", b'{"extra":true}')
        with self.assertRaisesRegex(ValueError, "reviewed source"):
            self.sign()

    def test_new_snapshot_preserves_unmanaged_current_market_entries(self):
        previous = self.previous_index([{"id": "demo.retired", "version": "1.0.0"}])
        (self.root / "marketplace/revoked.json").write_text(
            '[{"id":"demo.retired","version":"1.0.0"}]', encoding="utf8")
        output = self.root / "merged"
        store.sign(self.inputs, output, self.key, "plugins-456-1", 9001,
                   previous, self.previous_public)
        doc = publish.verify((output / "index.json").read_bytes(), self.public)
        self.assertEqual(doc["serial"], 9001)
        self.assertEqual(doc["revoked"], [{"id": "demo.retired", "version": "1.0.0"}])
        self.assertEqual({entry["manifest"]["id"] for entry in doc["entries"]},
                         {"demo.cards", "fardock.tap-code"})
        old_entry = next(entry for entry in doc["entries"] if entry["manifest"]["id"] == "fardock.tap-code")
        old_doc = publish.verify(previous, self.previous_public)
        self.assertEqual(old_entry, old_doc["entries"][0])

    def test_merge_rejects_rollback_and_revocation_loss(self):
        previous = self.previous_index([{"id": "demo.retired", "version": "1.0.0"}])
        with self.assertRaisesRegex(ValueError, "serial"):
            store.sign(self.inputs, self.root / "rollback", self.key, "plugins-456-1", 8000,
                       previous, self.previous_public)
        (self.root / "marketplace/revoked.json").write_bytes(b"[]")
        with self.assertRaisesRegex(ValueError, "revocations"):
            store.sign(self.inputs, self.root / "revocation-loss", self.key, "plugins-456-1", 9001,
                       previous, self.previous_public)

    def test_native_rebuild_requires_new_version_only_if_payload_changed(self):
        entry = {"asset": "demo.tool-1.0.0-windows-x64.fdplug", "sha256": "a" * 64,
                 "manifest": {"type": "native", "files": {"bin/plugin.exe": "b" * 64}}}
        old = {"serial": 1, "entries": [entry], "revoked": []}
        new = dict(deepcopy(old), serial=2)
        new["entries"][0]["sha256"] = "c" * 64
        publish.compare(old, new)
        new["entries"][0]["manifest"]["files"]["bin/plugin.exe"] = "d" * 64
        with self.assertRaisesRegex(ValueError, "bump"):
            publish.compare(old, new)

    def test_revoke_and_extra_entries(self):
        with zipfile.ZipFile(self.asset, "a") as z:
            z.writestr("../escape", b"")
        with self.assertRaisesRegex(ValueError, "unexpected archive"):
            self.sign()
        (self.root / "marketplace/revoked.json").write_bytes(b'[{"id":"demo.cards","version":"1.0.0"}]')
        with self.assertRaisesRegex(ValueError, "revoked"):
            store.sources()

    def test_changed_manifest_or_missing_target(self):
        with zipfile.ZipFile(self.asset) as z:
            m = store.loads(z.read("manifest.json"))
        with zipfile.ZipFile(self.asset, "w") as z:
            z.writestr("manifest.json", store.encode(dict(m, name="Other")))
            z.writestr("cards.json", b"{}")
        with self.assertRaisesRegex(ValueError, "unreviewed manifest"):
            self.sign()
        self.asset.rename(self.root / "missing.fdplug")
        with self.assertRaisesRegex(ValueError, "missing"):
            self.sign()

    def legacy_index(self):
        payload = store.encode({"schema": 1, "serial": 1, "entries": [], "revoked": []})
        return store.encode({"payload": store.b64(payload), "signature": store.b64(self.key.sign(payload))})

    def test_publisher_uploads_only_current_snapshot_assets(self):
        old = self.previous_index()
        merged = self.root / "merged-published"
        store.sign(self.inputs, merged, self.key, "plugins-456-1", 9001,
                   old, self.previous_public)
        previous = old
        uploaded = []
        stable = old

        def mock_gh(*args):
            nonlocal stable
            if args[0] == "api":
                return b"reviewed"
            if args[:2] == ("release", "download"):
                if args[2] == publish.STABLE:
                    return stable
                asset = args[args.index("--pattern") + 1]
                return (merged / asset).read_bytes()
            if args[:2] == ("release", "create"):
                uploaded.extend(Path(value).name for value in args if value.endswith(".fdplug"))
                return b""
            if args[:3] == ("release", "upload", publish.STABLE):
                self.assertIn("--clobber", args)
                stable = (merged / "index.json").read_bytes()
                return b""
            self.fail("unexpected publication command")

        with patch.object(publish, "gh", mock_gh):
            publish.publish(merged, "reviewed", "plugins-456-1", 9001, False, self.public,
                            repository=publish.SOURCE_REPOSITORY)
        self.assertEqual(uploaded, [self.asset.name])

    def test_corrupt_readback_never_updates_pointer(self):
        self.sign()
        previous = self.legacy_index()
        current = previous
        calls = 0

        def mock_gh(*args):
            nonlocal current, calls
            if args[0] == "api":
                return b"reviewed"
            if args[:2] == ("release", "download"):
                if args[2] == publish.STABLE:
                    return current
                return b"corrupt"
            if args[:2] == ("release", "create"):
                return b""
            if args[:3] == ("release", "upload", publish.STABLE):
                calls += 1
                current = (self.outputs / "index.json").read_bytes()
                return b""
            self.fail("unexpected publication command")

        with patch.object(publish, "gh", mock_gh):
            with self.assertRaisesRegex(ValueError, "published bytes differ"):
                publish.publish(self.outputs, "reviewed", self.tag, 1001, False, self.public,
                                repository=publish.SOURCE_REPOSITORY)
        self.assertEqual(calls, 0)

    def test_failed_index_replacement_restores_previous_snapshot_without_clobber(self):
        self.sign()
        previous = (self.outputs / "index.json").read_bytes()
        next_tag = "plugins-456-1"
        updated = self.root / "next"
        store.sign(self.inputs, updated, self.key, next_tag, 2001)
        restored = []

        def mock_gh(*args):
            if args[0] == "api":
                return b"reviewed"
            if args[:2] == ("release", "create"):
                return b""
            if args[:2] == ("release", "download"):
                if args[2] == publish.STABLE:
                    return previous
                return (updated / args[args.index("--pattern") + 1]).read_bytes()
            if args[:3] == ("release", "upload", publish.STABLE):
                if "--clobber" in args:
                    raise subprocess.CalledProcessError(1, "gh")
                restored.append(Path(args[-1]).read_bytes())
                return b""
            self.fail("unexpected command")

        with patch.object(publish, "gh", mock_gh), self.assertRaises(subprocess.CalledProcessError):
            publish.publish(updated, "reviewed", next_tag, 2001, False, self.public,
                            repository=publish.SOURCE_REPOSITORY)
        self.assertEqual(restored, [previous])

    def test_existing_store_rejects_bootstrap_mode(self):
        self.sign()
        with patch.object(publish, "gh") as gh, self.assertRaisesRegex(ValueError, "bootstrap is disabled"):
            publish.publish(self.outputs, "reviewed", self.tag, 1001, True, self.public,
                            repository=publish.SOURCE_REPOSITORY)
        gh.assert_not_called()

    def test_target_cannot_be_inferred_or_redirected(self):
        env = {"GITHUB_REPOSITORY": publish.SOURCE_REPOSITORY, "GITHUB_REF": "refs/heads/main",
               "GITHUB_EVENT_NAME": "workflow_dispatch"}
        with patch.object(publish, "gh") as gh:
            for invalid in ("", "owner/repo.git", "host/owner/repo", "https://github.com/org/repo",
                            "../repo", "owner/..", "owner/repo?query=1", "-owner/repo"):
                with self.assertRaisesRegex(ValueError, "owner/name"):
                    publish.publish(self.outputs, "local", self.tag, 1001, False, self.public,
                                    repository=invalid)
            with patch.dict("os.environ", dict(env, PLUGIN_STORE_REPOSITORY="org/store",
                                             CONFIRM_REPOSITORY="org/other"), clear=True), \
                    self.assertRaisesRegex(ValueError, "not confirmed"):
                publish.main()
            with patch.dict("os.environ", dict(env, PLUGIN_STORE_REPOSITORY="org/store",
                                             CONFIRM_REPOSITORY="org/store"), clear=True), \
                    self.assertRaisesRegex(ValueError, "authorization"):
                publish.main()
            gh.assert_not_called()
        self.sign()
        with patch.object(publish, "gh", side_effect=[b"reviewed", b"other/repo"]), \
                self.assertRaisesRegex(ValueError, "renamed"):
            publish.publish(self.outputs, "reviewed", self.tag, 1001, False, self.public,
                            repository="org/store")

    def test_separate_repository_pins_its_own_commit_and_only_moves_its_index(self):
        self.sign()
        destination = "new-owner/plugin-market"
        tip = "a" * 40
        current = self.legacy_index()
        writes = []

        def mock_gh(*args):
            nonlocal current
            if args[0] == "api":
                return {f"repos/{publish.SOURCE_REPOSITORY}/git/ref/heads/main": b"reviewed",
                        f"repos/{destination}": destination.encode(),
                        f"repos/{destination}/commits/HEAD": tip.encode()}[args[1]]
            self.assertEqual(args[args.index("--repo") + 1], destination)
            if args[:2] == ("release", "download"):
                if args[2] == publish.STABLE:
                    return current
                self.assertEqual(args[2], self.tag)
                return (self.outputs / args[args.index("--pattern") + 1]).read_bytes()
            writes.append(args[:3])
            if args[:2] == ("release", "create"):
                self.assertEqual(args[args.index("--target") + 1], tip)
                self.assertIn(f"{publish.SOURCE_REPOSITORY}@reviewed", args[args.index("--notes") + 1])
            else:
                self.assertIn("--clobber", args)
                current = Path(args[args.index("--clobber") - 1]).read_bytes()
            return b""

        with patch.object(publish, "gh", mock_gh):
            publish.publish(self.outputs, "reviewed", self.tag, 1001, False, self.public,
                            repository=destination)
        self.assertEqual(writes, [("release", "create", self.tag), ("release", "upload", publish.STABLE)])
        self.assertEqual(current, (self.outputs / "index.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
