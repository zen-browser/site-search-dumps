# site-search-dumps

The community-maintained list of site searches for the [Zen browser](https://zen-browser.app)'s URL bar.

When you type a site's keyword (`yt`) or its domain (`youtube.com`) in Zen's URL bar, the bar offers "Search YouTube". Pressing Tab enters a search mode for that site, and Enter opens the site's own results page for what you typed. This repository is where those sites are defined.

## Proposing a site

Open an issue with the [**Propose a site**](../../issues/new?template=site.yml) form and fill in the five fields:

| Field | What to enter | Example |
| --- | --- | --- |
| Site name | The name shown in the URL bar, as the site writes it. | `YouTube` |
| Domains | Host names in lowercase, without `https://`, `www.` or a path. Comma-separated. | `youtube.com` |
| Keywords | Short lowercase words without spaces, at least two characters. Comma-separated. | `yt, youtube` |
| Search URL | The results page address, starting with `https://`, with `{searchTerms}` exactly once where the search words go. | `https://www.youtube.com/results?search_query={searchTerms}` |
| Brand colour | The site's brand colour as `#rrggbb`. | `#ff0033` |
