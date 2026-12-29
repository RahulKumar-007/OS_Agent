"""
Test Suite: File Search Capability
Tests search_files tool using an isolated temporary directory fixture.
"""

import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tools.file_tools import SearchFilesTool


class TestFileSearch(unittest.TestCase):
    def setUp(self):
        self.tool = SearchFilesTool()
        self._temp = tempfile.TemporaryDirectory()
        self.test_base = self._temp.name

        os.makedirs(os.path.join(self.test_base, "Pic"), exist_ok=True)
        os.makedirs(os.path.join(self.test_base, "Books", "Pinnacle"), exist_ok=True)

        with open(os.path.join(self.test_base, "Offer_Letter.pdf"), "w") as f:
            f.write("PDF")
        with open(os.path.join(self.test_base, "week_01.pdf"), "w") as f:
            f.write("PDF")
        with open(os.path.join(self.test_base, "Pic", "photo.jpg"), "w") as f:
            f.write("JPG")
        with open(os.path.join(self.test_base, "Books", "Pinnacle", "Pinnacle_Book.pdf"), "w") as f:
            f.write("PDF")

    def tearDown(self):
        self._temp.cleanup()

    def test_search_pdf_files(self):
        """Search all PDF files recursively in temp fixture."""
        result = asyncio.run(
            self.tool.execute({"path": self.test_base, "pattern": "**/*.pdf"})
        )
        self.assertTrue(result.success)
        found_names = {item["name"] for item in (result.data or [])}
        self.assertIn("Offer_Letter.pdf", found_names)
        self.assertIn("week_01.pdf", found_names)
        self.assertIn("Pinnacle_Book.pdf", found_names)

    def test_search_with_keyword(self):
        """Search PDF files with 'week' keyword."""
        result = asyncio.run(
            self.tool.execute({"path": self.test_base, "pattern": "**/*week*.pdf"})
        )
        self.assertTrue(result.success)
        found_names = [item["name"] for item in (result.data or [])]
        week_files = [name for name in found_names if "week" in name.lower()]
        self.assertEqual(len(week_files), 1)
        self.assertEqual(week_files[0], "week_01.pdf")

    def test_search_nested_directories(self):
        """Search inside nested Books directory."""
        result = asyncio.run(
            self.tool.execute({
                "path": os.path.join(self.test_base, "Books"),
                "pattern": "**/*.pdf",
            })
        )
        self.assertTrue(result.success)
        found_names = [item["name"] for item in (result.data or [])]
        self.assertIn("Pinnacle_Book.pdf", found_names)

    def test_search_image_files(self):
        """Search for image files in Pic directory."""
        result_jpg = asyncio.run(
            self.tool.execute({"path": os.path.join(self.test_base, "Pic"), "pattern": "*.jpg"})
        )
        result_png = asyncio.run(
            self.tool.execute({"path": os.path.join(self.test_base, "Pic"), "pattern": "*.png"})
        )
        self.assertTrue(result_jpg.success)
        self.assertTrue(result_png.success)
        self.assertEqual(len(result_jpg.data or []), 1)
        self.assertEqual(len(result_png.data or []), 0)

    def test_search_nonexistent_pattern(self):
        """Search with pattern matching nothing returns empty list."""
        result = asyncio.run(
            self.tool.execute({"path": self.test_base, "pattern": "**/*.xyz123notexist"})
        )
        self.assertTrue(result.success)
        self.assertEqual(len(result.data or []), 0)


if __name__ == "__main__":
    unittest.main()
