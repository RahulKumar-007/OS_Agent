"""
Unittest Suite for AEGIS Core Refinements.
"""

import unittest
import asyncio
import os
import sys

# Ensure backend directory is on sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from permissions.policy import PolicyEngine
from cache.cache import TTLCache
from llm.client import LLMClient


class TestAEGISRefinements(unittest.TestCase):

    def test_policy_engine_symlink_and_realpath(self):
        policy = PolicyEngine()
        policy.allowed_paths = [os.path.realpath("/tmp")]
        policy.denied_paths = [os.path.realpath("/etc")]

        # Test allowed path
        res1 = policy.validate("/tmp/test.txt")
        self.assertTrue(res1["allowed"])

        # Test denied path
        res2 = policy.validate("/etc/passwd")
        self.assertFalse(res2["allowed"])

    def test_ttl_cache_invalidation(self):
        async def run_cache_test():
            cache = TTLCache(maxsize=100, ttl=60.0)
            await cache.set("k1", {"path": "/tmp/aegis_test/file1.txt"})
            await cache.set("k2", {"path": "/tmp/aegis_test/file2.txt"})
            await cache.set("k3", {"path": "/home/user/other.txt"})

            count = await cache.invalidate_path("/tmp/aegis_test")
            self.assertEqual(count, 2)
            self.assertIsNone(await cache.get("k1"))
            self.assertIsNotNone(await cache.get("k3"))

        asyncio.run(run_cache_test())

    def test_llm_json_repair(self):
        client = LLMClient()
        
        malformed = '''
        ```json
        {
            "goal": "test goal",
            "summary": "testing repair",
            "steps": [
                {"step_index": 0, "tool": "search_files",}
            ]
        }
        ```
        '''
        parsed, err = client._repair_and_parse_json(malformed)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["goal"], "test goal")
        self.assertEqual(len(parsed["steps"]), 1)


if __name__ == "__main__":
    unittest.main()
