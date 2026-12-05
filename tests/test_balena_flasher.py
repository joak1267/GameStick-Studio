import gzip
import hashlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from core.errors import VerificationError
from core.flasher import (
    PhysicalDrive,
    WriteHashManifest,
    flash_image_to_multiple_drives,
    verify_drive_with_manifest,
)


class TestBalenaLevelFlasher(unittest.TestCase):
    def test_verify_drive_with_manifest_success(self):
        chunk1 = b"A" * 1024
        chunk2 = b"B" * 1024
        full = chunk1 + chunk2

        manifest = WriteHashManifest(
            total_bytes=len(full),
            global_sha256=hashlib.sha256(full).hexdigest(),
            chunk_hashes=[
                (0, 1024, hashlib.sha256(chunk1).hexdigest()),
                (1024, 1024, hashlib.sha256(chunk2).hexdigest()),
            ],
        )

        mock_sd = io.BytesIO(full)
        sha = verify_drive_with_manifest(mock_sd, manifest)
        self.assertEqual(sha, manifest.global_sha256)

    def test_verify_drive_with_manifest_detects_corrupted_sector(self):
        chunk1 = b"A" * 1024
        chunk2 = b"B" * 1024
        full = chunk1 + chunk2

        manifest = WriteHashManifest(
            total_bytes=len(full),
            global_sha256=hashlib.sha256(full).hexdigest(),
            chunk_hashes=[
                (0, 1024, hashlib.sha256(chunk1).hexdigest()),
                (1024, 1024, hashlib.sha256(chunk2).hexdigest()),
            ],
        )

        # Corromper 1 byte en el segundo bloque (sector 2)
        corrupted = bytearray(full)
        corrupted[1024] ^= 0xFF
        mock_sd = io.BytesIO(bytes(corrupted))

        with self.assertRaises(VerificationError) as ctx:
            verify_drive_with_manifest(mock_sd, manifest)
        self.assertIn("sector 2", str(ctx.exception))

    def test_multi_drive_flashing_isolates_errors_per_drive(self):
        with tempfile.TemporaryDirectory() as tmp:
            gz_img = os.path.join(tmp, "test.img.gz")
            with gzip.open(gz_img, "wb") as f:
                f.write(b"\x55" * 1024)

            def fake_flash(image_path, drive_index, verify=True, progress_callback=None, cancel_event=None):
                if drive_index == 2:
                    raise VerificationError("Sector 10 corrupto en SD #2")
                return f"sha-ok-{drive_index}"

            with patch("core.flasher.flash_image_to_drive", side_effect=fake_flash):
                res = flash_image_to_multiple_drives(gz_img, [1, 2, 3], verify=True)

            self.assertTrue(res[1]["success"])
            self.assertEqual(res[1]["result"], "sha-ok-1")
            self.assertFalse(res[2]["success"])
            self.assertIn("Sector 10 corrupto", res[2]["error"])
            self.assertTrue(res[3]["success"])
            self.assertEqual(res[3]["result"], "sha-ok-3")


if __name__ == "__main__":
    unittest.main()
