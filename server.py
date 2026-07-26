"""
Google Search Console MCP Server
---------------------------------
Exposes your GSC data (search analytics, sitemaps, URL inspection) as MCP
tools that Claude can call.

Auth: uses a Google Cloud service account. You add the service account's
email as a user on your Search Console property (Settings > Users and
permissions > Add user), so no interactive OAuth flow is needed.

Run locally (stdio, for testing with Claude Desktop):
    python server.py

Run as a remote server (HTTP, for Claude's custom connectors):
    python server.py --http --port 8000

Full setup instructions: see README.md
"""

import os
import sys
import argparse
from datetime import date, timedelta

from google.oauth2 import service_account
from googleapiclient.discovery import build

from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

SCOPES = ["https://www.googleapis.com/auth/webmasters.readonly"]

# Path to your service account JSON key. Set via env var in production.
SERVICE_ACCOUNT_FILE = os.environ.get(
    "GSC_SERVICE_ACCOUNT_FILE", "service-account.json"
)

# Optional: restrict the server to one property, e.g. "sc-domain:example.com"
# or "https://www.example.com/". If unset, tools that need a site require
# the caller to pass one explicitly (Claude will ask you, or you can tell
# it up front).
DEFAULT_SITE_URL = os.environ.get("GSC_DEFAULT_SITE_URL")


def get_service():
    if not os.path.exists(SERVICE_ACCOUNT_FILE):
        raise RuntimeError(
            f"Service account file not found at '{SERVICE_ACCOUNT_FILE}'. "
            "Set GSC_SERVICE_ACCOUNT_FILE env var or place the JSON key there."
        )
    creds = service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=SCOPES
    )
    return build("searchconsole", "v1", credentials=creds)


mcp = FastMCP("google-search-console")


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def list_sites() -> str:
    """List all Search Console properties (domains/URL-prefix sites) the
    connected service account has access to."""
    service = get_service()
    sites = service.sites().list().execute().get("siteEntry", [])
    if not sites:
        return "No sites found. Did you add the service account as a user on the property?"
    lines = [f"- {s['siteUrl']} (permission: {s['permissionLevel']})" for s in sites]
    return "\n".join(lines)


@mcp.tool()
def query_search_analytics(
    site_url: str = "",
    start_date: str = "",
    end_date: str = "",
    dimensions: str = "query",
    row_limit: int = 25,
    search_type: str = "web",
    query_filter: str = "",
    page_filter: str = "",
    country_filter: str = "",
) -> str:
    """Query Search Console performance data (clicks, impressions, CTR, position).

    Args:
        site_url: Property to query, e.g. "sc-domain:example.com" or
            "https://www.example.com/". If omitted, uses the server's default
            site if one is configured.
        start_date: ISO date (YYYY-MM-DD). Defaults to 28 days ago.
        end_date: ISO date (YYYY-MM-DD). Defaults to today.
        dimensions: Comma-separated list from: query, page, country, device,
            date, searchAppearance. Default "query".
        row_limit: Max rows to return (default 25, max 25000).
        search_type: One of web, image, video, news, discover, googleNews.
        query_filter: Optional substring to filter the query dimension by.
        page_filter: Optional substring to filter the page dimension by.
        country_filter: Optional 3-letter country code (e.g. "usa") to filter by.
    """
    service = get_service()

    site = site_url or DEFAULT_SITE_URL
    if not site:
        return "Error: no site_url provided and no default site configured."

    if not end_date:
        end_date = date.today().isoformat()
    if not start_date:
        start_date = (date.today() - timedelta(days=28)).isoformat()

    dims = [d.strip() for d in dimensions.split(",") if d.strip()]

    filters = []
    if query_filter:
        filters.append({"dimension": "query", "operator": "contains", "expression": query_filter})
    if page_filter:
        filters.append({"dimension": "page", "operator": "contains", "expression": page_filter})
    if country_filter:
        filters.append({"dimension": "country", "operator": "equals", "expression": country_filter})

    body = {
        "startDate": start_date,
        "endDate": end_date,
        "dimensions": dims,
        "rowLimit": min(row_limit, 25000),
        "type": search_type,
    }
    if filters:
        body["dimensionFilterGroups"] = [{"filters": filters}]

    response = service.searchanalytics().query(siteUrl=site, body=body).execute()
    rows = response.get("rows", [])
    if not rows:
        return "No data returned for that query."

    header = " | ".join(dims + ["clicks", "impressions", "ctr", "position"])
    lines = [header, "-" * len(header)]
    for row in rows:
        keys = row.get("keys", [])
        lines.append(
            " | ".join(
                keys
                + [
                    str(row.get("clicks", 0)),
                    str(row.get("impressions", 0)),
                    f"{row.get('ctr', 0):.2%}",
                    f"{row.get('position', 0):.1f}",
                ]
            )
        )
    return "\n".join(lines)


@mcp.tool()
def inspect_url(site_url: str, inspection_url: str) -> str:
    """Run URL Inspection on a specific page to check indexing status,
    mobile usability, and coverage issues.

    Args:
        site_url: Property this URL belongs to, e.g. "sc-domain:example.com".
        inspection_url: The full URL to inspect.
    """
    service = get_service()
    body = {"inspectionUrl": inspection_url, "siteUrl": site_url}
    result = service.urlInspection().index().inspect(body=body).execute()
    status = result.get("inspectionResult", {}).get("indexStatusResult", {})
    lines = [
        f"URL: {inspection_url}",
        f"Coverage state: {status.get('coverageState', 'unknown')}",
        f"Verdict: {status.get('verdict', 'unknown')}",
        f"Last crawl: {status.get('lastCrawlTime', 'unknown')}",
        f"Google-selected canonical: {status.get('googleCanonical', 'unknown')}",
        f"User-declared canonical: {status.get('userCanonical', 'unknown')}",
        f"Indexing allowed: {status.get('robotsTxtState', 'unknown')}",
    ]
    return "\n".join(lines)


@mcp.tool()
def list_sitemaps(site_url: str) -> str:
    """List submitted sitemaps for a property and their status.

    Args:
        site_url: Property to check, e.g. "sc-domain:example.com".
    """
    service = get_service()
    result = service.sitemaps().list(siteUrl=site_url).execute()
    sitemaps = result.get("sitemap", [])
    if not sitemaps:
        return "No sitemaps found for this property."
    lines = []
    for sm in sitemaps:
        lines.append(
            f"- {sm.get('path')} | last submitted: {sm.get('lastSubmitted', 'n/a')} "
            f"| last downloaded: {sm.get('lastDownloaded', 'n/a')} "
            f"| errors: {sm.get('errors', 0)} | warnings: {sm.get('warnings', 0)}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true", help="Run as remote HTTP server")
    # Most hosts (Render, Fly, Railway) assign the port via $PORT.
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    parser.add_argument(
        "--host",
        default=os.environ.get("HOST", "0.0.0.0"),
        help="Bind address. Defaults to 0.0.0.0 so the server is reachable "
        "from outside a container. Use 127.0.0.1 to keep it local-only.",
    )
    args = parser.parse_args()

    if args.http:
        # Streamable HTTP transport, required for Claude's remote custom connectors.
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport="streamable-http")
    else:
        # stdio transport, for local testing with Claude Desktop.
        mcp.run(transport="stdio")
