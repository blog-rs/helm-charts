"""Check monitoring credential generation without a Kubernetes connection."""

import io
import pathlib
import tempfile
import unittest
from unittest import mock

import monitoring_credentials as credentials


class SecretFilesTest(unittest.TestCase):
    """Never use real or printed passwords in chart tests."""

    def test_private_and_no_overwrite(self):
        """Protect files, separate passwords and reject an existing path."""
        with tempfile.TemporaryDirectory() as path:
            folder = pathlib.Path(path) / "private"
            with mock.patch.object(
                credentials.subprocess,
                "check_output",
                return_value=b"monitor:$2y$hash\n",
            ):
                credentials.write_files(folder, b"metrics-fixture")
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            pairs = {f.name: f.read_bytes() for f in folder.iterdir()}
            self.assertEqual(len(pairs), 7)
            self.assertEqual(pairs["metrics-token"], b"metrics-fixture")
            self.assertNotEqual(
                pairs["prometheus-password"], pairs["alertmanager-password"]
            )
            for f in folder.iterdir():
                self.assertEqual(f.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                credentials.write_files(folder, None)

    def test_metrics_input(self):
        """Accept only a single Kubernetes Secret data field, never empty."""
        self.assertEqual(
            credentials.read_metrics(io.BytesIO(b"dGVzdA==\n")), b"test"
        )
        for sample in (b"", b"%%%wrong", b"Cg==", b"YWJjCmRlZg=="):
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                credentials.read_metrics(io.BytesIO(sample))
