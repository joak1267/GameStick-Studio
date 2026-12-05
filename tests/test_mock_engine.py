import unittest, os, struct, tempfile, shutil, io, hashlib
from core.detector import detect_board
from core.flasher import list_removable_drives, verify_drive_data, VerificationError

class TestGameStickStudio(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_mbr_detection(self):
        mock_mbr_path = os.path.join(self.temp_dir, 'mock_mbr.img')
        with open(mock_mbr_path, 'wb') as f:
            mbr = bytearray(512)
            struct.pack_into('<BBBBBBBBII', mbr, 0x1BE, 0, 0, 0, 0, 0x0C, 0, 0, 0, 32768, 100000)
            mbr[510:512] = b'\x55\xAA'
            f.write(mbr)
            f.write(bytearray(32768 * 512))
            bs = bytearray(512)
            bs[82:90] = b'FAT32   '
            f.write(bs)

        bi = detect_board(mock_mbr_path)
        self.assertEqual(bi.partition_scheme, 'MBR')
        self.assertEqual(bi.userdata_fs_type, 'FAT32')
        self.assertEqual(bi.userdata_start_lba, 32768)

    def test_gpt_detection(self):
        mock_gpt_path = os.path.join(self.temp_dir, 'mock_gpt.img')
        with open(mock_gpt_path, 'wb') as f:
            f.write(bytearray(512))
            gpt_hdr = bytearray(512)
            gpt_hdr[:8] = b'EFI PART'
            struct.pack_into('<QII', gpt_hdr, 72, 2, 4, 128)
            f.write(gpt_hdr)
            part_entries = bytearray(4 * 128)
            part_entries[0:16] = b'\xA2\xA0\xD0\xEB\xE5\xB9\x33\x44\x87\xC0\x68\xB6\xB7\x26\x99\xC7' 
            struct.pack_into('<Q', part_entries, 32, 165888)
            name_bytes = 'userdata'.encode('utf-16le')
            part_entries[56:56+len(name_bytes)] = name_bytes
            f.write(part_entries)
            f.seek(165888 * 512)
            bs = bytearray(512)
            bs[3:11] = b'EXFAT   '
            f.write(bs)

        bi = detect_board(mock_gpt_path)
        self.assertEqual(bi.partition_scheme, 'GPT')
        self.assertEqual(bi.userdata_start_lba, 165888)
        self.assertEqual(bi.database_type, 'sqlite_db')

    def test_drive_safeguards(self):
        drives = list_removable_drives()
        for d in drives:
            if d.is_safe_target:
                self.assertNotIn('C', d.drive_letter.upper())
                self.assertNotIn('D', d.drive_letter.upper())

    def test_native_verification_success(self):
        data = os.urandom(2 * 1024 * 1024)
        f_src = io.BytesIO(data)
        f_tgt = io.BytesIO(data)
        sha = verify_drive_data(f_src, f_tgt, len(data))
        self.assertEqual(sha, hashlib.sha256(data).hexdigest())

    def test_native_verification_detects_bad_sector(self):
        data = bytearray(1024 * 1024)
        data_corrupt = bytearray(data)
        data_corrupt[512 * 3] = 0xAA # Error en sector 3
        f_src = io.BytesIO(data)
        f_tgt = io.BytesIO(data_corrupt)
        with self.assertRaises(VerificationError) as ctx:
            verify_drive_data(f_src, f_tgt, len(data))
        self.assertIn("sector 3", str(ctx.exception))

if __name__ == '__main__':
    unittest.main()
