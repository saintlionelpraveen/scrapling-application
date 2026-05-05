"""
mcp_server.py — MCP wrapper for the Grant Scraper.

Exposes the scraper functionalities as MCP tools so that any MCP-compatible
AI client (like Claude Desktop or Gemini) can use them to extract, view,
and manage grants.
"""
from mcp.server.fastmcp import FastMCP
from scraper import scrape_grants
from database import init_db, upsert_grant, get_all_grants, delete_grant, clear_all_grants

# Initialize FastMCP server
mcp = FastMCP("Grant Scraper", dependencies=["scrapling", "mcp"])

@mcp.tool()
async def scrape_url(url: str, page_limit: int = 1, ai_model: str = "auto") -> dict:
    """
    Scrape a given URL for grant opportunities and save them to the database.
    
    Args:
        url: The base URL to scrape (e.g., https://www2.fundsforngos.org/)
        page_limit: Maximum number of pages to follow (1 = just the given URL, 0 = all discovered)
        ai_model: 'auto' (smart fallback), 'none' (pattern only), 'groq', or 'gemini'
        
    Returns:
        dict: A summary of the scrape including how many grants were saved.
    """
    init_db()
    
    # Scrape the grants using Scrapling
    result = await scrape_grants(url, page_limit=page_limit, llm_provider=ai_model)
    
    # Persist the scraped grants
    saved = 0
    for grant in result["grants"]:
        try:
            upsert_grant(grant, source_url=url)
            saved += 1
        except Exception:
            pass
            
    return {
        "success": True,
        "grants_found": len(result["grants"]),
        "grants_saved_to_db": saved,
        "metadata": result["metadata"]
    }

@mcp.tool()
def list_grants() -> list[dict]:
    """
    Retrieve all scraped grants from the database.
    Expired grants (deadline passed) are automatically filtered out.
    """
    init_db()
    return get_all_grants()

@mcp.tool()
def remove_grant(grant_id: int) -> str:
    """
    Remove a specific grant from the database by its ID.
    
    Args:
        grant_id: The ID of the grant to remove.
    """
    init_db()
    if delete_grant(grant_id):
        return f"Successfully deleted grant ID {grant_id}."
    return f"Failed to delete grant ID {grant_id} - not found."

@mcp.tool()
def clear_all_data() -> str:
    """
    Clear all scraped grants from the database.
    """
    init_db()
    count = clear_all_grants()
    return f"Successfully cleared {count} grants from the database."

if __name__ == "__main__":
    # Runs the standard stdio MCP transport
    mcp.run()
