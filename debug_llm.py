"""Debug the LLM call directly with fetched page text."""
import asyncio
import httpx
import json
import os
import re
from dotenv import load_dotenv

load_dotenv()

GROQ_KEY = os.environ.get("GROQ_API_KEY", "")

SYSTEM_PROMPT = """You are a grant information extraction assistant.
You will receive the text content of a web page. Your job is to extract ALL grants or funding opportunities found on the page.

For EACH grant found, extract:
- "organization": The name of the organization offering the grant
- "amount": The grant amount or funding range
- "country": The country or region where the grant is available
- "deadline": The application deadline in ISO format YYYY-MM-DD if possible
- "status": One of "Open", "Closed", "Upcoming", or "N/A"
- "url": A direct link to the specific grant page if available, otherwise "N/A"

Return ONLY a valid JSON array of objects. If no grants are found, return an empty array [].
Do NOT include any markdown formatting, code fences, or explanatory text — only the raw JSON array."""

# A small sample of the actual page text
SAMPLE_TEXT = """Open Call: Strengthening Productive Capacities of Medium Enterprises (Palestine)
Deadline: 18-May-2026
The SAWA II Project Call for Proposals offers over €4 million in funding to strengthen the sustainability, resilience, and competitiveness of medium enterprises in the West Bank.

Call for Concepts: GEF Small Grants Programme (Maldives)
Deadline: 30-May-2026
The GEF Small Grants Programme in Maldives provides funding for community-based projects.

Wessex Water Environment Fund for Community Environmental Projects (UK)
Deadline: 14-May-2026
Up to £2,000 available for environmental projects.

Call for Applications: Policy Research Grants Program (US)
Deadline: 10-Jun-2026
$50,000 grants for policy research.

Yosef Wosk Publication Grants for Heritage Publications (Canada)
Deadline: 01-Jul-2026
Grants for heritage publications."""


async def test_groq():
    print("Testing Groq API call...")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {GROQ_KEY}",
    }
    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Extract ALL grant details from this page content:\n\n{SAMPLE_TEXT}"},
        ],
        "temperature": 0.1,
        "max_tokens": 4096,
    }
    
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post("https://api.groq.com/openai/v1/chat/completions", headers=headers, json=payload)
            print(f"Status: {resp.status_code}")
            if resp.status_code != 200:
                print(f"Error body: {resp.text[:1000]}")
                return
            data = resp.json()
            raw = data["choices"][0]["message"]["content"]
            print(f"Raw LLM response ({len(raw)} chars):")
            print(raw[:2000])
            
            # Parse
            cleaned = re.sub(r"```(?:json)?\s*", "", raw).strip()
            cleaned = re.sub(r"```\s*$", "", cleaned).strip()
            result = json.loads(cleaned)
            print(f"\nParsed {len(result)} grants!")
            for g in result:
                print(f"  - {g.get('organization', 'N/A')}: {g.get('amount', 'N/A')}")
    except Exception as e:
        print(f"ERROR: {e}")
        import traceback
        traceback.print_exc()

asyncio.run(test_groq())
