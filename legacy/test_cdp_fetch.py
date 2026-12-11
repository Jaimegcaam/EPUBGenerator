"""Test CDP fetch approach"""
import time
import sys
sys.stdout.reconfigure(encoding='utf-8')
from playwright.sync_api import sync_playwright

def test_cdp_fetch():
    cdp_url = "http://127.0.0.1:9222"
    
    # Test với 2 URL khác nhau
    test_urls = [
        ("mongtruyen.com", "https://mongtruyen.com/dang-hoa-tieu.html?chuong=88"),
        ("truyenfull.live", "https://truyenfull.live/hoa-hai-duong-van-the-free/chuong-1/")
    ]
    
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        context = browser.contexts[0]
        page = context.new_page()
        
        for site_name, chapter_url in test_urls:
            print(f"\n{'='*60}")
            print(f"Testing {site_name}: {chapter_url}")
            print(f"{'='*60}\n")
            
            # Method 1: page.goto() with networkidle (old approach)
            print("Method 1: page.goto() with networkidle")
            page.unroute("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}")
            start = time.time()
            try:
                page.goto(chapter_url, wait_until="networkidle", timeout=60000)
                html1 = page.content()
                time1 = time.time() - start
                print(f"  Time: {time1:.2f}s")
                print(f"  HTML size: {len(html1)} chars")
            except Exception as e:
                print(f"  Error: {e}")
                html1 = ""
                time1 = 0
            
            # Method 2: domcontentloaded + block resources + wait for content
            print("\nMethod 2: domcontentloaded + block resources + wait for content")
            start = time.time()
            page.route("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}", lambda route: route.abort())
            page.goto(chapter_url, wait_until="domcontentloaded", timeout=60000)
            
            # Xác định content selector dựa trên site
            if "mongtruyen" in chapter_url:
                content_selector = "#noi_dung_truyen"
            else:  # truyenfull
                content_selector = "#chapter-c"
            
            # Kiểm tra có bị Cloudflare block không
            html_check = page.content()
            has_cloudflare = "Just a moment" in html_check or "challenges.cloudflare.com" in html_check
            
            if has_cloudflare:
                print(f"  ⚠️  Cloudflare detected, using networkidle...")
                page.unroute("**/*.{png,jpg,jpeg,gif,svg,webp,ico,woff,woff2,ttf,eot}")
                page.goto(chapter_url, wait_until="networkidle", timeout=60000)
            else:
                # Wait for content selector to appear
                try:
                    page.wait_for_selector(content_selector, state='attached', timeout=10000)
                    
                    # Wait until content is actually loaded (not placeholder)
                    page.wait_for_function(f"""
                        () => {{
                            const el = document.querySelector('{content_selector}');
                            if (!el) return false;
                            const text = el.innerText.trim();
                            return text.length > 100 && !text.includes('Đang tải') && !text.includes('bật JavaScript');
                        }}
                    """, timeout=15000)
                except:
                    # Fallback: wait a bit if selector/function fails
                    page.wait_for_timeout(2000)
            
            html2 = page.content()
            time2 = time.time() - start
            print(f"  Time: {time2:.2f}s")
            print(f"  HTML size: {len(html2)} chars")
            
            # Compare results
            print(f"\n=== Comparison ===")
            print(f"Method 1 (networkidle):      {time1:.2f}s")
            print(f"Method 2 (optimized):        {time2:.2f}s (speedup: {time1/time2:.1f}x)")
            
            # Check if content is similar
            from bs4 import BeautifulSoup
            soup1 = BeautifulSoup(html1, 'html.parser')
            soup2 = BeautifulSoup(html2, 'html.parser')
            
            content1 = soup1.select_one(content_selector)
            content2 = soup2.select_one(content_selector)
            
            print(f"\n=== Content check ===")
            print(f"Method 1 content: {len(content1.text) if content1 else 0} chars")
            print(f"Method 2 content: {len(content2.text) if content2 else 0} chars")
            
            if content1 and content2:
                similarity = 1 - (abs(len(content1.text) - len(content2.text)) / max(len(content1.text), len(content2.text)))
                print(f"Content similarity: {similarity*100:.1f}%")
            
            # Debug: nếu không tìm thấy content, kiểm tra HTML
            if not content1 or len(content1.text) == 0:
                print(f"\n=== Debug: Content not found ===")
                print(f"Checking if Cloudflare block...")
                if "Just a moment" in html1 or "challenges.cloudflare.com" in html1:
                    print("⚠️  Cloudflare detected!")
                else:
                    print("No Cloudflare detected")
                    print(f"\nLooking for alternative selectors...")
                    # Thử tìm các selector khác
                    for selector in ["#chapter-c", ".chapter-content", ".chapter-c", ".content", "#content"]:
                        alt_content = soup1.select_one(selector)
                        if alt_content:
                            print(f"  Found: {selector} ({len(alt_content.text)} chars)")
        
        page.close()

if __name__ == "__main__":
    test_cdp_fetch()
