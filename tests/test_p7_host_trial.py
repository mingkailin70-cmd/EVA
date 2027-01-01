from pathlib import Path
import tempfile
import json
import unittest
from qa.p7_host_trial import DIGEST, pending


class HostResume(unittest.TestCase):
    def test_pair_independence_and_partial_group(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            output = folder/"pilot-test"
            output.mkdir()
            path = output/"host.jsonl"
            matrix = {"one":(False,[1,2]),"two":(True,[3])}
            model = "neutrino-2"
            header = dict(model=model,revision="A",matrix=DIGEST)
            def write(*turns):
                rows = [header]+[dict(group="one",turn=t,model=model) for t in turns]
                path.write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf8")
            write(0)
            with self.assertRaises(RuntimeError):
                pending(folder,model,"A",matrix)
            write(0,1)
            self.assertEqual(pending(folder,model,"A",matrix),["two"])
            self.assertEqual(pending(folder,"qwen","A",matrix),list(matrix))
            self.assertEqual(pending(folder,model,"B",matrix),list(matrix))
            write(0,0)
            with self.assertRaises(RuntimeError):
                pending(folder,model,"A",matrix)
