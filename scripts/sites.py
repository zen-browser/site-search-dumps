#!/usr/bin/env python3
"""Validate sites/*.xml and build site-search.json.

    sites.py check                      validate only
    sites.py build [--output FILE]      validate, then write the JSON
    sites.py issue --event FILE --out-dir DIR
                                        turn a site-form issue into sites/<id>.xml
"""

import argparse
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape, quoteattr

ROOT = Path(__file__).resolve().parent.parent
SITES_DIR = ROOT / "sites"
FORM_FILE = ROOT / ".github" / "ISSUE_TEMPLATE" / "site.yml"
DEFAULT_OUTPUT = ROOT / "site-search.json"

PLACEHOLDER = "{searchTerms}"
ID_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
HOST_RE = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])"
)
COLOR_RE = re.compile(r"#[0-9a-f]{6}")
URL_FORBIDDEN = set('<>"{}|\\^`')

MAX_ID = 64
MAX_NAME = 40
MAX_KEYWORD = 32
MAX_VALUES = 5

FORM_FIELDS = [
    ("name", "Site name"),
    ("domains", "Domains"),
    ("keywords", "Keywords"),
    ("searchUrl", "Search URL"),
    ("color", "Brand colour"),
]
NO_RESPONSE = "_No response_"


def code(value):
    text = "".join(c if c.isprintable() else " " for c in str(value))
    text = text.replace("`", "'").strip()
    if len(text) > 100:
        text = text[:100] + "…"
    return f"`{text}`" if text else "(empty)"


def validate_site(site):
    problems = []

    name = site["name"]
    if not name:
        problems.append("The name is missing.")
    elif not name.isprintable() or name != " ".join(name.split()):
        problems.append(
            f"The name {code(name)} must be plain text on one line, without "
            "leading, trailing or repeated spaces."
        )
    elif len(name) > MAX_NAME:
        problems.append(
            f"The name {code(name)} is too long. Use at most {MAX_NAME} characters."
        )

    domains = site["domains"]
    if not domains:
        problems.append("At least one domain is required.")
    if len(domains) > MAX_VALUES:
        problems.append(f"Too many domains: list at most {MAX_VALUES}.")
    for domain in domains:
        if domain.startswith("www."):
            problems.append(
                f"The domain {code(domain)} must not start with `www.`: "
                f"write {code(domain[4:])}."
            )
        elif len(domain) > 253 or not HOST_RE.fullmatch(domain):
            problems.append(
                f"The domain {code(domain)} must be only a host name in lowercase, "
                "like `example.com`: no `https://`, no path, no spaces."
            )
    for domain in sorted({d for d in domains if domains.count(d) > 1}):
        problems.append(f"The domain {code(domain)} is listed more than once.")

    keywords = site["keywords"]
    if not keywords:
        problems.append("At least one keyword is required.")
    if len(keywords) > MAX_VALUES:
        problems.append(f"Too many keywords: list at most {MAX_VALUES}.")
    for keyword in keywords:
        if len(keyword) < 2:
            problems.append(
                f"The keyword {code(keyword)} is too short: one-character keywords "
                "would take over the Tab key, use at least two characters."
            )
        elif (
            len(keyword) > MAX_KEYWORD
            or keyword != keyword.lower()
            or not unicodedata.is_normalized("NFC", keyword)
            or not all(c.isalnum() or c in "-_." for c in keyword)
        ):
            problems.append(
                f"The keyword {code(keyword)} must be lowercase letters and digits "
                f"(`-`, `_` and `.` are also allowed), without spaces, at most "
                f"{MAX_KEYWORD} characters."
            )
    for keyword in sorted({k for k in keywords if keywords.count(k) > 1}):
        problems.append(f"The keyword {code(keyword)} is listed more than once.")

    problems.extend(validate_search_url(site["searchUrl"]))

    color = site["color"]
    if not color:
        problems.append("The colour is missing.")
    elif not COLOR_RE.fullmatch(color):
        problems.append(
            f"The colour {code(color)} must be written as `#rrggbb`: a `#` followed "
            "by exactly six lowercase hexadecimal digits, for example `#ff0033`."
        )

    return problems


def validate_search_url(url):
    if not url:
        return ["The search URL is missing."]
    problems = []
    is_https = url.startswith("https://")
    if not is_https:
        problems.append(
            f"The search URL {code(url)} must start with `https://` "
            "(plain `http://` and other schemes are not accepted)."
        )
    count = url.count(PLACEHOLDER)
    if count != 1:
        problems.append(
            f"The search URL must contain `{PLACEHOLDER}` exactly once, written "
            f"exactly like that, where the search words go. It appears {count} "
            f"time{'' if count == 1 else 's'} in {code(url)}."
        )
    rest = url.replace(PLACEHOLDER, "")
    if any(not 0x21 <= ord(c) <= 0x7E or c in URL_FORBIDDEN for c in rest):
        problems.append(
            f"The search URL {code(url)} contains characters that are not allowed "
            "in a URL (spaces, non-ASCII letters or one of `< > \" { } | \\ ^`). "
            "Percent-encode them."
        )
    elif is_https:
        try:
            host = urlsplit(url).netloc
        except ValueError:
            host = ""
        if not HOST_RE.fullmatch(host):
            problems.append(
                f"The search URL {code(url)} must have a plain lowercase host name "
                f"right after `https://`, without a port, a login or `{PLACEHOLDER}` "
                "in it."
            )
    return problems


class Index:
    def __init__(self):
        self.ids = {}
        self.domains = {}
        self.keywords = {}

    def add(self, site, source):
        owner = (site["name"] or site["id"], source)
        self.ids.setdefault(site["id"], owner)
        for domain in site["domains"]:
            self.domains.setdefault(domain, owner)
        for keyword in site["keywords"]:
            self.keywords.setdefault(keyword, owner)

    def collisions(self, site):
        def taken(what, value, owner, how="already used by"):
            return f"The {what} {code(value)} is {how} {owner[0]} ({code(owner[1])})."

        problems = []
        if site["id"] in self.ids:
            owner = self.ids[site["id"]]
            problems.append(
                f"A site with the id {code(site['id'])} already exists: "
                f"{owner[0]} ({code(owner[1])})."
            )
        for domain in dict.fromkeys(site["domains"]):
            if domain in self.domains:
                problems.append(taken("domain", domain, self.domains[domain]))
            if domain in self.keywords:
                problems.append(
                    taken("domain", domain, self.keywords[domain], "a keyword of")
                )
        for keyword in dict.fromkeys(site["keywords"]):
            if keyword in self.keywords:
                problems.append(taken("keyword", keyword, self.keywords[keyword]))
            if keyword in self.domains:
                problems.append(
                    taken("keyword", keyword, self.domains[keyword], "a domain of")
                )
        return problems


def parse_site_file(path):
    raw = path.read_bytes()
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        return None, ["DOCTYPE and entity declarations are not allowed."]
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        return None, [f"Not well-formed XML: {error}."]
    if root.tag != "site":
        return None, [f"The root element must be <site>, found <{root.tag}>."]

    problems = []
    site_id = root.get("id", "")
    for attribute in root.attrib:
        if attribute != "id":
            problems.append(f"Unknown attribute {code(attribute)} on <site>.")
    if not ID_RE.fullmatch(site_id) or len(site_id) > MAX_ID:
        problems.append(
            f"The id {code(site_id)} must be lowercase letters and digits, "
            f"optionally separated by single hyphens, at most {MAX_ID} characters."
        )
    if path.name != f"{site_id}.xml":
        problems.append(
            f"The file name must match the id: expected {code(site_id + '.xml')}."
        )

    values = {"name": [], "domain": [], "keyword": [], "search-url": [], "color": []}
    stray = (root.text or "").strip()
    for child in root:
        stray = stray or (child.tail or "").strip()
        if child.tag not in values:
            problems.append(f"Unknown element <{child.tag}>.")
        elif child.attrib or len(child):
            problems.append(
                f"<{child.tag}> must contain only text, no attributes or elements."
            )
        else:
            values[child.tag].append((child.text or "").strip())
    if stray:
        problems.append(f"Unexpected text outside the elements: {code(stray)}.")
    for tag in ("name", "search-url", "color"):
        if len(values[tag]) != 1:
            problems.append(
                f"Exactly one <{tag}> is required, found {len(values[tag])}."
            )

    site = {
        "id": site_id,
        "name": "".join(values["name"][:1]),
        "domains": values["domain"],
        "keywords": values["keyword"],
        "searchUrl": "".join(values["search-url"][:1]),
        "color": "".join(values["color"][:1]),
    }
    problems.extend(validate_site(site))
    return site, problems


def load_sites():
    sites, errors, index = [], [], Index()
    paths = sorted(SITES_DIR.iterdir()) if SITES_DIR.is_dir() else []
    for path in paths:
        source = f"sites/{path.name}"
        if not path.is_file() or path.suffix != ".xml":
            errors.append((source, "Only <id>.xml files belong in sites/."))
            continue
        site, problems = parse_site_file(path)
        if site is not None:
            problems.extend(index.collisions(site))
            index.add(site, source)
        if problems:
            errors.extend((source, problem) for problem in problems)
        else:
            sites.append(site)
    return sites, errors, index


def form_errors():
    if not FORM_FILE.is_file():
        return [(str(FORM_FILE.relative_to(ROOT)), "The issue form is missing.")]
    text = FORM_FILE.read_text(encoding="utf-8")
    return [
        (
            str(FORM_FILE.relative_to(ROOT)),
            f"No field labelled {code(label)}: the labels must match FORM_FIELDS "
            "in scripts/sites.py, which parses the issues created from this form.",
        )
        for _, label in FORM_FIELDS
        if f"label: {label}\n" not in text
    ]


def report(errors):
    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    for source, message in errors:
        source = code(source).strip("`")
        print(f"{source}: {message}", file=sys.stderr)
        if in_actions:
            prop = source.replace("%", "%25").replace(":", "%3A").replace(",", "%2C")
            print(f"::error file={prop}::{message.replace('%', '%25')}")
    print(f"\n{len(errors)} problem{'' if len(errors) == 1 else 's'} found.", file=sys.stderr)


def render_json(sites):
    lines = [
        json.dumps(site, ensure_ascii=False, separators=(",", ":"))
        for site in sorted(sites, key=lambda site: site["id"])
    ]
    if not lines:
        return '{"sites":[]}\n'
    return '{"sites":[\n' + ",\n".join(lines) + "\n]}\n"


def render_xml(site):
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', f"<site id={quoteattr(site['id'])}>"]
    lines.append(f"  <name>{escape(site['name'])}</name>")
    lines.extend(f"  <domain>{escape(d)}</domain>" for d in site["domains"])
    lines.extend(f"  <keyword>{escape(k)}</keyword>" for k in site["keywords"])
    lines.append(f"  <search-url>{escape(site['searchUrl'])}</search-url>")
    lines.append(f"  <color>{escape(site['color'])}</color>")
    lines.append("</site>")
    return "\n".join(lines) + "\n"


def command_build(output):
    sites, errors, _ = load_sites()
    errors.extend(form_errors())
    if errors:
        report(errors)
        return 1
    if output is None:
        print(f"{len(sites)} sites are valid.")
        return 0
    output.write_text(render_json(sites), encoding="utf-8")
    print(f"Wrote {len(sites)} sites to {output}.")
    return 0


def parse_form(body):
    keys = {label: key for key, label in FORM_FIELDS}
    order, values, current = [], {}, None
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        label = line[4:].strip() if line.startswith("### ") else None
        if label in keys:
            current = keys[label]
            order.append(current)
            values[current] = []
        elif current is not None:
            values[current].append(line)
    if order != [key for key, _ in FORM_FIELDS]:
        return None
    answers = {key: "\n".join(lines).strip() for key, lines in values.items()}
    return {key: "" if text == NO_RESPONSE else text for key, text in answers.items()}


def slugify(text):
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:MAX_ID].strip("-")


def site_from_answers(answers):
    def split(text):
        text = unicodedata.normalize("NFC", text).lower()
        return [part for part in re.split(r"[\s,]+", text) if part]

    name = " ".join(unicodedata.normalize("NFC", answers["name"]).split())
    domains = split(answers["domains"])
    return {
        "id": slugify(name) or slugify(domains[0] if domains else ""),
        "name": name,
        "domains": domains,
        "keywords": split(answers["keywords"]),
        "searchUrl": answers["searchUrl"].strip(),
        "color": answers["color"].strip().lower(),
    }


def search_host_is_listed(site):
    host = urlsplit(site["searchUrl"]).netloc.removeprefix("www.")
    return any(host == d or host.endswith("." + d) for d in site["domains"])


def render_pr_body(site, number):
    lines = [
        f"Adds the `{site['id']}` site search, proposed in #{number}.",
        "",
        f"- Name: {code(site['name'])}",
        f"- Domains: {', '.join(code(d) for d in site['domains'])}",
        f"- Keywords: {', '.join(code(k) for k in site['keywords'])}",
        f"- Search URL: {code(site['searchUrl'])}",
        f"- Colour: {code(site['color'])}",
        "",
        "The file was generated from the issue and passed `scripts/sites.py check`. "
        "Before merging, check that the search URL really belongs to the site and "
        "returns results, that the keywords are reasonable, and that the colour is "
        "the site's brand colour.",
    ]
    if not search_host_is_listed(site):
        lines += [
            "",
            "> [!WARNING]",
            "> The search URL's host is not one of the listed domains or a "
            "subdomain of one.",
        ]
    return "\n".join(lines) + "\n"


def render_invalid_comment(problems, repository):
    lines = ["Thanks for proposing a site. It cannot be added as submitted:", ""]
    lines += [f"- {problem}" for problem in problems]
    lines += [
        "",
        "Edit this issue to fix the points above and it will be checked again "
        "automatically. The "
        f"[README](https://github.com/{repository}#proposing-a-site) explains each field.",
    ]
    return "\n".join(lines) + "\n"


def command_issue(event_path, out_dir):
    event = json.loads(event_path.read_text(encoding="utf-8"))
    issue = event["issue"]
    action = event.get("action")

    def finish(result, **outputs):
        outputs["result"] = result
        print(" ".join(f"{key}={value}" for key, value in outputs.items()))
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
                file.writelines(f"{key}={value}\n" for key, value in outputs.items())
        return 0

    if action == "edited" and "body" not in event.get("changes", {}):
        return finish("skip")
    answers = parse_form(issue.get("body") or "")
    if answers is None:
        return finish("other" if action == "opened" else "skip")

    existing, errors, index = load_sites()
    if errors:
        report(errors)
        return 1

    site = site_from_answers(answers)
    problems = validate_site(site)
    if not ID_RE.fullmatch(site["id"]):
        problems = problems or ["The name must contain at least one letter or digit."]
    else:
        problems += index.collisions(site)
    if problems:
        repository = event.get("repository", {}).get("full_name", "")
        (out_dir / "comment.md").write_text(
            render_invalid_comment(problems, repository), encoding="utf-8"
        )
        return finish("invalid")

    path = SITES_DIR / f"{site['id']}.xml"
    SITES_DIR.mkdir(exist_ok=True)
    path.write_text(render_xml(site), encoding="utf-8")
    sites, errors, _ = load_sites()
    if errors or site not in sites or len(sites) != len(existing) + 1:
        path.unlink()
        report(errors or [(f"sites/{path.name}", "The generated file did not round-trip.")])
        return 1

    (out_dir / "pr-body.md").write_text(
        render_pr_body(site, int(issue["number"])), encoding="utf-8"
    )
    return finish("valid", id=site["id"], file=f"sites/{path.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    build = commands.add_parser("build")
    build.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    issue = commands.add_parser("issue")
    issue.add_argument("--event", type=Path, required=True)
    issue.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "check":
        return command_build(None)
    if args.command == "build":
        return command_build(args.output)
    return command_issue(args.event, args.out_dir)


if __name__ == "__main__":
    sys.exit(main())
