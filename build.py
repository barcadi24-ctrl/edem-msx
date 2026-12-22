#!/usr/bin/env python3
"""Builds the Edem TV site for Media Station X.

Env:
  EDEM_PLAYLIST_URL  playlist link (GitHub secret)   or  PLAYLIST_FILE  local .m3u
  SITE_HOST          host name of the Worker (GitHub secret)
  EPG_URL            optional, default: url-tvg from the playlist
  EPG_FILE           optional local epg.xml(.gz) instead of downloading

Output: site/  (msx/start.json, msx/app.html, msx/player.html, msx/g*.json,
                msx/channels.json, epg/<id>.json, _headers)
"""
import gzip, io, json, os, re, shutil, sys, time, urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import quote

HOST = re.sub(r"\s+", "", os.environ.get("SITE_HOST", "")) or "example.workers.dev"
BASE = f"https://{HOST}"
APP = f"{BASE}/msx/app.html"
PLAYER = f"{BASE}/msx/player.html"
ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "site")
UA = {"User-Agent": "Mozilla/5.0 (SMART-TV; Tizen) edem-msx"}

GROUPS = {
    "новости": ("article", 1), "кино": ("movie", 2), "спорт": ("sports-soccer", 3),
    "детские": ("child-care", 4), "познавательные": ("school", 5),
    "развлекательные": ("theater-comedy", 6), "музыка": ("music-note", 7),
    "4K": ("4k", 8), "HD": ("hd", 9), "HD Orig": ("high-quality", 10),
    "другие": ("tv", 11), "USA": ("language", 30), "взрослые": ("lock", 99),
}
ATTR = re.compile(r'([\w-]+)="([^"]*)"')


def fetch(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                return r.read()
        except Exception as e:  # noqa
            print(f"fetch failed ({i + 1}/{tries}): {type(e).__name__}", file=sys.stderr)
            time.sleep(5)
    raise SystemExit("could not download " + url.split("?")[0][:40] + "...")


def norm(s):
    s = re.sub(r"\s(?:[A-Z]{2})$", "", s.strip())
    s = s.lower().replace("ё", "е")
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    s = re.sub(r"\b(uhd|fhd|hd|sd|4k|8k|orig|original|hevc|50fps|tv)\b", " ", s)
    s = re.sub(r"(^|\s)[+]\d+\b|\s-\d+\b|\b50\b", " ", s)
    s = re.sub(r"[^\w]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def parse_m3u(text):
    head = text.split("\n", 1)[0]
    epg = dict(ATTR.findall(head)).get("url-tvg", "")
    chans, cur = [], None
    for line in (l.strip() for l in text.splitlines()):
        if line.startswith("#EXTINF"):
            h, _, name = line.partition(",")
            a = dict(ATTR.findall(h))
            cur = {"name": name.strip() or a.get("tvg-name", "Канал"), "logo": a.get("tvg-logo", ""),
                   "group": a.get("group-title", ""), "rec": int(a.get("tvg-rec", "0") or 0),
                   "tvg": a.get("tvg-id", "")}
        elif line.startswith("#EXTGRP:") and cur is not None:
            cur["group"] = line[8:].strip()
        elif line and not line.startswith("#") and cur:
            m = re.search(r"/iptv/[^/]+/([^/]+)/", line)
            cur["id"] = m.group(1) if m else str(len(chans) + 1)
            cur["url"] = line
            cur["group"] = cur["group"] or "Каналы"
            chans.append(cur)
            cur = None
    return chans, epg


def quality(name):
    for t, c in (("UHD", "msx-red"), ("4K", "msx-red"), ("FHD", "msx-blue"), ("HD", "msx-blue")):
        if re.search(rf"\b{t}\b", name):
            return t, c
    return None, None


def clean(name):
    return re.sub(r"\s+\b(UHD|FHD|HD|orig)\b", "", name).strip()


def player_action(url):
    return "video:plugin:" + PLAYER + "?url=" + quote(url, safe="")


def parse_epg(raw, chans, now):
    """Streams the XMLTV file, keeps programmes of matched channels."""
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    by_norm = {}
    for ch in chans:
        by_norm.setdefault(norm(ch["name"]), []).append(ch)
        by_norm.setdefault(norm(re.sub(r"\s[+-]\d+\b.*$", "", ch["name"])), []).append(ch)
    epg_map, icons = {}, {}
    progs = {}
    lo, hi = now - 8 * 86400, now + 36 * 3600

    def ts(v):
        m = re.match(r"(\d{14})\s*([+-]\d{4})?", v or "")
        if not m:
            return 0
        t = time.mktime(time.strptime(m.group(1), "%Y%m%d%H%M%S")) - time.timezone
        if m.group(2):
            off = int(m.group(2))
            t -= (abs(off) // 100 * 3600 + abs(off) % 100 * 60) * (1 if off > 0 else -1)
        return int(t)

    for ev, el in ET.iterparse(io.BytesIO(raw), events=("end",)):
        if el.tag == "channel":
            cid = el.get("id")
            for dn in el.findall("display-name"):
                for ch in by_norm.get(norm(dn.text or ""), []):
                    epg_map.setdefault(ch["id"], cid)
            ic = el.find("icon")
            if ic is not None and ic.get("src"):
                icons[cid] = ic.get("src")
            el.clear()
        elif el.tag == "programme":
            cid = el.get("channel")
            a, b = ts(el.get("start")), ts(el.get("stop"))
            if b > lo and a < hi:
                t = el.findtext("title") or ""
                progs.setdefault(cid, []).append([a, b, t.strip()])
            el.clear()
    return epg_map, icons, progs


def main():
    if os.environ.get("PLAYLIST_FILE"):
        text = open(os.environ["PLAYLIST_FILE"], encoding="utf-8-sig").read()
    else:
        url = os.environ.get("EDEM_PLAYLIST_URL", "").strip()
        if not url:
            raise SystemExit("EDEM_PLAYLIST_URL is not set")
        if not os.environ.get("SITE_HOST", "").strip():
            raise SystemExit("SITE_HOST is not set")
        text = fetch(url).decode("utf-8-sig", "replace")
    chans, epg_url = parse_m3u(text)
    if len(chans) < 10:
        raise SystemExit("playlist looks empty, keeping the old site")
    print(f"channels: {len(chans)}")

    now = int(time.time())
    epg_map, icons, progs = {}, {}, {}
    try:
        if os.environ.get("EPG_FILE"):
            raw = open(os.environ["EPG_FILE"], "rb").read()
        else:
            raw = fetch(os.environ.get("EPG_URL") or epg_url or "http://cdn.epg.one/epg.xml.gz")
        epg_map, icons, progs = parse_epg(raw, chans, now)
        print(f"epg: {len(epg_map)} channels matched")
    except BaseException as e:  # EPG is optional
        print("epg skipped:", e, file=sys.stderr)

    logos = json.load(open(os.path.join(ROOT, "logos.json"), encoding="utf-8"))

    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(os.path.join(OUT, "msx"))
    os.makedirs(os.path.join(OUT, "epg"))
    for f in ("app.html", "player.html"):
        shutil.copy(os.path.join(ROOT, "static", f), os.path.join(OUT, "msx", f))
    with open(os.path.join(OUT, "_headers"), "w") as f:
        f.write("/*\n  Access-Control-Allow-Origin: *\n  Cache-Control: max-age=300\n")

    def dump(rel, data):
        with open(os.path.join(OUT, rel), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))

    groups = {}
    for ch in chans:
        groups.setdefault(ch["group"], []).append(ch)
    order = sorted(groups, key=lambda g: (GROUPS.get(g, ("", 50))[1], list(groups).index(g)))

    n, index, menu = 0, [], []
    for gi, g in enumerate(order, 1):
        label = g.capitalize() if g.islower() else g
        items = []
        for ch in groups[g]:
            n += 1
            cid = ch["id"]
            eid = epg_map.get(cid)
            logo = ch["logo"] or logos.get(ch["name"]) or icons.get(eid, "")
            tag, tag_color = quality(ch["name"])
            has_epg = bool(eid and progs.get(eid))
            if has_epg:
                pl = sorted(progs[eid])
                dump(f"epg/{cid}.json", pl)
            index.append({"i": cid, "n": clean(ch["name"]), "f": ch["name"], "l": logo, "u": ch["url"],
                          "g": label, "a": ch["rec"], "e": int(has_epg), "num": n})
            item = {
                "title": clean(ch["name"]), "titleFooter": str(n),
                "playerLabel": f"{n}  {ch['name']}",
                "action": player_action(ch["url"]),
                "properties": {
                    "button:content:icon": "list",
                    "button:content:action": f"content:request:interaction:ch:{cid}@{APP}",
                    "button:speed:icon": "star",
                    "button:speed:action": f"interaction:commit:message:fav:{cid}",
                },
            }
            if logo:
                item["image"] = logo
            else:
                item["icon"] = "msx-white-soft:live-tv"
            if tag:
                item["tag"], item["tagColor"] = tag, tag_color
            if ch["rec"]:
                item["stamp"] = "{ico:history}"
            items.append(item)
        dump(f"msx/g{gi}.json", {
            "type": "pages", "headline": label, "extension": f"{len(items)} каналов",
            "template": {"type": "separate", "layout": "0,0,2,2", "color": "msx-glass",
                         "imageFiller": "fit"},
            "items": items,
        })
        menu.append({"icon": GROUPS.get(g, ("language", 50))[0], "label": label,
                     "extensionLabel": str(len(items)), "data": f"{BASE}/msx/g{gi}.json"})

    # a full MSX menu: works both as a plain start parameter (menu:.../menu.json)
    # and through the interaction plugin (which adds the live favourites count)
    dump("msx/menu.json", {"headline": "Edem TV", "menu": (
        [{"icon": "star", "label": "Избранное", "data": f"request:interaction:fav@{APP}"},
         # Gets TV app catalogue (its own MSX start page), shown as a section of this menu
         {"icon": "apps", "label": "Gets TV", "data": "https://msx.getstv.com/msx.json"}] + menu +
        [{"icon": "settings", "label": "Настройки", "data": f"request:interaction:settings@{APP}"}])})
    dump("msx/channels.json", index)
    dump("msx/start.json", {"name": "Edem TV", "version": "3.0.0",
                            "parameter": f"menu:request:interaction:init@{APP}"})
    with open(os.path.join(OUT, "msx", "build.txt"), "w") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now)))
    print(f"done: {n} channels, {len(groups)} groups, epg files: {sum(1 for c in index if c['e'])}")


if __name__ == "__main__":
    main()
