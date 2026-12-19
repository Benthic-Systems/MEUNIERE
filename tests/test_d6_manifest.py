"""Offline tests for the D-6 tool-hash manifest generator/verifier.

Temporary directory trees only: no VM, adb, game, capture or network.
"""

import hashlib
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location(
    "d6_manifest", REPO / "tools" / "d6_manifest.py")
d6 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(d6)


class D6ManifestTests(unittest.TestCase):

    def _tree(self):
        """A test-owned sandbox: the root lives inside a private container."""
        container = Path(tempfile.mkdtemp(prefix="d6m-"))
        self.addCleanup(shutil.rmtree, container, True)
        root = container / "tree"
        (root / "bin").mkdir(parents=True)
        (root / "config").mkdir()
        (root / "out").mkdir()
        (root / "bin" / "tool.py").write_bytes(b"tool-bytes")
        (root / "config" / "cfg.json").write_text("{}", encoding="utf-8")
        (root / "out" / "plan.json").write_text('{"plan": 1}', encoding="utf-8")
        return root

    def _outside_file(self, root, name, data):
        """A file outside the root but inside the test's own sandbox.

        Never the shared temp directory: a same-named unrelated file there
        must not be overwritten or removed by these tests.
        """
        path = root.parent / name
        path.write_bytes(data)
        return path

    def _generate(self, root):
        manifest = str(root / "d6-manifest.json")
        doc = d6.generate_manifest(root, [
            ("tool", "bin/tool.py"),
            ("config", "config/cfg.json"),
            ("plan", "out/plan.json"),
        ])
        d6.write_manifest(doc, manifest)
        return manifest

    def _load(self, path):
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _save(self, path, doc):
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(doc, handle)

    # -- generation ---------------------------------------------------

    def test_outside_root_fixtures_stay_in_the_test_sandbox(self):
        # Regression for the temp-file collision: "outside root" files are
        # created in the test's own container, never in the shared temp
        # directory, so they cannot overwrite or delete unrelated files.
        root = self._tree()
        outside = self._outside_file(root, "outside.txt", b"x")
        self.assertEqual(outside.parent, root.parent)
        self.assertNotEqual(
            os.path.normcase(os.path.normpath(str(outside.parent))),
            os.path.normcase(os.path.normpath(tempfile.gettempdir())))

    def test_generate_and_verify_roundtrip(self):
        root = self._tree()
        manifest = self._generate(root)
        doc = self._load(manifest)
        self.assertEqual(doc["schema_version"], d6.SCHEMA_VERSION)
        self.assertEqual(os.path.normcase(doc["root"]),
                         os.path.normcase(os.path.abspath(str(root))))
        self.assertEqual([e["path"] for e in doc["entries"]],
                         ["bin/tool.py", "config/cfg.json", "out/plan.json"])
        self.assertEqual([e["role"] for e in doc["entries"]],
                         ["tool", "config", "plan"])
        self.assertEqual(doc["entries"][0]["sha256"],
                         hashlib.sha256(b"tool-bytes").hexdigest())
        self.assertEqual(doc["entries"][0]["size"], len(b"tool-bytes"))
        self.assertEqual(d6.verify_manifest(root, doc), [])
        self.assertEqual(
            d6.main(["verify", "--root", str(root), "--manifest", manifest]),
            0)

    def test_generate_refuses_missing_file(self):
        root = self._tree()
        manifest = str(root / "d6-manifest.json")
        self.assertEqual(
            d6.main(["generate", "--root", str(root), "--manifest", manifest,
                     "--tool", "bin/nope.py"]),
            1)
        self.assertFalse(os.path.exists(manifest))

    def test_generate_refuses_paths_outside_root(self):
        root = self._tree()
        outside = self._outside_file(root, "outside.txt", b"x")
        for path in ("../outside.txt", str(outside)):
            with self.subTest(path=path):
                with self.assertRaises(d6.ManifestError):
                    d6.generate_manifest(root, [("tool", path)])

    def test_generate_refuses_duplicates(self):
        root = self._tree()
        with self.assertRaises(d6.ManifestError):
            d6.generate_manifest(root, [("tool", "bin/tool.py"),
                                        ("config", "bin/tool.py")])

    def test_generate_refuses_unknown_role_or_empty_list(self):
        root = self._tree()
        with self.assertRaises(d6.ManifestError):
            d6.generate_manifest(root, [("executor", "bin/tool.py")])
        with self.assertRaises(d6.ManifestError):
            d6.generate_manifest(root, [])

    # -- output safety -------------------------------------------------

    def test_manifest_path_colliding_with_input_is_rejected(self):
        # The manifest must never overwrite a file it records.
        root = self._tree()
        tool = root / "bin" / "tool.py"
        original = tool.read_bytes()
        doc = d6.generate_manifest(root, [("tool", "bin/tool.py")])
        for target in (tool, root / "bin" / ".." / "bin" / "tool.py"):
            with self.subTest(target=str(target)):
                with self.assertRaises(d6.ManifestError):
                    d6.write_manifest(doc, target)
                self.assertEqual(tool.read_bytes(), original)

    def test_manifest_path_symlink_alias_is_rejected(self):
        root = self._tree()
        tool = root / "bin" / "tool.py"
        link = root / "manifest-link.json"
        try:
            os.symlink(tool, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable on this host")
        doc = d6.generate_manifest(root, [("tool", "bin/tool.py")])
        with self.assertRaises(d6.ManifestError):
            d6.write_manifest(doc, link)
        self.assertEqual(tool.read_bytes(), b"tool-bytes")

    def test_manifest_path_hard_link_alias_is_rejected(self):
        root = self._tree()
        tool = root / "bin" / "tool.py"
        alias = root / "manifest-hardlink.json"
        try:
            os.link(tool, alias)
        except OSError:
            self.skipTest("hard links unavailable on this host")
        doc = d6.generate_manifest(root, [("tool", "bin/tool.py")])
        with self.assertRaises(d6.ManifestError):
            d6.write_manifest(doc, alias)
        self.assertEqual(tool.read_bytes(), b"tool-bytes")

    def test_output_failure_leaves_inputs_unchanged_and_no_temp_file(self):
        root = self._tree()
        manifest = str(root / "d6-manifest.json")
        doc = d6.generate_manifest(root, [("tool", "bin/tool.py")])
        before = {p.name: p.read_bytes() for p in (root / "bin").iterdir()}
        with mock.patch.object(d6.os, "replace",
                               side_effect=OSError(28, "disk full")):
            with self.assertRaises(d6.ManifestError):
                d6.write_manifest(doc, manifest)
        self.assertFalse(os.path.exists(manifest))
        self.assertEqual([p.name for p in root.iterdir()
                          if p.name.endswith(".tmp")], [])
        self.assertEqual({p.name: p.read_bytes()
                          for p in (root / "bin").iterdir()}, before)

    def test_cli_collision_exits_1_and_input_unchanged(self):
        root = self._tree()
        tool = root / "bin" / "tool.py"
        original = tool.read_bytes()
        code = d6.main(["generate", "--root", str(root),
                        "--manifest", str(tool), "--tool", "bin/tool.py"])
        self.assertEqual(code, 1)
        self.assertEqual(tool.read_bytes(), original)

    # -- verification -------------------------------------------------

    def test_verify_detects_modified_file(self):
        root = self._tree()
        manifest = self._generate(root)
        (root / "bin" / "tool.py").write_bytes(b"changed")
        errors = d6.verify_manifest(root, self._load(manifest))
        self.assertTrue(any("sha256 mismatch" in e for e in errors), errors)
        self.assertEqual(
            d6.main(["verify", "--root", str(root), "--manifest", manifest]),
            1)

    def test_verify_detects_missing_file(self):
        root = self._tree()
        manifest = self._generate(root)
        (root / "out" / "plan.json").unlink()
        errors = d6.verify_manifest(root, self._load(manifest))
        self.assertTrue(any("missing file" in e for e in errors), errors)

    def test_verify_detects_size_mismatch(self):
        root = self._tree()
        manifest = self._generate(root)
        doc = self._load(manifest)
        doc["entries"][0]["size"] += 1
        errors = d6.verify_manifest(root, doc)
        self.assertTrue(any("size mismatch" in e for e in errors), errors)

    def test_verify_detects_duplicate_entries(self):
        root = self._tree()
        manifest = self._generate(root)
        doc = self._load(manifest)
        doc["entries"].append(dict(doc["entries"][0]))
        errors = d6.verify_manifest(root, doc)
        self.assertTrue(any("duplicate entry" in e for e in errors), errors)

    def test_verify_detects_escaping_or_noncanonical_paths(self):
        root = self._tree()
        manifest = self._generate(root)
        for bad in ("../outside.txt", "bin/../bin/tool.py", "/abs/tool.py",
                    "bin\\tool.py"):
            with self.subTest(path=bad):
                doc = self._load(manifest)
                doc["entries"][0]["path"] = bad
                self.assertNotEqual(d6.verify_manifest(root, doc), [])

    def test_verify_rejects_symlink_escape(self):
        root = self._tree()
        manifest = self._generate(root)
        outside = self._outside_file(root, "outside-secret.txt", b"secret")
        link = root / "bin" / "link.py"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable on this host")
        doc = self._load(manifest)
        doc["entries"].append({
            "path": "bin/link.py", "role": "tool",
            "sha256": hashlib.sha256(b"secret").hexdigest(),
            "size": len("secret")})
        errors = d6.verify_manifest(root, doc)
        self.assertTrue(any("outside the declared root" in e for e in errors),
                        errors)

    def test_verify_rejects_wrong_root(self):
        root = self._tree()
        manifest = self._generate(root)
        other = self._tree()  # same relative files and contents
        errors = d6.verify_manifest(other, self._load(manifest))
        self.assertTrue(any("does not match the given root" in e
                            for e in errors), errors)

    def test_verify_rejects_malformed_manifests(self):
        root = self._tree()
        manifest = self._generate(root)
        base = self._load(manifest)

        def mutate(fn):
            doc = json.loads(json.dumps(base))
            fn(doc)
            return doc

        cases = [
            mutate(lambda d: d.__setitem__("schema_version", "other/1")),
            mutate(lambda d: d.__setitem__("entries", [])),
            mutate(lambda d: d["entries"][0].pop("size")),
            mutate(lambda d: d["entries"][0].__setitem__(
                "sha256", d["entries"][0]["sha256"].upper())),
            mutate(lambda d: d["entries"][0].__setitem__("size", True)),
            mutate(lambda d: d["entries"][0].__setitem__("role", "executor")),
            mutate(lambda d: d["entries"][0].__setitem__("extra", 1)),
            mutate(lambda d: d["entries"].__setitem__(0, "not-an-object")),
            mutate(lambda d: d.__setitem__("entries", "not-a-list")),
        ]
        for index, doc in enumerate(cases):
            with self.subTest(case=index):
                self.assertNotEqual(d6.verify_manifest(root, doc), [])

    def test_cli_missing_manifest_exits_1(self):
        root = self._tree()
        self.assertEqual(
            d6.main(["verify", "--root", str(root),
                     "--manifest", str(root / "none.json")]),
            1)


if __name__ == "__main__":
    unittest.main()
