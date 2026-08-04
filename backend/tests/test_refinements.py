"""
Pytest Suite for AEGIS Core Refinements.
Tests PolicyEngine realpath protection, TTLCache invalidation, and LLM JSON parsing repair.
"""

try:
    import pytest
except ImportError:
    import unittest
    raise unittest.SkipTest("pytest is not installed")

import os
import asyncio
from permissions.policy import PolicyEngine
from cache.cache import TTLCache
from llm.client import LLMClient


@pytest.mark.asyncio
async def test_policy_engine_symlink_and_realpath():
    policy = PolicyEngine()
    policy.allowed_paths = [os.path.realpath("/tmp")]
    policy.denied_paths = [os.path.realpath("/etc")]

    # Test allowed path
    res1 = policy.validate("/tmp/test.txt")
    assert res1["allowed"] is True

    # Test denied path
    res2 = policy.validate("/etc/passwd")
    assert res2["allowed"] is False


@pytest.mark.asyncio
async def test_ttl_cache_invalidation():
    cache = TTLCache(maxsize=100, ttl=60.0)
    await cache.set("k1", {"path": "/tmp/aegis_test/file1.txt"})
    await cache.set("k2", {"path": "/tmp/aegis_test/file2.txt"})
    await cache.set("k3", {"path": "/home/user/other.txt"})

    # Invalidate /tmp/aegis_test
    count = await cache.invalidate_path("/tmp/aegis_test")
    assert count == 2
    assert await cache.get("k1") is None
    assert await cache.get("k3") is not None


def test_llm_json_repair():
    client = LLMClient()
    
    # Test markdown fenced JSON with trailing commas
    malformed = '''
    ```json
    {
        "goal": "test goal",
        "summary": "testing repair",
        "steps": [
            {"step_index": 0, "tool": "search_files",},
        ],
    }
    ```
    '''
    parsed, err = client._repair_and_parse_json(malformed)
    assert parsed is not None
    assert parsed["goal"] == "test goal"
    assert len(parsed["steps"]) == 1
