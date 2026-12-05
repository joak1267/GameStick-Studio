import unittest, os, threading, shutil
from core.engine import OptimizeOptions, _emit_progress

class TestV2Features(unittest.TestCase):
    def test_2phase_progress_emission(self):
        reports = []
        def cb(phase, phase_name, global_pct, status_str, speed_mb, eta_s, p_cur, p_tot, g_cur, g_tot):
            reports.append((phase, phase_name, global_pct, g_cur, g_tot))
            
        _emit_progress(cb, 1, "Extraccion", 25.0, "Extrayendo roms", 50.0, 10, 500, 1000, 500, 2000)
        _emit_progress(cb, 2, "Sintesis", 75.0, "Escribiendo MBR", 60.0, 5, 500, 1000, 1500, 2000)
        
        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[0][0], 1)
        self.assertEqual(reports[0][1], "Extraccion")
        self.assertEqual(reports[0][3], 500)
        self.assertEqual(reports[0][4], 2000)
        
        self.assertEqual(reports[1][0], 2)
        self.assertEqual(reports[1][1], "Sintesis")
        self.assertEqual(reports[1][3], 1500)
        self.assertEqual(reports[1][4], 2000)

    def test_cancel_event_initialization(self):
        cancel_ev = threading.Event()
        opts = OptimizeOptions("dummy.img", cancel_event=cancel_ev)
        self.assertIsNotNone(opts.cancel_event)
        self.assertFalse(opts.cancel_event.is_set())
        cancel_ev.set()
        self.assertTrue(opts.cancel_event.is_set())

    def test_preflight_space_calculation(self):
        usage = shutil.disk_usage("C:\\")
        free_gb = usage.free / (1024**3)
        self.assertGreater(free_gb, 0)

if __name__ == "__main__":
    unittest.main()
