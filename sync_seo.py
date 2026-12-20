#!/usr/bin/env python3
"""Synchronize ONLY generated search files from the published home/catalogue.
2026-12-20: also lists the calculator landing pages (<meta name="sanlaw-calc">) in the directory and both sitemaps.

No browser, external service, source-page modification or AI is required.
Run from the repository root; --check validates that outputs are current.
"""
import argparse
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import quote, unquote, urlsplit
import xml.etree.ElementTree as ET

ORIGIN = "https://sanlaw.co.kr"
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
STRING = r'"(?:\\.|[^"\\])*"'
CARD_ORDER = ["motion", "sangsok", "deunggi", "bupin", "hugyeon", "gasa",
              "jok", "suit", "gongtak", "chul", "haeng", "exec", "dosan", "hyeongsa"]
CALC_GROUPS = {"type": "등기유형으로 찾기", "re": "부동산·담보등기",
               "corp": "법인·상업등기", "civil": "민사·비송·기타", "family": "가사"}
CARD_GROUPS = {"motion": "민사신청", "sangsok": "상속분야",
               "deunggi": "등기(부동산, 법인)",
               "bupin": "민법·특수법인 허가 및 등기(사단·재단법인)",
               "hugyeon": "후견심판청구", "gasa": "가사(이혼, 재산분할 등)",
               "jok": "가족관계등록 신청", "suit": "민사본안", "gongtak": "공탁",
               "chul": "출입국업무", "haeng": "행정처분"}
GROUP_RE = re.compile(r'<section class="group" id="([^"]+)"><h3>(.*?) <small>\d+개</small></h3><ul class="links">(.*?)</ul></section>', re.S)
ROW_RE = re.compile(r'<li data-item data-key="([^"]*)"><a href="([^"]*)">(.*?)</a>(?:<span>(.*?)</span>)?</li>', re.S)


def read(path):
    return Path(path).read_text(encoding="utf-8")


def escape(value):
    return html.escape(value, quote=True)


def clean(value):
    return " ".join(html.unescape(value).split())


def search_heading(value):
    # Drop internal guide numbers, not substantive legal terminology.
    value = re.sub(r'^\s*\[[^\]\n]{0,35}(?:\d|색인)[^\]\n]{0,15}\]\s*', '', clean(value))
    return value.strip()


def page_url(filename):
    return ORIGIN + "/" + quote(filename.removesuffix(".html"), safe="")


def local_filename(url):
    parsed = urlsplit(html.unescape(url))
    if parsed.netloc != "sanlaw.co.kr" or parsed.scheme != "https" or parsed.query or parsed.fragment:
        return None
    path = unquote(parsed.path).strip("/")
    if not path or "/" in path or "\\" in path:
        return None
    return path if path.endswith(".html") else path + ".html"


class PageInfo(HTMLParser):
    def __init__(self, raw):
        super().__init__(convert_charrefs=True)
        self.noindex = False
        self.canonical = None
        self.h1 = ""
        self.title = ""
        self.description = ""
        self.capture = None
        self.feed(raw)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.capture and tag in {"br", "small", "div", "p"}:
            setattr(self, self.capture, getattr(self, self.capture) + " ")
        if tag == "meta":
            name = (attrs.get("name") or "").lower()
            content = attrs.get("content") or ""
            if name in {"robots", "googlebot", "naverbot", "yeti"}:
                if re.search(r"\b(?:noindex|none)\b", content, re.I):
                    self.noindex = True
            if name == "description":
                self.description = clean(content)
        if tag == "link" and "canonical" in (attrs.get("rel") or "").lower().split():
            self.canonical = attrs.get("href")
        if tag in ("h1", "title") and not getattr(self, tag):
            self.capture = tag

    def handle_endtag(self, tag):
        if tag == self.capture:
            setattr(self, tag, clean(getattr(self, tag)))
            self.capture = None
        elif self.capture and tag in {"small", "div", "p"}:
            setattr(self, self.capture, getattr(self, self.capture) + " ")

    def handle_data(self, data):
        if self.capture:
            setattr(self, self.capture, getattr(self, self.capture) + data)


def home_cards(index):
    block = re.search(r'<script id="biz-data">(.*?)</script>', index, re.S)
    if not block:
        raise ValueError("Public card data not found; no files changed")
    source = block.group(1)
    mapping = re.search(r'var\s+CATMAP\s*=\s*\{(.*?)\n\};', source, re.S)
    if not mapping:
        raise ValueError("Card category map not found")
    categories = {}
    for key, title, var in re.findall(r"(?m)^\s*(\w+):\['([^']+)',\s*(\w+)\]", mapping.group(1)):
        if re.search(r'href=["\']#biz-' + re.escape(key) + r'["\']', index):
            categories[key] = (CARD_GROUPS.get(key, title), var)
    if len(categories) < 10:
        raise ValueError("Unexpected category loss; check homepage format")
    order = [k for k in CARD_ORDER if k in categories] + [k for k in categories if k not in CARD_ORDER]
    groups = {}
    candidates = {}
    for key in order:
        label, var = categories[key]
        match = re.search(r'\bvar\s+' + re.escape(var) + r'\s*=\s*\[(.*?)\n\];', source, re.S)
        if not match:
            raise ValueError("Missing card array: " + var)
        groups[key] = label
        # Homepage uses object literals, with t (label), u (URL), r:false for placeholders.
        for row in re.findall(r'\{[^{}]*?\}', match.group(1), re.S):
            title = re.search(r'\bt\s*:\s*(' + STRING + ')', row)
            target = re.search(r'\bu\s*:\s*(' + STRING + ')', row)
            if not title or not target or re.search(r'\br\s*:\s*false\b', row):
                continue
            filename = json.loads(target.group(1))
            if filename.startswith("./"):
                filename = filename[2:]
            if filename.startswith("#") or not filename.endswith(".html") or "/" in filename or "\\" in filename:
                continue
            if not Path(filename).is_file():
                raise ValueError("Published card file missing: " + filename)
            aliases = candidates.setdefault(filename, {}).setdefault(key, [])
            name = clean(json.loads(title.group(1)))
            if name not in aliases:
                aliases.append(name)
    if not candidates:
        raise ValueError("No published cards found")
    return groups, candidates


def calculator_items(calculator):
    match = re.search(r'\bconst\s+SCENARIO\s*=\s*\{(.*?)\n\};', calculator, re.S)
    if not match:
        raise ValueError("Calculator scenarios not found")
    parsed = {}
    for name, category in re.findall(r'^\s*(' + STRING + r')\s*:\s*\{[^\n]*?\bcat\s*:\s*\'([^\']+)\'', match.group(1), re.M):
        name = json.loads(name)
        if name in parsed:
            raise ValueError("Duplicate calculator scenario: " + name)
        parsed[name] = category
    if len(parsed) < 60:
        raise ValueError("Unexpected calculator scenario loss")
    return parsed


CALC_META = re.compile(r'<meta\s+name="sanlaw-calc"\s+content="([^"]*)"')


def calc_pages():
    # 2026-12-20 계산 항목별 검색용 안내 페이지(…-비용-계산기.html 등): <meta name="sanlaw-calc" content="계산기 화면 이름">
    found = {}
    for path in sorted(Path(".").glob("*.html")):
        raw = read(path)
        meta = CALC_META.search(raw.split("</head>", 1)[0])
        if not meta:
            continue
        info = PageInfo(raw)
        if info.noindex or (info.canonical and local_filename(info.canonical) != path.name):
            print("Skipped calculator page:", path.name)
            continue
        key = html.unescape(meta.group(1))
        if key in found:
            raise ValueError("Duplicate calculator page for: " + key)
        found[key] = path.name
    return found


def old_catalogue(directory):
    card_rows, calc_rows = {}, {}
    group_ids = {}
    for ident, label, rows in GROUP_RE.findall(directory):
        label = clean(label)
        group_ids[label] = ident
        for key, url, title, desc in ROW_RE.findall(rows):
            if ident.startswith("calc-"):
                calc_rows[html.unescape(key)] = (label, clean(title))
            elif ident.startswith("card-"):
                filename = local_filename(url)
                if filename:
                    card_rows[filename] = (label, clean(title), clean(desc))
    if not card_rows or not calc_rows:
        raise ValueError("Existing SEO directory format not recognized")
    return card_rows, calc_rows, group_ids


def make_row(title, url, description, key):
    desc = f'<span>{escape(description)}</span>' if description and description != title else ""
    return f'<li data-item data-key="{escape(key)}"><a href="{escape(url)}">{escape(title)}</a>{desc}</li>'


def group_html(ident, label, rows):
    return f'<section class="group" id="{ident}"><h3>{escape(label)} <small>{len(rows)}개</small></h3><ul class="links">{"".join(rows)}</ul></section>'


def lastmod(filename):
    # Only real tracked-file modification dates; never mass-stamp today's date.
    out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", filename],
                         check=True, text=True, capture_output=True).stdout.strip()
    return out if re.fullmatch(r"\d{4}-\d{2}-\d{2}", out) else ""


def regenerate():
    directory = read("seo-directory.html")
    index = read("index.html")
    calculator = read("tools-calculator.html")
    old_cards, old_calc, old_ids = old_catalogue(directory)
    groups, candidates = home_cards(index)
    scenarios = calculator_items(calculator)
    if len(candidates) < len(old_cards) * .85 or len(scenarios) < len(old_calc) * .85:
        raise ValueError("Unexpected loss of existing entries; refusing to overwrite")
    rows = {key: [] for key in groups}
    managed = {}
    # Preserve existing publication grouping for cross-listed cards.
    for filename, options in candidates.items():
        info = PageInfo(read(filename))
        if info.noindex:
            print("Skipped noindex:", filename)
            continue
        if info.canonical and local_filename(info.canonical) != filename:
            print("Skipped non-self canonical:", filename)
            continue
        former = old_cards.get(filename)
        key = next((k for k in options if former and groups[k] == former[0]), next(iter(options)))
        labels = options[key]
        label = former[1] if former and former[1] in labels else labels[0]
        aliases = " ".join(dict.fromkeys(name for names in options.values() for name in names))
        description = search_heading(info.h1 or info.title.split(" | ")[0] or info.description)
        if not description:
            description = label
        rows[key].append(make_row(label, page_url(filename), description, f"{aliases} {description} {groups[key]}"))
        managed[filename] = lastmod(filename)
    if len(managed) < len(old_cards) * .85:
        raise ValueError("Unexpected search exclusions; refusing to overwrite")
    landing = calc_pages()
    unknown = [k for k in landing if k not in scenarios and not k.startswith("hub:")]
    if unknown:
        raise ValueError("Calculator page names an unknown scenario: " + ", ".join(unknown))
    calc_rows = {key: [] for key in CALC_GROUPS}
    for name, category in scenarios.items():
        if category not in CALC_GROUPS:
            raise ValueError("Unknown calculator category: " + category)
        old = old_calc.get(name)
        label = old[1] if old else (name if "준비서류" in name else name + " 비용 계산")
        target = page_url(landing[name]) if name in landing else ORIGIN + "/tools-calculator#s=" + quote(name, safe="()")
        calc_rows[category].append(make_row(label, target, "", name))
    calc_html = "\n".join(group_html(f"calc-{i}", CALC_GROUPS[k], rs) for i, (k, rs) in enumerate(calc_rows.items(), 1) if rs)
    used_ids = set(old_ids.values())
    next_id = 1
    card_parts = []
    for key, rs in rows.items():
        if not rs:
            continue
        label = groups[key]
        ident = old_ids.get(label)
        if ident is None:
            while f"card-{next_id}" in used_ids:
                next_id += 1
            ident = f"card-{next_id}"
            used_ids.add(ident)
        card_parts.append(group_html(ident, label, rs))
    grids = list(re.finditer(r'<div class="grid">.*?</div>', directory, re.S))
    if len(grids) != 2:
        raise ValueError("Unexpected SEO directory layout")
    new_directory = directory[:grids[0].start()] + '<div class="grid">' + calc_html + '</div>' + directory[grids[0].end():grids[1].start()] + '<div class="grid">' + "\n".join(card_parts) + '</div>' + directory[grids[1].end():]
    new_directory = re.sub(r'(비용계산·등기유형 )\d+개', lambda m: m[1] + str(len(scenarios)) + "개", new_directory)
    new_directory = re.sub(r'(업무카드 )\d+개', lambda m: m[1] + str(len(managed)) + "개", new_directory)
    # All generated URLs are canonical, public homepage cards; include the calculator landing page once.
    dates = {page_url(name): date for name, date in managed.items()}
    dates[ORIGIN + "/tools-calculator"] = lastmod("tools-calculator.html")
    for name in sorted(set(landing.values())):
        dates[page_url(name)] = lastmod(name)
    source_dates = [v for v in dates.values() if v] + [lastmod("index.html")]
    dates[ORIGIN + "/seo-directory"] = max(source_dates, default="")
    sitemap = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    for url, date in sorted(dates.items()):
        stamp = f"<lastmod>{date}</lastmod>" if date else ""
        sitemap += f"  <url><loc>{escape(url)}</loc>{stamp}</url>\n"
    sitemap += "</urlset>\n"
    ET.fromstring(sitemap)
    # Update only matching search entries in the original sitemap; retain unrelated entries verbatim.
    original = read("sitemap.xml")
    ET.fromstring(original)
    def update_original(match):
        item = match.group(0)
        loc = re.search(r"<loc>(.*?)</loc>", item, re.S)
        if not loc:
            return item
        url = html.unescape(loc[1])
        filename = local_filename(url)
        # If an intentionally unpublished/noindex card was previously in the search directory, remove its sitemap entry.
        if filename in old_cards and filename not in managed:
            return ""
        date = dates.get(page_url(filename)) if filename else None
        if date:
            if re.search(r"<lastmod>.*?</lastmod>", item, re.S):
                item = re.sub(r"<lastmod>.*?</lastmod>", f"<lastmod>{date}</lastmod>", item, count=1, flags=re.S)
            else:
                item = item.replace("</loc>", f"</loc><lastmod>{date}</lastmod>", 1)
        return item
    new_original = re.sub(r"<url>.*?</url>", update_original, original, flags=re.S)
    # 계산 항목 안내 페이지가 sitemap.xml에 없으면 끝에 붙인다(기존 줄은 그대로).
    have = {html.unescape(x) for x in re.findall(r"<loc>(.*?)</loc>", new_original, re.S)}
    extra = ""
    for name in sorted(set(landing.values())):
        url = page_url(name)
        if url in have:
            continue
        stamp = f"<lastmod>{dates[url]}</lastmod>" if dates.get(url) else ""
        extra += f"  <url><loc>{escape(url)}</loc>{stamp}<priority>0.8</priority></url>\n"
    if extra:
        new_original = new_original.replace("</urlset>", extra + "</urlset>", 1)
    ET.fromstring(new_original)
    if new_directory.count('data-item data-key=') != len(managed) + len(scenarios):
        raise ValueError("Generated directory count mismatch")
    print(f"Verified {len(managed)} public cards, {len(scenarios)} calculator scenarios; {len(dates)} sitemap URLs")
    return {"seo-directory.html": new_directory, "seo-sitemap.xml": sitemap, "sitemap.xml": new_original}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    outputs = regenerate()  # all validation happens before any write
    changed = [path for path, content in outputs.items() if read(path) != content]
    if args.check:
        if changed:
            raise SystemExit("Out of date: " + ", ".join(changed))
    else:
        for path in changed:
            Path(path).write_text(outputs[path], encoding="utf-8")
    print("Changed: " + (", ".join(changed) or "none"))


if __name__ == "__main__":
    main()
