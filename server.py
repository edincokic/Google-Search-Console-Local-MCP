"""
Google Search Console + Analytics MCP Server
---------------------------------------------
Exposes your GSC data (search analytics, sitemaps, URL inspection) and your
GA4 data (reports, realtime) as MCP tools that Claude can call.

Auth: uses a single Google Cloud service account. You add the service
account's email as a user on your Search Console property (Settings > Users
and permissions > Add user) and as a Viewer on your GA4 property (Admin >
Property access management), so no interactive OAuth flow is needed.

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
from googleapiclient.errors import HttpError

from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

GSC_SCOPES = ["https://www.googleapis.com/auth/webmasters.readonly"]
GA_SCOPES = ["https://www.googleapis.com/auth/analytics.readonly"]

# Path to your service account JSON key. Set via env var in production.
# One key serves both APIs; the scopes above are requested per client.
SERVICE_ACCOUNT_FILE = os.environ.get(
    "GSC_SERVICE_ACCOUNT_FILE", "service-account.json"
)

# Optional: restrict the server to one property, e.g. "sc-domain:example.com"
# or "https://www.example.com/". If unset, tools that need a site require
# the caller to pass one explicitly (Claude will ask you, or you can tell
# it up front).
DEFAULT_SITE_URL = os.environ.get("GSC_DEFAULT_SITE_URL")

# Same idea for GA4, e.g. "properties/123456789" or just "123456789".
DEFAULT_PROPERTY_ID = os.environ.get("GA_DEFAULT_PROPERTY_ID")


def _credentials(scopes):
    if not os.path.exists(SERVICE_ACCOUNT_FILE):
        raise RuntimeError(
            f"Service account file not found at '{SERVICE_ACCOUNT_FILE}'. "
            "Set GSC_SERVICE_ACCOUNT_FILE env var or place the JSON key there."
        )
    return service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=scopes
    )


def get_service():
    """Search Console API client."""
    return build("searchconsole", "v1", credentials=_credentials(GSC_SCOPES))


def get_ga_data_service():
    """GA4 Data API client - runs reports."""
    return build("analyticsdata", "v1beta", credentials=_credentials(GA_SCOPES))


def get_ga_admin_service():
    """GA4 Admin API client - lists properties."""
    return build("analyticsadmin", "v1beta", credentials=_credentials(GA_SCOPES))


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
# Google Analytics 4 helpers
# ---------------------------------------------------------------------------

def _ga_property(property_id: str) -> str:
    """Normalise a GA4 property to the 'properties/123456789' form the API wants.
    Accepts a bare numeric ID, the prefixed form, or falls back to the default."""
    pid = (property_id or DEFAULT_PROPERTY_ID or "").strip()
    if not pid:
        raise ValueError(
            "No property_id provided and GA_DEFAULT_PROPERTY_ID is not set. "
            "Run list_ga_properties to see what this service account can read."
        )
    return pid if pid.startswith("properties/") else f"properties/{pid}"


def _ga_filter(expression: str):
    """Build a GA4 FilterExpression from a compact string.

    Syntax: comma-separated terms, AND-combined. Use '==' for an exact match
    and '=~' for a contains match, e.g. "pagePath=~/blog,country==Germany".
    """
    terms = []
    for raw in expression.split(","):
        raw = raw.strip()
        if not raw:
            continue
        if "=~" in raw:
            name, value = raw.split("=~", 1)
            match_type = "CONTAINS"
        elif "==" in raw:
            name, value = raw.split("==", 1)
            match_type = "EXACT"
        else:
            raise ValueError(
                f"Could not parse filter term '{raw}'. Use 'name==value' for an "
                "exact match or 'name=~value' for contains."
            )
        terms.append(
            {
                "filter": {
                    "fieldName": name.strip(),
                    "stringFilter": {
                        "matchType": match_type,
                        "value": value.strip(),
                        "caseSensitive": False,
                    },
                }
            }
        )
    if not terms:
        return None
    return terms[0] if len(terms) == 1 else {"andGroup": {"expressions": terms}}


def _fmt_metric(value: str, name: str = "", metric_type: str = "") -> str:
    """GA4 returns every metric as a string, and every rate as a bare 0-1
    fraction. Render counts as integers, rates as percentages (matching how
    query_search_analytics prints CTR), everything else to two places."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    if name.lower().endswith("rate"):
        return f"{number:.2%}"
    if metric_type == "TYPE_INTEGER":
        return str(int(number))
    return f"{number:.2f}"


def _format_ga_table(response) -> str:
    rows = response.get("rows", [])
    if not rows:
        return "No data returned for that query."

    metric_headers = response.get("metricHeaders", [])
    headers = [h["name"] for h in response.get("dimensionHeaders", [])] + [
        h["name"] for h in metric_headers
    ]
    header_line = " | ".join(headers)
    lines = [header_line, "-" * len(header_line)]
    for row in rows:
        values = [d.get("value", "") for d in row.get("dimensionValues", [])]
        values += [
            _fmt_metric(
                m.get("value", ""),
                header.get("name", ""),
                header.get("type", ""),
            )
            for m, header in zip(row.get("metricValues", []), metric_headers)
        ]
        lines.append(" | ".join(values))

    total = response.get("rowCount", len(rows))
    if total > len(rows):
        lines.append(f"\n(showing {len(rows)} of {total} rows - raise row_limit for more)")
    return "\n".join(lines)


def _ga_http_error(exc: HttpError) -> str:
    """Turn the common GA4 failures into something actionable."""
    status = getattr(exc.resp, "status", None)
    detail = getattr(exc, "reason", str(exc))
    if status == 403:
        return (
            f"403 Forbidden from the Analytics API: {detail}\n"
            "Most likely the service account isn't on this property yet. In GA4: "
            "Admin > Property access management > add the service account email "
            "with the Viewer role. If you just added it, give it a minute."
        )
    if status == 404:
        return (
            f"404 Not Found: {detail}\n"
            "Check the property ID - it's the numeric GA4 property ID "
            "(Admin > Property details), not the measurement ID (G-XXXXXXX)."
        )
    if status == 429:
        return f"429 Quota exceeded: {detail}\nGA4 API quotas are per-property per-day; try again later."
    return f"Analytics API error ({status}): {detail}"


# ---------------------------------------------------------------------------
# Google Analytics 4 tools
# ---------------------------------------------------------------------------

@mcp.tool()
def list_ga_properties() -> str:
    """List all Google Analytics 4 properties the connected service account can
    read, with their numeric property IDs. Run this first to find the ID that
    other GA tools need."""
    service = get_ga_admin_service()
    lines = []
    page_token = None
    try:
        while True:
            response = (
                service.accountSummaries()
                .list(pageSize=200, pageToken=page_token)
                .execute()
            )
            for account in response.get("accountSummaries", []):
                account_name = account.get("displayName", "unnamed account")
                for prop in account.get("propertySummaries", []):
                    # "properties/123456789" -> "123456789"
                    pid = prop.get("property", "").split("/")[-1]
                    lines.append(
                        f"- {prop.get('displayName', 'unnamed')} | id: {pid} | account: {account_name}"
                    )
            page_token = response.get("nextPageToken")
            if not page_token:
                break
    except HttpError as exc:
        return _ga_http_error(exc)

    if not lines:
        return (
            "No GA4 properties found. Add the service account email as a Viewer "
            "under GA4 Admin > Property access management, then try again."
        )
    return "\n".join(lines)


@mcp.tool()
def query_ga_report(
    property_id: str = "",
    start_date: str = "28daysAgo",
    end_date: str = "yesterday",
    dimensions: str = "date",
    metrics: str = "sessions,activeUsers",
    row_limit: int = 25,
    dimension_filter: str = "",
    order_by: str = "",
) -> str:
    """Run a Google Analytics 4 report (sessions, users, conversions, etc).

    Args:
        property_id: GA4 property, numeric ID or "properties/123456789".
            If omitted, uses the server's default property if configured.
        start_date: YYYY-MM-DD, or relative: "28daysAgo", "yesterday", "today".
        end_date: Same formats. Defaults to "yesterday" since today's data is partial.
        dimensions: Comma-separated GA4 dimension API names, e.g.
            "date", "pagePath", "sessionSource", "country", "deviceCategory".
            Pass "" for a totals-only report.
        metrics: Comma-separated GA4 metric API names, e.g.
            "sessions", "activeUsers", "screenPageViews", "conversions",
            "bounceRate", "averageSessionDuration".
        row_limit: Max rows to return (default 25, max 250000).
        dimension_filter: Optional filter, comma-separated and AND-combined.
            "==" is exact, "=~" is contains, e.g. "pagePath=~/blog,country==Germany".
        order_by: Dimension or metric name to sort by, "-" prefix for descending
            (e.g. "-sessions"). Defaults to the first metric, descending.

    Use list_ga_dimensions_and_metrics if you need the exact API name for a field.
    """
    service = get_ga_data_service()

    dims = [d.strip() for d in dimensions.split(",") if d.strip()]
    mets = [m.strip() for m in metrics.split(",") if m.strip()]
    if not mets:
        return "Error: at least one metric is required."

    body = {
        "dateRanges": [{"startDate": start_date, "endDate": end_date}],
        "dimensions": [{"name": d} for d in dims],
        "metrics": [{"name": m} for m in mets],
        "limit": min(row_limit, 250000),
    }

    if dimension_filter:
        try:
            parsed = _ga_filter(dimension_filter)
        except ValueError as exc:
            return f"Error: {exc}"
        if parsed:
            body["dimensionFilter"] = parsed

    # Default to the most interesting ordering: biggest numbers first.
    sort_field, descending = (order_by.lstrip("-"), order_by.startswith("-"))
    if not sort_field:
        sort_field, descending = mets[0], True
    if sort_field in mets:
        body["orderBys"] = [{"metric": {"metricName": sort_field}, "desc": descending}]
    elif sort_field in dims:
        body["orderBys"] = [{"dimension": {"dimensionName": sort_field}, "desc": descending}]
    else:
        return (
            f"Error: order_by '{sort_field}' is not one of the requested "
            f"dimensions or metrics ({', '.join(dims + mets)})."
        )

    try:
        prop = _ga_property(property_id)
        response = service.properties().runReport(property=prop, body=body).execute()
    except ValueError as exc:
        return f"Error: {exc}"
    except HttpError as exc:
        return _ga_http_error(exc)

    return _format_ga_table(response)


@mcp.tool()
def query_ga_realtime(
    property_id: str = "",
    dimensions: str = "unifiedScreenName",
    metrics: str = "activeUsers",
    row_limit: int = 25,
) -> str:
    """Show what's happening on the site right now (last 30 minutes) in GA4.

    Args:
        property_id: GA4 property, numeric ID or "properties/123456789".
        dimensions: Comma-separated realtime dimensions, e.g.
            "unifiedScreenName", "country", "deviceCategory". Note that the
            realtime API supports a smaller set than the standard report.
        metrics: Comma-separated realtime metrics, e.g. "activeUsers", "screenPageViews".
        row_limit: Max rows to return (default 25).
    """
    service = get_ga_data_service()

    dims = [d.strip() for d in dimensions.split(",") if d.strip()]
    mets = [m.strip() for m in metrics.split(",") if m.strip()]
    if not mets:
        return "Error: at least one metric is required."

    body = {
        "dimensions": [{"name": d} for d in dims],
        "metrics": [{"name": m} for m in mets],
        "limit": row_limit,
    }

    try:
        prop = _ga_property(property_id)
        response = (
            service.properties().runRealtimeReport(property=prop, body=body).execute()
        )
    except ValueError as exc:
        return f"Error: {exc}"
    except HttpError as exc:
        return _ga_http_error(exc)

    return _format_ga_table(response)


@mcp.tool()
def list_ga_dimensions_and_metrics(property_id: str = "", search: str = "") -> str:
    """List the dimensions and metrics available on a GA4 property, including
    any custom ones defined for it. Use this to find the exact API name to pass
    to query_ga_report.

    Args:
        property_id: GA4 property, numeric ID or "properties/123456789".
        search: Optional case-insensitive substring to filter by, matched
            against both the API name and the display name (e.g. "revenue").
    """
    service = get_ga_data_service()

    try:
        prop = _ga_property(property_id)
        metadata = service.properties().getMetadata(name=f"{prop}/metadata").execute()
    except ValueError as exc:
        return f"Error: {exc}"
    except HttpError as exc:
        return _ga_http_error(exc)

    needle = search.lower()

    def collect(items):
        out = []
        for item in items:
            api_name = item.get("apiName", "")
            display = item.get("uiName", "")
            if needle and needle not in api_name.lower() and needle not in display.lower():
                continue
            out.append(f"- {api_name} ({display})" if display else f"- {api_name}")
        return out

    dims = collect(metadata.get("dimensions", []))
    mets = collect(metadata.get("metrics", []))

    if not dims and not mets:
        return f"Nothing matched '{search}'." if search else "No metadata returned."

    sections = []
    if dims:
        sections.append("DIMENSIONS\n" + "\n".join(dims))
    if mets:
        sections.append("METRICS\n" + "\n".join(mets))
    return "\n\n".join(sections)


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
