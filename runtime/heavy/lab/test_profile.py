import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from build_profile import analyze


class ProfileTests(unittest.TestCase):
    def test_duplicates_and_redaction(self):
        log="""#4 [large  2/3] RUN example --secret confidential
#4 DONE 0.0s
#4 [large  2/3] RUN example --secret confidential
#4 DONE 9.8s
#6 [second 1/1] RUN make
#6 DONE 3.0s
#7 [final 1/1] RUN incomplete"""
        profile=analyze(log.splitlines())
        self.assertEqual([step["seconds"] for step in profile["steps"]],[9.8,3.0])
        self.assertNotIn("confidential",str(profile))

    def test_counters(self):
        log="""BS_CPU 0 0 0 0 0 0 0 0
BS_MEM_KB 102400
BS_SAMPLE 1
BS_RX 0
BS_CPU 50 0 0 30 10 0 0 10
BS_MEM_KB 51200
BS_SAMPLE 6
BS_RX 15000000
BS_NETWORK_RX_BYTES=15123456"""
        profile=analyze(log.splitlines())
        self.assertEqual(profile["network_rx_bytes"],15123456)
        self.assertEqual(profile["intervals"],[dict(end_s=6.0,duration_s=5.0,busy_pct=50.0,
            io_wait_pct=10.0,available_mib=50,rx_MB_s=3.0)])

if __name__=="__main__":
    unittest.main()
