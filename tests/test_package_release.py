import gzip
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "package_release.py"
RELEASE = "kaikki-v20260909"
sys.path.insert(0, str(SCRIPT.parent))
import package_release
from dictionary_format import DATABASE_FORMAT_VERSION


def create_database(path: Path, word: str) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(f"PRAGMA user_version = {DATABASE_FORMAT_VERSION}")
        connection.execute("CREATE TABLE fixture (word TEXT NOT NULL)")
        connection.execute("INSERT INTO fixture VALUES (?)", (word,))


class PackageReleaseTest(unittest.TestCase):
    def test_publish_failure_restores_old_archives_and_manifest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            old_archives = {}
            for lang in ("en", "de", "tr"):
                directory = root / "out" / lang
                directory.mkdir(parents=True)
                for source in ("", "_espeak"):
                    database = directory / f"{lang}{source}_{RELEASE}.db"
                    create_database(database, f"{lang}{source}")
                    archive = Path(f"{database}.gz")
                    old_archives[archive] = f"old {lang}{source}".encode()
                    archive.write_bytes(old_archives[archive])
            manifest = root / "out" / "SHA256SUMS"
            manifest.write_text("old manifest\n", encoding="ascii")
            # Include a newly-created destination and an overwritten one in
            # the rollback before the third replacement fails.
            new_archive, _, failing_archive = sorted(old_archives)[:3]
            new_archive.unlink()
            del old_archives[new_archive]
            real_replace = os.replace
            failed = False

            def fail_publish(source, destination):
                nonlocal failed
                if Path(destination) == failing_archive and not failed:
                    failed = True
                    raise OSError("publish failed")
                return real_replace(source, destination)

            with mock.patch.object(package_release, "PROJECT_DIR", root), \
                 mock.patch.object(sys, "argv", [str(SCRIPT), "--release-version", RELEASE]), \
                 mock.patch.object(os, "replace", side_effect=fail_publish):
                with self.assertRaisesRegex(OSError, "publish failed"):
                    package_release.main()

            self.assertTrue(failed)
            self.assertFalse(new_archive.exists())
            self.assertEqual(manifest.read_text(encoding="ascii"), "old manifest\n")
            for archive, previous in old_archives.items():
                self.assertEqual(archive.read_bytes(), previous)
            self.assertEqual(list((root / "out").rglob("*.part")), [])

    def test_packages_six_databases_and_writes_matching_manifest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            scripts = root / "scripts"
            scripts.mkdir()
            shutil.copy2(SCRIPT, scripts / SCRIPT.name)
            shutil.copy2(SCRIPT.with_name("build_reports.py"), scripts)
            shutil.copy2(SCRIPT.with_name("dictionary_format.py"), scripts)
            for lang in ("en", "de", "tr"):
                directory = root / "out" / lang
                directory.mkdir(parents=True)
                for source in ("", "_espeak"):
                    database = directory / f"{lang}{source}_{RELEASE}.db"
                    create_database(database, f"{lang}{source}")

            command = [sys.executable, str(scripts / SCRIPT.name), "--release-version", RELEASE]
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=True,
                cwd=temp_dir,
            )
            self.assertIn("SHA256SUMS", result.stderr)
            expected_lines = []
            for database in (root / "out").glob("*/*.db"):
                archive = database.with_name(database.name + ".gz")
                self.assertEqual(gzip.decompress(archive.read_bytes()), database.read_bytes())
                self.assertEqual(archive.read_bytes()[4:8], b"\0\0\0\0")
                expected_lines.append(
                    f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  "
                    f"{archive.relative_to(root / 'out')}"
                )
            self.assertEqual(
                (root / "out" / "SHA256SUMS").read_text(encoding="ascii").splitlines(),
                sorted(expected_lines, key=lambda line: line.split("  ", 1)[1]),
            )

            published = [*sorted((root / "out").glob("*/*.db.gz")), root / "out" / "SHA256SUMS"]
            original_bytes = {path: path.read_bytes() for path in published}
            database = root / "out" / "tr" / f"tr_espeak_{RELEASE}.db"
            for version in (0, DATABASE_FORMAT_VERSION - 1, DATABASE_FORMAT_VERSION + 1):
                with self.subTest(version=version):
                    with closing(sqlite3.connect(database)) as connection:
                        connection.execute(f"PRAGMA user_version = {version}")
                    rejected = subprocess.run(command, capture_output=True, text=True, cwd=temp_dir)
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertIn(database.name, rejected.stderr)
                    self.assertIn(
                        f"incompatible dictionary format {version}; expected {DATABASE_FORMAT_VERSION}",
                        rejected.stderr,
                    )
                    self.assertNotIn("Compressing", rejected.stderr)
                    self.assertEqual({path: path.read_bytes() for path in published}, original_bytes)

    def test_missing_database_preserves_existing_archive(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            scripts = root / "scripts"
            scripts.mkdir()
            shutil.copy2(SCRIPT, scripts / SCRIPT.name)
            shutil.copy2(SCRIPT.with_name("build_reports.py"), scripts)
            shutil.copy2(SCRIPT.with_name("dictionary_format.py"), scripts)
            directory = root / "out" / "en"
            directory.mkdir(parents=True)
            archive = directory / f"en_{RELEASE}.db.gz"
            archive.write_bytes(b"previous archive")
            manifest = root / "out" / "SHA256SUMS"
            manifest.write_text("previous manifest\n", encoding="ascii")
            result = subprocess.run(
                [sys.executable, str(scripts / SCRIPT.name), "--release-version", RELEASE],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("missing or empty databases", result.stderr)
            self.assertEqual(archive.read_bytes(), b"previous archive")
            self.assertEqual(manifest.read_text(encoding="ascii"), "previous manifest\n")


if __name__ == "__main__":
    unittest.main()
