import unittest
from core.profiles import load_board_profiles


class TestBoardProfiles(unittest.TestCase):
    def test_load_default_profiles(self):
        profiles = load_board_profiles()
        self.assertGreaterEqual(len(profiles), 3)
        ids = {p["id"] for p in profiles}
        self.assertIn("allwinner_mbr_classic", ids)
        self.assertIn("rockchip_gpt_modern", ids)
        self.assertIn("r39_max_arkos", ids)


if __name__ == "__main__":
    unittest.main()
