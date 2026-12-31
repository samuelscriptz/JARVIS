"""
J.A.R.V.I.S. Tool — Web Search (Tavily)
"""

from tools.base import register_tool
import config


@register_tool(
    name="web_search",
    description=(
        "Search the web for current information on any topic. "
        "Returns a summary of top results with source URLs. "
        "Use this when the user asks about recent events, facts you're unsure about, "
        "or anything that benefits from real-time information."
    ),
    parameters={
        "query": {
            "type": "str",
            "description": "The search query string.",
            "required": True,
        },
    },
)
def web_search(query: str) -> str:
    if not config.TAVILY_API_KEY:
        return (
            "Web search is not available — TAVILY_API_KEY is not configured. "
            "Please add it to the .env file to enable this feature."
        )

    try:
        from tavily import TavilyClient

        client = TavilyClient(api_key=config.TAVILY_API_KEY)
        response = client.search(query=query, max_results=5, search_depth="basic")

        results = response.get("results", [])
        if not results:
            return f"No results found for: {query}"

        lines: list[str] = [f"Search results for: {query}\n"]
        for i, r in enumerate(results, 1):
            title = r.get("title", "No title")
            url = r.get("url", "")
            snippet = r.get("content", "")[:300]
            lines.append(f"{i}. {title}\n   {snippet}\n   Source: {url}\n")

        return "\n".join(lines)

    except ImportError:
        return "tavily-python is not installed. Run: pip install tavily-python"
    except Exception as exc:
        return f"Search failed: {exc}"
