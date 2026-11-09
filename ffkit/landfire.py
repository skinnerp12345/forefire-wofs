"""
Step 01 (optional): download LANDFIRE data for a new area from the LANDFIRE
Product Service (LFPS), https://lfps.usgs.gov.

You only need this to run somewhere OTHER than the bundled example area
(data/example_landfire/). LFPS is free but requires an email address with
every request.

How LFPS works (the same API the official rlandfire R package uses):
  1. GET /api/job/submit?Email=...&Layer_List=a;b;c&Area_of_Interest=W S E N
         &Output_Projection=<EPSG code>  ->  {"jobId": "..."}
  2. GET /api/job/status?JobId=...  every few seconds until "status" contains
         "Succeeded" (or "Failed"); the response then has "outputFile" (a URL)
  3. download that .zip; it contains one multi-band GeoTIFF

The layer list below reproduces the bundled example exactly (2020 topography,
2024 fuels). Band order in the output GeoTIFF follows the layer order:
    1 Elev  2 SlpD  3 Asp  4 FBFM40  5 CC  6 CH  7 CBH  8 CBD
case_builder.py relies on band 1 = elevation and band 4 = FBFM40.
"""
import time
import warnings
import zipfile
from pathlib import Path

import pyproj
import requests

from . import ROOT

API = "https://lfps.usgs.gov/api/job"
TOPO_VERSION = "LF2020"
FUEL_VERSION = "LF2024"


def layer_list(fuel_version=FUEL_VERSION, topo_version=TOPO_VERSION):
    topo = [f"{topo_version}_{x}" for x in ("Elev", "SlpD", "Asp")]
    fuel = [f"{fuel_version}_{x}" for x in ("FBFM40", "CC", "CH", "CBH", "CBD")]
    return ";".join(topo + fuel)


def utm_epsg(lon, lat):
    """EPSG code of the WGS84 UTM zone containing (lon, lat)."""
    zone = int((lon + 180) // 6) + 1
    return (32600 if lat >= 0 else 32700) + zone


# Largest side accepted. Areas above BIG_KM work but are slow to build, run
# and plot (a 150 x 70 km area is ~11.7 million 30 m cells).
MAX_KM = 300.0
BIG_KM = 100.0


def check_size(width_km, height_km):
    """Raise for impossible sizes; warn for very large ones."""
    for name, v in (("width", width_km), ("height", height_km)):
        if not 0 < v <= MAX_KM:
            raise ValueError(f"area {name} must be between 0 and {MAX_KM:g} km, got {v:g}")
    if max(width_km, height_km) > BIG_KM:
        cells = width_km * height_km * 1e6 / 900
        warnings.warn(f"large area ({width_km:g} x {height_km:g} km, ~{cells / 1e6:.1f} million "
                      "30 m cells): building, running and plotting will be slow; raise "
                      "run.timeout_s (docs/08_extending.md)")


def aoi_bounds(lat, lon, width_km, height_km=None):
    """Box `width_km` (east-west) x `height_km` (north-south; default = width,
    i.e. a square) centred on (lat, lon), returned as (W, S, E, N) in degrees.
    The box is built in UTM so its sides are those lengths in meters, then
    its corners are converted to lon/lat (taking the outer envelope so the
    whole box is covered)."""
    height_km = width_km if height_km is None else height_km
    epsg = utm_epsg(lon, lat)
    to_utm = pyproj.Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    to_ll = pyproj.Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    cx, cy = to_utm.transform(lon, lat)
    hx, hy = width_km * 500.0, height_km * 500.0
    corners = [to_ll.transform(cx + sx * hx, cy + sy * hy) for sx in (-1, 1) for sy in (-1, 1)]
    lons, lats = zip(*corners)
    return min(lons), min(lats), max(lons), max(lats)


def fetch(lat, lon, width_km, email, tag, fuel_version=FUEL_VERSION,
          poll_s=10, max_wait_s=1800, height_km=None):
    """Submit, wait for, download and unzip one LFPS job for a width_km x
    height_km box (height defaults to width: a square).
    Returns the path to data/landfire_<tag>/landfire_aoi.tif."""
    height_km = width_km if height_km is None else height_km
    check_size(width_km, height_km)
    out_dir = ROOT / "data" / f"landfire_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    W, S, E, N = aoi_bounds(lat, lon, width_km, height_km)
    params = {
        "Email": email,
        "Layer_List": layer_list(fuel_version),
        "Area_of_Interest": f"{W} {S} {E} {N}",
        "Output_Projection": str(utm_epsg(lon, lat)),
    }
    print(f"submitting LFPS job: {width_km:g} x {height_km:g} km box at {lat:.4f}N {lon:.4f}E, "
          f"EPSG:{params['Output_Projection']}")
    r = requests.get(f"{API}/submit", params=params, timeout=60)
    body = r.json()
    if r.status_code != 200 or "jobId" not in body:
        raise RuntimeError(f"LFPS submit failed ({r.status_code}): {body}")
    job_id = body["jobId"]
    print(f"  job id {job_id}")

    t0 = time.time()
    while True:
        s = requests.get(f"{API}/status", params={"JobId": job_id}, timeout=60).json()
        status = str(s.get("status", ""))
        print(f"  [{time.time() - t0:5.0f} s] {status}")
        if "Succeeded" in status:
            url = s["outputFile"]
            break
        if "Failed" in status:
            raise RuntimeError(f"LFPS job failed: {s.get('messages')}")
        if time.time() - t0 > max_wait_s:
            raise TimeoutError(f"LFPS job {job_id} not done after {max_wait_s} s; "
                               f"check https://lfps.usgs.gov/api/job/status?JobId={job_id}")
        time.sleep(poll_s)

    zip_path = out_dir / "landfire_aoi.zip"
    with requests.get(url, stream=True, timeout=300) as dl:
        dl.raise_for_status()
        with open(zip_path, "wb") as f:
            for chunk in dl.iter_content(1 << 20):
                f.write(chunk)
    with zipfile.ZipFile(zip_path) as z:
        tifs = [n for n in z.namelist() if n.lower().endswith(".tif")]
        if len(tifs) != 1:
            raise RuntimeError(f"expected one .tif in {zip_path}, found {tifs}")
        target = out_dir / "landfire_aoi.tif"
        target.write_bytes(z.read(tifs[0]))
    print(f"wrote {target}")
    return target


def synthetic(lat, lon, width_km, tag, fuel_code=102, elevation_m=0.0, res_m=30.0, height_km=None):
    """Write a SYNTHETIC LANDFIRE-style GeoTIFF: flat terrain and one fuel
    model everywhere, on a UTM grid centred on (lat, lon). No download and no
    email needed. Useful for testing the wind input on its own (no terrain
    or fuel effects), or when LFPS is unavailable.

    Same 8-band layout as a real LFPS file (case_builder.py reads band 1 =
    elevation and band 4 = FBFM40); the canopy bands are zero.
    Returns the path to data/landfire_<tag>/landfire_aoi.tif."""
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    height_km = width_km if height_km is None else height_km
    check_size(width_km, height_km)
    epsg = utm_epsg(lon, lat)
    to_utm = pyproj.Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    cx, cy = to_utm.transform(lon, lat)
    nx = int(round(width_km * 1000 / res_m))
    ny = int(round(height_km * 1000 / res_m))
    left = round((cx - nx * res_m / 2) / res_m) * res_m
    top = round((cy + ny * res_m / 2) / res_m) * res_m
    bands = np.zeros((8, ny, nx), dtype="int16")
    bands[0] = int(round(elevation_m))
    bands[3] = fuel_code
    names = [f"{TOPO_VERSION}_{x}" for x in ("Elev", "SlpD", "Asp")] + \
            [f"SYNTHETIC_{x}" for x in ("FBFM40", "CC", "CH", "CBH", "CBD")]
    out_dir = ROOT / "data" / f"landfire_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "landfire_aoi.tif"
    with rasterio.open(target, "w", driver="GTiff", width=nx, height=ny, count=8, dtype="int16",
                       crs=f"EPSG:{epsg}", transform=from_origin(left, top, res_m, res_m),
                       nodata=-9999, compress="deflate") as dst:
        dst.write(bands)
        for i, name in enumerate(names, start=1):
            dst.set_band_description(i, name)
    print(f"wrote SYNTHETIC {width_km:g} x {height_km:g} km area (FBFM40 {fuel_code} everywhere, flat "
          f"{elevation_m:g} m) at {lat:.4f}N {lon:.4f}E, EPSG:{epsg}: {target}")
    return target
