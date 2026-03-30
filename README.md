# TradingView Scripts SQLite Scraper

This project scrapes TradingView Editor's Picks and stores results in SQLite with duplicate prevention using `ON CONFLICT` upsert logic.

## 1. Install Dependencies

```bash
pip install -r requirements.txt
playwright install chromium
```

## 2. Run Scraper

```bash
python scraper_db.py
```

By default, this now processes all available Editor's Picks pages.

Optional flags:

```bash
python scraper_db.py --pages 0 --top 3

python scraper_db.py --pages 10 --author zeiierman --top 20 --db-name tradingview_data.db
```

Notes:
- `--pages 0` means scrape all available pages (default behavior).
- Use `--pages <N>` to limit scraping to the first `N` pages.

## 3. Output

- Database file: `tradingview_data.db`
- Table: `scripts`
- Primary key: `script_id`

If you run the script repeatedly, existing rows are not duplicated. Instead, `boosts`, `comments`, and `last_updated` are refreshed for each existing `script_id`.

## 4. Inspect Database in VS Code

Install a SQLite extension such as **SQLite Viewer**, then open `tradingview_data.db`.

## 5. Use All Data From SQLite (Detailed)

This section shows how to query and export everything stored in the `scripts` table.

### 5.1 Schema (All Available Columns)

The table contains one row per unique script:

- `script_id` (TEXT, PRIMARY KEY): unique TradingView script id
- `title` (TEXT): script title
- `author` (TEXT): author username
- `boosts` (INTEGER): current boosts count
- `comments` (INTEGER): current comments count
- `link` (TEXT): full script URL
- `last_updated` (TEXT): last sync timestamp (`YYYY-MM-DD HH:MM:SS`)

### 5.2 Open Database With sqlite3 (Optional CLI)

If `sqlite3` CLI is installed:

```bash
sqlite3 tradingview_data.db
```

Inside sqlite3:

```sql
.tables
PRAGMA table_info(scripts);
SELECT COUNT(*) FROM scripts;
```

Exit:

```sql
.quit
```

### 5.3 Useful SQL Queries

Top traction (boosts, then comments):

```sql
SELECT title, author, boosts, comments, link
FROM scripts
ORDER BY boosts DESC, comments DESC
LIMIT 20;
```

Top by combined traction score:

```sql
SELECT
	title,
	author,
	boosts,
	comments,
	(boosts + comments) AS traction_score,
	link
FROM scripts
ORDER BY traction_score DESC, boosts DESC
LIMIT 20;
```

Filter by author:

```sql
SELECT script_id, title, author, boosts, comments, link, last_updated
FROM scripts
WHERE author LIKE '%zeiierman%'
ORDER BY boosts DESC;
```

Most recently updated rows:

```sql
SELECT script_id, title, author, boosts, comments, last_updated
FROM scripts
ORDER BY last_updated DESC
LIMIT 30;
```

Check duplicate safety (should match):

```sql
SELECT COUNT(*) AS total_rows FROM scripts;
SELECT COUNT(DISTINCT script_id) AS unique_script_ids FROM scripts;
```

### 5.4 Run Queries From Python (No sqlite3 CLI Needed)

```python
import sqlite3
import pandas as pd

conn = sqlite3.connect("tradingview_data.db")

df = pd.read_sql_query(
		"""
		SELECT title, author, boosts, comments, (boosts + comments) AS traction_score, link
		FROM scripts
		ORDER BY traction_score DESC
		LIMIT 25
		""",
		conn,
)

print(df)
conn.close()
```

### 5.5 Export SQLite Data to CSV

Export full table:

```python
import sqlite3
import pandas as pd

conn = sqlite3.connect("tradingview_data.db")
df = pd.read_sql_query("SELECT * FROM scripts", conn)
df.to_csv("scripts_export.csv", index=False)
conn.close()
```

Export top traction only:

```python
import sqlite3
import pandas as pd

conn = sqlite3.connect("tradingview_data.db")
df = pd.read_sql_query(
		"""
		SELECT title, author, boosts, comments, (boosts + comments) AS traction_score, link
		FROM scripts
		ORDER BY traction_score DESC
		LIMIT 200
		""",
		conn,
)
df.to_csv("top_traction.csv", index=False)
conn.close()
```

### 5.6 Recommended Daily Workflow

1. Run scraper to refresh counts:

```bash
python scraper_db.py
```

2. Validate duplicate-safe state with SQL:

```sql
SELECT COUNT(*) FROM scripts;
SELECT COUNT(DISTINCT script_id) FROM scripts;
```

3. Export updated data to CSV for reporting.
