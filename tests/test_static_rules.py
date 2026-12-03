import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from static_rules import is_public_path  # noqa: E402


class StaticRules(unittest.TestCase):
    def test_site_files_are_public(self):
        for path in ["", "index.html", "claim.html", "app.js", "api.js", "styles.css",
                     "claims/engine.js", "terms/demo_models.json", "terms/reference_terms.json"]:
            with self.subTest(path=path):
                self.assertTrue(is_public_path(path))

    def test_database_code_and_service_files_are_closed(self):
        for path in ["data/policies.sqlite3", "server.py", "claims/engine.py", "claims/service.py",
                     "static_rules.py", "requirements.txt", "README.md", "BACKLOG.md",
                     ".git/config", ".gitignore", ".venv/pyvenv.cfg", "tests/test_payout.py",
                     "eval/payout_cases.json", "docs/policy-calc.md", "docs/policy-calc-workbook.xlsx"]:
            with self.subTest(path=path):
                self.assertFalse(is_public_path(path))

    def test_tricks_do_not_help(self):
        for path in ["../server.py", "terms/../server.py", "Data/policies.sqlite3", "TERMS/x.PY", "data\\policies.sqlite3", "terms/.env"]:
            with self.subTest(path=path):
                self.assertFalse(is_public_path(path))


if __name__ == "__main__":
    unittest.main()
