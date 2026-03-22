"""Web tools — web_search, web_fetch, browse, http_request, download, render_html."""

import datetime
import json
import logging
import os

from kernel.tools._base import WORKSPACE, _resolve, _is_inside_workspace, _git_commit

logger = logging.getLogger("water.tools")


def tool_web_search(query: str, max_results: int = 5) -> str:
    """Search the internet. Tries: SearXNG → Tavily → DuckDuckGo."""
    today = datetime.date.today().isoformat()
    year = datetime.date.today().year
    date_hint = f" (as of {today})"

    def _format_results(results_list: list[dict], source: str) -> str:
        lines = [f"Search results for: {query}{date_hint} (via {source})\n"]
        for i, r in enumerate(results_list, 1):
            lines.append(f"[{i}] {r.get('title', '')}")
            lines.append(f"    URL: {r.get('url', '')}")
            lines.append(f"    {r.get('snippet', '')}")
            lines.append("")
        lines.append("IMPORTANT: Present these ACTUAL search results. Do NOT substitute with training data.")
        lines.append("TIP: For full details, use web_fetch or browse on the top URL.")
        return "\n".join(lines).strip()

    # 1. Try SearXNG (local, free, multi-engine)
    searxng_url = os.environ.get("SEARXNG_URL", "")
    if searxng_url:
        try:
            import httpx
            r = httpx.get(
                f"{searxng_url}/search",
                params={"q": query, "format": "json", "categories": "general", "language": "en"},
                timeout=10,
            )
            if r.status_code == 200:
                data = r.json()
                results = []
                for item in data.get("results", [])[:max_results]:
                    results.append({
                        "title": item.get("title", ""),
                        "url": item.get("url", ""),
                        "snippet": item.get("content", ""),
                    })
                if results:
                    engines = ", ".join(sorted(set(
                        e for item in data.get("results", [])[:max_results]
                        for e in item.get("engines", [])
                    )))
                    return _format_results(results, f"SearXNG [{engines}]")
                logger.warning("SearXNG returned no results, falling back")
        except Exception as e:
            logger.warning(f"SearXNG failed: {e}, falling back")

    # 2. Try Tavily (best quality, needs API key)
    tavily_key = os.environ.get("TAVILY_API_KEY", "")
    if tavily_key:
        try:
            from tavily import TavilyClient
            client = TavilyClient(api_key=tavily_key)
            response = client.search(
                query=query, search_depth="basic",
                max_results=max_results, include_answer=True, time_range="month",
            )
            results = []
            for item in response.get("results", []):
                results.append({
                    "title": item.get("title", ""),
                    "url": item.get("url", ""),
                    "snippet": item.get("content", ""),
                })
            text = _format_results(results, "Tavily")
            if response.get("answer"):
                text = f"AI Summary: {response['answer']}\n\n" + text
            return text
        except Exception as e:
            logger.warning(f"Tavily failed: {e}, falling back to DuckDuckGo")

    # 3. Fallback: DuckDuckGo
    try:
        from ddgs import DDGS
        augmented = f"{query} {year}"
        ddg_results = DDGS().text(augmented, max_results=max_results)
        if not ddg_results:
            ddg_results = DDGS().text(query, max_results=max_results)
        if not ddg_results:
            return "No search results found for: " + query
        results = []
        for item in ddg_results:
            results.append({
                "title": item.get("title", ""),
                "url": item.get("href", ""),
                "snippet": item.get("body", ""),
            })
        return _format_results(results, "DuckDuckGo")
    except Exception as e:
        return f"Search error: {e}"


async def tool_web_fetch(url: str) -> str:
    """Fetch a URL and return content (simple HTTP GET, no JS rendering)."""
    import httpx
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15) as client:
            r = await client.get(url, headers={"User-Agent": "WaterContainer/0.1"})
            return f"[{r.status_code}] {r.text[:5000]}"
    except Exception as e:
        return f"Error fetching {url}: {e}"


async def tool_browse(url: str, action: str = "read") -> str:
    """Browse a URL with a real browser. Renders JavaScript, reads dynamic content."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return "Error: playwright not installed. Run: pip install playwright && playwright install chromium"
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2000)

            if action == "screenshot":
                screenshot_path = WORKSPACE / "data" / "screenshot.png"
                screenshot_path.parent.mkdir(parents=True, exist_ok=True)
                await page.screenshot(path=str(screenshot_path), full_page=False)
                await browser.close()
                rel = screenshot_path.relative_to(WORKSPACE)
                return f"OK: screenshot saved to {rel} (accessible at /f/{rel})"

            title = await page.title()
            text = await page.evaluate("() => document.body.innerText")
            text = text.strip()[:8000] if text else ""
            meta_desc = await page.evaluate(
                "() => { const m = document.querySelector('meta[name=\"description\"]'); return m ? m.content : ''; }"
            )
            await browser.close()
            parts = [f"Title: {title}"]
            if meta_desc:
                parts.append(f"Description: {meta_desc}")
            parts.append(f"URL: {url}")
            parts.append(f"\n{text}")
            return "\n".join(parts)
    except Exception as e:
        return f"Error browsing {url}: {e}"


async def tool_http_request(method: str, url: str, body: str = "", headers: dict | None = None) -> str:
    """Make an HTTP request with any method, body, and headers."""
    import httpx
    method = method.upper()
    if method not in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
        return f"Error: unsupported method '{method}'"
    try:
        req_headers = {"User-Agent": "WaterContainer/0.1"}
        if headers:
            req_headers.update(headers)
        async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
            if body:
                try:
                    json_body = json.loads(body)
                    r = await client.request(method, url, json=json_body, headers=req_headers)
                except (json.JSONDecodeError, ValueError):
                    r = await client.request(method, url, content=body, headers=req_headers)
            else:
                r = await client.request(method, url, headers=req_headers)
            return f"[{r.status_code}] {r.text[:5000]}"
    except Exception as e:
        return f"Error: {e}"


async def tool_download(url: str, path: str) -> str:
    """Download a file from URL and save to workspace. Supports images, PDFs, any binary."""
    import httpx
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return "Error: access denied — cannot write outside workspace"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
            r = await client.get(url, headers={"User-Agent": "WaterContainer/0.1"})
            if r.status_code != 200:
                return f"Error: HTTP {r.status_code}"
            p.write_bytes(r.content)
            rel = p.relative_to(WORKSPACE)
            size = len(r.content)
            _git_commit(f"download: {rel}")
            logger.info(f"Downloaded {rel} ({size}b)")
            return f"OK: downloaded {size} bytes to {rel} (accessible at /f/{rel})"
    except Exception as e:
        return f"Error downloading {url}: {e}"


# ── NEW: render_html ──────────────────────────────────────────

async def tool_render_html(source: str, output: str = "data/render.png",
                           width: int = 1280, height: int = 720) -> str:
    """Render HTML to PNG or PDF. Source can be a workspace path or raw HTML string.
    Use to: see what your pages look like, generate social cards, create PDF reports.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return "Error: playwright not installed"

    # Determine if source is a file path or raw HTML
    is_file = not source.strip().startswith("<")
    if is_file:
        p = _resolve(source)
        if not _is_inside_workspace(p) or not p.exists():
            return f"Error: {source} not found in workspace"
        html_content = None
        file_url = f"file:///{p.as_posix()}"
    else:
        html_content = source
        file_url = None

    out_path = _resolve(output)
    if not _is_inside_workspace(out_path):
        return "Error: output path outside workspace"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    is_pdf = output.lower().endswith(".pdf")

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width": width, "height": height})

            if html_content:
                await page.set_content(html_content, wait_until="domcontentloaded")
            else:
                await page.goto(file_url, wait_until="domcontentloaded", timeout=15000)
            await page.wait_for_timeout(1000)

            if is_pdf:
                await page.pdf(path=str(out_path), format="A4", print_background=True)
            else:
                await page.screenshot(path=str(out_path), full_page=True)

            await browser.close()

        rel = out_path.relative_to(WORKSPACE)
        _git_commit(f"render: {rel}")
        size = out_path.stat().st_size
        logger.info(f"Rendered {rel} ({size}b)")
        return f"OK: rendered to {rel} ({size} bytes, accessible at /f/{rel})"
    except Exception as e:
        return f"Error rendering: {e}"
