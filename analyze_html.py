"""Analyze the HTML structure of fundsforngos.org to build CSS-based extractors."""
from scrapling.fetchers import Fetcher

page = Fetcher.get("https://www2.fundsforngos.org/", stealthy_headers=True, follow_redirects=True, timeout=30)

# Look at article structure
articles = page.css("article")
print(f"Found {len(articles)} <article> elements")

for i, art in enumerate(articles[:3]):
    print(f"\n{'='*60}")
    print(f"Article {i}")
    cls = art.attrib.get("class", "")
    print(f"Classes: {cls[:100]}")

    # Title — use css() and get first
    titles = art.css("h2.entry-title a")
    if not titles:
        titles = art.css("h2 a")
    if not titles:
        titles = art.css(".entry-title a")
    if titles:
        t = titles[0]
        print(f"Title: {t.text}")
        print(f"Link: {t.attrib.get('href', '')}")

    # Excerpt
    excerpts = art.css(".entry-content p")
    if not excerpts:
        excerpts = art.css("p")
    if excerpts:
        print(f"Excerpt: {excerpts[0].text[:300]}")

    # Full text
    all_text = art.text[:600] if art.text else ""
    print(f"Full text: {all_text}")

# Check common selectors
print(f"\n{'='*60}")
print("Checking selectors...")
for sel in [".entry-title", "h2.entry-title", "article h2", ".entry-content"]:
    found = page.css(sel)
    if found:
        print(f"  {sel}: {len(found)} matches")
