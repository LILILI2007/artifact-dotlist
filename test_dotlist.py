import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

import dotlist


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "dist"
        self.output = self.base / "bundle.zip"
        for name in ("a", ".env", "docs/.marker", "docs/.meta/合同", "docs/.meta/other",
                     "docs/.meta/sub/x", ".git/config", ".cache/out"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())

    def cli(self, code, action, *args):
        cmd = [sys.executable, "-I", "-S", dotlist.__file__, action, self.root]
        if action != "plan":
            cmd.append(self.output)
        result = subprocess.run(cmd + list(args), capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        if code:
            self.assertFalse(result.stdout)
        else:
            return json.loads(result.stdout)

    def test_expect_plan(self):
        plan = self.base / "plan.json"
        flags = ("--include", "docs/.meta/合同")
        plan.write_bytes(json.dumps(self.cli(0, "plan", *flags)).encode("utf-16"))
        checked = (*flags, "--expect-plan", plan)
        new = self.root / "debug.log"
        new.touch()
        self.cli(1, "pack", *checked)
        self.assertFalse(self.output.exists())
        new.unlink()
        self.cli(0, "pack", *checked)
        self.cli(0, "verify", *checked)
        self.cli(1, "verify", *checked, "--check-modes")

    def test_plan_modes(self):
        plan = self.base / "plan.json"
        plan.write_text(json.dumps(self.cli(0, "plan", "--executable", "a")))
        flags = ("--expect-plan", plan)
        self.cli(1, "pack", *flags, "--check-modes")
        self.cli(0, "pack", *flags, "--executable", "a")
        self.cli(0, "verify", *flags, "--executable", "a", "--exact")

    def test_bad_plans(self):
        plan = self.base / "plan.json"
        for text in ['{', '["a","a"]', '{"a":"100644","a":"100644"}', '[1]', '{"a":1}']:
            plan.write_text(text)
            self.cli(2, "pack", "--expect-plan", plan)
        self.cli(2, "plan", "--expect-plan", plan)
        self.cli(2, "pack", "--expect-plan", self.root / "a")
        self.assertFalse(self.output.exists())

    def test_selected_budget(self):
        flags = ("--max-input-bytes", "1", "--keep-empty")
        (self.root / "empty").mkdir()
        self.assertEqual(self.cli(0, "plan", *flags), ["a", "empty/"])
        self.cli(1, "pack", *flags, "--include", ".env")
        self.assertFalse(self.output.exists())
        self.cli(0, "pack", *flags)
        self.cli(1, "verify", "--max-input-bytes", "0")

    def test_zip_budget(self):
        self.cli(1, "pack", "--max-zip-bytes", "1")
        self.assertFalse(self.output.exists())
        self.cli(0, "pack")
        size = self.output.stat().st_size
        self.cli(1, "verify", "--max-zip-bytes", str(size - 1))
        self.cli(0, "verify", "--max-zip-bytes", str(size))
        self.output.unlink()
        self.cli(0, "pack", "--max-zip-bytes", str(size))

    def test_invalid_budget(self):
        self.cli(2, "plan", "--max-zip-bytes", "5")
        self.cli(2, "plan", "--max-input-bytes", "-1")
        self.cli(2, "pack", "--max-zip-bytes", "5MB")
        self.output.write_bytes(b"existing")
        self.cli(2, "pack", "--max-zip-bytes", "0")
        self.assertEqual(self.output.read_bytes(), b"existing")

    def test_exact(self):
        (self.root / "empty").mkdir()
        flags = ("--executable", "a", "--keep-empty", "--include", "docs/.marker")
        self.cli(0, "pack", *flags)
        original = self.output.read_bytes()
        self.cli(0, "verify", *flags, "--exact")
        self.cli(1, "verify", "--keep-empty", "--include", "docs/.marker", "--exact")
        self.assertEqual(self.output.read_bytes(), original)

    def test_comment(self):
        self.cli(0, "pack")
        with zipfile.ZipFile(self.output, "a") as z:
            z.comment = b"added"
        self.cli(0, "verify", "--check-modes")
        self.cli(1, "verify", "--exact")

    def test_trailing_bytes(self):
        self.cli(0, "pack")
        with self.output.open("ab") as stream:
            stream.write(b"extra")
        self.cli(0, "verify")
        self.cli(1, "verify", "--exact")

    def test_exact_only_for_verify(self):
        self.cli(2, "plan", "--exact")
        self.cli(2, "pack", "--exact")
        self.assertFalse(self.output.exists())

    def test_hidden_siblings(self):
        self.assertEqual(self.cli(0, "plan"), ["a"])
        args = ["--include", "docs/.meta/合同", "--include", "docs/.marker"]
        self.assertEqual(self.cli(0, "plan", *args), ["a", "docs/.marker", "docs/.meta/合同"])
        self.assertEqual(self.cli(0, "pack", *args), {"files": 3})
        self.cli(0, "verify", *args)
        self.cli(1, "verify")
        with zipfile.ZipFile(self.output) as archive:
            self.assertEqual(archive.namelist(), ["a", "docs/.marker", "docs/.meta/合同"])
            self.assertEqual(archive.read("docs/.meta/合同"), "docs/.meta/合同".encode())

    def test_bad_requests(self):
        for bad in (".missing", ".git/config", ".cache", "a", "docs/.meta/", ".cache/../a",
                    ".cache/*", "/.env", ".cache\\out", ".cache/NUL", "C:/.env", ".cache//out"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dotlist.select(self.root, [bad])

    def test_no_overwrite(self):
        self.output.write_bytes(b"original")
        self.cli(2, "pack")
        self.assertEqual(self.output.read_bytes(), b"original")

    def test_nested_archive(self):
        self.output = self.root / "output.zip"
        self.cli(2, "pack")
        self.assertFalse(self.output.exists())

    def test_wrong_bytes(self):
        (self.root / "a").write_bytes(b"1" * 300000)
        self.cli(0, "pack")
        (self.root / "a").write_bytes(b"1" * 299999 + b"2")
        self.cli(1, "verify")

    def test_duplicate(self):
        with warnings.catch_warnings(), zipfile.ZipFile(self.output, "w") as z:
            warnings.simplefilter("ignore", UserWarning)
            z.writestr("a", b"a")
            z.writestr("a", b"a")
        self.cli(1, "verify")

    def test_link_entry(self):
        info = zipfile.ZipInfo("a")
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        with zipfile.ZipFile(self.output, "w") as z:
            z.writestr(info, b"a")
        self.cli(1, "verify")

    def test_link_source(self):
        with patch.object(dotlist.stat, "S_ISLNK", side_effect=[False, True]):
            with self.assertRaisesRegex(ValueError, "Link"):
                dotlist.select(self.root, [])

    def test_damaged(self):
        self.output.write_bytes(b"not a zip")
        self.cli(2, "verify")

    def test_explicit_executables(self):
        (self.root / "logs").mkdir()
        (self.root / "data").touch()
        opts = ["--include", "docs/.marker", "--keep-empty"]
        args = opts + ["--executable", "a", "--executable", "docs/.marker"]
        self.assertEqual(self.cli(0, "plan", *args),
                         {"a": "100755", "data": "100644", "docs/.marker": "100755", "logs/": "040755"})
        self.cli(0, "pack", *args)
        self.cli(0, "verify", *args)
        self.cli(0, "verify", *opts)
        self.cli(1, "verify", *opts, "--check-modes")
        self.cli(1, "verify", *args[:-2])
        self.cli(1, "verify", *args, "--executable", "data")

    def test_mode_never_adds_files(self):
        (self.root / "logs").mkdir()
        for name in (".env", "logs/", "missing", "A", "../a"):
            self.cli(2, "pack", "--keep-empty", "--executable", name)
            self.assertFalse(self.output.exists())

    def test_mode_metadata(self):
        for system, mode in [(0, 0o100755), (3, 0o104755), (3, 0o100777), (3, 0o100644)]:
            info = zipfile.ZipInfo("a")
            info.create_system = system
            info.external_attr = mode << 16
            with zipfile.ZipFile(self.output, "w") as z:
                z.writestr(info, b"a")
            self.cli(0, "verify")
            self.cli(1, "verify", "--executable", "a")
        self.cli(0, "verify", "--check-modes")

    def test_empty(self):
        (self.root / "a").unlink()
        self.cli(2, "pack")
        self.assertFalse(self.output.exists())

    def test_empty_leaf(self):
        (self.root / "run/cache").mkdir(parents=True)
        (self.root / ".private").mkdir()
        (self.root / "docs/.meta/empty").mkdir()
        args = "--keep-empty", "--include", "docs/.meta/other"
        self.assertEqual(self.cli(0, "plan", *args), ["a", "docs/.meta/other", "run/cache/"])
        self.assertEqual(self.cli(0, "pack", *args), {"files": 2, "empty_directories": 1})
        self.cli(0, "verify", *args)
        self.cli(1, "verify", *args[1:])
        (self.root / "run/cache/.private").touch()
        self.cli(1, "verify", *args)

    def test_directories_only(self):
        (self.root / "a").unlink()
        (self.root / "empty").mkdir()
        self.cli(2, "plan")
        self.assertEqual(self.cli(0, "pack", "--keep-empty"), {"files": 0, "empty_directories": 1})
        with zipfile.ZipFile(self.output) as archive:
            self.assertEqual(archive.namelist(), ["empty/"])
            self.assertTrue(archive.getinfo("empty/").is_dir())

    def test_invalid_directory(self):
        (self.root / "empty").mkdir()
        for mode, data in [(0o120777, b""), (0o40755, b"x")]:
            info = zipfile.ZipInfo("empty/")
            info.create_system = 3
            info.external_attr = mode << 16
            with zipfile.ZipFile(self.output, "w") as z:
                z.writestr("a", b"a")
                z.writestr(info, data)
            self.cli(1, "verify", "--keep-empty")

    def test_readback_failure(self):
        with patch.object(dotlist, "matches", return_value=False):
            with self.assertRaises(ValueError):
                dotlist.pack(self.output, dotlist.select(self.root, []))
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
