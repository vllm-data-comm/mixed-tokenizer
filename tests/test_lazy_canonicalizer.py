from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from mixed_tokenizer.codec import canonical_json
from mixed_tokenizer.deployment import (
    CANONICALIZER_DEPLOYMENT_FORMAT,
    CANONICALIZER_FILE,
    DEPLOYMENT_FILES,
    DEPLOYMENT_FORMAT,
    load_deployment,
)
from mixed_tokenizer.lgram_runtime import (
    LGRAM_FORMAT,
    LGRAM_LAZY_FORMAT,
    _read_prepared,
)


class LazyCanonicalizerDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="lazy-canonicalizer-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write_deployment(
        self, name: str, format_name: str, *, include_canonicalizer=True
    ):
        directory = self.root / name
        directory.mkdir()
        names = set(DEPLOYMENT_FILES)
        if include_canonicalizer:
            names.add(CANONICALIZER_FILE)
        hashes = {}
        for filename in names:
            raw = canonical_json({"file": filename})
            (directory / filename).write_bytes(raw)
            hashes[filename] = hashlib.sha256(raw).hexdigest()
        manifest = {
            "format": format_name,
            "profile_id": "profile",
            "artifact_sha256": "1" * 64,
            "files_sha256": hashes,
        }
        (directory / "deployment.json").write_bytes(canonical_json(manifest))
        return directory

    def test_v3_hashes_canonicalizer_and_v2_remains_legacy(self):
        directory = self.write_deployment("v3", CANONICALIZER_DEPLOYMENT_FORMAT)
        manifest, blobs = load_deployment(directory)
        self.assertEqual(manifest["format"], CANONICALIZER_DEPLOYMENT_FORMAT)
        self.assertEqual(set(blobs), set(DEPLOYMENT_FILES) | {CANONICALIZER_FILE})
        self.assertEqual(
            hashlib.sha256(blobs[CANONICALIZER_FILE]).hexdigest(),
            manifest["files_sha256"][CANONICALIZER_FILE],
        )
        legacy = self.write_deployment(
            "v2", DEPLOYMENT_FORMAT, include_canonicalizer=False
        )
        _, legacy_blobs = load_deployment(legacy)
        self.assertEqual(set(legacy_blobs), set(DEPLOYMENT_FILES))
        (directory / CANONICALIZER_FILE).unlink()
        with self.assertRaises((FileNotFoundError, ValueError)):
            load_deployment(directory)

    def test_compile_uses_trusted_native_compiler(self):
        from mixed_tokenizer.canonicalizer import compile_canonicalizer

        observed = {}

        class FakeCanonicalizer:
            @staticmethod
            def trusted_native(artifact, native, permutation):
                observed["args"] = (artifact, native, permutation)
                return SimpleNamespace(to_json=lambda: b'{"format":"lazy"}')

        with patch(
            "mixed_tokenizer.canonicalizer.LLMixedCanonicalizer",
            FakeCanonicalizer,
            create=True,
        ):
            raw = compile_canonicalizer(b"artifact", b"native", bytes(range(256)))
        self.assertEqual(raw, b'{"format":"lazy"}')
        self.assertEqual(observed["args"], (b"artifact", b"native", bytes(range(256))))


class LazyPreparedRegistryTests(unittest.TestCase):
    def setUp(self):
        if not hasattr(os, "O_NOFOLLOW"):
            nofollow = patch.object(os, "O_NOFOLLOW", 0, create=True)
            nofollow.start()
            self.addCleanup(nofollow.stop)
        if not hasattr(os, "O_NONBLOCK"):
            nonblock = patch.object(os, "O_NONBLOCK", 0, create=True)
            nonblock.start()
            self.addCleanup(nonblock.stop)
        self.temporary = tempfile.TemporaryDirectory(prefix="lazy-lgram-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.mixed = SimpleNamespace(
            profile_id="profile",
            artifact_digest="2" * 64,
            permutation_commitment="3" * 64,
        )
        self.canonicalizer = "4" * 64

    def publish(self, format_name: str, *, canonicalizer=True, forced=False):
        binding = {
            "profile_id": self.mixed.profile_id,
            "artifact_sha256": self.mixed.artifact_digest,
            "permutation_commitment": self.mixed.permutation_commitment,
        }
        if canonicalizer:
            binding["canonicalizer_sha256"] = self.canonicalizer
        guidance = {"special_ids": [], "direct_state_map": []}
        if forced:
            guidance["forced_state_map"] = ["unexpected"]
        document = {
            "format": format_name,
            "compiler_abi": "test",
            "binding": binding,
            "grammar": {},
            "guidance": guidance,
            "payload_sha256": "0" * 64,
        }
        raw = canonical_json(document)
        checksum = hashlib.sha256(raw).hexdigest()
        path = self.root / (checksum + ".json")
        path.write_bytes(raw)
        return path, checksum

    def test_v2_requires_matching_canonicalizer_and_no_forced_map(self):
        path, checksum = self.publish(LGRAM_LAZY_FORMAT)
        raw, format_name = _read_prepared(
            path,
            checksum,
            self.mixed,
            expected_canonicalizer_sha256=self.canonicalizer,
        )
        self.assertEqual(json.loads(raw)["format"], LGRAM_LAZY_FORMAT)
        self.assertEqual(format_name, LGRAM_LAZY_FORMAT)
        for expected in (None, "5" * 64):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                _read_prepared(
                    path,
                    checksum,
                    self.mixed,
                    expected_canonicalizer_sha256=expected,
                )
        path, checksum = self.publish(LGRAM_LAZY_FORMAT, canonicalizer=False)
        with self.assertRaises(ValueError):
            _read_prepared(
                path,
                checksum,
                self.mixed,
                expected_canonicalizer_sha256=self.canonicalizer,
            )
        path, checksum = self.publish(LGRAM_LAZY_FORMAT, forced=True)
        with self.assertRaises(ValueError):
            _read_prepared(
                path,
                checksum,
                self.mixed,
                expected_canonicalizer_sha256=self.canonicalizer,
            )

    def test_v3_rejects_legacy_exact_but_allows_relaxed(self):
        path, checksum = self.publish(LGRAM_FORMAT, canonicalizer=False)
        with self.assertRaises(ValueError):
            _read_prepared(
                path,
                checksum,
                self.mixed,
                expected_canonicalizer_sha256=self.canonicalizer,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
