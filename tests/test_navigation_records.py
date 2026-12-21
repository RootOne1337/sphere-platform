"""The published catalog is complete, searchable and reproducible."""

import tempfile
import unittest
from pathlib import Path

from scripts import navigation_records as catalog


class RecordTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def report(self, key="NAV-20261221-041", title="Ночь и туман", priority="P1", body=""):
        path = self.root / f"{key}-test.md"
        path.write_text(f"# {key} · {title}\n\nДата · {priority}\n\n{body}", encoding="utf-8")
        return catalog.parse(path)

    def test_published_register_covers_tracked_documents(self):
        actual = (catalog.ROOT / catalog.FOLDER / "INDEX.md").read_text(encoding="utf-8")
        self.assertEqual(catalog.render(catalog.records()), actual)

    def test_duplicate_ids_cannot_overwrite_history(self):
        row = self.report()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            catalog.render([row, row])

    def test_invalid_calendar_dates_and_missing_retention_fail(self):
        with self.assertRaises(ValueError):
            self.report("NAV-20260229-001")
        with self.assertRaisesRegex(ValueError, "retention"):
            self.report(priority="")

    def test_file_name_must_agree_with_the_title(self):
        path = self.root / "NAV-20261221-041-wrong.md"
        path.write_text("# NAV-20261221-042 · Wrong ID\n\nP1", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "mismatched"):
            catalog.parse(path)

    def test_search_requires_all_fragments_and_prefers_titles(self):
        first = self.report()
        second = self.report("NAV-20261221-042", title="Камера", body="Ночью в тумане")
        unrelated = self.report("NAV-20261221-043", title="Ночь")
        entries = [unrelated, second, first]
        self.assertEqual(catalog.search(entries, "ТУМАН ноч"), [first, second])
        self.assertEqual(catalog.search(entries, first.key), [first])
        self.assertEqual(catalog.search(entries, "туман посадка"), [])
        with self.assertRaises(ValueError):
            catalog.search(entries, " ")


if __name__ == "__main__":
    unittest.main()
