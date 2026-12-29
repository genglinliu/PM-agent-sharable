"""Execute the shipped UI script against a minimal offline DOM."""
import shutil
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("node"), "Node.js required for UI script regression")
class WorkspaceWebTests(unittest.TestCase):
    def test_user_workspace_feedback_permissions_and_isolation(self):
        repo = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [shutil.which("node"), str(repo / "tests/workspace_web_regression.cjs"),
             str(repo / "src/prospective_control/human_workspace/web/index.html")],
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_finance_chart_styles_and_inspection(self):
        repo = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [shutil.which("node"), str(repo / "tests/finance_chart_regression.cjs"),
             str(repo / "src/prospective_control/human_workspace/web/finance-chart.js")],
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
