import argparse
import asyncio
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
from playwright.async_api import async_playwright

DB_NAME = "tradingview_data.db"
# 0 means scrape all available pages.
DEFAULT_PAGES_TO_SCRAPE = 0
DEFAULT_TARGET_AUTHOR = "zeiierman"


def parse_items_from_json_payload(payload: str) -> list[dict]:
    """Return idea items from the old component-data JSON payload."""
    if not payload:
        return []
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return []

    items = (
        data.get("data", {})
        .get("ideas", {})
        .get("data", {})
        .get("items", [])
    )
    if isinstance(items, list):
        return items
    return []


def script_short_id_from_link(link: str) -> str:
    """Extract TradingView short script id from /script/<short_id>-<title>/ links."""
    try:
        path = urlparse(link).path
        match = re.search(r"/script/([^/]+)/?", path)
        if not match:
            return ""
        token = match.group(1)
        return token.split("-", 1)[0]
    except Exception:
        return ""


async def extract_items_from_dom(page) -> list[dict]:
    """Extract scripts from card DOM when JSON endpoint is unavailable."""
    await page.wait_for_selector("article")
    raw_items = await page.eval_on_selector_all(
        "article",
        """
        cards => cards.map(card => {
          const scriptAnchor = card.querySelector("a[href*='/script/']");
          const authorAnchor = card.querySelector("a[href*='/u/']");
          const boostButton = card.querySelector("button[title='Boost']");
          const commentAnchor = card.querySelector("a[title='Comment']");

          const link = scriptAnchor ? scriptAnchor.href : null;
          const title = scriptAnchor ? (scriptAnchor.textContent || '').trim() : null;
          const author = authorAnchor ? (authorAnchor.textContent || '').trim() : null;

          let boosts = 0;
          if (boostButton) {
            const txt = (boostButton.textContent || '').replace(/[^0-9]/g, '');
            boosts = txt ? parseInt(txt, 10) : 0;
          }

          let comments = 0;
          if (commentAnchor) {
            const aria = (commentAnchor.getAttribute('aria-label') || '');
                        const m = aria.match(/([0-9]+)/);
            comments = m ? parseInt(m[1], 10) : 0;
          }

          return { link, title, author, boosts, comments };
        }).filter(item => item.link)
        """,
    )

    items: list[dict] = []
    for item in raw_items:
        short_id = script_short_id_from_link(item.get("link") or "")
        if not short_id:
            continue
        items.append(
            {
                "id": short_id,
                "short_id": short_id,
                "name": item.get("title"),
                "author": {"username": item.get("author")},
                "agreement_count": int(item.get("boosts") or 0),
                "comment_count": int(item.get("comments") or 0),
                "_link": item.get("link"),
            }
        )
    return items


def init_db(db_path: str) -> None:
    """Initialize the SQLite database schema if it does not exist."""
    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS scripts (
                script_id TEXT PRIMARY KEY,
                title TEXT,
                author TEXT,
                boosts INTEGER,
                comments INTEGER,
                link TEXT,
                last_updated TEXT
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


async def scrape_to_sqlite(db_path: str, pages_to_scrape: int) -> None:
    init_db(db_path)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/146.0.0.0 Safari/537.36"
            )
        )
        page = await context.new_page()

        if pages_to_scrape == 0:
            print("Scraping all available pages to SQLite...")
        else:
            print(f"Scraping {pages_to_scrape} pages to SQLite...")

        conn = sqlite3.connect(db_path)
        try:
            cursor = conn.cursor()

            i = 1
            seen_page_signatures: set[tuple[str, ...]] = set()
            while True:
                if pages_to_scrape > 0 and i > pages_to_scrape:
                    break

                component_url = (
                    f"https://www.tradingview.com/scripts/editors-picks/page-{i}/"
                    "?component-data-only=1"
                )
                page_url = f"https://www.tradingview.com/scripts/editors-picks/page-{i}/"

                try:
                    print(f"Processing page {i}...")
                    response = await page.goto(component_url, wait_until="domcontentloaded")
                    if response is None:
                        print("No response received; stopping.")
                        break
                    if response.status != 200:
                        print(f"Received status {response.status}; stopping.")
                        break

                    payload = await response.text()
                    items = parse_items_from_json_payload(payload)

                    # TradingView currently serves HTML on component-data-only URLs.
                    # Fallback to DOM extraction from the full page when JSON is absent.
                    if not items:
                        print("JSON payload not found; using DOM fallback.")
                        await page.goto(page_url, wait_until="networkidle")
                        items = await extract_items_from_dom(page)

                    if not items:
                        print("No items found on page; stopping.")
                        break

                    # Stop if TradingView serves repeated content for out-of-range pages.
                    page_signature = tuple(
                        str(item.get("id") or "")
                        for item in items[:5]
                        if item.get("id") is not None
                    )
                    if page_signature and page_signature in seen_page_signatures:
                        print("Repeated page detected; stopping.")
                        break
                    if page_signature:
                        seen_page_signatures.add(page_signature)

                    for item in items:
                        script_id = str(item.get("id") or "")
                        if not script_id:
                            continue

                        short_id = item.get("short_id") or script_id
                        author = (item.get("author") or {}).get("username")
                        if isinstance(author, str) and author.lower().startswith("by "):
                            author = author[3:].strip()
                        link = item.get("_link") or f"https://www.tradingview.com/script/{short_id}/"

                        cursor.execute(
                            """
                            INSERT INTO scripts (
                                script_id, title, author, boosts, comments, link, last_updated
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(script_id) DO UPDATE SET
                                title = excluded.title,
                                author = excluded.author,
                                boosts = excluded.boosts,
                                comments = excluded.comments,
                                link = excluded.link,
                                last_updated = excluded.last_updated
                            """,
                            (
                                script_id,
                                item.get("name"),
                                author,
                                int(item.get("agreement_count") or 0),
                                int(item.get("comment_count") or 0),
                                link,
                                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            ),
                        )

                    conn.commit()
                    await asyncio.sleep(1)
                    i += 1

                except Exception as e:
                    print(f"Error on page {i}: {e}")
                    break

        finally:
            conn.close()
            await context.close()
            await browser.close()

    print(f"Data sync complete. Saved to {db_path}")


def display_results(db_path: str, target_author: str, limit: int = 15) -> None:
    """Read from SQLite with pandas and print top scripts by traction."""
    conn = sqlite3.connect(db_path)
    try:
        query = (
            "SELECT title, author, boosts, comments "
            "FROM scripts "
            "ORDER BY boosts DESC, comments DESC "
            "LIMIT ?"
        )
        df = pd.read_sql_query(query, conn, params=(limit,))

        print("\n" + "=" * 60)
        print("TOP SCRIPTS IN DATABASE (BY TRACTION)")
        print("=" * 60)
        if df.empty:
            print("No rows found.")
        else:
            print(df.to_string(index=False))

        if target_author:
            creator_query = (
                "SELECT * FROM scripts "
                "WHERE author LIKE ? "
                "ORDER BY boosts DESC"
            )
            creator_df = pd.read_sql_query(
                creator_query, conn, params=(f"%{target_author}%",)
            )
            print(
                f"\nTOTAL SCRIPTS FOUND FOR '{target_author}': {len(creator_df)}"
            )
    finally:
        conn.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scrape TradingView editor picks to SQLite with upsert."
    )
    parser.add_argument(
        "--db-name",
        default=DB_NAME,
        help="SQLite database filename/path (default: tradingview_data.db)",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=DEFAULT_PAGES_TO_SCRAPE,
        help="Number of editor-picks pages to scrape; use 0 for all pages (default: 0)",
    )
    parser.add_argument(
        "--author",
        default=DEFAULT_TARGET_AUTHOR,
        help="Author filter for summary output (default: zeiierman)",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=15,
        help="Top N scripts to print (default: 15)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    db_path = str(Path(args.db_name))

    if args.pages < 0:
        raise ValueError("--pages must be 0 or greater")
    if args.top < 1:
        raise ValueError("--top must be at least 1")

    asyncio.run(scrape_to_sqlite(db_path=db_path, pages_to_scrape=args.pages))
    display_results(db_path=db_path, target_author=args.author, limit=args.top)


if __name__ == "__main__":
    main()
