import unittest
from core.win32_raw_io import (
    FILE_FLAG_NO_BUFFERING,
    FILE_FLAG_WRITE_THROUGH,
    FSCTL_DISMOUNT_VOLUME,
    FSCTL_LOCK_VOLUME,
    IOCTL_STORAGE_EJECT_MEDIA,
    VolumeLockGuard,
    is_admin,
    parse_safe_volume_letters,
)


class TestWin32RawIO(unittest.TestCase):
    def test_win32_constants_match_spec(self):
        self.assertEqual(FILE_FLAG_NO_BUFFERING, 0x20000000)
        self.assertEqual(FILE_FLAG_WRITE_THROUGH, 0x80000000)
        self.assertEqual(FSCTL_LOCK_VOLUME, 0x00090018)
        self.assertEqual(FSCTL_DISMOUNT_VOLUME, 0x00090020)
        self.assertEqual(IOCTL_STORAGE_EJECT_MEDIA, 0x002D4808)

    def test_parse_safe_volume_letters_blocks_c_and_d(self):
        self.assertEqual(parse_safe_volume_letters("C:, D:, E:, f, E"), ["E", "F"])
        self.assertEqual(parse_safe_volume_letters("C,D"), [])
        self.assertEqual(parse_safe_volume_letters(""), [])

    def test_volume_lock_guard_skips_protected_letters(self):
        with VolumeLockGuard("C:, D:") as guard:
            self.assertEqual(guard.letters, [])

    def test_is_admin_returns_bool(self):
        self.assertIsInstance(is_admin(), bool)


if __name__ == "__main__":
    unittest.main()
