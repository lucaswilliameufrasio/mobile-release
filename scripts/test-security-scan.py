import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("scanner", Path(__file__).with_name("security-scan.py"))
scanner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scanner)


class SecurityScan(unittest.TestCase):
    def test_wrong_sha(self):
        with self.assertRaises(ValueError):
            scanner.snapshot(".", "main", Path("."))

    def test_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(scanner, "snapshot"), patch("subprocess.run", side_effect=FileNotFoundError):
                self.assertEqual(scanner.main(directory, "a" * 40), 1)

    def test_real_tools(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)

            def git(*args):
                return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()

            git("init", "-q")
            workflows = repo / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "build.yml").write_text(
                "name: Build\non: push\npermissions: {}\njobs:\n  test:\n"
                "    runs-on: ubuntu-latest\n    steps:\n      - run: echo test\n")
            (repo / "requirements.txt").write_text("requests==2.0.0\n")
            (repo / "build.gradle.kts").write_text('println(System.getenv("MOBILE_RELEASE_ANDROID_KEY_PASSWORD"))\n')
            (repo / "project.pbxproj").write_text('shellScript = "printenv | sort";\n')
            git("add", ".")
            git("-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
            with patch("builtins.print") as report:
                self.assertEqual(scanner.main(directory, git("rev-parse", "HEAD")), 1)
            output = str(report.call_args_list)
            self.assertIn("Semgrep: BLOCK", output)
            self.assertIn("project.pbxproj", output)
            self.assertIn("build.gradle.kts", output)
            self.assertIn("OSV: BLOCK", output)
            self.assertNotIn("ERROR", output)
            self.assertNotIn("KEY_PASSWORD", output)


if __name__ == "__main__":
    unittest.main()
