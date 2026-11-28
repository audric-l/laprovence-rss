#!/usr/bin/env python3
"""Génère des flux RSS à partir des pages de listing La Provence (JSON-LD + cartes HTML).
Usage: python scrape.py            (télécharge les pages)
       python scrape.py --offline FILE.html --feed france-monde   (test)
"""
import json, re, sys, html, os, urllib.request
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from html.parser import HTMLParser

BASE = "https://www.laprovence.com"
FEEDS = {
    "france-monde": {"url": BASE + "/france-monde", "title": "La Provence – France / Monde"},
    "marseille": {"url": BASE + "/bouches-du-rhone/marseille-13055", "title": "La Provence – Marseille"},
}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MAX_ITEMS = 200
OUT = "docs"
STATE = "state.json"


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def ld_urls(h):
    for m in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', h, re.S):
        try:
            d = json.loads(m)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") == "ItemList":
            it = d["itemListElement"]
            if isinstance(it, str):
                it = json.loads(it)
            return [i["url"] for i in sorted(it, key=lambda x: x.get("position", 0))]
    return []


def first_img(seg):
    for m in re.finditer(r"<img [^>]*>", seg):
        tag = m.group(0)
        a = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        src = a.get("src", "")
        m2 = re.match(r"\s*(\S+)", a.get("srcset", ""))  # les URLs CDN contiennent des virgules
        cand = m2.group(1) if m2 else src
        if "pictures.laprovence.com" in cand or "ultimedia" in cand or "pictures.laprovence.com" in src:
            return html.unescape(cand or src)
    return None


def parse(h):
    urls = ld_urls(h)
    items = []
    for u in urls:
        path = u.replace(BASE, "")
        pos = [m.start() for m in re.finditer(re.escape('href="' + path + '"'), h)]
        title = desc = img = None
        for p in pos:
            a0 = h.rfind("<a ", 0, p)
            a1 = h.find("</a>", p)
            tag = h[a0:a1]
            if not title:
                m = re.search(r'data-xiti-text="([^"]*)"', tag)
                if m:
                    title = html.unescape(m.group(1))
            if not desc:
                m = re.search(r'subtitle[^"]*"[^>]*>(.*?)</p>', tag, re.S)
                if m:
                    desc = html.unescape(re.sub(r"<[^>]+>", "", m.group(1)))
            if not img:
                img = first_img(h[max(0, a0 - 1500):a1 + 200])
        if not title:  # repli: slug
            title = path.rsplit("/", 1)[-1].replace("-", " ").capitalize()
        rub = path.split("/")[2] if path.count("/") > 2 else ""
        items.append({"url": u, "title": title, "desc": desc or "", "img": img, "rubric": rub})
    return items


def rfc(dt):
    return format_datetime(dt)


def build_rss(key, items, seen):
    cfg = FEEDS[key]
    esc = lambda s: html.escape(s, quote=True)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" xmlns:atom="http://www.w3.org/2005/Atom"><channel>',
           f"<title>{esc(cfg['title'])}</title><link>{esc(cfg['url'])}</link>",
           f"<description>Flux généré automatiquement depuis {esc(cfg['url'])}</description><language>fr</language>",
           f"<lastBuildDate>{rfc(datetime.now(timezone.utc))}</lastBuildDate>"]
    for it in items:
        d = datetime.fromisoformat(seen[it["url"]])
        body = (f'<img src="{esc(it["img"])}"/><br/>' if it["img"] else "") + esc(it["desc"])
        out.append("<item>")
        out.append(f"<title>{esc(it['title'])}</title><link>{esc(it['url'])}</link>")
        out.append(f'<guid isPermaLink="true">{esc(it["url"])}</guid>')
        out.append(f"<pubDate>{rfc(d)}</pubDate>")
        if it["rubric"]:
            out.append(f"<category>{esc(it['rubric'])}</category>")
        out.append(f"<description><![CDATA[{body}]]></description>")
        if it["img"]:
            out.append(f'<media:content url="{esc(it["img"])}" medium="image"/>')
        out.append("</item>")
    out.append("</channel></rss>")
    return "\n".join(out)


def run(key, h, state, now):
    items = parse(h)
    s = state.setdefault(key, {})
    # Nouveaux articles : on étale les secondes pour garder l'ordre de la page
    # (premier de la page = le plus récent), sans jamais modifier une date déjà vue.
    new = [it for it in items if it["url"] not in s]
    n = len(new)
    for i, it in enumerate(new):
        s[it["url"]] = (now - timedelta(seconds=i)).isoformat()
    known = state.setdefault(key + "_items", {})
    for it in items:
        known[it["url"]] = it
    # tri : date de 1re vue décroissante
    allit = sorted(known.values(), key=lambda it: s[it["url"]], reverse=True)[:MAX_ITEMS]
    for k in list(known):
        if k not in {i["url"] for i in allit}:
            known.pop(k); s.pop(k, None)
    return allit, n


def main():
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    now = datetime.now(timezone.utc).replace(microsecond=0)
    os.makedirs(OUT, exist_ok=True)
    offline = None
    if "--offline" in sys.argv:
        offline = (sys.argv[sys.argv.index("--offline") + 1], sys.argv[sys.argv.index("--feed") + 1])
    for key, cfg in FEEDS.items():
        if offline and key != offline[1]:
            continue
        h = open(offline[0], encoding="utf-8").read() if offline else fetch(cfg["url"])
        items, n = run(key, h, state, now)
        if not items:
            print(f"{key}: aucun article trouvé (page changée ou bloquée ?)", file=sys.stderr)
            sys.exit(1)
        open(f"{OUT}/{key}.xml", "w", encoding="utf-8").write(build_rss(key, items, state[key]))
        print(f"{key}: {len(items)} articles, {n} nouveaux, {sum(1 for i in items if i['img'])} avec photo")
    json.dump(state, open(STATE, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
