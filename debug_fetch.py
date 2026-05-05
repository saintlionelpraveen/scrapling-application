"""Quick debug script to see what Scrapling fetches from the target URL."""
from scrapling.fetchers import Fetcher

url = "https://www2.fundsforngos.org/"
print(f"Fetching: {url}")

try:
    page = Fetcher.get(url, stealthy_headers=True, follow_redirects=True, timeout=30)
    print(f"Status: {page.status}")
    text = page.get_all_text(ignore_tags=("script", "style", "noscript", "iframe"))
    print(f"Text length: {len(text)} chars")
    print("=" * 80)
    print("FIRST 3000 CHARS:")
    print("=" * 80)
    print(text[:3000])
    print("=" * 80)
    print("LAST 2000 CHARS:")
    print("=" * 80)
    print(text[-2000:])
    
    # Also check links
    print("\n" + "=" * 80)
    print("GRANT-RELATED LINKS found:")
    print("=" * 80)
    count = 0
    for a in page.css("a[href]"):
        href = a.attrib.get("href", "")
        link_text = a.text.strip() if hasattr(a, 'text') and a.text else ""
        if len(link_text) > 10:
            count += 1
            if count <= 30:
                print(f"  [{link_text[:80]}] -> {href[:120]}")
    print(f"Total links with descriptive text: {count}")
except Exception as e:
    print(f"ERROR: {e}")
    import traceback
    traceback.print_exc()
