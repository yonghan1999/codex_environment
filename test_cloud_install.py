"""Offline checks for the installer. No network, credentials or Blender required."""
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import cloud_install as ci


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.dest = self.base / "tools"
        self.source = self.base / ci.BUNDLE

    def bundle(self, prefix="", extra=None):
        with zipfile.ZipFile(self.source, "w") as z:
            for name in ("install", "audit/archive.sha256", *ci.COMMANDS):
                z.writestr(prefix + name, "fixture")
            if extra:
                z.writestr(extra, "ignored")
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        replacement = patch.object(ci, "ZIP_SHA", digest)
        replacement.start()
        self.addCleanup(replacement.stop)

    def test_missing_input(self):
        with self.assertRaisesRegex(RuntimeError, "Missing Blender-MCP"):
            ci.provision(self.dest, self.source)
        self.assertFalse(self.dest.exists())

    def test_bad_digest_never_executes(self):
        self.source.write_bytes(b"broken")
        with patch.object(ci.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                ci.provision(self.dest, self.source)
            run.assert_not_called()
        self.assertEqual(list(self.base.iterdir()), [self.source])

    def test_wrong_directory_is_preserved(self):
        self.dest.mkdir()
        saved = self.dest / "keep"
        saved.write_text("private")
        with self.assertRaises(RuntimeError):
            ci.provision(self.dest, self.source)
        self.assertEqual(saved.read_text(), "private")

    def test_bad_member(self):
        self.bundle(extra="../outside")
        with self.assertRaisesRegex(RuntimeError, "Unsafe"):
            ci.provision(self.dest, self.source)
        self.assertFalse(self.dest.exists())

    def test_manifest_failure_stops_install(self):
        self.bundle()
        with patch.object(ci, "run", side_effect=RuntimeError("manifest failed")) as run:
            with self.assertRaisesRegex(RuntimeError, "manifest failed"):
                ci.provision(self.dest, self.source)
            self.assertEqual(run.call_count, 1)
        self.assertFalse(self.dest.exists())

    def test_unpacked_archive_and_reuse(self):
        for prefix in ("", "bundle/subdir/"):
            with self.subTest(prefix=prefix):
                self.bundle(prefix)
                dest = self.base / ("nested" if prefix else "flat")
                calls = []

                def simulate(argv, **kwargs):
                    calls.append(argv[0])
                    if argv[0] == "mv":
                        self.assertEqual(argv[1], "-Tn")
                        Path(argv[-2]).rename(argv[-1])
                    elif argv[0] == "./install":
                        self.assertEqual(tuple(argv[1:]), ("--fresh-deps",))
                    elif argv[0] == "bash":
                        kwargs["stdout"].write(b"fixture")
                    else:
                        self.assertEqual(argv[0], "sha256sum")

                with patch.object(ci.subprocess, "run", side_effect=simulate):
                    ci.provision(dest, self.source)
                    ci.provision(dest, self.base / "not-needed.zip")
                self.assertTrue((dest / ci.RECEIPT).is_file())
                self.assertEqual(calls.count("./install"), 1)
                self.assertEqual(calls.count("mv"), 1)
                self.assertEqual(calls[-2:], ["sha256sum", "sha256sum"])

    def test_old_image_verified_offline(self):
        self.dest.mkdir()
        for name in (*ci.COMMANDS, "runtime/usr/bin/Xvfb", "blender-5.3.1-linux-x64/blender"):
            path = self.dest / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("fixture")
            path.chmod(0o700)
        (self.dest / ".installed").write_text("fixture")
        (self.dest / ".payload").write_text(ci.EMBEDDED_SHA)
        with patch.object(ci, "run") as run:
            ci.provision(self.dest, self.source)
            self.assertEqual([c.args[1] for c in run.call_args_list],
                             ["sha256sum", "sha256sum", "node"])
            (self.dest / ".payload").write_text("wrong")
            with self.assertRaisesRegex(RuntimeError, "Unknown installation"):
                ci.provision(self.dest, self.source)


if __name__ == "__main__":
    unittest.main()
