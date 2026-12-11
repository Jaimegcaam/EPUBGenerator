"""Opens every section and genre of catalog.json (first page, and page 2 for one of each site) in the real browser
and reports the ones that return no novels. Usage: python tools/check_catalog.py [site-id ...]"""
import asyncio, json, os, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("EPUBGEN_DATA_DIR", os.path.join(os.environ.get("TEMP", "/tmp"), "epubgen-check"))
import search
from browser import BrowserSession
from web_to_epub import RateLimited, open_page
from workflows import new_page

wanted = set(sys.argv[1:])
catalog = [s for s in json.loads((ROOT / "catalog.json").read_text(encoding="utf-8")) if not wanted or s["id"] in wanted]
SLOW = {"tunovelaligera": 5.0}   # sites that cut off quick readers


async def check(context):
    bad = 0
    for site in catalog:
        entries = [("sección", e) for e in site.get("sections", [])] + [("género", e) for e in site.get("genres", [])]
        first_titles = {}
        for kind, entry in entries:
            url = entry["url"].replace("{page}", "1")
            for attempt in range(3):
                page = await new_page(context)
                try:
                    html = await open_page(page, url, timeout_s=60)
                    await page.wait_for_timeout(800)
                    html = await page.content()
                    found = search.parse_results(html, url)
                    break
                except RateLimited:
                    found = None
                    await asyncio.sleep(20)
                except Exception as exc:
                    found = []
                    print(f"   ! {exc}"[:120])
                    break
                finally:
                    await page.close()
            titles = tuple(n["title"] for n in found[:3]) if found else ()
            same = [k for k, t in first_titles.items() if t == titles and titles]
            first_titles[entry["label"]] = titles
            flag = "OK " if found and not (kind == "género" and same) else "MAL"
            if flag == "MAL":
                bad += 1
            print(f"{flag} {site['id']:15s} {kind:8s} {entry['label']:22s} {len(found or []):3d} {'(igual que ' + same[0] + ')' if same else ''}", flush=True)
            await asyncio.sleep(SLOW.get(site["id"], 1.5))
    print("problemas:", bad, flush=True)


session = BrowserSession()
try:
    session.submit(check).result(timeout=3 * 3600)
finally:
    session.close()
