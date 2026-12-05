import bz2
import gzip
import lzma
import os
import tempfile
import unittest
import zipfile

from core.image_stream import (
    SECTOR_SIZE,
    StreamingImageSource,
    align_to_sector,
    detect_image_format,
)


class TestImageStream(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        # 2000 bytes (no múltiplo de 512 para probar alineación)
        self.payload = os.urandom(2000)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _path(self, name: str) -> str:
        return os.path.join(self.tmp_dir.name, name)

    def test_align_to_sector(self):
        self.assertEqual(len(align_to_sector(b"A" * 512)), 512)
        aligned = align_to_sector(b"A" * 10)
        self.assertEqual(len(aligned), SECTOR_SIZE)
        self.assertTrue(aligned.startswith(b"A" * 10))
        self.assertEqual(aligned[10:], b"\x00" * (SECTOR_SIZE - 10))

    def test_raw_image_streaming_and_alignment(self):
        p = self._path("test.img")
        with open(p, "wb") as f:
            f.write(self.payload)

        self.assertEqual(detect_image_format(p), "raw")
        with StreamingImageSource(p) as src:
            self.assertEqual(src.estimated_uncompressed_size, len(self.payload))
            chunks = list(src.iter_chunks(chunk_size=1024, sector_align=True))

        self.assertEqual(len(chunks), 2)
        self.assertEqual(len(chunks[0][0]), 1024)
        self.assertEqual(chunks[0][1], 1024)
        # Segundo chunk: 976 bytes raw -> alineado a 1024
        self.assertEqual(chunks[1][1], 976)
        self.assertEqual(len(chunks[1][0]), 1024)
        reconstructed = chunks[0][0] + chunks[1][0][: chunks[1][1]]
        self.assertEqual(reconstructed, self.payload)

    def test_gzip_xz_bz2_zip_streaming(self):
        # GZIP
        p_gz = self._path("game.img.gz")
        with gzip.open(p_gz, "wb") as f:
            f.write(self.payload)
        self.assertEqual(detect_image_format(p_gz), "gzip")

        # XZ
        p_xz = self._path("game.img.xz")
        with lzma.open(p_xz, "wb") as f:
            f.write(self.payload)
        self.assertEqual(detect_image_format(p_xz), "xz")

        # BZ2
        p_bz2 = self._path("game.img.bz2")
        with bz2.open(p_bz2, "wb") as f:
            f.write(self.payload)
        self.assertEqual(detect_image_format(p_bz2), "bz2")

        # ZIP
        p_zip = self._path("game_pack.zip")
        with zipfile.ZipFile(p_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("readme.txt", "info")
            zf.writestr("firmware.img", self.payload)
        self.assertEqual(detect_image_format(p_zip), "zip")

        for path in (p_gz, p_xz, p_bz2, p_zip):
            with StreamingImageSource(path) as src:
                out = bytearray()
                for chunk, raw_len in src.iter_chunks(chunk_size=1024, sector_align=True):
                    self.assertEqual(len(chunk) % SECTOR_SIZE, 0)
                    out.extend(chunk[:raw_len])
                self.assertEqual(bytes(out), self.payload)


if __name__ == "__main__":
    unittest.main()
