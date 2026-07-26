# Google Search Console MCP

A self-hosted [MCP](https://modelcontextprotocol.io) server that lets Claude Desktop read your
Google Search Console data - search analytics, URL inspection, and sitemap status -
directly in a conversation.

Ask things like *"what queries lost the most clicks in the last 28 days?"* or
*"is this page indexed?"* and Claude answers from your live GSC data.

```
You:    Which pages on my site dropped in average position this month?
Claude: [calls query_search_analytics] Here are the 10 biggest position drops...
```

**Read-only.** The server requests only the `webmasters.readonly` scope, so it can
never change your site settings, submit sitemaps, or request indexing.

---

## What you get

| Tool | What it does |
|---|---|
| `list_sites` | Every property the service account can access |
| `query_search_analytics` | Clicks / impressions / CTR / position, broken down by query, page, country, device, or date, with filters |
| `inspect_url` | Indexing status, coverage state, canonical, and last crawl for a single URL |
| `list_sitemaps` | Submitted sitemaps with error and warning counts |

## Requirements

- Python 3.10+ (3.12 recommended)
- A Google Cloud account (free tier is fine)
- A verified Search Console property you own

---

## Setup

There are three parts: get a Google credential, give it access to your Search Console
property, then point Claude at the server. Budget about 10 minutes.

### Step 1 - Create a Google service account

A service account is a robot user with its own email address. You'll grant *it*
access to your GSC property, which avoids any interactive OAuth flow.

1. Go to [console.cloud.google.com](https://console.cloud.google.com) and create or
   select a project.
2. Enable the API: **APIs & Services → Library** → search for
   **"Google Search Console API"** → **Enable**.
3. **APIs & Services → Credentials → Create Credentials → Service account.**
   Name it anything (e.g. `gsc-mcp`). Skip the optional role and user-access steps.
4. Open the service account → **Keys → Add key → Create new key → JSON**.
   A file downloads. Rename it to `service-account.json` and drop it in this
   project's folder. That's the whole credential setup - nothing to fill in or copy out.
5. Copy the service account's email - it looks like
   `gsc-mcp@your-project.iam.gserviceaccount.com`. You need it in the next step.

> ⚠️ **`service-account.json` is a private key.** Anyone who has it can read your
> Search Console data. It's already in `.gitignore` - keep it out of git, chat
> messages, and screenshots. If it leaks, delete the key in the Cloud Console and
> create a new one.

### Step 2 - Grant it access in Search Console

1. Go to [search.google.com/search-console](https://search.google.com/search-console).
2. Pick the property you want Claude to read.
3. **Settings → Users and permissions → Add user.**
4. Paste the service account email from step 1.
5. Permission: **Restricted** is enough for every tool here. Choose **Full** only if
   you need `inspect_url` - Google's URL Inspection API requires full access.

Repeat for each property you want available. Run `list_sites` afterwards to confirm
what the account can see.

### Step 3 - Install

```bash
git clone https://github.com/YOUR-USERNAME/google-search-console-mcp.git
cd google-search-console-mcp
pip install -r requirements.txt
```

Drop your `service-account.json` in the project root, then sanity-check it:

```bash
python server.py --http --port 8000
```

In another terminal:

```bash
curl http://localhost:8000/mcp
```

A response - even an MCP protocol error about a missing session - means the server is
alive. A connection-refused means it isn't. Stop it with `Ctrl+C` once you've confirmed.

---

## Connecting it to Claude

Pick the path that matches how you use Claude.

### Option A - Claude Desktop / Claude Code (local, no deployment)

The simplest route. The server runs on your machine over stdio; nothing is exposed to
the internet.

**Claude Desktop** - edit your config file:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "google-search-console": {
      "command": "python",
      "args": ["/absolute/path/to/google-search-console-mcp/server.py"],
      "env": {
        "GSC_SERVICE_ACCOUNT_FILE": "/absolute/path/to/google-search-console-mcp/service-account.json"
      }
    }
  }
}
```

Use absolute paths for both - Claude Desktop doesn't run from your project directory.
On Windows, escape backslashes (`C:\\Users\\you\\...`) or just use forward slashes.
Restart Claude Desktop, and the tools appear under the connectors icon.

**Claude Code** - one command, no file editing:

```bash
claude mcp add google-search-console \
  --env GSC_SERVICE_ACCOUNT_FILE=/absolute/path/to/service-account.json \
  -- python /absolute/path/to/server.py
```

### Option B - claude.ai web or mobile (needs a public HTTPS URL)

Custom connectors on claude.ai can't reach your laptop, so the server has to be
deployed somewhere with a public HTTPS address. The included `Dockerfile` works
as-is on any host that runs containers.

**Render.com**

1. Push this repo to GitHub.
2. **New → Web Service** → connect the repo. Render detects the Dockerfile.
3. **Environment → Secret Files**: upload your `service-account.json` with the
   filename `service-account.json`. Render mounts it at `/etc/secrets/service-account.json`.
4. **Environment → Environment Variables**: add
   `GSC_SERVICE_ACCOUNT_FILE=/etc/secrets/service-account.json`.
5. Deploy. Your endpoint is `https://<your-service>.onrender.com/mcp`.

Note: Render's free tier sleeps after inactivity, so the first call after a quiet
period may time out. Retry once and it wakes up.

**Fly.io**

```bash
fly launch --no-deploy          # accepts the Dockerfile
fly secrets set GSC_SERVICE_ACCOUNT_JSON="$(cat service-account.json)"
```

Fly secrets are environment variables, not files, so write the key to disk at
startup - add this to the top of your `Dockerfile` CMD or use a small entrypoint
script that does `echo "$GSC_SERVICE_ACCOUNT_JSON" > /app/service-account.json`.
Then `fly deploy`. Your endpoint is `https://<app>.fly.dev/mcp`.

**Then, in claude.ai:**

Settings → **Connectors** → **Add custom connector** → paste your URL, including the
`/mcp` path → **Add**.

### Configuration

Nothing here is required - the defaults work if `service-account.json` sits in the
project folder. Set these as real environment variables (or in your host's dashboard);
the server does not read a `.env` file.

| Variable | Default | Purpose |
|---|---|---|
| `GSC_SERVICE_ACCOUNT_FILE` | `service-account.json` | Path to your JSON key |
| `GSC_DEFAULT_SITE_URL` | *(unset)* | Pin to one property so you don't pass `site_url` every call |
| `PORT` | `8000` | HTTP port. Most hosts set this for you |
| `HOST` | `0.0.0.0` | Bind address. Set `127.0.0.1` for local-only |

Property URLs come in two shapes and must match Search Console exactly:
`sc-domain:example.com` for domain properties, `https://www.example.com/` (with the
trailing slash) for URL-prefix properties.

---

## Troubleshooting

**`list_sites` returns "No sites found"** - the service account hasn't been added to
any property, or you added a different email. Re-check step 2, and note that GSC user
changes can take a minute to propagate.

**`403 Forbidden` on `inspect_url`** - URL Inspection needs **Full** permission in
Search Console, not Restricted. The other three tools work fine with Restricted.

**`403` with "Search Console API has not been used in project..."** - step 1.2 was
skipped. Enable the API, then wait a minute for it to take effect.

**Tools don't appear in Claude Desktop** - almost always a path problem. Both paths in
the config must be absolute, and `python` must resolve on your `PATH` (try the full
interpreter path, e.g. `/usr/bin/python3`). Check Claude Desktop's MCP log for the
actual error.

**"No data returned for that query"** - GSC data lags roughly 2–3 days. A range ending
today often has no rows yet; try an end date a few days back.

---

## Security

- The server holds a **read-only** GSC scope. It cannot modify anything in your
  Search Console account.
- **Never commit `service-account.json`.** It's gitignored here; that protection
  doesn't follow the file if you copy it elsewhere.
- **A deployed HTTP server is unauthenticated.** MCP's streamable HTTP transport ships
  with no auth, so anyone who learns your URL can call these tools and read your
  Search Console data. For anything past personal use, put it behind an
  authenticating proxy or add a bearer-token check in `server.py`. If you only use
  Claude Desktop or Claude Code, prefer Option A and never expose it at all.
- Each person running this uses **their own** service account and **their own**
  deployment. There's no shared server - this repo is the recipe, not a hosted service.

## License

MIT - see [LICENSE](LICENSE).
