"""The experimental planner must leave the input tree untouched and reject unsafe shapes."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class PipelineTests(unittest.TestCase):
    def run_case(self, text, success):
        with tempfile.TemporaryDirectory() as tmp:
            src=Path(tmp)/"app"
            src.mkdir()
            (src/"Dockerfile").write_text(text)
            dst=Path(tmp)/"trial"
            result=subprocess.run([sys.executable,Path(__file__).with_name("go-pipeline.py"),src,dst,
                                   "--start-at","RUN go build"],capture_output=True)
            self.assertEqual((src/"Dockerfile").read_text(),text)
            self.assertEqual(result.returncode==0,success,result.stderr)
            if success:
                plan=(dst/"Dockerfile").read_text()
                self.assertIn("go mod download",plan)
                self.assertIn('wait "$fetch"',plan)
                self.assertIn("go build ./cmd/server",plan)
            else:
                self.assertFalse(dst.exists())

    def test_ordinary_go_stage(self):
        self.run_case("FROM golang AS build\nWORKDIR /app\nRUN go mod download\nCOPY . .\nRUN go build ./cmd/server\nFROM scratch\n",True)

    def test_final_stage(self):
        self.run_case("FROM golang\nRUN go mod download\nRUN go build .\n",False)

    def test_cross_stage(self):
        self.run_case("FROM golang\nRUN go mod download\nFROM alpine\nRUN go build .\nFROM scratch\n",False)

    def test_ambiguous(self):
        self.run_case("FROM golang\nRUN go mod download\nRUN go build .\nRUN go build ./tool\nFROM scratch\n",False)


if __name__=="__main__":
    unittest.main()
