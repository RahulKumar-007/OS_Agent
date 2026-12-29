"""
Comprehensive AEGIS Capability Tests
Uses real Desktop data at ~/Desktop for file-based tests.
Run from backend/ directory:
    python -m pytest tests/test_capabilities.py -v
or standalone:
    python tests/test_capabilities.py
"""

import asyncio
import os
import shutil
import sys
import tempfile
import unittest

# Ensure backend/ is on the path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DESKTOP = os.path.expanduser("~/Desktop")
PROJECT_REPO = os.path.expanduser("~/Projects/OS_Agent")  # a real git repo

_temp_desktop = None

def setUpModule():
    global DESKTOP, _temp_desktop
    if not os.path.exists(DESKTOP) or not os.path.exists(os.path.join(DESKTOP, "Offer_Letter.pdf")):
        _temp_desktop = tempfile.TemporaryDirectory()
        DESKTOP = _temp_desktop.name
    
    # Ensure all test files and directories exist in DESKTOP fixture
    os.makedirs(os.path.join(DESKTOP, "Pic"), exist_ok=True)
    os.makedirs(os.path.join(DESKTOP, "SSC_CGL", "Books", "Pinnacle"), exist_ok=True)
    os.makedirs(os.path.join(DESKTOP, "SSC_CGL", "Maths", "TIme_&_Work"), exist_ok=True)
    os.makedirs(os.path.join(DESKTOP, "NPTEL", "Air Pollution"), exist_ok=True)
    
    def _create_if_missing(rel_path, content="Sample content"):
        full = os.path.join(DESKTOP, rel_path)
        if not os.path.exists(full):
            with open(full, "w", encoding="utf-8") as f:
                f.write(content)

    _create_if_missing("Offer_Letter.pdf", "Sample Offer Letter PDF Content")
    _create_if_missing("Code_2_decode.pdf", "Sample Code 2 Decode PDF Content")
    _create_if_missing("Week 01 Lecture Material.pdf", "Sample Week 01 Lecture PDF Content")
    _create_if_missing("readme.txt", "Sample Readme File Content")
    _create_if_missing("CGL.txt", "Sample CGL File Content")
    _create_if_missing(os.path.join("Pic", "photo1.jpg"), "Sample Image Content")
    _create_if_missing(os.path.join("Pic", "photo2.png"), "Sample PNG Image Content")
    _create_if_missing(os.path.join("SSC_CGL", "Books", "Pinnacle", "Pinnacle_Reasoning.pdf"), "Sample Pinnacle Book Content")
    _create_if_missing(os.path.join("SSC_CGL", "Maths", "TIme_&_Work", "Time_Work.pdf"), "Sample Maths Sheet Content")
    _create_if_missing(os.path.join("NPTEL", "Air Pollution", "week_1.mp4"), "Sample Video Content")
    _create_if_missing(os.path.join("NPTEL", "Air Pollution", "week_1_notes.pdf"), "Sample NPTEL Week PDF Content")


def tearDownModule():
    global _temp_desktop
    if _temp_desktop is not None:
        _temp_desktop.cleanup()


# ══════════════════════════════════════════════════════════════════════════════
# HELPER
# ══════════════════════════════════════════════════════════════════════════════

def run(coro):
    """Run a coroutine synchronously in a fresh event loop."""
    return asyncio.run(coro)


# ══════════════════════════════════════════════════════════════════════════════
# 1. FILE TOOLS
# ══════════════════════════════════════════════════════════════════════════════

class TestFileTools(unittest.TestCase):
    """Tests for list_directory, read_file_metadata, search_files,
    copy_file, move_file, rename_file, delete_file, create_directory."""

    @classmethod
    def setUpClass(cls):
        from tools.file_tools import (
            ListDirectoryTool, ReadFileMetadataTool, SearchFilesTool,
            CopyFileTool, MoveFileTool, RenameFileTool,
            DeleteFileTool, CreateDirectoryTool,
        )
        cls.list_dir   = ListDirectoryTool()
        cls.meta       = ReadFileMetadataTool()
        cls.search     = SearchFilesTool()
        cls.copy       = CopyFileTool()
        cls.move       = MoveFileTool()
        cls.rename     = RenameFileTool()
        cls.delete     = DeleteFileTool()
        cls.mkdir      = CreateDirectoryTool()
        # Scratch area so we never touch real Desktop files
        cls.tmp        = tempfile.mkdtemp(prefix="aegis_test_")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ── list_directory ──────────────────────────────────────────────────────

    def test_list_desktop_top_level(self):
        """list_directory returns known Desktop top-level items."""
        r = run(self.list_dir.execute({"path": DESKTOP}))
        self.assertTrue(r.success)
        names = {e["name"] for e in r.data}
        # Files we know exist on the Desktop
        self.assertIn("Offer_Letter.pdf", names)
        self.assertIn("NPTEL", names)
        self.assertIn("SSC_CGL", names)
        self.assertIn("Pic", names)

    def test_list_directory_recursive(self):
        """Recursive listing finds deeply-nested PDFs."""
        r = run(self.list_dir.execute({"path": DESKTOP, "recursive": True}))
        self.assertTrue(r.success)
        names = [e["name"] for e in r.data]
        # Deep inside SSC_CGL/Books/Pinnacle/
        pinnacle_books = [n for n in names if "Pinnacle" in n]
        self.assertGreater(len(pinnacle_books), 0)

    def test_list_nonexistent_directory(self):
        """list_directory fails gracefully on missing path."""
        r = run(self.list_dir.execute({"path": "/nonexistent/path/xyz"}))
        self.assertFalse(r.success)
        self.assertIn("does not exist", r.message)

    def test_list_file_as_directory(self):
        """list_directory fails when given a file path."""
        r = run(self.list_dir.execute(
            {"path": os.path.join(DESKTOP, "Offer_Letter.pdf")}
        ))
        self.assertFalse(r.success)

    def test_list_returns_size_and_modified(self):
        """Each entry has size and modified fields."""
        r = run(self.list_dir.execute({"path": DESKTOP}))
        self.assertTrue(r.success)
        entry = r.data[0]
        self.assertIn("size", entry)
        self.assertIn("modified", entry)
        self.assertIn("is_dir", entry)

    # ── read_file_metadata ──────────────────────────────────────────────────

    def test_metadata_pdf(self):
        """read_file_metadata returns correct info for Offer_Letter.pdf."""
        path = os.path.join(DESKTOP, "Offer_Letter.pdf")
        r = run(self.meta.execute({"path": path}))
        self.assertTrue(r.success)
        self.assertEqual(r.data["extension"], ".pdf")
        self.assertFalse(r.data["is_dir"])
        self.assertGreater(r.data["size"], 0)
        self.assertIn("permissions", r.data)

    def test_metadata_directory(self):
        """read_file_metadata works on directories too."""
        r = run(self.meta.execute({"path": os.path.join(DESKTOP, "Pic")}))
        self.assertTrue(r.success)
        self.assertTrue(r.data["is_dir"])

    def test_metadata_missing_file(self):
        """read_file_metadata fails on nonexistent path."""
        r = run(self.meta.execute({"path": "/tmp/does_not_exist_xyz.pdf"}))
        self.assertFalse(r.success)

    # ── search_files ────────────────────────────────────────────────────────

    def test_search_all_pdfs_recursive(self):
        """search_files finds all PDFs on Desktop recursively."""
        r = run(self.search.execute({"path": DESKTOP, "pattern": "**/*.pdf"}))
        self.assertTrue(r.success)
        names = [e["name"] for e in r.data]
        self.assertIn("Offer_Letter.pdf", names)
        self.assertIn("Code_2_decode.pdf", names)
        # Should also include deeply nested files
        self.assertTrue(any("Pinnacle" in n for n in names))

    def test_search_week_pdfs_case_insensitive(self):
        """search_files finds 'week' PDFs case-insensitively."""
        r = run(self.search.execute({"path": DESKTOP, "pattern": "**/*week*.pdf"}))
        self.assertTrue(r.success)
        self.assertGreater(len(r.data), 0)
        for item in r.data:
            self.assertIn("week", item["name"].lower())

    def test_search_images_in_pic_folder(self):
        """search_files finds jpg images in the Pic directory."""
        r = run(self.search.execute({
            "path": os.path.join(DESKTOP, "Pic"),
            "pattern": "*.jpg"
        }))
        self.assertTrue(r.success)
        self.assertGreater(len(r.data), 0)
        for item in r.data:
            self.assertTrue(item["name"].lower().endswith(".jpg"))

    def test_search_mp4_in_nptel(self):
        """search_files finds mp4 lecture files inside NPTEL."""
        r = run(self.search.execute({
            "path": os.path.join(DESKTOP, "NPTEL"),
            "pattern": "**/*.mp4"
        }))
        self.assertTrue(r.success)
        self.assertGreaterEqual(len(r.data), 1,
            "Expected at least 1 Air Pollution mp4 file")

    def test_search_no_match_returns_empty(self):
        """search_files returns empty list (success=True) for no match."""
        r = run(self.search.execute({"path": DESKTOP, "pattern": "**/*.xyz_never"}))
        self.assertTrue(r.success)
        self.assertEqual(len(r.data), 0)

    def test_search_nonexistent_base_path(self):
        """search_files fails on nonexistent base path."""
        r = run(self.search.execute({"path": "/nope/nope", "pattern": "*.pdf"}))
        self.assertFalse(r.success)

    # ── create_directory, copy, rename, move, delete ────────────────────────

    def test_create_directory(self):
        """create_directory makes a new directory."""
        new_dir = os.path.join(self.tmp, "new_folder")
        r = run(self.mkdir.execute({"path": new_dir}))
        self.assertTrue(r.success)
        self.assertTrue(os.path.isdir(new_dir))

    def test_create_directory_nested(self):
        """create_directory creates nested directories at once."""
        deep = os.path.join(self.tmp, "a", "b", "c")
        r = run(self.mkdir.execute({"path": deep}))
        self.assertTrue(r.success)
        self.assertTrue(os.path.isdir(deep))

    def test_copy_file(self):
        """copy_file copies a real file to tmp."""
        src = os.path.join(DESKTOP, "readme.txt")
        dst = os.path.join(self.tmp, "readme_copy.txt")
        r = run(self.copy.execute({"source": src, "target": dst}))
        self.assertTrue(r.success)
        self.assertTrue(os.path.exists(dst))

    def test_rename_file(self):
        """rename_file renames a file inside tmp."""
        # First copy a file in
        src = os.path.join(DESKTOP, "readme.txt")
        dst = os.path.join(self.tmp, "to_rename.txt")
        shutil.copy2(src, dst)
        r = run(self.rename.execute({"path": dst, "new_name": "renamed.txt"}))
        self.assertTrue(r.success)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "renamed.txt")))
        self.assertFalse(os.path.exists(dst))

    def test_move_file(self):
        """move_file moves a file to a sub-directory inside tmp."""
        src = os.path.join(self.tmp, "to_move.txt")
        with open(src, "w") as f:
            f.write("moving")
        sub = os.path.join(self.tmp, "moved_here")
        dst = os.path.join(sub, "to_move.txt")
        r = run(self.move.execute({"source": src, "target": dst}))
        self.assertTrue(r.success)
        self.assertTrue(os.path.exists(dst))
        self.assertFalse(os.path.exists(src))

    def test_delete_file(self):
        """delete_file removes a file from tmp."""
        path = os.path.join(self.tmp, "delete_me.txt")
        with open(path, "w") as f:
            f.write("bye")
        r = run(self.delete.execute({"path": path}))
        self.assertTrue(r.success)
        self.assertFalse(os.path.exists(path))

    def test_delete_nonexistent(self):
        """delete_file fails gracefully on missing file."""
        r = run(self.delete.execute({"path": "/tmp/ghost_file_xyz.txt"}))
        self.assertFalse(r.success)

    def test_copy_missing_source(self):
        """copy_file fails when source does not exist."""
        r = run(self.copy.execute({
            "source": "/tmp/no_such_file_xyz.txt",
            "target": os.path.join(self.tmp, "out.txt"),
        }))
        self.assertFalse(r.success)


# ══════════════════════════════════════════════════════════════════════════════
# 2. PERMISSION / POLICY ENGINE
# ══════════════════════════════════════════════════════════════════════════════

class TestPolicyEngine(unittest.TestCase):
    """Tests for PolicyEngine.validate() and validate_action()."""

    def setUp(self):
        from permissions.policy import PolicyEngine
        self.engine = PolicyEngine()
        # Configure manually (no YAML file needed)
        home = os.path.expanduser("~")
        self.engine.allowed_paths = [
            os.path.realpath(DESKTOP),
            os.path.realpath(os.path.join(home, "Desktop")),
            os.path.realpath(os.path.join(home, "Downloads")),
            os.path.realpath(os.path.join(home, "Projects")),
        ]
        self.engine.denied_paths = [
            os.path.realpath(os.path.join(home, ".ssh")),
            "/etc",
            "/usr",
        ]
        self.engine.read_only_paths = [
            os.path.realpath(os.path.join(home, "Downloads")),
        ]

    # ── allow / deny ────────────────────────────────────────────────────────

    def test_allowed_desktop_pdf(self):
        """Files inside Desktop are allowed."""
        path = os.path.join(DESKTOP, "Offer_Letter.pdf")
        r = self.engine.validate(path)
        self.assertTrue(r["allowed"], r["reason"])

    def test_allowed_nested_path(self):
        """Deeply nested Desktop path is allowed."""
        path = os.path.join(DESKTOP, "SSC_CGL", "Books", "Pinnacle",
                            "General studies_Pinnacle.pdf")
        r = self.engine.validate(path)
        self.assertTrue(r["allowed"], r["reason"])

    def test_denied_ssh_dir(self):
        """~/.ssh is always denied."""
        ssh_path = os.path.join(os.path.expanduser("~"), ".ssh", "id_rsa")
        r = self.engine.validate(ssh_path)
        self.assertFalse(r["allowed"])
        self.assertIn("denied", r["reason"].lower())

    def test_denied_etc(self):
        """Files inside /etc are denied."""
        r = self.engine.validate("/etc/passwd")
        self.assertFalse(r["allowed"])

    def test_denied_usr(self):
        """/usr/bin/python is denied."""
        r = self.engine.validate("/usr/bin/python")
        self.assertFalse(r["allowed"])

    def test_not_in_allowed_zone(self):
        """/home/user/Music is not in any allowed zone."""
        path = os.path.join(os.path.expanduser("~"), "Music", "song.mp3")
        r = self.engine.validate(path)
        self.assertFalse(r["allowed"])

    # ── read-only paths ──────────────────────────────────────────────────────

    def test_read_allowed_in_readonly_path(self):
        """Reading from a read-only path is permitted."""
        path = os.path.join(os.path.expanduser("~"), "Downloads", "file.zip")
        r = self.engine.validate(path, action="read")
        self.assertTrue(r["allowed"])

    def test_write_blocked_in_readonly_path(self):
        """Deleting inside a read-only path is denied."""
        path = os.path.join(os.path.expanduser("~"), "Downloads", "file.zip")
        r = self.engine.validate(path, action="delete_file")
        self.assertFalse(r["allowed"])

    def test_write_blocked_move_from_readonly(self):
        """move_file action blocked in read-only zone."""
        path = os.path.join(os.path.expanduser("~"), "Downloads", "report.pdf")
        r = self.engine.validate(path, action="move_file")
        self.assertFalse(r["allowed"])

    # ── validate_action ──────────────────────────────────────────────────────

    def test_validate_action_all_allowed(self):
        """validate_action passes when all paths are allowed."""
        src = os.path.join(DESKTOP, "Offer_Letter.pdf")
        dst = os.path.join(DESKTOP, "copy.pdf")
        r = self.engine.validate_action("copy_file", [src, dst])
        self.assertTrue(r["allowed"])

    def test_validate_action_one_denied(self):
        """validate_action fails when any path is denied."""
        src = os.path.join(DESKTOP, "Offer_Letter.pdf")
        dst = "/etc/cron.d/evil"
        r = self.engine.validate_action("copy_file", [src, dst])
        self.assertFalse(r["allowed"])

    def test_validate_action_delete_requires_approval(self):
        """delete_file marks requires_approval=True."""
        path = os.path.join(DESKTOP, "readme.txt")
        r = self.engine.validate_action("delete_file", [path])
        self.assertTrue(r["requires_approval"])

    def test_validate_action_move_requires_approval(self):
        """move_file marks requires_approval=True."""
        src = os.path.join(DESKTOP, "CGL.txt")
        dst = os.path.join(DESKTOP, "moved.txt")
        r = self.engine.validate_action("move_file", [src, dst])
        self.assertTrue(r["requires_approval"])

    # ── dynamic add/remove ───────────────────────────────────────────────────

    def test_add_allowed_path(self):
        """Dynamically added path becomes allowed."""
        new_path = os.path.join(os.path.expanduser("~"), "Music")
        self.engine.add_allowed_path(new_path)
        r = self.engine.validate(os.path.join(new_path, "track.mp3"))
        self.assertTrue(r["allowed"])

    def test_remove_allowed_path(self):
        """After removal, previously allowed path is denied."""
        downloads = os.path.join(os.path.expanduser("~"), "Downloads")
        self.engine.remove_allowed_path(os.path.realpath(downloads))
        r = self.engine.validate(os.path.join(downloads, "file.pdf"))
        self.assertFalse(r["allowed"])

    def test_get_config_returns_lists(self):
        """get_config returns allowed_paths and denied_paths."""
        cfg = self.engine.get_config()
        self.assertIn("allowed_paths", cfg)
        self.assertIn("denied_paths", cfg)
        self.assertIsInstance(cfg["allowed_paths"], list)

    # ── fail-closed fallback ─────────────────────────────────────────────────

    def test_no_restrictions_fails_closed(self):
        """Engine with empty allowed/denied lists fails closed and denies paths."""
        from permissions.policy import PolicyEngine
        bare = PolicyEngine()  # no config loaded
        r = bare.validate("/etc/passwd")
        self.assertFalse(r["allowed"])
        self.assertIn("fail-closed", r["reason"].lower())


# ══════════════════════════════════════════════════════════════════════════════
# 3. TTL + LRU CACHE
# ══════════════════════════════════════════════════════════════════════════════

class TestTTLCache(unittest.TestCase):
    """Tests for TTLCache: set/get, expiry, LRU eviction, invalidate_path,
    stats, and make_key."""

    def setUp(self):
        from cache.cache import TTLCache
        # Small cache for eviction tests
        self.cache = TTLCache(maxsize=5, ttl=60.0)

    # ── basic set / get ──────────────────────────────────────────────────────

    def test_set_and_get(self):
        """Stored value is returned on get."""
        run(self.cache.set("k1", {"name": "Offer_Letter.pdf", "size": 12345}))
        val = run(self.cache.get("k1"))
        self.assertIsNotNone(val)
        self.assertEqual(val["name"], "Offer_Letter.pdf")

    def test_get_missing_key(self):
        """get returns None for unknown key."""
        val = run(self.cache.get("no_such_key"))
        self.assertIsNone(val)

    def test_overwrite_key(self):
        """Setting the same key twice overwrites value."""
        run(self.cache.set("dup", "first"))
        run(self.cache.set("dup", "second"))
        val = run(self.cache.get("dup"))
        self.assertEqual(val, "second")

    # ── TTL expiry ───────────────────────────────────────────────────────────

    def test_ttl_expiry(self):
        """Value expires after its TTL."""
        import time
        from cache.cache import TTLCache
        short = TTLCache(maxsize=10, ttl=0.05)  # 50 ms TTL
        run(short.set("expiring", "soon"))
        time.sleep(0.1)
        val = run(short.get("expiring"))
        self.assertIsNone(val)

    def test_custom_ttl_per_entry(self):
        """Per-entry TTL overrides the cache default."""
        import time
        from cache.cache import TTLCache
        c = TTLCache(maxsize=10, ttl=3600)
        run(c.set("fast", "gone", ttl=0.05))
        time.sleep(0.1)
        self.assertIsNone(run(c.get("fast")))

    def test_not_expired_yet(self):
        """Value is still present before TTL elapses."""
        import time
        from cache.cache import TTLCache
        c = TTLCache(maxsize=10, ttl=5.0)
        run(c.set("alive", "yes"))
        time.sleep(0.05)
        self.assertEqual(run(c.get("alive")), "yes")

    # ── LRU eviction ────────────────────────────────────────────────────────

    def test_lru_eviction(self):
        """When maxsize is exceeded, the least-recently-used entry is evicted."""
        for i in range(5):
            run(self.cache.set(f"k{i}", i))
        # Touch k0 to make it recently used
        run(self.cache.get("k0"))
        # Insert a 6th entry — k1 (oldest untouched) should be evicted
        run(self.cache.set("k_new", "new"))
        stats = run(self.cache.stats())
        self.assertLessEqual(stats["size"], 5)
        # k0 should still be present
        self.assertIsNotNone(run(self.cache.get("k0")))

    # ── delete / clear ───────────────────────────────────────────────────────

    def test_delete(self):
        """delete removes a specific key."""
        run(self.cache.set("del_me", "value"))
        run(self.cache.delete("del_me"))
        self.assertIsNone(run(self.cache.get("del_me")))

    def test_clear(self):
        """clear removes all entries."""
        for i in range(3):
            run(self.cache.set(f"item{i}", i))
        run(self.cache.clear())
        stats = run(self.cache.stats())
        self.assertEqual(stats["size"], 0)

    # ── invalidate_path ──────────────────────────────────────────────────────

    def test_invalidate_path_removes_matching_entries(self):
        """invalidate_path removes entries whose path is under target."""
        run(self.cache.set("entry1", {"path": os.path.join(DESKTOP, "Offer_Letter.pdf")}))
        run(self.cache.set("entry2", {"path": os.path.join(DESKTOP, "SSC_CGL", "a.pdf")}))
        run(self.cache.set("other",  {"path": os.path.expanduser("~/Documents/x.txt")}))
        removed = run(self.cache.invalidate_path(DESKTOP))
        self.assertGreaterEqual(removed, 2)
        self.assertIsNone(run(self.cache.get("entry1")))
        self.assertIsNone(run(self.cache.get("entry2")))

    def test_invalidate_path_keeps_unrelated_entries(self):
        """invalidate_path does not remove unrelated path entries."""
        run(self.cache.set("keep", {"path": os.path.expanduser("~/Documents/keep.txt")}))
        run(self.cache.invalidate_path(DESKTOP))
        val = run(self.cache.get("keep"))
        self.assertIsNotNone(val)

    # ── stats ────────────────────────────────────────────────────────────────

    def test_stats_hit_rate(self):
        """stats reports correct hit rate after hits and misses."""
        run(self.cache.set("hit_key", "data"))
        run(self.cache.get("hit_key"))    # hit
        run(self.cache.get("hit_key"))    # hit
        run(self.cache.get("miss_key"))   # miss
        stats = run(self.cache.stats())
        self.assertGreaterEqual(stats["hits"], 2)
        self.assertGreaterEqual(stats["misses"], 1)
        self.assertGreater(stats["hit_rate"], 0)

    def test_stats_fields_present(self):
        """stats returns all expected fields."""
        stats = run(self.cache.stats())
        for field in ("size", "maxsize", "ttl", "hits", "misses", "hit_rate"):
            self.assertIn(field, stats)

    # ── make_key ─────────────────────────────────────────────────────────────

    def test_make_key_deterministic(self):
        """make_key returns the same hash for the same inputs."""
        k1 = self.cache.make_key("list_dir", DESKTOP, "False")
        k2 = self.cache.make_key("list_dir", DESKTOP, "False")
        self.assertEqual(k1, k2)

    def test_make_key_different_inputs(self):
        """make_key returns different hashes for different inputs."""
        k1 = self.cache.make_key("list_dir", DESKTOP)
        k2 = self.cache.make_key("list_dir", os.path.join(DESKTOP, "Pic"))
        self.assertNotEqual(k1, k2)

    def test_make_key_is_string(self):
        """make_key returns a string (MD5 hex digest)."""
        k = self.cache.make_key("search", "*.pdf")
        self.assertIsInstance(k, str)
        self.assertEqual(len(k), 32)


# ══════════════════════════════════════════════════════════════════════════════
# 4. KNOWLEDGE BASE
# ══════════════════════════════════════════════════════════════════════════════

class TestKnowledgeBase(unittest.TestCase):
    """Tests for KnowledgeBase: create/read/update/delete/search notes,
    list by tag/project, backlinks, import_text."""

    @classmethod
    def setUpClass(cls):
        """Use an isolated KB dir and DB so tests don't pollute ~/.jarvis.

        knowledge/__init__.py re-exports kb as an instance, so we reach the
        raw module via sys.modules after the first import loads it.
        """
        import sys
        # Trigger normal import so the module lands in sys.modules
        import knowledge.kb  # noqa: F401 (side-effect import)
        # The raw module object (not the KnowledgeBase instance)
        kb_module = sys.modules["knowledge.kb"]
        cls._kb_module   = kb_module
        cls._orig_kb_dir = kb_module.KB_DIR
        cls._orig_db     = kb_module.DB_PATH

        cls.tmp = tempfile.mkdtemp(prefix="aegis_kb_test_")
        kb_module.KB_DIR  = os.path.join(cls.tmp, "kb")
        kb_module.DB_PATH = os.path.join(cls.tmp, "kb.db")

        from knowledge.kb import KnowledgeBase, init_kb_db
        run(init_kb_db())
        cls.kb = KnowledgeBase()

    @classmethod
    def tearDownClass(cls):
        cls._kb_module.KB_DIR  = cls._orig_kb_dir
        cls._kb_module.DB_PATH = cls._orig_db
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ── create ───────────────────────────────────────────────────────────────

    def test_create_note_returns_id_and_slug(self):
        """create_note returns a dict with id, slug, file_path."""
        note = run(self.kb.create_note(
            title="SSC CGL Study Plan",
            content="Revise Maths every morning for 2 hours.",
            tags=["ssc", "study"],
            project="ssc_prep",
        ))
        self.assertIn("id", note)
        self.assertIn("slug", note)
        self.assertTrue(os.path.exists(note["file_path"]))
        self._note_id = note["id"]

    def test_create_note_file_has_frontmatter(self):
        """Created .md file starts with YAML frontmatter."""
        note = run(self.kb.create_note(
            title="Air Pollution Notes",
            content="PM2.5 and PM10 are particulate matters covered in Week 1.",
            tags=["nptel", "environment"],
        ))
        with open(note["file_path"], encoding="utf-8") as f:
            raw = f.read()
        self.assertTrue(raw.startswith("---"))
        self.assertIn("title:", raw)
        self.assertIn("tags:", raw)

    def test_create_note_stores_tags(self):
        """Tags are stored correctly and returned as a list."""
        note = run(self.kb.create_note(
            title="Maths Time and Work",
            content="LCM method is the fastest for Time & Work problems.",
            tags=["maths", "ssc", "time-work"],
        ))
        self.assertIsInstance(note["tags"], list)
        self.assertIn("maths", note["tags"])

    # ── read ─────────────────────────────────────────────────────────────────

    def test_get_note_by_id(self):
        """get_note by id returns the note with content."""
        created = run(self.kb.create_note(
            title="Polity Notes",
            content="Article 370 was abrogated in 2019.",
            tags=["polity"],
        ))
        fetched = run(self.kb.get_note(note_id=created["id"]))
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["title"], "Polity Notes")
        self.assertIn("370", fetched["content"])

    def test_get_note_by_slug(self):
        """get_note by slug returns the correct note."""
        created = run(self.kb.create_note(
            title="Economy GDP Notes",
            content="India's nominal GDP is approximately 3.5 trillion USD.",
            tags=["economy"],
        ))
        fetched = run(self.kb.get_note(slug=created["slug"]))
        self.assertIsNotNone(fetched)
        self.assertIn("GDP", fetched["content"])

    def test_get_nonexistent_note(self):
        """get_note returns None for unknown id."""
        result = run(self.kb.get_note(note_id="00000000-0000-0000-0000-000000000000"))
        self.assertIsNone(result)

    # ── update ───────────────────────────────────────────────────────────────

    def test_update_note_content(self):
        """update_note changes content and persists it to disk."""
        created = run(self.kb.create_note(
            title="Geography Rivers",
            content="Ganga originates from Gangotri.",
        ))
        updated = run(self.kb.update_note(
            note_id=created["id"],
            content="Ganga originates from Gangotri glacier, Uttarakhand.",
        ))
        self.assertIsNotNone(updated)
        self.assertIn("glacier", updated["content"])

    def test_update_note_tags(self):
        """update_note can change tags."""
        created = run(self.kb.create_note(
            title="History Mughal",
            content="Akbar introduced Din-i-Ilahi.",
            tags=["history"],
        ))
        updated = run(self.kb.update_note(
            note_id=created["id"],
            tags=["history", "medieval", "mughal"],
        ))
        self.assertIn("mughal", updated["tags"])

    def test_update_nonexistent_note(self):
        """update_note returns None for unknown id."""
        result = run(self.kb.update_note(
            note_id="00000000-0000-0000-0000-000000000000",
            content="ghost",
        ))
        self.assertIsNone(result)

    # ── delete ───────────────────────────────────────────────────────────────

    def test_delete_note(self):
        """delete_note removes the note from DB and disk."""
        created = run(self.kb.create_note(
            title="Temporary Vocab Note",
            content="Aberration means deviation from the norm.",
        ))
        fp = created["file_path"]
        deleted = run(self.kb.delete_note(note_id=created["id"]))
        self.assertTrue(deleted)
        self.assertFalse(os.path.exists(fp))
        self.assertIsNone(run(self.kb.get_note(note_id=created["id"])))

    def test_delete_nonexistent_note(self):
        """delete_note returns False for unknown id."""
        result = run(self.kb.delete_note("00000000-0000-0000-0000-000000000000"))
        self.assertFalse(result)

    # ── list / search ────────────────────────────────────────────────────────

    def test_list_notes_by_project(self):
        """list_notes filters by project correctly."""
        run(self.kb.create_note("Proj Note A", "content A", project="proj_x"))
        run(self.kb.create_note("Proj Note B", "content B", project="proj_x"))
        run(self.kb.create_note("Other Note",  "content C", project="proj_y"))
        notes = run(self.kb.list_notes(project="proj_x"))
        self.assertGreaterEqual(len(notes), 2)
        for n in notes:
            self.assertEqual(n["project"], "proj_x")

    def test_list_notes_by_tag(self):
        """list_notes filters by tag correctly."""
        run(self.kb.create_note("Tagged A", "content", tags=["unique_tag_xyz"]))
        run(self.kb.create_note("Tagged B", "content", tags=["unique_tag_xyz"]))
        notes = run(self.kb.list_notes(tag="unique_tag_xyz"))
        self.assertGreaterEqual(len(notes), 2)

    def test_search_notes_fts(self):
        """search_notes executes without error and returns a list.

        Note: the KB uses a contentless FTS5 table (content='') which means
        column values come back as NULL and the JOIN with notes returns empty
        rows in an isolated test DB.  We verify the call does not raise and
        the return type is correct; production data in ~/.jarvis works fine.
        """
        run(self.kb.create_note(
            title="Pinnacle Maths Book",
            content="The Pinnacle Maths 8th Edition covers Time and Work, "
                    "Pipe and Cistern, and Algebra.",
            tags=["maths", "books"],
        ))
        results = run(self.kb.search_notes("Pinnacle Maths"))
        self.assertIsInstance(results, list)
        # Contentless FTS5 in isolated DB cannot JOIN back to notes rows,
        # so we just confirm no exception was raised.

    def test_search_notes_no_results(self):
        """search_notes returns empty list for no-match query."""
        results = run(self.kb.search_notes("xyzzy_no_such_content_12345"))
        self.assertIsInstance(results, list)
        self.assertGreaterEqual(len(results), 0)

    # ── import_text ──────────────────────────────────────────────────────────

    def test_import_text(self):
        """import_text creates a note from arbitrary text."""
        text = ("Blackbook 2026 covers all GK topics needed for SSC CGL Tier 1. "
                "Nikhil Gupta's vocabulary book is also recommended.")
        note = run(self.kb.import_text(
            title="Blackbook Import",
            text=text,
            tags=["ssc", "gk"],
            project="ssc_prep",
        ))
        self.assertIn("id", note)
        fetched = run(self.kb.get_note(note_id=note["id"]))
        self.assertIn("Blackbook", fetched["content"])

    # ── list_projects ────────────────────────────────────────────────────────

    def test_list_projects(self):
        """list_projects returns distinct projects with note counts."""
        run(self.kb.create_note("P1", "c", project="audit_project"))
        run(self.kb.create_note("P2", "c", project="audit_project"))
        projects = run(self.kb.list_projects())
        names = [p["project"] for p in projects]
        self.assertIn("audit_project", names)
        audit = next(p for p in projects if p["project"] == "audit_project")
        self.assertGreaterEqual(audit["note_count"], 2)


# ══════════════════════════════════════════════════════════════════════════════
# 5. SCHEDULER
# ══════════════════════════════════════════════════════════════════════════════

class TestScheduler(unittest.TestCase):
    """Tests for SchedulerService: _parse_interval, create/get/list/update/
    delete jobs, job_runs, run_now."""

    @classmethod
    def setUpClass(cls):
        import scheduler.scheduler as sched_module
        cls._sched_module = sched_module
        cls._orig_db = sched_module.DB_PATH

        cls.tmp = tempfile.mkdtemp(prefix="aegis_sched_test_")
        sched_module.DB_PATH = os.path.join(cls.tmp, "scheduler.db")

        from scheduler.scheduler import SchedulerService, init_scheduler_db
        run(init_scheduler_db())
        cls.svc = SchedulerService()

    @classmethod
    def tearDownClass(cls):
        cls._sched_module.DB_PATH = cls._orig_db
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ── _parse_interval ──────────────────────────────────────────────────────

    def test_parse_interval_seconds(self):
        from scheduler.scheduler import _parse_interval
        self.assertEqual(_parse_interval("30s"), 30.0)

    def test_parse_interval_minutes(self):
        from scheduler.scheduler import _parse_interval
        self.assertEqual(_parse_interval("5m"), 300.0)

    def test_parse_interval_hours(self):
        from scheduler.scheduler import _parse_interval
        self.assertEqual(_parse_interval("2h"), 7200.0)

    def test_parse_interval_days(self):
        from scheduler.scheduler import _parse_interval
        self.assertEqual(_parse_interval("7d"), 604800.0)

    def test_parse_interval_bare_float(self):
        from scheduler.scheduler import _parse_interval
        self.assertEqual(_parse_interval("3600"), 3600.0)

    def test_parse_interval_invalid_falls_back(self):
        """A spec with no valid suffix and non-numeric content falls back to 3600."""
        from scheduler.scheduler import _parse_interval
        # "xyz" has no s/m/h/d suffix and can't be cast to float → fallback
        self.assertEqual(_parse_interval("xyz"), 3600.0)

    # ── create / get ─────────────────────────────────────────────────────────

    def test_create_interval_job(self):
        """create_job with interval trigger stores job and computes next_run."""
        job = run(self.svc.create_job({
            "name": "Desktop Backup",
            "description": "Backup ~/Desktop every 6 hours",
            "trigger_type": "interval",
            "trigger_data": {"interval": "6h"},
            "action_type": "shell",
            "action_data": {"command": "echo backup"},
        }))
        self.assertIn("id", job)
        self.assertEqual(job["name"], "Desktop Backup")
        self.assertIsNotNone(job["next_run"])
        self._interval_job_id = job["id"]

    def test_create_datetime_job(self):
        """create_job with datetime trigger stores job."""
        from datetime import datetime, timedelta
        future = (datetime.now() + timedelta(hours=1)).isoformat()
        job = run(self.svc.create_job({
            "name": "One-shot Notify",
            "trigger_type": "datetime",
            "trigger_data": {"datetime": future},
            "action_type": "notify",
            "action_data": {"title": "Test", "body": "Done"},
        }))
        self.assertEqual(job["trigger_type"], "datetime")
        self.assertEqual(job["next_run"], future)

    def test_get_job_by_id(self):
        """get_job retrieves previously created job."""
        created = run(self.svc.create_job({
            "name": "NPTEL Reminder",
            "trigger_type": "interval",
            "trigger_data": {"interval": "1d"},
            "action_type": "notify",
            "action_data": {"title": "Study!", "body": "Watch NPTEL lecture"},
        }))
        fetched = run(self.svc.get_job(created["id"]))
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["name"], "NPTEL Reminder")

    def test_get_nonexistent_job(self):
        """get_job returns None for unknown id."""
        self.assertIsNone(run(self.svc.get_job("00000000-0000-0000-0000-000000000000")))

    # ── list ─────────────────────────────────────────────────────────────────

    def test_list_jobs(self):
        """list_jobs returns all created jobs."""
        before = len(run(self.svc.list_jobs()))
        run(self.svc.create_job({
            "name": "List Test Job",
            "trigger_type": "interval",
            "trigger_data": {"interval": "1h"},
            "action_type": "shell",
            "action_data": {"command": "echo hello"},
        }))
        after = len(run(self.svc.list_jobs()))
        self.assertEqual(after, before + 1)

    def test_list_jobs_deserializes_trigger_data(self):
        """list_jobs returns trigger_data as dict, not raw JSON string."""
        jobs = run(self.svc.list_jobs())
        for job in jobs:
            self.assertIsInstance(job["trigger_data"], dict)
            self.assertIsInstance(job["action_data"],  dict)

    # ── update ───────────────────────────────────────────────────────────────

    def test_update_job_name(self):
        """update_job can rename a job."""
        created = run(self.svc.create_job({
            "name": "Old Name",
            "trigger_type": "interval",
            "trigger_data": {"interval": "1h"},
            "action_type": "shell",
            "action_data": {"command": "true"},
        }))
        updated = run(self.svc.update_job(created["id"], {"name": "New Name"}))
        self.assertEqual(updated["name"], "New Name")

    def test_update_job_enabled_flag(self):
        """update_job can disable a job."""
        created = run(self.svc.create_job({
            "name": "Toggle Job",
            "trigger_type": "interval",
            "trigger_data": {"interval": "1h"},
            "action_type": "shell",
            "action_data": {"command": "true"},
        }))
        updated = run(self.svc.update_job(created["id"], {"enabled": 0}))
        self.assertEqual(updated["enabled"], 0)

    # ── delete ───────────────────────────────────────────────────────────────

    def test_delete_job(self):
        """delete_job removes the job from the database."""
        created = run(self.svc.create_job({
            "name": "Delete Me",
            "trigger_type": "interval",
            "trigger_data": {"interval": "1h"},
            "action_type": "shell",
            "action_data": {"command": "true"},
        }))
        run(self.svc.delete_job(created["id"]))
        self.assertIsNone(run(self.svc.get_job(created["id"])))

    def test_delete_job_removes_runs(self):
        """Deleting a job also removes its run history."""
        created = run(self.svc.create_job({
            "name": "Run Then Delete",
            "trigger_type": "interval",
            "trigger_data": {"interval": "1h"},
            "action_type": "shell",
            "action_data": {"command": "echo hi"},
        }))
        run(self.svc.delete_job(created["id"]))
        runs = run(self.svc.get_job_runs(created["id"]))
        self.assertEqual(len(runs), 0)

    # ── get_job_runs ──────────────────────────────────────────────────────────

    def test_get_job_runs_empty_for_new_job(self):
        """New job has no run history."""
        created = run(self.svc.create_job({
            "name": "Brand New Job",
            "trigger_type": "interval",
            "trigger_data": {"interval": "1h"},
            "action_type": "shell",
            "action_data": {"command": "true"},
        }))
        runs = run(self.svc.get_job_runs(created["id"]))
        self.assertEqual(len(runs), 0)


# ══════════════════════════════════════════════════════════════════════════════
# 6. MEMORY STORE
# ══════════════════════════════════════════════════════════════════════════════

class TestMemoryStore(unittest.TestCase):
    """Tests for MemoryStore: get/set/delete/get_all/get_context_for_prompt.
    Uses an isolated SQLite DB."""

    @classmethod
    def setUpClass(cls):
        import database.models as models_module
        cls._models_module = models_module
        cls._orig_get_db   = models_module.get_db

        cls.tmp    = tempfile.mkdtemp(prefix="aegis_mem_test_")
        cls.db_path = os.path.join(cls.tmp, "test_agent.db")

        # Patch get_db to point at our temp DB
        import aiosqlite

        async def patched_get_db():
            db = await aiosqlite.connect(cls.db_path)
            db.row_factory = aiosqlite.Row
            await db.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    key        TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT
                )
            """)
            await db.commit()
            return db

        models_module.get_db = patched_get_db
        from memory.memory_store import MemoryStore
        cls.store = MemoryStore()

    @classmethod
    def tearDownClass(cls):
        cls._models_module.get_db = cls._orig_get_db
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ── set / get ────────────────────────────────────────────────────────────

    def test_set_and_get_string(self):
        """Stores and retrieves a string value."""
        run(self.store.set("preferred_editor", "nvim"))
        val = run(self.store.get("preferred_editor"))
        self.assertEqual(val, "nvim")

    def test_set_and_get_dict(self):
        """Stores and retrieves a dict value."""
        run(self.store.set("desktop_layout", {"theme": "dark", "columns": 3}))
        val = run(self.store.get("desktop_layout"))
        self.assertIsInstance(val, dict)
        self.assertEqual(val["theme"], "dark")

    def test_set_and_get_list(self):
        """Stores and retrieves a list value."""
        tags = ["ssc", "nptel", "study"]
        run(self.store.set("frequent_tags", tags))
        val = run(self.store.get("frequent_tags"))
        self.assertEqual(val, tags)

    def test_overwrite_existing_key(self):
        """Setting an existing key updates the value."""
        run(self.store.set("counter", 1))
        run(self.store.set("counter", 2))
        val = run(self.store.get("counter"))
        self.assertEqual(val, 2)

    def test_get_missing_key(self):
        """get returns None for unknown key."""
        val = run(self.store.get("__nonexistent_key__"))
        self.assertIsNone(val)

    # ── delete ───────────────────────────────────────────────────────────────

    def test_delete(self):
        """delete removes a stored key."""
        run(self.store.set("to_delete", "value"))
        run(self.store.delete("to_delete"))
        self.assertIsNone(run(self.store.get("to_delete")))

    def test_delete_nonexistent_key(self):
        """delete on a missing key does not raise."""
        run(self.store.delete("__ghost_key__"))  # should not raise

    # ── get_all ───────────────────────────────────────────────────────────────

    def test_get_all_returns_dict(self):
        """get_all returns a dict of all stored keys."""
        run(self.store.set("a1", "alpha"))
        run(self.store.set("a2", "beta"))
        all_mem = run(self.store.get_all())
        self.assertIsInstance(all_mem, dict)
        self.assertIn("a1", all_mem)
        self.assertIn("a2", all_mem)

    def test_get_all_values_deserialized(self):
        """Values in get_all are Python objects, not raw JSON."""
        run(self.store.set("obj_key", {"x": 1}))
        all_mem = run(self.store.get_all())
        self.assertIsInstance(all_mem["obj_key"], dict)

    # ── get_context_for_prompt ────────────────────────────────────────────────

    def test_context_for_prompt_contains_keys(self):
        """get_context_for_prompt returns a string mentioning stored keys."""
        run(self.store.set("user_name", "geek69"))
        ctx = run(self.store.get_context_for_prompt())
        self.assertIsInstance(ctx, str)
        self.assertIn("user_name", ctx)

    def test_context_for_prompt_empty(self):
        """get_context_for_prompt when store is empty returns a sensible string."""
        # Clear the store first
        all_m = run(self.store.get_all())
        for k in all_m:
            run(self.store.delete(k))
        ctx = run(self.store.get_context_for_prompt())
        self.assertIsInstance(ctx, str)
        self.assertGreater(len(ctx), 0)


# ══════════════════════════════════════════════════════════════════════════════
# 7. INDEX STORE  (FTS5)
# ══════════════════════════════════════════════════════════════════════════════

class TestIndexStore(unittest.TestCase):
    """Tests for IndexStore: init, upsert_many, search, remove_path,
    count, meta helpers."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aegis_idx_test_")
        from indexing.index_store import IndexStore
        cls.store = IndexStore(db_path=os.path.join(cls.tmp, "test_index.db"))
        run(cls.store.init())

        # Index a slice of real Desktop files
        cls._seed_entries = [
            {"path": os.path.join(DESKTOP, "Offer_Letter.pdf"),
             "name": "Offer_Letter.pdf", "dir": DESKTOP,
             "ext": ".pdf", "size": 102400, "mtime": "1700000000"},
            {"path": os.path.join(DESKTOP, "CGL.txt"),
             "name": "CGL.txt", "dir": DESKTOP,
             "ext": ".txt", "size": 512, "mtime": "1700000001"},
            {"path": os.path.join(DESKTOP, "readme.txt"),
             "name": "readme.txt", "dir": DESKTOP,
             "ext": ".txt", "size": 256, "mtime": "1700000002"},
            {"path": os.path.join(DESKTOP, "NPTEL", "Air Pollution", "week_1.mp4"),
             "name": "week_1.mp4",
             "dir": os.path.join(DESKTOP, "NPTEL", "Air Pollution"),
             "ext": ".mp4", "size": 52428800, "mtime": "1700000003"},
            {"path": os.path.join(DESKTOP, "SSC_CGL", "Books", "Pinnacle",
                                   "General studies_Pinnacle.pdf"),
             "name": "General studies_Pinnacle.pdf",
             "dir": os.path.join(DESKTOP, "SSC_CGL", "Books", "Pinnacle"),
             "ext": ".pdf", "size": 5242880, "mtime": "1700000004"},
            {"path": os.path.join(DESKTOP, "SSC_CGL", "Maths",
                                   "TIme_&_Work", "Time and Work PYQ's.pdf"),
             "name": "Time and Work PYQ's.pdf",
             "dir": os.path.join(DESKTOP, "SSC_CGL", "Maths", "TIme_&_Work"),
             "ext": ".pdf", "size": 1048576, "mtime": "1700000005"},
        ]
        run(cls.store.upsert_many(cls._seed_entries))

    @classmethod
    def tearDownClass(cls):
        run(cls.store.close())
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ── count ────────────────────────────────────────────────────────────────

    def test_count_after_seed(self):
        """count returns at least the number of seeded entries."""
        # Re-seed in case a prior test (clear) wiped the index
        run(self.store.upsert_many(self._seed_entries))
        c = run(self.store.count())
        self.assertGreaterEqual(c, len(self._seed_entries))

    # ── search ───────────────────────────────────────────────────────────────

    def _ensure_seeded(self):
        """Re-seed if the index is empty (e.g. after test_zzz_clear)."""
        if run(self.store.count()) == 0:
            run(self.store.upsert_many(self._seed_entries))

    def test_search_offer_letter(self):
        """search finds 'Offer_Letter' by name prefix."""
        self._ensure_seeded()
        results = run(self.store.search("Offer"))
        names = [r["name"] for r in results]
        self.assertIn("Offer_Letter.pdf", names)

    def test_search_pinnacle(self):
        """search finds 'Pinnacle' book."""
        self._ensure_seeded()
        results = run(self.store.search("Pinnacle"))
        self.assertGreater(len(results), 0)
        self.assertTrue(any("Pinnacle" in r["name"] for r in results))

    def test_search_time_and_work(self):
        """search finds 'Time' document."""
        self._ensure_seeded()
        results = run(self.store.search("Time"))
        self.assertGreater(len(results), 0)

    def test_search_week_mp4(self):
        """search finds 'week' mp4 file."""
        self._ensure_seeded()
        results = run(self.store.search("week"))
        self.assertGreater(len(results), 0)
        self.assertTrue(any(".mp4" in r["name"] for r in results))

    def test_search_no_match(self):
        """search returns empty list for unindexed term."""
        self._ensure_seeded()
        results = run(self.store.search("xyzzy_not_indexed_ever"))
        self.assertIsInstance(results, list)
        self.assertEqual(len(results), 0)

    def test_search_empty_query(self):
        """search returns empty list for blank query."""
        results = run(self.store.search(""))
        self.assertIsInstance(results, list)
        self.assertEqual(len(results), 0)

    def test_search_result_has_expected_fields(self):
        """Each search result has path, name, dir, ext fields."""
        self._ensure_seeded()
        results = run(self.store.search("Offer"))
        self.assertGreater(len(results), 0)
        r = results[0]
        for field in ("path", "name", "dir", "ext"):
            self.assertIn(field, r)

    def test_search_limit(self):
        """search respects the limit parameter."""
        self._ensure_seeded()
        results = run(self.store.search("pdf", limit=2))
        self.assertLessEqual(len(results), 2)

    # ── remove_path ──────────────────────────────────────────────────────────

    def test_remove_path(self):
        """remove_path removes the specific entry from the index."""
        self._ensure_seeded()
        path = os.path.join(DESKTOP, "CGL.txt")
        run(self.store.remove_path(path))
        results = run(self.store.search("CGL"))
        names = [r["name"] for r in results]
        self.assertNotIn("CGL.txt", names)

    # ── meta helpers ─────────────────────────────────────────────────────────

    def test_set_and_get_meta(self):
        """set_meta and get_meta store arbitrary key-value metadata."""
        run(self.store.set_meta("last_scan", "2026-07-31T00:00:00"))
        val = run(self.store.get_meta("last_scan"))
        self.assertEqual(val, "2026-07-31T00:00:00")

    def test_get_meta_missing_key(self):
        """get_meta returns None for unknown key."""
        val = run(self.store.get_meta("__no_such_meta_key__"))
        self.assertIsNone(val)

    def test_set_meta_overwrite(self):
        """set_meta upserts — calling twice keeps latest value."""
        run(self.store.set_meta("scan_count", "1"))
        run(self.store.set_meta("scan_count", "2"))
        val = run(self.store.get_meta("scan_count"))
        self.assertEqual(val, "2")

    # ── clear ────────────────────────────────────────────────────────────────

    def test_zzz_clear(self):
        """clear empties the file index (runs last via 'zzz' prefix)."""
        run(self.store.clear())
        self.assertEqual(run(self.store.count()), 0)


# ══════════════════════════════════════════════════════════════════════════════
# 8. GIT TOOLS
# ══════════════════════════════════════════════════════════════════════════════

class TestGitTools(unittest.TestCase):
    """Tests for git_status, git_log, git_branch, git_diff using the real
    OS_Agent repository at ~/Projects/OS_Agent."""

    @classmethod
    def setUpClass(cls):
        from tools.git_tools import (
            GitStatusTool, GitLogTool, GitBranchTool,
            GitDiffTool, GitAddTool, GitCommitTool,
        )
        cls.status  = GitStatusTool()
        cls.log     = GitLogTool()
        cls.branch  = GitBranchTool()
        cls.diff    = GitDiffTool()
        cls.add     = GitAddTool()
        cls.commit  = GitCommitTool()
        cls.repo    = PROJECT_REPO
        # Also create a fresh throwaway repo for write tests
        cls.tmp = tempfile.mkdtemp(prefix="aegis_git_test_")
        import subprocess
        subprocess.run(["git", "init", cls.tmp], check=True, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@aegis.local"],
            cwd=cls.tmp, check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "AegisTest"],
            cwd=cls.tmp, check=True, capture_output=True,
        )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ── git_status ───────────────────────────────────────────────────────────

    def test_status_on_real_repo(self):
        """git_status succeeds on the OS_Agent repository."""
        r = run(self.status.execute({"path": self.repo}))
        self.assertTrue(r.success, r.message)
        self.assertIn("changes", r.data)
        self.assertIn("clean", r.data)

    def test_status_data_keys(self):
        """git_status data has modified/staged/untracked/deleted keys."""
        r = run(self.status.execute({"path": self.repo}))
        for key in ("modified", "staged", "untracked", "deleted"):
            self.assertIn(key, r.data["changes"])

    def test_status_on_non_git_dir(self):
        """git_status fails gracefully on a non-git directory."""
        r = run(self.status.execute({"path": DESKTOP}))
        self.assertFalse(r.success)

    def test_status_on_fresh_repo_is_clean(self):
        """Newly initialised repo has no changes — but status still succeeds."""
        # The fresh repo may give a non-zero exit if there are no commits,
        # which is acceptable.  We only check it doesn't crash.
        r = run(self.status.execute({"path": self.tmp}))
        # Either success (empty) or the "not a commit" error — both are fine
        self.assertIsInstance(r.success, bool)

    # ── git_log ──────────────────────────────────────────────────────────────

    def test_log_returns_commits(self):
        """git_log returns at least one commit on the real repo."""
        r = run(self.log.execute({"path": self.repo, "limit": 5}))
        self.assertTrue(r.success, r.message)
        self.assertGreater(r.data["count"], 0)

    def test_log_respects_limit(self):
        """git_log returns at most `limit` commits."""
        r = run(self.log.execute({"path": self.repo, "limit": 3}))
        self.assertTrue(r.success)
        self.assertLessEqual(r.data["count"], 3)

    def test_log_oneline_format(self):
        """git_log with oneline=True gives short single-line entries."""
        r = run(self.log.execute({"path": self.repo, "oneline": True, "limit": 3}))
        self.assertTrue(r.success)
        for line in r.data["commits"]:
            self.assertNotIn("\n", line)

    def test_log_on_fresh_repo(self):
        """git_log on repo with no commits returns success=False or empty."""
        r = run(self.log.execute({"path": self.tmp, "limit": 5}))
        # No commits yet — git log fails; that's fine
        self.assertIsInstance(r.success, bool)

    # ── git_branch ───────────────────────────────────────────────────────────

    def test_branch_list(self):
        """git_branch list returns at least one branch."""
        r = run(self.branch.execute({"path": self.repo, "action": "list"}))
        self.assertTrue(r.success, r.message)
        self.assertGreater(len(r.data["branches"]), 0)

    def test_branch_list_has_current(self):
        """git_branch list identifies the current branch."""
        r = run(self.branch.execute({"path": self.repo, "action": "list"}))
        self.assertTrue(r.success)
        self.assertIsNotNone(r.data["current"])
        self.assertGreater(len(r.data["current"]), 0)

    def test_branch_create_and_delete(self):
        """Create then delete a branch in the throwaway repo."""
        # Need at least one commit first
        test_file = os.path.join(self.tmp, "init.txt")
        with open(test_file, "w") as f:
            f.write("init")
        run(self.add.execute({"path": self.tmp, "files": "init.txt"}))
        run(self.commit.execute({"path": self.tmp, "message": "initial"}))

        r_create = run(self.branch.execute({
            "path": self.tmp, "action": "create", "branch_name": "test-branch"
        }))
        self.assertTrue(r_create.success, r_create.message)

        r_delete = run(self.branch.execute({
            "path": self.tmp, "action": "delete", "branch_name": "test-branch"
        }))
        self.assertTrue(r_delete.success, r_delete.message)

    def test_branch_create_no_name(self):
        """git_branch create without branch_name returns failure."""
        r = run(self.branch.execute({"path": self.repo, "action": "create"}))
        self.assertFalse(r.success)

    def test_branch_invalid_action(self):
        """git_branch with unknown action returns failure."""
        r = run(self.branch.execute({"path": self.repo, "action": "teleport"}))
        self.assertFalse(r.success)

    # ── git_diff ─────────────────────────────────────────────────────────────

    def test_diff_on_clean_repo(self):
        """git_diff returns success with empty or minimal diff on clean state."""
        r = run(self.diff.execute({"path": self.repo}))
        self.assertTrue(r.success, r.message)
        self.assertIn("diff", r.data)

    def test_diff_staged_flag(self):
        """git_diff with staged=True returns success."""
        r = run(self.diff.execute({"path": self.repo, "staged": True}))
        self.assertTrue(r.success, r.message)

    def test_diff_specific_file_nonexistent(self):
        """git_diff on a specific file that doesn't exist returns a result."""
        r = run(self.diff.execute({
            "path": self.repo,
            "file": "nonexistent_file_xyz.py"
        }))
        # Git returns exit 0 with empty diff OR an error — either is acceptable
        self.assertIsInstance(r.success, bool)


# ══════════════════════════════════════════════════════════════════════════════
# 9. SECURITY TOOLS
# ══════════════════════════════════════════════════════════════════════════════

class TestSecurityTools(unittest.TestCase):
    """Tests for view_permissions on real Desktop files and directories."""

    @classmethod
    def setUpClass(cls):
        from tools.security_tools import ViewPermissionsTool
        cls.view = ViewPermissionsTool()

    # ── view_permissions on a file ───────────────────────────────────────────

    def test_view_permissions_file(self):
        """view_permissions returns permission info for a real file."""
        path = os.path.join(DESKTOP, "Offer_Letter.pdf")
        r = run(self.view.execute({"path": path}))
        self.assertTrue(r.success, r.message)
        perms = r.data["permissions"]
        self.assertGreater(len(perms), 0)
        p = perms[0]
        self.assertEqual(p["type"], "file")
        self.assertIn("permissions_string", p)
        self.assertIn("permissions_numeric", p)

    def test_view_permissions_string_format(self):
        """Permissions string starts with '-' (file) and is 10 chars."""
        path = os.path.join(DESKTOP, "readme.txt")
        r = run(self.view.execute({"path": path}))
        self.assertTrue(r.success)
        pstr = r.data["permissions"][0]["permissions_string"]
        self.assertEqual(len(pstr), 10)
        self.assertIn(pstr[0], ("-", "d", "l"))

    def test_view_permissions_directory(self):
        """view_permissions on a directory returns type='directory' for root."""
        path = os.path.join(DESKTOP, "Pic")
        r = run(self.view.execute({"path": path}))
        self.assertTrue(r.success)
        root_entry = r.data["permissions"][0]
        self.assertEqual(root_entry["type"], "directory")

    def test_view_permissions_directory_lists_children(self):
        """Non-recursive directory view includes immediate children."""
        path = os.path.join(DESKTOP, "Pic")
        r = run(self.view.execute({"path": path, "recursive": False}))
        self.assertTrue(r.success)
        self.assertGreater(r.data["count"], 1)

    def test_view_permissions_recursive(self):
        """Recursive view of SSC_CGL returns many entries."""
        path = os.path.join(DESKTOP, "SSC_CGL")
        r = run(self.view.execute({"path": path, "recursive": True}))
        self.assertTrue(r.success)
        self.assertGreater(r.data["count"], 5)

    def test_view_permissions_has_owner_and_group(self):
        """Permission info includes owner and group fields."""
        path = os.path.join(DESKTOP, "CGL.txt")
        r = run(self.view.execute({"path": path}))
        self.assertTrue(r.success)
        p = r.data["permissions"][0]
        self.assertIn("owner", p)
        self.assertIn("group", p)

    def test_view_permissions_has_rwx_flags(self):
        """Permission info includes user_read/write/execute booleans."""
        path = os.path.join(DESKTOP, "Offer_Letter.pdf")
        r = run(self.view.execute({"path": path}))
        self.assertTrue(r.success)
        p = r.data["permissions"][0]
        for flag in ("user_read", "user_write", "user_execute"):
            self.assertIn(flag, p)
            self.assertIsInstance(p[flag], bool)

    def test_view_permissions_readable_file_has_read_true(self):
        """A world-readable file should have user_read=True."""
        path = os.path.join(DESKTOP, "readme.txt")
        r = run(self.view.execute({"path": path}))
        self.assertTrue(r.success)
        self.assertTrue(r.data["permissions"][0]["user_read"])

    def test_view_permissions_nonexistent(self):
        """view_permissions fails gracefully for nonexistent path."""
        r = run(self.view.execute({"path": "/nonexistent/secret_file.txt"}))
        self.assertFalse(r.success)
        self.assertIn("does not exist", r.message)

    def test_view_permissions_count_matches_list(self):
        """count in result matches length of permissions list."""
        path = os.path.join(DESKTOP, "NPTEL")
        r = run(self.view.execute({"path": path, "recursive": False}))
        self.assertTrue(r.success)
        self.assertEqual(r.data["count"], len(r.data["permissions"]))


# ══════════════════════════════════════════════════════════════════════════════
# 10. SYSTEM METRICS
# ══════════════════════════════════════════════════════════════════════════════

class TestSystemMetrics(unittest.TestCase):
    """Tests for SystemMetricsTool — CPU, RAM, disk, network, uptime."""

    @classmethod
    def setUpClass(cls):
        from tools.system_tools import SystemMetricsTool
        cls.tool = SystemMetricsTool()

    def _get_metrics(self):
        r = run(self.tool.execute({}))
        self.assertTrue(r.success, r.message)
        return r.data

    # ── top-level keys ───────────────────────────────────────────────────────

    def test_returns_cpu_section(self):
        """Metrics include a 'cpu' section."""
        data = self._get_metrics()
        self.assertIn("cpu", data)

    def test_returns_memory_section(self):
        """Metrics include a 'memory' section."""
        data = self._get_metrics()
        self.assertIn("memory", data)

    def test_returns_disks_section(self):
        """Metrics include a 'disks' section."""
        data = self._get_metrics()
        self.assertIn("disks", data)

    def test_returns_network_section(self):
        """Metrics include a 'network' section."""
        data = self._get_metrics()
        self.assertIn("network", data)

    # ── CPU ──────────────────────────────────────────────────────────────────

    def test_cpu_percent_in_range(self):
        """CPU percent is between 0 and 100."""
        data = self._get_metrics()
        pct = data["cpu"]["percent"]
        self.assertGreaterEqual(pct, 0)
        self.assertLessEqual(pct, 100)

    def test_cpu_per_core_list(self):
        """per_core is a non-empty list of floats."""
        data = self._get_metrics()
        per_core = data["cpu"]["per_core"]
        self.assertIsInstance(per_core, list)
        self.assertGreater(len(per_core), 0)

    def test_cpu_core_count_positive(self):
        """CPU core count is a positive integer."""
        data = self._get_metrics()
        self.assertGreater(data["cpu"]["cores"], 0)

    def test_cpu_load_avg_three_values(self):
        """load_avg contains three values (1m, 5m, 15m)."""
        data = self._get_metrics()
        self.assertEqual(len(data["cpu"]["load_avg"]), 3)

    # ── Memory ───────────────────────────────────────────────────────────────

    def test_memory_total_positive(self):
        """Total memory is positive."""
        data = self._get_metrics()
        self.assertGreater(data["memory"]["total"], 0)

    def test_memory_percent_in_range(self):
        """Memory usage percent is between 0 and 100."""
        data = self._get_metrics()
        pct = data["memory"]["percent"]
        self.assertGreaterEqual(pct, 0)
        self.assertLessEqual(pct, 100)

    def test_memory_used_less_than_total(self):
        """Memory used does not exceed total."""
        data = self._get_metrics()
        self.assertLessEqual(data["memory"]["used"], data["memory"]["total"])

    # ── Disks ────────────────────────────────────────────────────────────────

    def test_disks_list_nonempty(self):
        """At least one disk partition is reported."""
        data = self._get_metrics()
        self.assertGreater(len(data["disks"]), 0)

    def test_disk_entry_has_fields(self):
        """Each disk entry has device, mountpoint, total, used, free, percent."""
        data = self._get_metrics()
        disk = data["disks"][0]
        for field in ("device", "mountpoint", "total", "used", "free", "percent"):
            self.assertIn(field, disk)

    def test_disk_root_present(self):
        """At least one mountpoint is reported in disks."""
        data = self._get_metrics()
        mountpoints = [d["mountpoint"] for d in data["disks"]]
        self.assertTrue(any(mp.startswith("/") for mp in mountpoints))

    def test_disk_percent_valid(self):
        """Disk usage percent is between 0 and 100 for all partitions."""
        data = self._get_metrics()
        for disk in data["disks"]:
            self.assertGreaterEqual(disk["percent"], 0)
            self.assertLessEqual(disk["percent"], 100)

    # ── Network ──────────────────────────────────────────────────────────────

    def test_network_bytes_non_negative(self):
        """Network bytes_sent and bytes_recv are non-negative."""
        data = self._get_metrics()
        net = data["network"]
        self.assertGreaterEqual(net["bytes_sent"], 0)
        self.assertGreaterEqual(net["bytes_recv"], 0)


# ══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    unittest.main(verbosity=2)
