"""Test the Mac integration coordinator without starting any runtimes."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import verify_mac as mac


class Coordinator(unittest.TestCase):
    def test_reject_remote_or_unrelated_endpoint(self):
        expected = Mock()
        expected.is_socket.return_value = True
        for host in ["tcp://example.invalid:2375", "ssh://host", "unix://relative", "unix:///dev/null"]:
            with self.assertRaises(ValueError):
                mac.verify_endpoint(host, expected)

    def test_expected_socket(self):
        with patch.object(Path, "is_socket", return_value=True), patch.object(Path, "samefile", return_value=True):
            self.assertEqual(mac.verify_endpoint("unix:///tmp/sock", Path("/tmp/sock")), Path("/tmp/sock"))

    def test_order(self):
        with patch.object(mac, "output", return_value="initial"):
            step = Mock()
            mac.exercise(step)
            self.assertEqual(step.call_args_list, [
                call("apple lifecycle 1", "scripts/live.sh", "apple"),
                call("apple lifecycle 2", "scripts/live.sh", "apple"),
                call("orb lifecycle 1", "scripts/live.sh", "orb"),
                call("orb lifecycle 2", "scripts/live.sh", "orb"),
                call("OrbStack Compose", "scripts/compose-live.sh")])

    def test_context_drift(self):
        with patch.object(mac, "output", side_effect=["initial", "changed"]):
            with self.assertRaisesRegex(ValueError, "context changed"):
                mac.exercise(Mock())

    def test_failed_step_is_recorded_without_output(self):
        import json
        with tempfile.TemporaryDirectory() as root, patch.object(mac.tempfile, "mkdtemp", return_value=root), \
                patch.object(mac, "preflight", return_value=Path("/tmp/sock")), \
                patch.object(mac.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "fixture", output="private")):
            self.assertEqual(mac.main(), 1)
            data = (Path(root) / "checks.json").read_text()
            self.assertNotIn("private", data)
            report = json.loads(data)
            self.assertEqual(report["checks"][0]["status"], "incomplete")
            self.assertFalse(report["production_approved"])


if __name__ == "__main__":
    unittest.main()
