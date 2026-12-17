"""Vendor the map geometry: world countries and US states.

Same posture as the Perspective assets - **an instrument that needs a CDN to
draw is not one to rely on**. Natural Earth is public domain, so there is no
licence question, and the files are simplified here rather than at render time
so the browser does no work it does not have to.

Simplification is deliberate and lossy: coordinates are rounded to two decimal
places (about a kilometre) and rings with fewer than four points are dropped.
At the size Kaiju draws a world map, that is invisible, and it takes the
payload from megabytes to a few hundred kilobytes.

Only two properties are kept - an ISO code and a name. A choropleth needs a key
and a label; everything else Natural Earth ships is weight.

Usage:  python tools/vendor_geo.py [--force]
"""

import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEST = os.path.join(os.path.dirname(HERE), "static", "vendor", "geo")

BASE = ("https://raw.githubusercontent.com/nvkelso/natural-earth-vector/"
        "master/geojson/")
# 50m rather than 110m: at 110m a country is a handful of vertices, which
# reads as a low-poly model once the map is drawn 400px tall. 50m costs about
# four times the bytes and is the difference between coastlines and blobs.
SOURCES = {
    "world-50m.json": "ne_50m_admin_0_countries.geojson",
    "us-states-50m.json": "ne_50m_admin_1_states_provinces.geojson",
}
PRECISION = 2


def fetch(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": "kaiju/1.0 (private research)"})
    with urllib.request.urlopen(req, timeout=180) as r:
        if r.status != 200:
            raise RuntimeError("%s -> HTTP %s" % (url, r.status))
        return json.loads(r.read().decode("utf-8"))


def _round_ring(ring):
    out, last = [], None
    for pt in ring:
        p = [round(float(pt[0]), PRECISION), round(float(pt[1]), PRECISION)]
        if p != last:          # drop points the rounding collapsed together
            out.append(p)
            last = p
    return out if len(out) >= 4 else None


def _simplify_geometry(geom):
    if not geom:
        return None
    t = geom.get("type")
    if t == "Polygon":
        rings = [r for r in (_round_ring(x) for x in geom["coordinates"]) if r]
        return {"type": "Polygon", "coordinates": rings} if rings else None
    if t == "MultiPolygon":
        polys = []
        for poly in geom["coordinates"]:
            rings = [r for r in (_round_ring(x) for x in poly) if r]
            if rings:
                polys.append(rings)
        return {"type": "MultiPolygon", "coordinates": polys} if polys else None
    return None


def _prop(props, *names):
    for n in names:
        v = props.get(n)
        if v and v not in ("-99", -99):
            return v
    return None


def build(name, source, force=False):
    path = os.path.join(DEST, name)
    if os.path.isfile(path) and os.path.getsize(path) > 0 and not force:
        print("  have %-22s %8d bytes" % (name, os.path.getsize(path)))
        return
    doc = fetch(BASE + source)
    feats = []
    for f in doc.get("features", []):
        props = f.get("properties") or {}
        geom = _simplify_geometry(f.get("geometry"))
        if not geom:
            continue
        if "admin_1" in source:
            # US states only. The Natural Earth admin-1 file covers the whole
            # world, and Kaiju has state-level data for exactly one country.
            if _prop(props, "iso_a2", "adm0_a3") not in ("US", "USA"):
                continue
            code = (_prop(props, "postal", "iso_3166_2") or "")[-2:]
            label = _prop(props, "name", "gn_name")
        else:
            code = _prop(props, "ISO_A3", "ADM0_A3", "iso_a3", "adm0_a3")
            label = _prop(props, "NAME", "ADMIN", "name", "admin")
            # Antarctica is dropped. Kaiju holds no data for it, and on a
            # Robinson projection it spans the entire bottom of the frame -
            # about a fifth of the drawing area given to a continent that can
            # never light up. Dropping it lets the rest of the map be larger.
            if code == "ATA":
                continue
        if not code:
            continue
        feats.append({"type": "Feature",
                      "properties": {"code": code, "name": label},
                      "geometry": geom})
    os.makedirs(DEST, exist_ok=True)
    body = json.dumps({"type": "FeatureCollection", "features": feats},
                      separators=(",", ":"))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)
    print("  GET  %-22s %8d bytes, %d features"
          % (name, len(body), len(feats)))


def main(force=False):
    for name, source in SOURCES.items():
        build(name, source, force)
    print("map geometry vendored into %s" % DEST)
    return 0


if __name__ == "__main__":
    sys.exit(main("--force" in sys.argv))
