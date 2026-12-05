"""
Web Intelligence routes (search, scrape, deep synthesis, save to KB).
"""
import asyncio
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.deps import deps
from knowledge.kb import kb
from tools.base import registry

router = APIRouter()


class WebSearchRequest(BaseModel):
    query: str
    max_results: int = 5


class WebScrapeRequest(BaseModel):
    url: str
    max_length: int = 5000


class WebSynthesizeRequest(BaseModel):
    query: str
    max_results: Optional[int] = 4


class SaveToKBRequest(BaseModel):
    title: str
    content: str
    url: Optional[str] = ""
    tags: Optional[List[str]] = []
    project: Optional[str] = "Web Imports"


@router.post("/api/web/search")
async def web_search(request: WebSearchRequest):
    tool = registry.get("web_search")
    if not tool:
        raise HTTPException(status_code=503, detail="web_search tool not available")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/web/scrape")
async def web_scrape(request: WebScrapeRequest):
    tool = registry.get("web_scrape")
    if not tool:
        raise HTTPException(status_code=503, detail="web_scrape tool not available")
    result = await tool.execute(request.model_dump())
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/web/synthesize")
async def web_synthesize(request: WebSynthesizeRequest):
    search_tool = registry.get("web_search")
    scrape_tool = registry.get("web_scrape")
    if not search_tool or not scrape_tool:
        raise HTTPException(status_code=503, detail="Web tools not available")

    search_res = await search_tool.execute({"query": request.query, "max_results": request.max_results or 4})
    if not search_res.success:
        raise HTTPException(status_code=400, detail=search_res.message)

    results = search_res.data.get("results", [])
    if not results:
        return {
            "query": request.query,
            "synthesis": f"No web search results found for '{request.query}'.",
            "sources": [],
            "scraped_count": 0,
        }

    async def fetch_one(r):
        try:
            scr = await scrape_tool.execute({"url": r["url"], "max_length": 1500})
            if scr.success:
                return {
                    "title": r.get("title", r["url"]),
                    "url": r["url"],
                    "domain": r.get("domain", ""),
                    "snippet": r.get("snippet", ""),
                    "text": scr.data.get("text", "")[:1200],
                }
        except Exception:
            pass
        return {
            "title": r.get("title", r["url"]),
            "url": r["url"],
            "domain": r.get("domain", ""),
            "snippet": r.get("snippet", ""),
            "text": r.get("snippet", ""),
        }

    scraped_sources = await asyncio.gather(*[fetch_one(r) for r in results[:4]])

    context_blocks = []
    for i, s in enumerate(scraped_sources, 1):
        context_blocks.append(
            f"Source [{i}]: {s['title']} ({s['url']})\nSnippet: {s['snippet']}\nContent excerpt:\n{s['text']}\n"
        )

    prompt = (
        f"You are an AI research assistant. Synthesize a detailed, well-structured answer to the query based strictly on the provided web search sources.\n\n"
        f'Query: "{request.query}"\n\n'
        f"--- Web Sources ---\n" + "\n".join(context_blocks) + "\n\n"
        f"Instructions:\n"
        f"- Provide a comprehensive, clear synthesis with key findings, markdown formatting, bullet points, and citations in the format [1], [2] where appropriate.\n"
        f"- Keep the tone professional, objective, and informative."
    )

    llm_resp = await deps.llm_client.chat(messages=[{"role": "user", "content": prompt}], temperature=0.2)
    synthesis_text = llm_resp.get("content") or "Synthesis could not be generated."

    return {
        "query": request.query,
        "synthesis": synthesis_text,
        "sources": scraped_sources,
        "scraped_count": len(scraped_sources),
    }


@router.post("/api/web/save-to-kb")
async def save_web_to_kb(request: SaveToKBRequest):
    try:
        tags = list(request.tags or ["web-import"])
        if "web" not in tags:
            tags.append("web")

        full_content = request.content
        if request.url:
            full_content = f"Source URL: [{request.url}]({request.url})\n\n" + full_content

        note = await kb.create_note(
            title=request.title,
            content=full_content,
            tags=tags,
            project=request.project or "Web Imports",
        )
        return {"success": True, "note": note, "message": f"Saved '{request.title}' to Knowledge Base"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save to KB: {str(e)}")
