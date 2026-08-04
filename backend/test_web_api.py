"""
Scratch verification for the Web Intelligence endpoints.
Boots the real FastAPI app (lifespan included) and hits:
    POST /api/web/search
    POST /api/web/scrape
    POST /api/web/synthesize
    POST /api/web/save-to-kb

Requires internet. The LLM step of synthesize degrades gracefully
(walks through search + scrape even if no LLM server is running).

Run from backend/:
    ./venv/bin/python test_web_api.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient

from main import app

passed = []
failed = []


def check(name, cond, extra=""):
    if cond:
        passed.append(name)
        print(f"  ✅ {name}")
    else:
        failed.append(name)
        print(f"  ❌ {name}  {extra}")


def main():
    with TestClient(app) as c:
        print("== /api/web/search ==")
        r = c.post("/api/web/search", json={"query": "Python 3.12 release notes", "max_results": 5})
        check("search 200", r.status_code == 200, r.text[:200])
        if r.status_code == 200:
            data = r.json()
            check("search has results", len(data.get("results", [])) > 0)
            first = data["results"][0]
            check("search result metadata",
                  all(k in first for k in ("title", "url", "domain", "favicon", "snippet")))
            check("search cache flag present", "cached" in data)
            # Second identical call should come from cache
            r2 = c.post("/api/web/search", json={"query": "Python 3.12 release notes", "max_results": 5})
            check("search served from cache", r2.status_code == 200 and r2.json().get("cached") is True)

        print("== /api/web/scrape ==")
        url = data["results"][0]["url"] if r.status_code == 200 and data.get("results") else "https://www.python.org/about/"
        r = c.post("/api/web/scrape", json={"url": url, "max_length": 3000})
        check("scrape 200", r.status_code == 200, r.text[:200])
        if r.status_code == 200:
            s = r.json()
            check("scrape extracted text", len(s.get("text", "")) > 50)
            check("scrape extracted links", isinstance(s.get("links"), list))

        print("== /api/web/synthesize ==")
        r = c.post("/api/web/synthesize", json={"query": "What is ASGI in Python?", "max_results": 3})
        check("synthesize 200", r.status_code == 200, r.text[:200])
        if r.status_code == 200:
            d = r.json()
            check("synthesize has synthesis text", bool(d.get("synthesis")))
            check("synthesize has sources", len(d.get("sources", [])) > 0)

        print("== /api/web/save-to-kb ==")
        r = c.post("/api/web/save-to-kb", json={
            "title": "Web Import Test",
            "content": "Verification snippet from test_web_api.py",
            "url": url,
            "tags": ["web-import"],
        })
        check("save-to-kb 200", r.status_code == 200, r.text[:200])
        if r.status_code == 200:
            note = r.json().get("note", {})
            check("save-to-kb returned note", note.get("id") and note.get("slug"))

    print("\n" + "=" * 46)
    print(f"PASSED: {len(passed)}  FAILED: {len(failed)}")
    for name in failed:
        print(f"  ✗ {name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
