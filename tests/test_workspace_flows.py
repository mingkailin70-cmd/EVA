"""Keep each HTTP server and its disposable DB globals in a separate process."""
from pathlib import Path
import subprocess
import sys
import unittest


class WorkspaceFlows(unittest.TestCase):
    def run_flow(self, module):
        completed = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", module],
                                   cwd=Path(__file__).resolve().parents[1],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout.decode("utf8", "replace")[-1800:])

    def test_workspace_http_notice(self):
        self.run_flow("qa.verify_notice_workspace")

    def test_chat_http_scope(self):
        self.run_flow("qa.verify_scope_revision")

    def test_chat_project_and_search(self):
        self.run_flow("qa.verify_chat_tools")
