# WebNovelCrawler

A tool to convert web novel content into EPUB format, with browser extension support for element detection and selection.

## Disclaimer

This tool is created for **educational and learning purposes only**. 

- The author is not responsible for any misuse of this tool
- Users are solely responsible for ensuring they have the right to access and copy content from websites
- This tool should only be used with websites that allow content copying or with content you have permission to use
- Do not use this tool to infringe on copyrights or violate website terms of service

## Features

- Convert web novel chapters to EPUB format
- Automatic pagination detection and crawling
- Support for JavaScript-rendered pages
- Browser extension for visual element selection
- Cloudflare bypass via Chrome DevTools Protocol (CDP)
- Multi-site configuration support
- Up to five concurrent CDP browser tabs for faster JavaScript crawling
- Adaptive validation and retrying for JavaScript-rendered chapter content

## Project Structure

```
WebNovelCrawler/
├── web_to_epub.py          # Core scraping and EPUB generation logic
├── server.py               # Flask API server
├── sites_config.json       # Saved site configurations
├── start_chrome_cdp.bat    # Batch file to start Chrome with CDP enabled
├── requirements.txt        # Python dependencies
├── README.md              # This file
├── extension/             # Chrome Extension
│   ├── manifest.json      # Extension configuration
│   ├── popup.html         # Extension popup UI
│   ├── popup.js           # Popup logic
│   ├── content.js         # Content script for element picking
│   ├── background.js      # Background service worker
│   ├── content.css        # Content script styles
│   └── icons/             # Extension icons
└── output/                # Generated EPUB files
```

## Installation

### Prerequisites

- Python 3.8 or higher
- Google Chrome or Microsoft Edge browser
- Git (optional, for cloning the repository)

### Step 1: Clone or Download the Project

**Option A: Using Git (Recommended)**
```bash
git clone <repository-url>
cd WebNovelCrawler
```

**Option B: Download ZIP**
1. Download the project as a ZIP file
2. Extract it to your desired location
3. Open a terminal/command prompt in the extracted folder

### Step 2: Install Python Dependencies

```bash
pip install -r requirements.txt
```

This will install:
- `requests` - HTTP requests
- `beautifulsoup4` - HTML parsing
- `ebooklib` - EPUB file generation
- `lxml` - XML/HTML parser
- `playwright` - Browser automation
- `playwright-stealth` - Anti-detection for Playwright
- `flask` - Web server
- `flask-cors` - CORS support for Flask

### Step 3: Install Playwright Browsers

```bash
python -m playwright install chromium
```

This downloads the Chromium browser needed for web scraping.

### Step 4: Install the Chrome Extension

1. Open Chrome or Edge browser
2. Navigate to `chrome://extensions/` (or `edge://extensions/` for Edge)
3. Enable **Developer mode** (toggle in the top-right corner)
4. Click **Load unpacked**
5. Select the `extension` folder from the project directory
6. The extension icon should appear in your browser toolbar

## Quick Start

### For Beginners (Recommended)

The easiest way to use this tool is with the Chrome extension and the batch file:

1. **Start Chrome with CDP enabled:**
   ```bash
   # Windows
   start_chrome_cdp.bat
   
   # Or manually:
   "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir=C:\temp\chrome-debug
   ```

2. **Open the target website** in the Chrome window that just opened

3. **Handle any authentication:**
   - If the site requires login, log in manually
   - If there's a captcha, solve it manually
   - Wait for the page to fully load

4. **Open the extension** by clicking its icon in the toolbar

5. **Configure the site:**
   - Go to the **Config** tab
   - Enter the site domain (e.g., `example.com`)
   - Use the floating widget to pick elements:
     - Click the **W** button on the bottom-right of any page
     - Click **Pick Content** and select the content area
     - Click **Pick Chapter List** and select the chapter list
   - Save the configuration

6. **Start crawling:**
   - Go to the **Crawl** tab
   - Open either the novel's index page or an individual chapter, then use that page's URL
   - Select the site configuration from the dropdown
   - Click **Crawl All Chapters** only when the URL is the novel's main/index page
   - Click **Crawl Current Chapter** only when the URL is an individual chapter page
   - Monitor progress in the extension popup

### For Advanced Users (CLI)

If you prefer command-line usage:

```bash
# Start the server
python server.py

# Crawl a single chapter
python web_to_epub.py "https://example.com/chapter-1" "#content" -o chapter.epub

# Crawl with JavaScript rendering
python web_to_epub.py "https://example.com/chapter-1" "#content" -o chapter.epub --js --delay 3

# Crawl an entire novel
python web_to_epub.py "https://example.com/novel?page=1" "#content" -o novel.epub --js --crawl

# Use CDP to bypass Cloudflare
python web_to_epub.py "https://example.com/novel" "#content" -o novel.epub --js --crawl --cdp-url http://127.0.0.1:9222
```

## Usage Guide

### Extension Widget

The extension adds a floating widget to every web page:

- **W Button**: Click to show/hide the control panel
- **Pick Content**: Select the main content area (e.g., chapter text)
- **Pick Chapter List**: Select the list of chapter links

When you pick an element, the extension automatically generates a CSS selector and fills it in the Config tab.

### Extension Popup

The extension popup has two tabs:

#### Config Tab

- **Site name**: Domain of the website (e.g., `example.com`)
- **Display name**: Friendly name for the site
- **Chapter list selector**: CSS selector for chapter links
- **Content selector**: CSS selector for chapter content
- **Pagination pattern**: Pattern for pagination URLs (e.g., `page={n}`)
- **Requires JS rendering**: Check if the site needs JavaScript

#### Crawl Tab

- **Index URL**: URL of the novel's index/chapter list page
- **Site config**: Select a saved configuration
- **Number of pages**: How many pages to crawl (0 = all)
- **Output format**: EPUB (default), HTML, Markdown, or plain text
- **CDP URL**: Chrome DevTools Protocol URL (default: `http://127.0.0.1:9222`)
- **Use browser (JS rendering)**: Enable for JavaScript-heavy sites
- **Crawl All Chapters**: Download every chapter linked from the novel index page
- **Crawl Current Chapter**: Download only the chapter at the current URL

During a crawl, the extension reports processed, saved, skipped, and failed
chapters separately. The **Use browser (JS rendering)** checkbox applies to the
current job, overriding the saved site default without changing that config.

## Handling Cloudflare, Captcha, and Login

### Cloudflare Protection

Many websites use Cloudflare to protect against bots. This tool supports bypassing Cloudflare via Chrome DevTools Protocol (CDP):

1. **Start Chrome with CDP enabled:**
   ```bash
   start_chrome_cdp.bat
   ```

2. **Open the target website** in the Chrome window

3. **Solve the Cloudflare challenge manually:**
   - Wait for the "Verify you are human" checkbox
   - Click it and complete any additional verification
   - Wait for the page to load fully

4. **Use the extension** with CDP enabled:
   - The CDP URL field should already be filled with `http://127.0.0.1:9222`
   - Start crawling as normal

The tool will use your authenticated Chrome session to access the content.

### Login-Required Sites

For sites that require authentication:

1. Start Chrome with CDP enabled
2. **Log in manually** to the website
3. Navigate to the novel page
4. Use the extension to crawl (it will use your logged-in session)

### Manual Captcha Solving

If you encounter captchas (reCAPTCHA, hCaptcha, etc.):

1. Start Chrome with CDP enabled
2. **Solve the captcha manually** when it appears
3. Wait for the page to load
4. Proceed with crawling

**Note:** This tool does not automatically solve captchas. You must handle them manually.

## CLI Options

### Basic Options

- `url`: The URL to crawl (required)
- `selector`: CSS selector for content (required)
- `-o, --output`: Output EPUB file path

### Advanced Options

- `-d, --delay`: Delay in seconds before extracting content (default: 0)
- `--js`: Use Playwright browser for JavaScript rendering
- `--crawl`: Crawl mode - download all chapters from index page
- `--pages`: Maximum number of pages to crawl (0 = all, default: 0)
- `--no-headless`: Show browser window (useful for debugging)
- `--cdp-url`: Connect to Chrome via CDP (e.g., `http://127.0.0.1:9222`)

### Examples

```bash
# Crawl a single chapter without JavaScript
python web_to_epub.py "https://example.com/chapter-1" "#content" -o chapter.epub

# Crawl with JavaScript rendering and 3-second delay
python web_to_epub.py "https://example.com/chapter-1" "#content" -o chapter.epub --js --delay 3

# Crawl entire novel with pagination
python web_to_epub.py "https://example.com/novel?page=1" "#content" -o novel.epub --js --crawl

# Crawl with CDP to bypass Cloudflare
python web_to_epub.py "https://example.com/novel" "#content" -o novel.epub --js --crawl --cdp-url http://127.0.0.1:9222

# Show browser window for debugging
python web_to_epub.py "https://example.com/chapter-1" "#content" -o chapter.epub --js --no-headless
```

## API Endpoints

The Flask server provides the following endpoints:

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/health` | Check server health |
| GET | `/api/configs` | List all saved site configurations |
| GET | `/api/configs/<site>` | Get configuration for a specific site |
| POST | `/api/configs` | Save a new site configuration |
| POST | `/api/extract` | Test content extraction |
| POST | `/api/crawl` | Start a new crawl job |
| POST | `/api/crawl/<job_id>/retry` | Retry selected or all queued chapters |
| POST | `/api/chapter` | Create an EPUB from one chapter URL |
| GET | `/api/crawl/<job_id>` | Get job status and progress |
| GET | `/api/download/<job_id>` | Download the generated output file |

## Configuration Format

Site configurations are stored in `sites_config.json`:

```json
{
  "example.com": {
    "name": "Example Site",
    "chapter_list_selector": "ul.chapter-list a",
    "content_selector": "#chapter-content",
    "pagination_pattern": "page={n}",
    "requires_js": true
  }
}
```

### Configuration Fields

- `name`: Display name for the site
- `chapter_list_selector`: CSS selector for the chapter list container
- `content_selector`: CSS selector for the chapter content
- `pagination_pattern`: URL pattern for pagination (use `{n}` for page number)
- `requires_js`: Whether the site requires JavaScript rendering

## Troubleshooting

### Server won't start

- Make sure Python is installed: `python --version`
- Install dependencies: `pip install -r requirements.txt`
- Check if port 5000 is available

### Extension not working

- Make sure Developer mode is enabled in `chrome://extensions/`
- Reload the extension after making changes
- Check the browser console for errors (F12)

### Cloudflare blocking

- Use the CDP approach: start Chrome with `start_chrome_cdp.bat`
- Solve the Cloudflare challenge manually
- Make sure the CDP URL is set to `http://127.0.0.1:9222`

### Content not found

- Verify the CSS selectors are correct using browser DevTools (F12)
- Use the extension's element picker to generate selectors
- Enable "Use browser (JS rendering)" for JavaScript-heavy sites

### Some chapters are still loading

For JavaScript crawls, the crawler waits up to 30 seconds for each chapter and
checks its character count before extraction. The first valid chapter must have
at least 500 characters; later chapters must have at least 25% of the rolling
median length of previously validated chapters. Loading messages such as
"Waiting for content to load" are always rejected.

If a chapter does not pass these checks during an all-chapters crawl, it is added
to the extension's retry queue and the crawler continues with the next chapter.
After the initial pass, choose **Retry Selected** or **Retry All**. Recovered
chapters are merged back into the same EPUB in their original order; unresolved
chapters remain listed in the retry queue.

### Slow crawling

- When using CDP, the crawler uses up to five concurrent browser tabs by default
- Reduce the delay between requests
- Block unnecessary resources (images, fonts) - already implemented

## License

This project is for educational purposes only. Use at your own risk.

## Contributing

Contributions are welcome! Please feel free to submit issues or pull requests.
