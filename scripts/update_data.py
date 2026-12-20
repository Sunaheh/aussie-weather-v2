#!/usr/bin/env python3
"""Aussie Weather measured-data relay.

Fetches free, sanctioned measured/official data that a browser cannot fetch
directly (no CORS / FTP), and writes data/relay.json next to the app:

  - BOM station observations  : anonymous FTP, state summary XML
                                ftp.bom.gov.au/anon/gen/fwo/ID?60920.xml
  - BOM warnings              : official RSS feeds per state (reg.bom.gov.au)
  - ARPANSA measured UV       : uvdata.arpansa.gov.au/xml/uvvalues.xml
  - BOM precis town forecast  : anonymous FTP ID? precis XML packages,
                                with town coordinates from IDM00013.dbf

Design rules:
  - Each source is independent. On failure the previous payload for that
    source is kept and its status records the error; the client
    staleness-checks everything, so old data is never shown as fresh.
  - No API keys. Honest User-Agent. Polite polling (workflow runs ~10 min).
  - Standard library only, so GitHub Actions needs no pip installs.
"""
import json
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from ftplib import FTP
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "relay.json"
UA = "AussieWeather/2.0 (personal weather app; +https://github.com/Sunaheh/aussie-weather-v2)"

OBS_PRODUCTS = {  # state -> BOM anonymous-FTP observation summary product
    "VIC": "IDV60920", "NSW": "IDN60920", "QLD": "IDQ60920", "SA": "IDS60920",
    "WA": "IDW60920", "TAS": "IDT60920", "NT": "IDD60920",
}
WARNING_FEEDS = {  # state -> BOM warnings RSS (official feeds)
    "NSW": "IDZ00054.warnings_nsw", "VIC": "IDZ00059.warnings_vic",
    "QLD": "IDZ00056.warnings_qld", "WA": "IDZ00060.warnings_wa",
    "SA": "IDZ00057.warnings_sa", "TAS": "IDZ00058.warnings_tas",
    "NT": "IDZ00055.warnings_nt", "ACT": "IDZ00085.warnings_act",
}
PRECIS_PRODUCTS = {  # state -> BOM precis forecast XML package
    "VIC": "IDV10753", "NSW": "IDN11060", "QLD": "IDQ11295", "SA": "IDS10044",
    "WA": "IDW14199", "TAS": "IDT16710", "NT": "IDD10207",
}
# ARPANSA detector locations (approx. city coordinates; feed has no coords)
UV_SITES = {
    "Adelaide": (-34.93, 138.60), "Alice Springs": (-23.80, 133.89),
    "Brisbane": (-27.47, 153.03), "Canberra": (-35.28, 149.13),
    "Darwin": (-12.46, 130.84), "Emerald": (-23.53, 148.16),
    "Gold Coast": (-28.02, 153.40), "Melbourne": (-37.81, 144.96),
    "Newcastle": (-32.93, 151.78), "Perth": (-31.95, 115.86),
    "Sydney": (-33.87, 151.21), "Townsville": (-19.26, 146.77),
}


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/xml,text/xml,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- BOM obs
def parse_obs_xml(data, state):
    """Parse a BOM ID?60920 state observation summary. Defensive about
    attribute/element naming variants across products."""
    root = ET.fromstring(data)
    stations = []
    for st in root.iter("station"):
        name = (st.get("stn-name") or st.get("description") or st.get("name") or "").strip()
        lat = fnum(st.get("lat") or st.get("latitude"))
        lon = fnum(st.get("lon") or st.get("longitude"))
        if not name or lat is None or lon is None:
            continue
        # latest period only
        periods = st.findall("period")
        if not periods:
            continue
        period = periods[0]
        observed = period.get("time-utc") or period.get("time_utc") or ""
        # BOM time-utc looks like 2026-12-18T18:30:00Z or 20261218183000
        if observed and "T" not in observed and len(observed) == 14 and observed.isdigit():
            observed = (f"{observed[0:4]}-{observed[4:6]}-{observed[6:8]}"
                        f"T{observed[8:10]}:{observed[10:12]}:{observed[12:14]}Z")
        vals = {}
        for el in period.iter("element"):
            t = el.get("type")
            if t and el.text and el.text.strip() not in ("", "-"):
                vals[t] = el.text.strip()
        def pick(*keys):
            for k in keys:
                if k in vals:
                    return vals[k]
            return None
        temp = fnum(pick("air_temperature"))
        if temp is None:
            continue
        pretty = name.title() if name.isupper() else name
        for abbr in ("Raaf", "Aws", "Nsw", "Qld", "Vic", "Tas", "Act"):
            pretty = pretty.replace(abbr, abbr.upper() if abbr != "Vic" else "VIC")
        stations.append({
            "name": pretty,
            "state": state, "lat": lat, "lon": lon,
            "observed_at": observed or None,
            "temp": temp,
            "apparent": fnum(pick("apparent_temp")),
            "dew": fnum(pick("dew_point")),
            "humidity": fnum(pick("rel-humidity", "relative_humidity")),
            "wind_dir": pick("wind_dir"),
            "wind_kmh": fnum(pick("wind_spd_kmh")),
            "gust_kmh": fnum(pick("gust_kmh", "wind_gust_kmh")),
            "rain_since_9am": fnum(pick("rainfall", "rain_trace")),
            "pressure": fnum(pick("msl_pressure", "press_msl", "pressure")),
        })
    return stations


def fetch_observations():
    all_stations, errors = [], []
    ftp = FTP("ftp.bom.gov.au", timeout=30)
    try:
        ftp.login()  # anonymous
        ftp.cwd("/anon/gen/fwo")
        for state, product in OBS_PRODUCTS.items():
            try:
                buf = BytesIO()
                ftp.retrbinary(f"RETR {product}.xml", buf.write)
                got = parse_obs_xml(buf.getvalue(), state)
                if got:
                    all_stations.extend(got)
                else:
                    errors.append(f"{product}: parsed 0 stations")
            except Exception as e:  # keep going state by state
                errors.append(f"{product}: {e}")
    finally:
        try:
            ftp.quit()
        except Exception:
            pass
    if not all_stations:
        raise RuntimeError("; ".join(errors) or "no stations parsed")
    return all_stations, errors


# ---------------------------------------------------------------- warnings
def fetch_warnings():
    out, errors = {}, []
    for state, feed in WARNING_FEEDS.items():
        items = None
        for host in ("reg.bom.gov.au", "www.bom.gov.au"):
            try:
                root = ET.fromstring(http_get(f"https://{host}/fwo/{feed}.xml"))
                items = []
                for item in root.iter("item"):
                    title = (item.findtext("title") or "").strip()
                    link = (item.findtext("link") or "").strip()
                    pub = (item.findtext("pubDate") or "").strip()
                    if title:
                        items.append({"title": title, "link": link, "published": pub})
                break
            except Exception as e:
                errors.append(f"{state}@{host}: {e}")
        if items is not None:
            out[state] = {"items": items}
    if not out:
        raise RuntimeError("; ".join(errors) or "no warning feeds fetched")
    return out, errors


# ---------------------------------------------------------------- ARPANSA UV
def fetch_uv():
    # ARPANSA's server can be slow to answer from GitHub runners; retry
    # with a longer timeout before giving up for this cycle.
    last_err = None
    raw = None
    for attempt in range(3):
        try:
            raw = http_get("https://uvdata.arpansa.gov.au/xml/uvvalues.xml", timeout=45)
            break
        except Exception as e:
            last_err = e
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
    if raw is None:
        raise RuntimeError(f"ARPANSA fetch failed after 3 attempts: {last_err}")
    root = ET.fromstring(raw)
    sites = []
    for loc in root.iter("location"):
        name = (loc.get("id") or "").strip()
        if name not in UV_SITES:
            continue  # skip Antarctic stations etc.
        idx = fnum((loc.findtext("index") or "").strip())
        status = (loc.findtext("status") or "").strip().lower()
        utc = (loc.findtext("utcdatetime") or "").strip()  # "2026/12/18 18:56"
        observed = None
        try:
            observed = datetime.strptime(utc, "%Y/%m/%d %H:%M").replace(
                tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass
        lat, lon = UV_SITES[name]
        sites.append({"name": name, "lat": lat, "lon": lon, "index": idx,
                      "status": status or "unknown", "observed_at": observed})
    if not sites:
        raise RuntimeError("no ARPANSA sites parsed")
    return sites


# ---------------------------------------------------------------- BOM precis
def parse_dbf_coords(data):
    """Minimal dBase III reader: AAC -> (lat, lon) from IDM00013.dbf.
    Field names vary between releases, so detect them."""
    import struct
    if len(data) < 32:
        return {}
    nrec = struct.unpack_from("<I", data, 4)[0]
    hlen = struct.unpack_from("<H", data, 8)[0]
    rlen = struct.unpack_from("<H", data, 10)[0]
    fields = []
    off = 32
    while off + 32 <= len(data) and data[off] != 0x0D:
        name = data[off:off+11].split(b"\x00")[0].decode("ascii", "ignore").strip().upper()
        flen = data[off+16]
        fields.append((name, flen))
        off += 32
    def find(*names):
        for i, (n, _) in enumerate(fields):
            if n in names:
                return i
        return None
    ia = find("AAC", "AAC_CODE", "CODE")
    ilat = find("LAT", "LATITUDE")
    ilon = find("LON", "LONG", "LONGITUDE")
    if ia is None or ilat is None or ilon is None:
        return {}
    starts, pos = [], 1
    for _, flen in fields:
        starts.append(pos); pos += flen
    out = {}
    for r in range(nrec):
        rec = data[hlen + r*rlen: hlen + (r+1)*rlen]
        if len(rec) < rlen or rec[0:1] == b"*":
            continue
        def val(i):
            return rec[starts[i]:starts[i]+fields[i][1]].decode("ascii", "ignore").strip()
        aac, lat, lon = val(ia), fnum(val(ilat)), fnum(val(ilon))
        if aac and lat is not None and lon is not None:
            out[aac] = (lat, lon)
    return out


def parse_precis_xml(data, state, coords):
    root = ET.fromstring(data)
    towns = []
    for area in root.iter("area"):
        if area.get("type") not in (None, "location"):
            continue
        name = (area.get("description") or "").strip()
        aac = (area.get("aac") or "").strip()
        periods = area.findall("forecast-period")
        if not name or not periods:
            continue
        days = []
        for per in periods:
            start = per.get("start-time-local") or ""
            vals = {}
            for el in list(per):
                t = el.get("type")
                if t and el.text and el.text.strip():
                    vals[t] = el.text.strip()
            if not vals:
                continue
            pop = vals.get("probability_of_precipitation", "").rstrip("%")
            days.append({
                "date": start[:10],
                "min": fnum(vals.get("air_temperature_minimum")),
                "max": fnum(vals.get("air_temperature_maximum")),
                "precis": vals.get("precis"),
                "rain_chance": fnum(pop),
                "rain_range": vals.get("precipitation_range"),
                "icon": vals.get("forecast_icon_code"),
            })
        if not days:
            continue
        lat, lon = coords.get(aac, (None, None))
        towns.append({"name": name, "state": state, "aac": aac,
                      "lat": lat, "lon": lon, "days": days})
    return towns


def fetch_precis():
    towns, errors = [], []
    ftp = FTP("ftp.bom.gov.au", timeout=30)
    try:
        ftp.login()
        coords = {}
        try:
            buf = BytesIO()
            ftp.retrbinary("RETR /anon/home/adfd/spatial/IDM00013.dbf", buf.write)
            coords = parse_dbf_coords(buf.getvalue())
            if not coords:
                errors.append("IDM00013.dbf: no coordinates parsed")
        except Exception as e:
            errors.append(f"IDM00013.dbf: {e}")
        ftp.cwd("/anon/gen/fwo")
        for state, product in PRECIS_PRODUCTS.items():
            try:
                buf = BytesIO()
                ftp.retrbinary(f"RETR {product}.xml", buf.write)
                got = parse_precis_xml(buf.getvalue(), state, coords)
                if got:
                    towns.extend(got)
                else:
                    errors.append(f"{product}: parsed 0 towns")
            except Exception as e:
                errors.append(f"{product}: {e}")
    finally:
        try:
            ftp.quit()
        except Exception:
            pass
    if not towns:
        raise RuntimeError("; ".join(errors) or "no precis towns parsed")
    return towns, errors


# ---------------------------------------------------------------- main
def main():
    previous = {}
    if OUT.exists():
        try:
            previous = json.loads(OUT.read_text())
        except Exception:
            previous = {}
    payload = {"generated_at": now_iso(), "sources": {},
               "observations": previous.get("observations", []),
               "warnings": previous.get("warnings", {}),
               "uv": previous.get("uv", []),
               "precis": previous.get("precis", [])}

    jobs = [
        ("bom_observations", fetch_observations, "observations"),
        ("bom_warnings", fetch_warnings, "warnings"),
        ("arpansa_uv", lambda: (fetch_uv(), []), "uv"),
        ("bom_precis", fetch_precis, "precis"),
    ]
    failures = 0
    for key, fn, field in jobs:
        try:
            data, errors = fn()
            payload[field] = data
            count = len(data) if hasattr(data, "__len__") else 0
            payload["sources"][key] = {"ok": True, "count": count,
                                       "fetched_at": now_iso(), "errors": errors}
            print(f"{key}: ok ({count})" + (f" partial errors: {errors}" if errors else ""))
        except Exception as e:
            failures += 1
            payload["sources"][key] = {"ok": False, "error": str(e),
                                       "fetched_at": now_iso(),
                                       "kept_previous": bool(previous.get(field))}
            print(f"{key}: FAILED ({e}); kept previous payload", file=sys.stderr)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, separators=(",", ":")) + "\n")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    # Succeed if at least one source worked; the client handles the rest.
    return 0 if failures < len(jobs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
