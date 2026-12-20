import argparse
import heapq
import math
import os
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import xml.etree.ElementTree as ET
import numpy as np
import osmium
import gpxpy
import gpxpy.gpx
from scipy.spatial import cKDTree
import matplotlib
try:
    matplotlib.use("TkAgg")
except Exception:
    pass
import matplotlib.pyplot as plt
from matplotlib.widgets import Button
from matplotlib.collections import LineCollection, PolyCollection
from shapely.geometry import LineString, Polygon, box

if sys.platform.startswith("win"):
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

APP_NAME = "OSM GPX Router"
APP_VERSION = "v0.4-beta"
PRESERVE_GPX_UNKNOWN_SEGMENTS = True
MAX_DEVIATION_WITH_RETURN = 35.0  # Lunghezza minima (in metri, andata+ritorno) per conservare una deviazione cieca
GPX_SAMPLE_STEP_M = 15.0  # Passo minimo (in metri) tra punti campionati dal GPX originale
SNAP_MAX_DIST_M = 55.0    # Raggio massimo (in metri) per agganciare un punto GPX alla rete OSM
SNAP_CANDIDATES_K = 12    # Numero massimo di nodi OSM candidati valutati per ogni punto GPX
ALPHA_ROUTE = 0.42            # Routing track transparency (0.0 transparent .. 1.0 opaque)
ROUTE_LINEWIDTH = 5.5         # Routing track width (highlighter effect over trails)
BASE_UI_SCALE = 1.0           # Global UI, line & font scale multiplier for all displays (1.0 = default)
HIDPI_WIDTH_THRESHOLD = 2560  # Window width threshold (px) above which extra 4K/HiDPI scaling applies (> 2K)
HIDPI_SCALE_FACTOR = 2.0      # Additional multiplier applied when window width > HIDPI_WIDTH_THRESHOLD
_S = chr(47)
_D = chr(46)
GPXED_NS = f"https:{_S}{_S}osm2topopdf{_D}local{_S}xmlschemas{_S}GpxEditor{_S}v1"
GPXX_NS = f"http:{_S}{_S}www{_D}garmin{_D}com{_S}xmlschemas{_S}GpxExtensions{_S}v3"


GARMIN_COLORS = [
    "",
    "Black",
    "DarkRed",
    "DarkGreen",
    "DarkYellow",
    "DarkBlue",
    "DarkMagenta",
    "DarkCyan",
    "LightGray",
    "DarkGray",
    "Red",
    "Green",
    "Yellow",
    "Blue",
    "Magenta",
    "Cyan",
    "White",
]

plt.rcParams['path.simplify'] = True
plt.rcParams['path.simplify_threshold'] = 1.0
plt.rcParams['agg.path.chunksize'] = 10000


def haversine(lat1, lon1, lat2, lon2):
    R = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (math.sin(dphi / 2.0) ** 2 +
         math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2)
    return 2.0 * R * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


class OSMHandler(osmium.SimpleHandler):
    """Estrae rete stradale/sentieristica, aree naturali e nomi dei luoghi dal file .osm/.osm.pbf."""
    def __init__(self, bbox):
        super().__init__()
        self.min_lat, self.min_lon, self.max_lat, self.max_lon = bbox
        self.has_explicit_bbox = (bbox != (-90.0, -180.0, 90.0, 180.0))
        self.file_bounds = None
        self.nodes = {}          # node_id -> (lat, lon)
        self.ways = []           # lista di dict: {nodes, highway, name}
        self.places = []         # lista di dict: {lat, lon, name, type}
        self.polygons = []       # lista di dict: {coords, kind}
        self.used_node_ids = set()

    def bounds(self, b):
        if b.valid():
            self.file_bounds = (
                b.bottom_left.lat,
                b.bottom_left.lon,
                b.top_right.lat,
                b.top_right.lon
            )
            self.min_lat = max(self.min_lat, self.file_bounds[0])
            self.min_lon = max(self.min_lon, self.file_bounds[1])
            self.max_lat = min(self.max_lat, self.file_bounds[2])
            self.max_lon = min(self.max_lon, self.file_bounds[3])

    def _in_bbox(self, lat, lon):
        return (self.min_lat <= lat <= self.max_lat and
                self.min_lon <= lon <= self.max_lon)

    def node(self, n):
        if n.location.valid():
            lat, lon = n.location.lat, n.location.lon
            if self._in_bbox(lat, lon):
                place = n.tags.get('place')
                name = n.tags.get('name')
                if place in ('city', 'town', 'village', 'hamlet', 'locality', 'isolated_dwelling') and name:
                    self.places.append({'lat': lat, 'lon': lon, 'name': name, 'type': place})
                elif n.tags.get('natural') == 'peak' and name:
                    ele = n.tags.get('ele', '')
                    label = f"{name} ({ele}m)" if ele else name
                    self.places.append({'lat': lat, 'lon': lon, 'name': label, 'type': 'peak'})

    def way(self, w):
      hw = w.tags.get('highway')
      am = w.tags.get('amenity')
      nat = w.tags.get('natural')
      lu = w.tags.get('landuse')
      ww = w.tags.get('waterway')
      lei = w.tags.get('leisure')
      area_tag = w.tags.get('area')

      # Consider parking areas as navigable ways too
      is_parking = am == 'parking'
      if not hw and is_parking:
        hw = 'parking'

      poly_kind = None
      if not hw:
        if nat in ('wood', 'scrub') or lu in ('forest', 'orchard', 'vineyard'):
          poly_kind = 'forest'
        elif lu in ('meadow', 'grass', 'village_green') or lei in (
            'park',
            'nature_reserve',
        ):
          poly_kind = 'meadow'
        elif nat == 'water' or ww == 'riverbank' or lu in ('reservoir', 'basin'):
          poly_kind = 'water'
        else:
          return
      elif hw in ('motorway', 'motorway_link', 'proposed', 'construction'):
        return

      node_ids = []
      any_inside = False
      for nd in w.nodes:
        if nd.location.valid():
          lat, lon = nd.location.lat, nd.location.lon
          self.nodes[nd.ref] = (lat, lon)
          node_ids.append(nd.ref)
          if self._in_bbox(lat, lon):
            any_inside = True
        elif nd.ref in self.nodes:
          lat, lon = self.nodes[nd.ref]
          node_ids.append(nd.ref)
          if self._in_bbox(lat, lon):
            any_inside = True

      if not any_inside:
        return

      if hw and len(node_ids) >= 2:
        is_closed = len(node_ids) >= 4 and node_ids[0] == node_ids[-1]
        is_area = is_closed and (is_parking or area_tag == 'yes')
        self.ways.append({
            'nodes': node_ids,
            'highway': hw,
            'name': w.tags.get('name', ''),
            'is_area': is_area,
        })
        self.used_node_ids.update(node_ids)
      elif poly_kind and len(node_ids) >= 3:
        coords = [(self.nodes[nid][1], self.nodes[nid][0]) for nid in node_ids]
        self.polygons.append({'coords': coords, 'kind': poly_kind})


class MapGraph:
    """Grafo topologico per snap automatico e calcolo percorsi/deviazioni."""
    def __init__(self, osm_file=None, bbox=(-90.0, -180.0, 90.0, 180.0)):
        self.osm_file = osm_file
        self.loaded_bbox = bbox
        self.nodes = {}
        self.ways = list()
        self.places = list()
        self.polygons = list()
        self.bounds = (-90.0, -180.0, 90.0, 180.0)
        self.adj = {}
        self.node_ids = list()
        self.kdtree = None

        if not osm_file:
            return

        print(f"Caricamento mappa OSM da {osm_file}...")

        handler = OSMHandler(bbox)
        handler.apply_file(osm_file, locations=True)

        self.nodes = {nid: handler.nodes[nid] for nid in handler.used_node_ids}
        self.ways = handler.ways
        self.places = handler.places
        self.polygons = handler.polygons

        if handler.file_bounds is not None:
            self.bounds = handler.file_bounds
        elif handler.has_explicit_bbox and self.nodes:
            self.bounds = bbox
        elif self.nodes:
            lats = np.array([c[0] for c in self.nodes.values()])
            lons = np.array([c[1] for c in self.nodes.values()])
            self.bounds = (
                float(np.percentile(lats, 1.0)),
                float(np.percentile(lons, 1.0)),
                float(np.percentile(lats, 99.0)),
                float(np.percentile(lons, 99.0)),
            )
        else:
            self.bounds = (-90.0, -180.0, 90.0, 180.0)

        b_min_lat, b_min_lon, b_max_lat, b_max_lon = self.bounds
        self.places = [
            p for p in self.places
            if b_min_lat <= p['lat'] <= b_max_lat and b_min_lon <= p['lon'] <= b_max_lon
        ]
        self.adj = {nid: [] for nid in self.nodes}
        neighbor_sets = {nid: set() for nid in self.nodes}

        for w in self.ways:
          nlist = w['nodes']
          for i in range(len(nlist) - 1):
            u, v = nlist[i], nlist[i + 1]
            if v in neighbor_sets[u]:
              continue
            lat1, lon1 = self.nodes[u]
            lat2, lon2 = self.nodes[v]
            dist = haversine(lat1, lon1, lat2, lon2)
            self.adj[u].append((v, dist))
            self.adj[v].append((u, dist))
            neighbor_sets[u].add(v)
            neighbor_sets[v].add(u)

          # For navigable areas (parking, pedestrian squares, area=yes), add direct straight
          # chords between perimeter nodes so routing cuts straight across from entry to exit
          if w.get('is_area') and len(nlist) >= 4:
            ring_nids = list(dict.fromkeys(nlist[:-1]))
            if 3 <= len(ring_nids) <= 80:
              poly = Polygon(
                  [(self.nodes[nid][1], self.nodes[nid][0]) for nid in nlist]
              )
              if not poly.is_valid:
                poly = poly.buffer(0)
              poly_buffered = poly.buffer(1e-7) if not poly.is_empty else None
              for idx_a in range(len(ring_nids)):
                u = ring_nids[idx_a]
                lat1, lon1 = self.nodes[u]
                for idx_b in range(idx_a + 1, len(ring_nids)):
                  v = ring_nids[idx_b]
                  if v in neighbor_sets[u]:
                    continue
                  lat2, lon2 = self.nodes[v]
                  if poly_buffered is not None:
                    chord = LineString([(lon1, lat1), (lon2, lat2)])
                    if not poly_buffered.contains(chord):
                      continue
                  dist = haversine(lat1, lon1, lat2, lon2)
                  self.adj[u].append((v, dist))
                  self.adj[v].append((u, dist))
                  neighbor_sets[u].add(v)
                  neighbor_sets[v].add(u)

        self.node_ids = list(self.nodes.keys())
        if self.node_ids:
          coords = np.array([self.nodes[nid] for nid in self.node_ids])
          self.kdtree = cKDTree(coords)
        else:
          self.kdtree = None
        print(
            f"Grafo pronto: {len(self.node_ids)} nodi, {len(self.ways)} vie,"
            f" {len(self.places)} etichette."
        )

    def covers_points(self, pts, margin=0.005):
        if not self.nodes or not pts:
            return False
        if self.loaded_bbox == (-90.0, -180.0, 90.0, 180.0):
            return True
        b_min_lat, b_min_lon, b_max_lat, b_max_lon = self.bounds
        lats = [p[0] for p in pts]
        lons = [p[1] for p in pts]
        return (
            min(lats) >= b_min_lat + margin and
            max(lats) <= b_max_lat - margin and
            min(lons) >= b_min_lon + margin and
            max(lons) <= b_max_lon - margin
        )


    def snap(self, lat, lon, max_dist_m=150.0):
        """Aggancia una coordinata al nodo della rete più vicino entro max_dist_m."""
        if self.kdtree is None:
            return (lat, lon), None
        _, idx = self.kdtree.query([lat, lon])
        nid = self.node_ids[idx]
        nlat, nlon = self.nodes[nid]
        if haversine(lat, lon, nlat, nlon) <= max_dist_m:
            return (nlat, nlon), nid
        return (lat, lon), None

    def snap_candidates(self, lat, lon, max_dist_m=55.0, k=6):
        """Restituisce fino a k nodi OSM candidati entro max_dist_m con la loro distanza."""
        if self.kdtree is None:
            return []
        k_eff = min(k, len(self.node_ids))
        _, idxs = self.kdtree.query([lat, lon], k=k_eff)
        if np.ndim(idxs) == 0:
            idxs = [int(idxs)]
        res = []
        for idx in idxs:
            nid = self.node_ids[idx]
            nlat, nlon = self.nodes[nid]
            d = haversine(lat, lon, nlat, nlon)
            if d <= max_dist_m:
                res.append(((nlat, nlon), nid, d))
        return res

    def shortest_path(self, start_nid, end_nid):
        """Calcola il percorso minimo (Dijkstra) tra due nodi OSM restituendo [(pt, nid), ...]."""
        if start_nid is None or end_nid is None or start_nid == end_nid:
            return []
        pq = [(0.0, start_nid)]
        dists = {start_nid: 0.0}
        prev = {}

        while pq:
            d, u = heapq.heappop(pq)
            if u == end_nid:
                break
            if d > dists.get(u, float('inf')):
                continue
            for v, w in self.adj.get(u, []):
                nd = d + w
                if nd < dists.get(v, float('inf')):
                    dists[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))

        if end_nid not in prev:
            return []
        path = []
        curr = end_nid
        while curr != start_nid:
            path.append((self.nodes[curr], curr))
            curr = prev[curr]
        path.append((self.nodes[start_nid], start_nid))
        path.reverse()
        return path

def prompt_gpx_metadata(
    init_path="", init_name="", init_desc="", init_color="", ask_filename=False, default_add_nodes=True
):
  """Mostra una finestra modale per inserire File, Name, Desc, Colore Garmin e opzioni nodi."""
  result = {"path": None, "name": None, "desc": None, "color": None, "add_nodes": False, "all_nodes": False}

  parent = tk._default_root
  owns_root = False
  if parent is None:
    parent = tk.Tk()
    parent.withdraw()
    owns_root = True

  win = tk.Toplevel(parent)
  win.title("Save GPX Track")
  win.resizable(False, False)
  win.attributes("-topmost", True)
  win.transient(parent)
  win.grab_set()

  frame = tk.Frame(win, padx=16, pady=14)
  frame.pack(fill="both", expand=True)

  var_path = tk.StringVar(value=init_path)
  var_name = tk.StringVar(value=init_name)
  var_desc = tk.StringVar(value=init_desc)
  var_add_nodes = tk.BooleanVar(value=default_add_nodes)
  var_all_nodes = tk.BooleanVar(value=False)
  user_edited_path = {"flag": bool(init_path)}

  if ask_filename:
    tk.Label(
        frame,
        text="GPX file to save:",
        anchor="w",
        font=("Segoe UI", 9, "bold"),
    ).pack(fill="x")
    path_row = tk.Frame(frame)
    path_row.pack(fill="x", pady=(3, 10))
    entry_path = tk.Entry(
        path_row, textvariable=var_path, width=38, font=("Segoe UI", 10)
    )
    entry_path.pack(side="left", fill="x", expand=True)

    def on_mark_edited(event=None):
      user_edited_path["flag"] = True

    entry_path.bind(chr(60) + "Key" + chr(62), on_mark_edited)

    def on_browse():
      curr = var_path.get().strip()
      init_dir = os.path.dirname(os.path.abspath(curr)) if curr else os.getcwd()
      init_file = os.path.basename(curr) if curr else "new_track.gpx"
      chosen = filedialog.asksaveasfilename(
          parent=win,
          title="Choose where to save GPX file",
          initialdir=init_dir,
          initialfile=init_file,
          defaultextension=".gpx",
          filetypes=[("GPX files", "*.gpx"), ("All Files", "*.*")],
      )
      if chosen:
        var_path.set(chosen)
        user_edited_path["flag"] = True

    tk.Button(path_row, text="Browse...", width=9, command=on_browse).pack(
        side="right", padx=(6, 0)
    )

  tk.Label(
      frame,
      text="Track name (required):",
      anchor="w",
      font=("Segoe UI", 9, "bold"),
  ).pack(fill="x")
  entry_name = tk.Entry(
      frame, textvariable=var_name, width=48, font=("Segoe UI", 10)
  )
  entry_name.pack(fill="x", pady=(3, 10))

  tk.Label(
      frame,
      text="Description / Copyright (optional):",
      anchor="w",
      font=("Segoe UI", 9),
  ).pack(fill="x")
  entry_desc = tk.Entry(
      frame, textvariable=var_desc, width=48, font=("Segoe UI", 10)
  )
  entry_desc.pack(fill="x", pady=(3, 10))

  tk.Label(
      frame,
      text="Garmin track color (optional):",
      anchor="w",
      font=("Segoe UI", 9),
  ).pack(fill="x")
  init_col_norm = next(
      (c for c in GARMIN_COLORS if c.lower() == init_color.strip().lower()), ""
  )
  var_color = tk.StringVar(
      value=init_col_norm if init_col_norm else "(None / Automatic)"
  )
  combo_values = ["(None / Automatic)"] + [c for c in GARMIN_COLORS if c]
  combo_color = ttk.Combobox(
      frame,
      textvariable=var_color,
      values=combo_values,
      state="readonly",
      width=45,
      font=("Segoe UI", 10),
  )
  combo_color.pack(fill="x", pady=(3, 10))

  chk_nodes = tk.Checkbutton(
      frame,
      text="Add missing nodes (locks all intermediate junctions)",
      variable=var_add_nodes,
      anchor="w",
      font=("Segoe UI", 9),
  )
  chk_nodes.pack(fill="x", pady=(0, 2))

  chk_all = tk.Checkbutton(
      frame,
      text="Add all nodes (re-runs auto-routing before saving)",
      variable=var_all_nodes,
      anchor="w",
      font=("Segoe UI", 9),
  )
  chk_all.pack(fill="x", pady=(0, 12))

  def on_confirm(event=None):
    name_val = var_name.get().strip()
    if not name_val:
      messagebox.showwarning(
          "Required Field",
          "The 'Track name' field cannot be empty.",
          parent=win,
      )
      entry_name.focus_set()
      return

    path_val = var_path.get().strip() if ask_filename else init_path
    if ask_filename:
      if not path_val:
        messagebox.showwarning(
            "Required Field",
            "Please specify a filename for the GPX track.",
            parent=win,
        )
        return
      if not path_val.lower().endswith(".gpx"):
        path_val += ".gpx"

    col_val = var_color.get().strip()
    result["path"] = path_val
    result["name"] = name_val
    result["desc"] = var_desc.get().strip()
    result["color"] = "" if col_val == "(None / Automatic)" else col_val
    result["add_nodes"] = bool(var_add_nodes.get())
    result["all_nodes"] = bool(var_all_nodes.get())
    win.destroy()

  def on_cancel(event=None):
    win.destroy()

  btn_frame = tk.Frame(frame)
  btn_frame.pack(fill="x")
  tk.Button(btn_frame, text="Cancel", width=11, command=on_cancel).pack(
      side="right", padx=(6, 0)
  )
  tk.Button(
      btn_frame, text="Save", width=11, bg="#d4edda", command=on_confirm
  ).pack(side="right")

  win.bind(chr(60) + "Return" + chr(62), on_confirm)
  win.bind(chr(60) + "Escape" + chr(62), on_cancel)
  win.protocol("WM_DELETE_WINDOW", on_cancel)

  win.update_idletasks()
  w, h = win.winfo_width(), win.winfo_height()
  x = (win.winfo_screenwidth() // 2) - (w // 2)
  y = (win.winfo_screenheight() // 2) - (h // 2)
  win.geometry(f"+{x}+{y}")

  if not init_name.strip():
    entry_name.focus_set()
  else:
    entry_desc.focus_set()

  win.wait_window()
  if owns_root:
    parent.destroy()
  return (
      result["path"],
      result["name"],
      result["desc"],
      result["color"],
      result["add_nodes"],
      result["all_nodes"],
  )


class GPXEditor:
    def __init__(
        self, map_graph, track_pts, output_path, headless=False,
        track_name="", track_desc="", track_color="",
        control_data=None, gpx_links=None, trk_links=None, skip_autoroute=False
    ):
        self.graph = map_graph
        self.output_path = output_path
        self.track_name = (track_name or "").strip()
        self.track_desc = (track_desc or "").strip()
        self.track_color = (track_color or "").strip()
        self.gpx_links = list(gpx_links) if gpx_links else list()
        self.trk_links = list(trk_links) if trk_links else list()
        self.orig_pts = list(track_pts)
        self._bg_cache = None

        if skip_autoroute and track_pts:
            self.control_pts = list()
            self.control_nids = list()
            self.control_routed = list()
            self.segment_paths = list()
            if control_data:
                for pt, _, r_flag in control_data:
                    if r_flag:
                        _, nid = self.graph.snap(pt[0], pt[1], max_dist_m=35.0)
                    else:
                        nid = None
                    self.control_pts.append(pt)
                    self.control_nids.append(nid)
                    self.control_routed.append(r_flag)

                if len(self.control_pts) >= 2:
                    pts_arr = np.array(track_pts)
                    split_indices = [0]
                    search_start = 0
                    for c_idx in range(1, len(self.control_pts) - 1):
                        cpt = self.control_pts[c_idx]
                        sub = pts_arr[search_start:]
                        if len(sub) > 0:
                            dists = np.hypot(sub[:, 0] - cpt[0], sub[:, 1] - cpt[1])
                            rel_idx = int(np.argmin(dists))
                            abs_idx = search_start + rel_idx
                            split_indices.append(abs_idx)
                            search_start = abs_idx
                    split_indices.append(len(track_pts) - 1)

                    for s_i in range(len(split_indices) - 1):
                        i_start = split_indices[s_i]
                        i_end = split_indices[s_i + 1]
                        seg = list(track_pts[i_start : i_end + 1])
                        if not seg:
                            seg = [self.control_pts[s_i], self.control_pts[s_i + 1]]
                        else:
                            seg[0] = self.control_pts[s_i]
                            seg[-1] = self.control_pts[s_i + 1]
                        self.segment_paths.append(seg)
            else:
                self.control_pts.append(track_pts[0])
                _, nid0 = self.graph.snap(track_pts[0][0], track_pts[0][1], max_dist_m=35.0)
                self.control_nids.append(nid0)
                self.control_routed.append(nid0 is not None)
                curr_seg = [track_pts[0]]
                acc_dist = 0.0
                for k in range(1, len(track_pts) - 1):
                    curr_seg.append(track_pts[k])
                    acc_dist += haversine(track_pts[k - 1][0], track_pts[k - 1][1],
                                          track_pts[k][0], track_pts[k][1])
                    nid_k = None
                    if acc_dist >= 5.0:
                        _, nid_k = self.graph.snap(track_pts[k][0], track_pts[k][1], max_dist_m=20.0)
                    is_junction = (nid_k is not None and len(self.graph.adj.get(nid_k, [])) > 2)
                    if (is_junction and acc_dist >= 5.0) or acc_dist >= 600.0:
                        if nid_k is None:
                            _, nid_k = self.graph.snap(track_pts[k][0], track_pts[k][1], max_dist_m=35.0)
                        self.control_pts.append(track_pts[k])
                        self.control_nids.append(nid_k)
                        self.control_routed.append(nid_k is not None)
                        self.segment_paths.append(curr_seg)
                        curr_seg = [track_pts[k]]
                        acc_dist = 0.0
                if len(track_pts) > 1:
                    curr_seg.append(track_pts[-1])
                    _, nid_end = self.graph.snap(track_pts[-1][0], track_pts[-1][1], max_dist_m=35.0)
                    self.control_pts.append(track_pts[-1])
                    self.control_nids.append(nid_end)
                    self.control_routed.append(nid_end is not None)
                    self.segment_paths.append(curr_seg)

            self.points = list(track_pts)
            if not self.segment_paths and len(self.control_pts) >= 2:
                self._rebuild_full_track(recompute_all=True)
            self._finish_init(headless, manual_mode=False)
            return

        # Detect sharp U-turns / turnaround tips in the recorded GPX track
        turnaround_indices = set()
        for i in range(1, len(track_pts) - 1):
            p_prev = track_pts[i - 1]
            p_curr = track_pts[i]
            p_next = track_pts[i + 1]
            v1_lat, v1_lon = p_curr[0] - p_prev[0], p_curr[1] - p_prev[1]
            v2_lat, v2_lon = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
            n1 = math.hypot(v1_lat, v1_lon)
            n2 = math.hypot(v2_lat, v2_lon)
            if n1 > 0 and n2 > 0:
                cos_ang = (v1_lat * v2_lat + v1_lon * v2_lon) / (n1 * n2)
                if cos_ang < -0.76:
                    turnaround_indices.add(i)

        samples = list()
        last_idx = -1
        for i, (lat, lon) in enumerate(track_pts):
            is_end = (i == 0 or i == len(track_pts) - 1)
            is_turn = (i in turnaround_indices)
            if not is_end and not is_turn and last_idx >= 0:
                if haversine(track_pts[last_idx][0], track_pts[last_idx][1], lat, lon) < GPX_SAMPLE_STEP_M:
                    continue
            cands = self.graph.snap_candidates(lat, lon, max_dist_m=SNAP_MAX_DIST_M, k=SNAP_CANDIDATES_K)
            if cands:
                samples.append((i, (lat, lon), cands))
                last_idx = i
            elif is_end or is_turn or PRESERVE_GPX_UNKNOWN_SEGMENTS:
                samples.append((i, (lat, lon), [((lat, lon), None, 0.0)]))
                last_idx = i

        self.points = list()
        self.node_refs = list()
        raw_pts = list()
        raw_nids = list()
        if samples:
            dp = list()
            dp.append({c_idx: (c[2], None, list()) for c_idx, c in enumerate(samples[0][2])})

            for s_idx in range(1, len(samples)):
                prev_orig_i, _, prev_cands = samples[s_idx - 1]
                curr_orig_i, _, curr_cands = samples[s_idx]
                orig_dist = sum(
                    haversine(track_pts[k][0], track_pts[k][1], track_pts[k + 1][0], track_pts[k + 1][1])
                    for k in range(prev_orig_i, curr_orig_i)
                )

                curr_dp = {}
                for c_idx, (cpt, cnid, cdist) in enumerate(curr_cands):
                    best_cost = float('inf')
                    best_prev = None
                    best_path = list()

                    for p_idx, (prev_cost, _, _) in dp[-1].items():
                        ppt, pnid, _ = prev_cands[p_idx]
                        if pnid is None or cnid is None:
                            trans_cost = haversine(ppt[0], ppt[1], cpt[0], cpt[1]) * 3.0
                            path = list()
                        elif pnid == cnid:
                            trans_cost = orig_dist * 0.5
                            path = list()
                        else:
                            path = self.graph.shortest_path(pnid, cnid)
                            if not path:
                                trans_cost = haversine(ppt[0], ppt[1], cpt[0], cpt[1]) * 15.0 + 500.0
                            else:
                                osm_dist = sum(
                                    haversine(path[m][0][0], path[m][0][1], path[m + 1][0][0], path[m + 1][0][1])
                                    for m in range(len(path) - 1)
                                )
                                diff = abs(osm_dist - orig_dist)
                                trans_cost = osm_dist + diff * 2.5

                        tot = prev_cost + cdist * 1.5 + trans_cost
                        if tot < best_cost:
                            best_cost = tot
                            best_prev = p_idx
                            best_path = path

                    curr_dp[c_idx] = (best_cost, best_prev, best_path)
                dp.append(curr_dp)

            best_last = min(dp[-1].keys(), key=lambda k: dp[-1][k][0])
            chosen = list()
            curr_k = best_last
            for s_idx in range(len(samples) - 1, -1, -1):
                _, prev_k, path = dp[s_idx][curr_k]
                chosen.append((samples[s_idx][2][curr_k], path))
                curr_k = prev_k
            chosen.reverse()

            for step_i, ((pt, nid, _), path) in enumerate(chosen):
                if step_i == 0:
                    raw_pts.append(pt)
                    raw_nids.append(nid)
                else:
                    if len(path) > 2:
                        for p, pnid in path[1:-1]:
                            raw_pts.append(p)
                            raw_nids.append(pnid)
                    if not raw_pts or raw_pts[-1] != pt:
                        raw_pts.append(pt)
                        raw_nids.append(nid)

            cleaned = True
            while cleaned:
                cleaned = False
                n = len(raw_nids)
                for k in range(n - 2):
                    if raw_nids[k] is None:
                        continue
                    # Only prune spur deviations at actual junctions (> 2 connected edges)
                    if len(self.graph.adj.get(raw_nids[k], [])) <= 2:
                        continue
                    for m in range(k + 2, min(n, k + 6)):
                        if raw_nids[k] == raw_nids[m]:
                            loop_dist = sum(
                                haversine(raw_pts[j][0], raw_pts[j][1],
                                          raw_pts[j + 1][0], raw_pts[j + 1][1])
                                for j in range(k, m)
                            )
                            if loop_dist < MAX_DEVIATION_WITH_RETURN:
                                del raw_pts[k + 1 : m + 1]
                                del raw_nids[k + 1 : m + 1]
                                cleaned = True
                                break
                    if cleaned:
                        break

        self.control_pts = list()
        self.control_nids = list()
        self.control_routed = list()
        self.segment_paths = list()

        if samples and raw_pts:
            self.control_pts.append(raw_pts[0])
            self.control_nids.append(raw_nids[0])
            self.control_routed.append(raw_nids[0] is not None)
            curr_seg = [raw_pts[0]]
            acc_dist = 0.0
            for k in range(1, len(raw_pts) - 1):
                curr_seg.append(raw_pts[k])
                acc_dist += haversine(raw_pts[k - 1][0], raw_pts[k - 1][1],
                                      raw_pts[k][0], raw_pts[k][1])
                nid_k = raw_nids[k]
                is_junction = (nid_k is not None and len(self.graph.adj.get(nid_k, [])) > 2)
                if (is_junction and acc_dist >= 5.0) or acc_dist >= 600.0:
                    self.control_pts.append(raw_pts[k])
                    self.control_nids.append(nid_k)
                    self.control_routed.append(nid_k is not None)
                    self.segment_paths.append(curr_seg)
                    curr_seg = [raw_pts[k]]
                    acc_dist = 0.0
            if len(raw_pts) > 1:
                curr_seg.append(raw_pts[-1])
                self.control_pts.append(raw_pts[-1])
                self.control_nids.append(raw_nids[-1])
                self.control_routed.append(raw_nids[-1] is not None)
                self.segment_paths.append(curr_seg)

        self.points = list()
        self._rebuild_full_track(recompute_all=False)
        self._finish_init(headless, manual_mode=(len(track_pts) == 0))
    def _finish_init(self, headless, manual_mode=False):
        self.undo_stack = list()
        self.redo_stack = list()
        self.dragging_idx = None
        self.ui_scale = BASE_UI_SCALE
        self.snap_threshold_px = int(12 * self.ui_scale)
        self.move_mode = False
        self.routing_mode = True
        self.manual_mode = manual_mode
        self.raster_map = True
        self._base_artists = list()
        self._raster_cache = None
        self.orig_line = None

        if not headless:
            self._setup_ui()
            self._draw_base_map()
            self._update_track_plot()
            if not self.graph.nodes:
                self.ax.set_title(
                    "Use File -> Load OSM... to open a local map (.osm / .osm.pbf)",
                    color="#2980b9", fontsize=10 * self.ui_scale
                )

    def _compute_segment(self, i):
        p_start = self.control_pts[i]
        p_end = self.control_pts[i + 1]
        u_nid = self.control_nids[i]
        v_nid = self.control_nids[i + 1]
        use_routing = self.control_routed[i + 1]
        seg = [p_start]
        if use_routing and u_nid is not None and v_nid is not None:
            path = self.graph.shortest_path(u_nid, v_nid)
            if len(path) > 2:
                for pt, _ in path[1:-1]:
                    seg.append(pt)
        if seg[-1] != p_end:
            seg.append(p_end)
        return seg

    def _rebuild_full_track(self, recompute_all=True):
        self.points = []
        if not self.control_pts:
            self.segment_paths = []
            return
        n_segs = len(self.control_pts) - 1
        if recompute_all or len(self.segment_paths) != n_segs:
            self.segment_paths = [self._compute_segment(i) for i in range(n_segs)]

        self.points.append(self.control_pts[0])
        for seg in self.segment_paths:
            for pt in seg[1:]:
                if self.points[-1] != pt:
                    self.points.append(pt)

    def _save_state(self):
        self.undo_stack.append((
            list(self.control_pts),
            list(self.control_nids),
            list(self.control_routed),
            [list(s) for s in self.segment_paths]
        ))
        self.redo_stack.clear()

    def _update_track_plot(self, fast=False):
        if not self.control_pts:
            self.track_line.set_data([], [])
            self.start_scatter.set_offsets(np.empty((0, 2)))
            self.end_scatter.set_offsets(np.empty((0, 2)))
            self.mid_scatter.set_offsets(np.empty((0, 2)))
            self.fig.canvas.draw_idle()
            return

        lats = [p[0] for p in self.points]
        lons = [p[1] for p in self.points]
        self.track_line.set_data(lons, lats)

        clats = [p[0] for p in self.control_pts]
        clons = [p[1] for p in self.control_pts]
        self.start_scatter.set_offsets([[clons[0], clats[0]]])
        self.end_scatter.set_offsets([[clons[-1], clats[-1]]])
        is_loop = len(self.control_pts) >= 3 and (
            haversine(clats[0], clons[0], clats[-1], clons[-1]) < 3.0
        )
        half_path = getattr(self, "_half_circle_path", None)
        if is_loop and half_path is not None:
          self.end_scatter.set_paths([half_path])
        else:
          self.end_scatter.set_paths([self.start_scatter.get_paths()[0]])

        if len(self.control_pts) > 2:
            mid_offsets = np.column_stack([clons[1:-1], clats[1:-1]])
            self.mid_scatter.set_offsets(mid_offsets)
        else:
            self.mid_scatter.set_offsets(np.empty((0, 2)))

        if fast and self._bg_cache is not None:
            self.fig.canvas.restore_region(self._bg_cache)
            self.ax.draw_artist(self.track_line)
            self.ax.draw_artist(self.mid_scatter)
            self.ax.draw_artist(self.start_scatter)
            self.ax.draw_artist(self.end_scatter)
            self.fig.canvas.blit(self.ax.bbox)
        else:
            self.fig.canvas.draw_idle()

    def _find_nearest_point_idx(self, event):
        if event.inaxes != self.ax or not self.control_pts:
            return None
        pts_data = np.array([[p[1], p[0]] for p in self.control_pts])
        pts_px = self.ax.transData.transform(pts_data)
        dists = np.hypot(pts_px[:, 0] - event.x, pts_px[:, 1] - event.y)
        min_dist = float(np.min(dists))
        if min_dist <= self.snap_threshold_px:
            # When Start (0) and Finish (last) overlap, prefer Finish (highest index)
            candidates = np.where(dists <= min_dist + 1.0)[0]
            return int(candidates[-1])
        return None

    def _insert_deviation(self, event):
        if event.xdata is None or event.ydata is None:
            return
        self._save_state()

        if self.routing_mode:
            pt, nid = self.graph.snap(event.ydata, event.xdata, max_dist_m=50.0)
        else:
            pt, nid = (event.ydata, event.xdata), None

        if len(self.control_pts) < 2 or self.manual_mode:
            self.control_pts.append(pt)
            self.control_nids.append(nid)
            self.control_routed.append(self.routing_mode)
            if len(self.control_pts) >= 2:
                self.segment_paths.append(self._compute_segment(len(self.control_pts) - 2))
            self._rebuild_full_track(recompute_all=False)
            self._update_track_plot(fast=False)
            return

        click_px = np.array([event.x, event.y])
        best_seg = 0
        best_dist = float('inf')
        for i in range(len(self.control_pts) - 1):
            p1 = self.ax.transData.transform([self.control_pts[i][1], self.control_pts[i][0]])
            p2 = self.ax.transData.transform([self.control_pts[i + 1][1], self.control_pts[i + 1][0]])
            seg_vec = p2 - p1
            seg_len2 = np.dot(seg_vec, seg_vec)
            if seg_len2 == 0:
                d = np.linalg.norm(click_px - p1)
            else:
                t = np.clip(np.dot(click_px - p1, seg_vec) / seg_len2, 0.0, 1.0)
                proj = p1 + t * seg_vec
                d = np.linalg.norm(click_px - proj)
            if d < best_dist:
                best_dist = d
                best_seg = i

        self.control_pts.insert(best_seg + 1, pt)
        self.control_nids.insert(best_seg + 1, nid)
        self.control_routed.insert(best_seg + 1, self.routing_mode)
        self.segment_paths[best_seg : best_seg + 1] = [
            self._compute_segment(best_seg),
            self._compute_segment(best_seg + 1),
        ]
        self._rebuild_full_track(recompute_all=False)
        self._update_track_plot(fast=False)

    def _delete_point(self, idx):
        if not self.control_pts:
            return
        self._save_state()
        self.control_pts.pop(idx)
        self.control_nids.pop(idx)
        self.control_routed.pop(idx)
        if len(self.control_pts) < 2:
            self.segment_paths = []
        elif idx == 0:
            self.segment_paths.pop(0)
        elif idx == len(self.control_pts):
            self.segment_paths.pop(-1)
        else:
            self.segment_paths[idx - 1 : idx + 1] = [self._compute_segment(idx - 1)]
        self._rebuild_full_track(recompute_all=False)
        self._update_track_plot(fast=False)

    def _check_toolbar_warning(self):
        tb = getattr(self.fig.canvas, "toolbar", None)
        mode = getattr(tb, "mode", "") if tb else ""
        if mode:
            msg = "Disable Zoom / Pan (bottom-left toolbar) before inserting or moving points!"
            if self.ax.get_title() != msg:
                self.ax.set_title(msg, color="#c0392b", fontweight="bold", fontsize=10 * self.ui_scale)
                self.fig.canvas.draw_idle()
            return True
        else:
            if self.ax.get_title().startswith("Disable Zoom"):
                self.ax.set_title(self.default_title, color="black", fontweight="normal", fontsize=10 * self.ui_scale)
                self.fig.canvas.draw_idle()
            return False

    def on_press(self, event):
        self._check_toolbar_warning()
        if event.inaxes != self.ax:
            return
        if event.button == 3:
            idx = self._find_nearest_point_idx(event)
            if idx is not None:
                self._delete_point(idx)
            return
        if event.button != 1:
            return
        if event.dblclick:
            self._insert_deviation(event)
            return
        if not self.move_mode:
            return
        idx = self._find_nearest_point_idx(event)
        if idx is not None:
            self._save_state()
            self.dragging_idx = idx
            for art in (self.track_line, self.mid_scatter, self.start_scatter, self.end_scatter):
                art.set_visible(False)
            self.fig.canvas.draw()
            self._bg_cache = self.fig.canvas.copy_from_bbox(self.ax.bbox)
            for art in (self.track_line, self.mid_scatter, self.start_scatter, self.end_scatter):
                art.set_visible(True)
            self._update_track_plot(fast=True)

    def on_motion(self, event):
        self._check_toolbar_warning()
        if self.dragging_idx is None or event.inaxes != self.ax:
            return
        if event.xdata is None or event.ydata is None:
            return
        if self.routing_mode:
            pt, nid = self.graph.snap(event.ydata, event.xdata, max_dist_m=50.0)
        else:
            pt, nid = (event.ydata, event.xdata), None
        self.control_pts[self.dragging_idx] = pt
        self.control_nids[self.dragging_idx] = nid
        self.control_routed[self.dragging_idx] = self.routing_mode

        self.points = list(self.control_pts)
        self._update_track_plot(fast=True)

    def on_release(self, event):
        if self.dragging_idx is None:
            return
        idx = self.dragging_idx
        pt_curr = self.control_pts[idx]
        nid_curr = self.control_nids[idx]

        dup_idx = None
        last_idx = len(self.control_pts) - 1
        for j, (pt_j, nid_j) in enumerate(
            zip(self.control_pts, self.control_nids)
        ):
          if j == idx:
            continue
          # Allow start (0) and finish (last_idx) to overlap on loop tracks
          if {idx, j} == {0, last_idx} and len(self.control_pts) >= 3:
            continue
          if (nid_curr is not None and nid_curr == nid_j) or haversine(
              pt_curr[0], pt_curr[1], pt_j[0], pt_j[1]
          ) < 3.0:
            dup_idx = j
            break

        if dup_idx is not None:
            self.control_pts.pop(dup_idx)
            self.control_nids.pop(dup_idx)
            self.control_routed.pop(dup_idx)
            if dup_idx < idx:
                idx -= 1
            self.segment_paths = [
                self._compute_segment(i) for i in range(len(self.control_pts) - 1)
            ]
        else:
            if idx > 0:
                self.segment_paths[idx - 1] = self._compute_segment(idx - 1)
            if idx < len(self.control_pts) - 1:
                self.segment_paths[idx] = self._compute_segment(idx)

        self.dragging_idx = None
        self._bg_cache = None
        self._rebuild_full_track(recompute_all=False)
        self._update_track_plot(fast=False)

    def on_toggle_mode(self, event):
        self.routing_mode = not self.routing_mode
        if self.routing_mode:
            self.btn_mode.label.set_text('Mode: Routing')
            self.btn_mode.color = '#d1ecf1'
            self.btn_mode.hovercolor = '#bee5eb'
        else:
            self.btn_mode.label.set_text('Mode: P2P')
            self.btn_mode.color = '#fff3cd'
            self.btn_mode.hovercolor = '#ffeeba'
        self.fig.canvas.draw_idle()

    def on_toggle_map(self, event):
        self.raster_map = not self.raster_map
        cur_xlim = self.ax.get_xlim()
        cur_ylim = self.ax.get_ylim()

        if self.raster_map:
            self.btn_map.label.set_text('Map: Raster')
            self.btn_map.color = '#e2d9f3'
            self.btn_map.hovercolor = '#d6c8ef'
        else:
            self.btn_map.label.set_text('Map: Vector')
            self.btn_map.color = '#f8f9fa'
            self.btn_map.hovercolor = '#e2e6ea'

        self._render_base_layer()
        self.ax.set_xlim(cur_xlim)
        self.ax.set_ylim(cur_ylim)
        self.fig.canvas.draw_idle()

    def on_toggle_move(self, event):
        self.move_mode = not self.move_mode
        if self.move_mode:
            self.btn_move.label.set_text('Move: ON')
            self.btn_move.color = '#cce5ff'
            self.btn_move.hovercolor = '#b8daff'
        else:
            self.btn_move.label.set_text('Move: OFF')
            self.btn_move.color = '#f8f9fa'
            self.btn_move.hovercolor = '#e2e6ea'
        self.fig.canvas.draw_idle()

    def on_undo(self, event):
        if not self.undo_stack:
            return
        self.redo_stack.append((
            list(self.control_pts),
            list(self.control_nids),
            list(self.control_routed),
            [list(s) for s in self.segment_paths]
        ))
        self.control_pts, self.control_nids, self.control_routed, self.segment_paths = self.undo_stack.pop()
        self._rebuild_full_track(recompute_all=False)
        self._update_track_plot(fast=False)

    def on_redo(self, event):
        if not self.redo_stack:
            return
        self.undo_stack.append((
            list(self.control_pts),
            list(self.control_nids),
            list(self.control_routed),
            [list(s) for s in self.segment_paths]
        ))
        self.control_pts, self.control_nids, self.control_routed, self.segment_paths = self.redo_stack.pop()
        self._rebuild_full_track(recompute_all=False)
        self._update_track_plot(fast=False)

    def _update_window_title(self):
        parts = [f"{APP_NAME} {APP_VERSION}"]
        if getattr(self.graph, "osm_file", None):
            parts.append(f"OSM: {os.path.basename(self.graph.osm_file)}")
        if getattr(self, "points", None) and getattr(self, "output_path", None):
            parts.append(f"GPX: {os.path.basename(self.output_path)}")
        title_str = " | ".join(parts)
        try:
            self.fig.canvas.manager.set_window_title(title_str)
        except Exception:
            pass

    def _setup_ui(self):
        self.fig, self.ax = plt.subplots(figsize=(14, 9))
        mng = plt.get_current_fig_manager()
        win = getattr(mng, "window", None)

        if win is not None:
            try:
                dpi_scale = win.winfo_fpixels('1i') / 96.0
                if dpi_scale > 1.1:
                    win.tk.call('tk', 'scaling', dpi_scale)
            except Exception:
                pass

            if sys.platform.startswith("win"):
                try:
                    win.state('zoomed')
                except Exception:
                    pass
            else:
                try:
                    win.attributes('-zoomed', True)
                except Exception:
                    try:
                        w, h = win.winfo_screenwidth(), win.winfo_screenheight()
                        win.geometry(f"{w}x{h}+0+0")
                    except Exception:
                        pass

            try:
                tb = getattr(self.fig.canvas, "toolbar", None)
                if tb is not None:
                    tb.pack_forget()
                    tb.pack(side=tk.BOTTOM, fill=tk.X)
            except Exception:
                pass

            try:
                menubar = tk.Menu(win)
                file_menu = tk.Menu(menubar, tearoff=0)
                self.file_menu = file_menu
                gpx_state = "normal" if self.graph.nodes else "disabled"
                file_menu.add_command(label="Load OSM...", command=lambda: self.on_load_osm(None))
                file_menu.add_separator()
                file_menu.add_command(label="Load GPX (Auto-Routing)...", state=gpx_state, command=lambda: self.on_load_gpx(skip_autoroute=False))
                file_menu.add_command(label="Load GPX Routed (Edit)...", state=gpx_state, command=lambda: self.on_load_gpx(skip_autoroute=True))
                file_menu.add_command(label="Load Original GPX...", command=lambda: self.on_load_original_gpx())
                file_menu.add_command(label="Close GPX", state=gpx_state, command=lambda: self.on_close_gpx())
                file_menu.add_separator()
                file_menu.add_command(label="Save GPX...", command=lambda: self.on_save(None))
                menubar.add_cascade(label="File", menu=file_menu)
                win.config(menu=menubar)
            except Exception:
                self.file_menu = None

        plt.subplots_adjust(bottom=0.10, top=0.95, left=0.045, right=0.99)
        self.ax.set_aspect('equal', adjustable='datalim')
        self.default_title = (
            "Move (when ON): drag | Double-click: add point | Right-click: delete"
        )
        self.ax.set_title(self.default_title, fontsize=10)
        self.ax.grid(True, linestyle=':', alpha=0.4)

        self.info_text = self.fig.text(
            0.015, 0.045, f"{APP_NAME} {APP_VERSION}",
            fontsize=8.5, fontweight='bold', color='#2c3e50', va='center'
        )

        ax_file = plt.axes([0.09, 0.03, 0.06, 0.05])
        ax_map  = plt.axes([0.16, 0.03, 0.14, 0.05])
        ax_mode = plt.axes([0.31, 0.03, 0.15, 0.05])
        ax_move = plt.axes([0.47, 0.03, 0.14, 0.05])
        ax_undo = plt.axes([0.62, 0.03, 0.10, 0.05])
        ax_redo = plt.axes([0.73, 0.03, 0.10, 0.05])
        ax_save = plt.axes([0.84, 0.03, 0.13, 0.05])

        self.btn_file = Button(ax_file, 'File ▾', color='#e9ecef', hovercolor='#dde2e6')
        init_map_label = 'Map: Raster' if self.raster_map else 'Map: Vector'
        init_map_color = '#e2d9f3' if self.raster_map else '#f8f9fa'
        self.btn_map  = Button(ax_map, init_map_label, color=init_map_color, hovercolor='#d6c8ef')
        self.btn_mode = Button(ax_mode, 'Mode: Routing', color='#d1ecf1', hovercolor='#bee5eb')
        self.btn_move = Button(ax_move, 'Move: OFF', color='#f8f9fa', hovercolor='#e2e6ea')
        self.btn_undo = Button(ax_undo, 'Undo')
        self.btn_redo = Button(ax_redo, 'Redo')
        self.btn_save = Button(ax_save, 'Save GPX', color='#d4edda', hovercolor='#c3e6cb')

        self.btn_file.on_clicked(self._popup_file_menu)
        self.btn_map.on_clicked(self.on_toggle_map)
        self.btn_mode.on_clicked(self.on_toggle_mode)
        self.btn_move.on_clicked(self.on_toggle_move)
        self.btn_undo.on_clicked(self.on_undo)
        self.btn_redo.on_clicked(self.on_redo)
        self.btn_save.on_clicked(self.on_save)

        self.fig.canvas.mpl_connect('button_press_event', self.on_press)
        self.fig.canvas.mpl_connect('motion_notify_event', self.on_motion)
        self.fig.canvas.mpl_connect('button_release_event', self.on_release)
        self.fig.canvas.mpl_connect('axes_enter_event', lambda e: self._check_toolbar_warning())
        self.fig.canvas.draw()
        self._update_window_title()

        self.fig.canvas.mpl_connect('resize_event', self.on_resize)

    def _popup_file_menu(self, event):
        if getattr(self, "file_menu", None) is None:
            return
        try:
            win = self.fig.canvas.manager.window
            gui_ev = getattr(event, "guiEvent", None)
            if gui_ev is not None and hasattr(gui_ev, "x_root") and hasattr(gui_ev, "y_root"):
                x, y = gui_ev.x_root, gui_ev.y_root
            else:
                x = win.winfo_pointerx()
                y = win.winfo_pointery()
            self.file_menu.tk_popup(x, y)
        finally:
            try:
                self.file_menu.grab_release()
            except Exception:
                pass

    def _apply_ui_scale(self):
        self.snap_threshold_px = int(12 * self.ui_scale)
        if getattr(self, "orig_line", None) is not None:
            self.orig_line.set_linewidth(2.0 * self.ui_scale)
        if getattr(self, "track_line", None) is not None:
            self.track_line.set_linewidth(ROUTE_LINEWIDTH * self.ui_scale)
        if getattr(self, "mid_scatter", None) is not None:
            self.mid_scatter.set_sizes([28.0 * (self.ui_scale ** 2)])
        if getattr(self, "start_scatter", None) is not None:
            self.start_scatter.set_sizes([90.0 * (self.ui_scale ** 2)])
        if getattr(self, "end_scatter", None) is not None:
            self.end_scatter.set_sizes([90.0 * (self.ui_scale ** 2)])
        if self.ax.get_legend() is not None:
            self.ax.legend(loc='upper right', fontsize=8 * self.ui_scale)
        self.ax.tick_params(labelsize=9 * self.ui_scale)
        if self.graph.nodes:
            cur_xlim, cur_ylim = self.ax.get_xlim(), self.ax.get_ylim()
            self._render_base_layer()
            self.ax.set_xlim(cur_xlim)
            self.ax.set_ylim(cur_ylim)

    def on_resize(self, event):
        if event is None or event.width <= 0 or event.height <= 0:
            return

        try:
            win = self.fig.canvas.manager.window
            if win is not None:
                dpi_scale = win.winfo_fpixels('1i') / 96.0
                if dpi_scale > 1.0:
                    win.tk.call('tk', 'scaling', dpi_scale)
        except Exception:
            pass

        w_px, h_px = event.width, event.height
        new_scale = BASE_UI_SCALE * (HIDPI_SCALE_FACTOR if w_px > HIDPI_WIDTH_THRESHOLD else 1.0)
        if new_scale != self.ui_scale:
            self.ui_scale = new_scale
            self._apply_ui_scale()

        btn_h = max(0.035, min(0.065, (36.0 * BASE_UI_SCALE) / h_px))
        bottom_margin = btn_h + 0.045
        left_margin = max(0.035, min(0.075, (55.0 * self.ui_scale) / w_px))
        right_margin = 1.0 - max(0.01, min(0.025, 18.0 / w_px))
        top_margin = 1.0 - max(0.045, min(0.085, (36.0 * self.ui_scale) / h_px))

        self.fig.subplots_adjust(
            bottom=bottom_margin, top=top_margin, left=left_margin, right=right_margin
        )

        y_btn = 0.02
        self.info_text.set_position((0.012, y_btn + btn_h / 2.0))
        if w_px < 1350:
            self.info_text.set_text(APP_VERSION)
            start_x = 0.10
        else:
            self.info_text.set_text(f"{APP_NAME} {APP_VERSION}")
            start_x = 0.18

        gap = 0.008
        avail_w = 0.985 - start_x
        weights = [0.75, 1.3, 1.4, 1.3, 0.9, 0.9, 1.2]
        total_w = sum(weights)
        unit_w = (avail_w - gap * (len(weights) - 1)) / total_w

        buttons = [
            self.btn_file, self.btn_map, self.btn_mode,
            self.btn_move, self.btn_undo, self.btn_redo, self.btn_save
        ]
        curr_x = start_x
        for btn, w_ratio in zip(buttons, weights):
            bw = unit_w * w_ratio
            btn.ax.set_position([curr_x, y_btn, bw, btn_h])
            curr_x += bw + gap

        font_sz = max(7.5, min(11.0, w_px / 145.0)) * BASE_UI_SCALE
        for btn in buttons:
            btn.label.set_fontsize(font_sz)
        self.info_text.set_fontsize(max(7.5, font_sz - 0.5))
        self.ax.title.set_fontsize(10 * self.ui_scale)

        self.fig.canvas.draw_idle()

    def _category_for_highway(self, hw):
        if hw in ('primary', 'secondary', 'tertiary', 'trunk', 'primary_link', 'secondary_link'):
            return 'main'
        elif hw in ('residential', 'unclassified', 'service', 'living_street'):
            return 'local'
        elif hw in ('track', 'bridleway'):
            return 'track'
        elif hw == 'cycleway':
            return 'cycle'
        elif hw in ('path', 'footway', 'steps'):
            return 'path'
        return 'other'

    def _render_base_layer(self):
        for art in self._base_artists:
            try:
                art.remove()
            except Exception:
                pass
        self._base_artists.clear()

        if not self.graph.nodes:
            return None

        b_min_lat, b_min_lon, b_max_lat, b_max_lon = self.graph.bounds
        min_lon, max_lon = b_min_lon, b_max_lon
        min_lat, max_lat = b_min_lat, b_max_lat
        extent = [min_lon, max_lon, min_lat, max_lat]
        clip_box = box(min_lon, min_lat, max_lon, max_lat)

        poly_groups = {'forest': [], 'meadow': [], 'water': []}
        poly_styles = {
            'forest': ('#d5e8d4', '#b9d8b8'),
            'meadow': ('#eaf4e2', 'none'),
            'water':  ('#cce5ff', '#99caff'),
        }
        for poly in self.graph.polygons:
            if len(poly['coords']) < 3:
                continue
            pg = Polygon(poly['coords'])
            if not pg.is_valid:
                pg = pg.buffer(0)
            if pg.is_empty or not pg.intersects(clip_box):
                continue
            clipped_pg = pg.intersection(clip_box)
            if clipped_pg.is_empty:
                continue
            geoms = [clipped_pg] if clipped_pg.geom_type == 'Polygon' else list(getattr(clipped_pg, 'geoms', []))
            for g in geoms:
                if g.geom_type == 'Polygon' and not g.is_empty:
                    poly_groups[poly['kind']].append(list(g.exterior.coords))

        groups = {'main': [], 'local': [], 'track': [], 'cycle': [], 'path': [], 'other': []}
        styles = {
            'main':  ('#e67e22', 2.0, '-'),
            'local': ('#7f8c8d', 1.3, '-'),
            'track': ('#8d6e63', 1.4, '--'),
            'cycle': ('#8e44ad', 1.8, '--'),
            'path':  ('#27ae60', 1.2, ':'),
            'other': ('#bdc3c7', 0.8, '-'),
        }
        for w in self.graph.ways:
            cat = self._category_for_highway(w['highway'])
            raw_seg = [(self.graph.nodes[nid][1], self.graph.nodes[nid][0]) for nid in w['nodes']]
            if len(raw_seg) < 2:
                continue
            ls = LineString(raw_seg)
            if not ls.intersects(clip_box):
                continue
            clipped_ls = ls.intersection(clip_box)
            if clipped_ls.is_empty:
                continue
            parts = [clipped_ls] if clipped_ls.geom_type == 'LineString' else list(getattr(clipped_ls, 'geoms', []))
            for part in parts:
                if part.geom_type == 'LineString' and len(part.coords) >= 2:
                    groups[cat].append(list(part.coords))

        if self.raster_map:
            if self._raster_cache is None:
                aspect_ratio = (extent[1] - extent[0]) / max(extent[3] - extent[2], 1e-6)
                fig_h = 18.0
                fig_w = max(12.0, min(26.0, fig_h * aspect_ratio))
                off_fig = plt.figure(figsize=(fig_w, fig_h), dpi=300)
                off_ax = off_fig.add_axes([0, 0, 1, 1])
                off_ax.set_xlim(extent[0], extent[1])
                off_ax.set_ylim(extent[2], extent[3])
                off_ax.axis('off')

                for kind, polys in poly_groups.items():
                    if polys:
                        fc, ec = poly_styles[kind]
                        pc = PolyCollection(polys, facecolors=fc, edgecolors=ec, linewidths=0.4, alpha=0.75, zorder=0)
                        off_ax.add_collection(pc)

                for cat, segs in groups.items():
                    if segs:
                        color, lw, ls = styles[cat]
                        lc = LineCollection(segs, colors=color, linewidths=lw * 0.45, linestyles=ls, zorder=1)
                        off_ax.add_collection(lc)

                off_fig.canvas.draw()
                self._raster_cache = np.asarray(off_fig.canvas.buffer_rgba()).copy()
                plt.close(off_fig)

            im = self.ax.imshow(
                self._raster_cache, extent=extent, aspect='equal', origin='upper',
                interpolation='bilinear', zorder=1
            )
            self._base_artists.append(im)
        else:
            for kind, polys in poly_groups.items():
                if polys:
                    fc, ec = poly_styles[kind]
                    pc = PolyCollection(
                        polys, facecolors=fc, edgecolors=ec,
                        linewidths=0.4 * self.ui_scale, alpha=0.75, zorder=0, rasterized=True
                    )
                    self.ax.add_collection(pc)
                    self._base_artists.append(pc)

            for cat, segs in groups.items():
                if segs:
                    color, lw, ls = styles[cat]
                    lc = LineCollection(
                        segs, colors=color, linewidths=lw * self.ui_scale,
                        linestyles=ls, zorder=1, rasterized=True
                    )
                    self.ax.add_collection(lc)
                    self._base_artists.append(lc)

        for p in self.graph.places:
            marker = '^' if p['type'] == 'peak' else 'o'
            sc = self.ax.scatter(p['lon'], p['lat'], s=16 * (self.ui_scale ** 2), color='#2c3e50', marker=marker, zorder=2)
            tx = self.ax.text(
                p['lon'], p['lat'], f" {p['name']}",
                fontsize=7.5 * self.ui_scale, color='#1a252f', fontweight='bold',
                bbox=dict(boxstyle='round,pad=0.12', facecolor='white', alpha=0.75, edgecolor='none'),
                clip_on=True,
                zorder=3
            )
            tx.get_bbox_patch().set_clip_box(self.ax.bbox)
            self._base_artists.extend([sc, tx])

        return extent

    def _draw_base_map(self):
        extent = self._render_base_layer()
        if extent:
            self.ax.set_xlim(extent[0], extent[1])
            self.ax.set_ylim(extent[2], extent[3])

        if self.orig_pts:
            orig_lats = [p[0] for p in self.orig_pts]
            orig_lons = [p[1] for p in self.orig_pts]
            self.orig_line, = self.ax.plot(
                orig_lons, orig_lats,
                color='#e74c3c', linewidth=2.0 * self.ui_scale, linestyle='--', alpha=0.85,
                zorder=4, label='Original GPX'
            )

        self.track_line, = self.ax.plot(
            [], [], color='#0077cc', linewidth=ROUTE_LINEWIDTH * self.ui_scale, linestyle='-', alpha=ALPHA_ROUTE,
            solid_capstyle='round', solid_joinstyle='round',
            zorder=5, label='Routed Track'
        )
        from matplotlib.path import Path

        theta = np.linspace(-np.pi / 2.0, np.pi / 2.0, 25)
        verts = 0.5 * np.vstack(
            [np.column_stack([np.cos(theta), np.sin(theta)]), [0.0, -1.0]]
        )
        codes = (
            [Path.MOVETO] + [Path.LINETO] * (len(theta) - 1) + [Path.CLOSEPOLY]
        )
        self._half_circle_path = Path(verts, codes)
        self.mid_scatter = self.ax.scatter(
            [],
            [],
            color='#00a8ff',
            s=28 * (self.ui_scale**2),
            zorder=6,
            label='Control Points',
        )
        self.start_scatter = self.ax.scatter(
            [],
            [],
            color='#2ecc71',
            s=90 * (self.ui_scale**2),
            edgecolors='black',
            zorder=7,
            label='Start',
        )
        self.end_scatter = self.ax.scatter(
            [],
            [],
            color='#e74c3c',
            s=90 * (self.ui_scale**2),
            edgecolors='black',
            zorder=8,
            label='Finish',
        )
        self.ax.legend(loc='upper right', fontsize=8 * self.ui_scale)

    def _reload_track_into_ui(
        self, track_pts, out_path, track_name, track_desc, track_color,
        control_data=None, gpx_links=None, trk_links=None, skip_autoroute=False
    ):
        if self.graph.osm_file and track_pts and not self.graph.covers_points(track_pts):
            lats = [p[0] for p in track_pts]
            lons = [p[1] for p in track_pts]
            margin = 0.03
            bbox = (min(lats) - margin, min(lons) - margin, max(lats) + margin, max(lons) + margin)
            self.ax.set_title("Cropping and loading OSM area...", color="#2980b9", fontsize=10 * self.ui_scale)
            self.fig.canvas.draw()
            self.graph = MapGraph(self.graph.osm_file, bbox)
            self._raster_cache = None

        extent = self._render_base_layer()
        if extent:
            self.ax.set_xlim(extent[0], extent[1])
            self.ax.set_ylim(extent[2], extent[3])
        elif track_pts:
            lats = [p[0] for p in track_pts]
            lons = [p[1] for p in track_pts]
            self.ax.set_xlim(min(lons) - 0.01, max(lons) + 0.01)
            self.ax.set_ylim(min(lats) - 0.01, max(lats) + 0.01)

        if self.orig_line is not None:
            try:
                self.orig_line.remove()
            except Exception:
                pass
            self.orig_line = None

        temp = GPXEditor(
            self.graph, track_pts, out_path, headless=True,
            track_name=track_name, track_desc=track_desc, track_color=track_color,
            control_data=control_data, gpx_links=gpx_links, trk_links=trk_links,
            skip_autoroute=skip_autoroute
        )
        self.output_path = temp.output_path
        self.track_name = temp.track_name
        self.track_desc = temp.track_desc
        self.track_color = temp.track_color
        self.gpx_links = temp.gpx_links
        self.trk_links = temp.trk_links
        self.orig_pts = temp.orig_pts
        self.control_pts = temp.control_pts
        self.control_nids = temp.control_nids
        self.control_routed = temp.control_routed
        self.segment_paths = temp.segment_paths
        self.points = temp.points
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.manual_mode = (len(track_pts) == 0)

        if self.orig_pts:
            orig_lats = [p[0] for p in self.orig_pts]
            orig_lons = [p[1] for p in self.orig_pts]
            self.orig_line, = self.ax.plot(
                orig_lons, orig_lats,
                color='#e74c3c', linewidth=2.0 * self.ui_scale, linestyle='--', alpha=0.85,
                zorder=4, label='Original GPX'
            )

        self.ax.legend(loc='upper right', fontsize=8 * self.ui_scale)
        self.ax.set_title(self.default_title, color="black", fontweight="normal", fontsize=10 * self.ui_scale)
        self._update_track_plot(fast=False)
        self._update_window_title()

    def on_load_osm(self, event=None):
        chosen = filedialog.askopenfilename(
            title="Select local OSM map (.osm or .osm.pbf)",
            filetypes=[("OSM Maps", "*.osm *.osm.pbf *.pbf"), ("All Files", "*.*")]
        )
        if not chosen:
            return
        if self.points:
            lats = [p[0] for p in self.points]
            lons = [p[1] for p in self.points]
            margin = 0.03
            bbox = (min(lats) - margin, min(lons) - margin, max(lats) + margin, max(lons) + margin)
        else:
            bbox = (-90.0, -180.0, 90.0, 180.0)

        self.ax.set_title("Loading OSM map...", color="#2980b9", fontsize=10 * self.ui_scale)
        self.fig.canvas.draw()
        self.graph = MapGraph(chosen, bbox)
        if self.control_pts and self.graph.nodes:
            for idx_c, (pt_c, r_flag) in enumerate(zip(self.control_pts, self.control_routed)):
                if r_flag:
                    _, nid_c = self.graph.snap(pt_c[0], pt_c[1], max_dist_m=35.0)
                    self.control_nids[idx_c] = nid_c

        if getattr(self, "file_menu", None) is not None and self.graph.nodes:
            for lbl in ("Load GPX (Auto-Routing)...", "Load GPX Routed (Edit)...", "Close GPX"):
                try:
                    self.file_menu.entryconfig(lbl, state="normal")
                except Exception:
                    pass
        if not self.points:
            base, _ = os.path.splitext(chosen)
            self.output_path = f"{base}_new_track.gpx"
        self._raster_cache = None
        extent = self._render_base_layer()
        if extent:
            self.ax.set_xlim(extent[0], extent[1])
            self.ax.set_ylim(extent[2], extent[3])
        self.ax.set_title(self.default_title, color="black", fontweight="normal", fontsize=10 * self.ui_scale)
        self.fig.canvas.draw_idle()
        self._update_window_title()

    def on_load_gpx(self, skip_autoroute=False):
        if not self.graph.nodes:
            messagebox.showwarning(
                "No OSM Map Loaded",
                "Please load a local OSM map (.osm / .osm.pbf) first from File -> Load OSM...",
            )
            return
        title_dlg = "Load GPX Routed (Edit)" if skip_autoroute else "Load GPX (Auto-Routing)"
        chosen = filedialog.askopenfilename(
            title=title_dlg,
            filetypes=[("GPX Files", "*.gpx"), ("All Files", "*.*")]
        )
        if not chosen:
            return
        try:
            track_pts, t_name, t_desc, t_color, ctrl_data, g_links, t_links = load_gpx_data(chosen)
        except Exception as exc:
            messagebox.showerror(
                "GPX Read Error",
                f"Unable to read GPX file (empty file or invalid XML):\n{chosen}\n\nDetails: {exc}",
            )
            return
        if not track_pts:
            messagebox.showwarning("Empty GPX", "No track points found in the selected GPX file.")
            return
        if skip_autoroute:
            out_path = chosen
        else:
            base, ext = os.path.splitext(chosen)
            out_path = f"{base}_osm{ext}"
        self._reload_track_into_ui(
            track_pts, out_path, t_name, t_desc, t_color,
            control_data=ctrl_data, gpx_links=g_links, trk_links=t_links,
            skip_autoroute=skip_autoroute
        )

    def on_load_original_gpx(self, gpx_file=None):
        if not gpx_file:
            chosen = filedialog.askopenfilename(
                title="Load Original GPX (Reference Overlay)",
                filetypes=[("GPX Files", "*.gpx"), ("All Files", "*.*")]
            )
            if not chosen:
                return
            gpx_file = chosen

        try:
            ref_pts, _, _, _, _, _, _ = load_gpx_data(gpx_file)
        except Exception as exc:
            messagebox.showerror(
                "GPX Read Error",
                f"Unable to read GPX file (empty file or invalid XML):\n{gpx_file}\n\nDetails: {exc}",
            )
            return

        if not ref_pts:
            messagebox.showwarning("Empty GPX", "No track points found in the selected GPX file.")
            return

        self.orig_pts = list(ref_pts)
        if self.orig_line is not None:
            try:
                self.orig_line.remove()
            except Exception:
                pass
            self.orig_line = None

        orig_lats = [p[0] for p in self.orig_pts]
        orig_lons = [p[1] for p in self.orig_pts]
        self.orig_line, = self.ax.plot(
            orig_lons, orig_lats,
            color='#e74c3c', linewidth=2.0 * self.ui_scale, linestyle='--', alpha=0.85,
            zorder=4, label='Original GPX'
        )

        if not self.graph.nodes and not self.points:
            self.ax.set_xlim(min(orig_lons) - 0.01, max(orig_lons) + 0.01)
            self.ax.set_ylim(min(orig_lats) - 0.01, max(orig_lats) + 0.01)

        self.ax.legend(loc='upper right', fontsize=8 * self.ui_scale)
        self.fig.canvas.draw_idle()

    def on_close_gpx(self):
        if self.orig_line is not None:
            try:
                self.orig_line.remove()
            except Exception:
                pass
            self.orig_line = None

        self.orig_pts = list()
        self.control_pts = list()
        self.control_nids = list()
        self.control_routed = list()
        self.segment_paths = list()
        self.points = list()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.dragging_idx = None
        self._bg_cache = None
        self.manual_mode = True
        self.track_name = ""
        self.track_desc = ""
        self.track_color = ""
        self.gpx_links = list()
        self.trk_links = list()
        if self.graph.osm_file:
            base, _ = os.path.splitext(self.graph.osm_file)
            self.output_path = f"{base}_new_track.gpx"
        else:
            self.output_path = "new_track.gpx"

        self.ax.legend(loc='upper right', fontsize=8 * self.ui_scale)
        self.ax.set_title(self.default_title, color="black", fontweight="normal", fontsize=10 * self.ui_scale)
        self._update_track_plot(fast=False)
        self._update_window_title()

    def _add_missing_nodes(self):
        if len(self.control_pts) < 2 or not self.graph.nodes:
            return 0
        self._save_state()

        new_pts = []
        new_nids = []
        new_routed = []
        new_segs = []
        added_count = 0

        for i in range(len(self.control_pts) - 1):
            seg = self.segment_paths[i] if i < len(self.segment_paths) else self._compute_segment(i)
            u_pt = self.control_pts[i]
            u_nid = self.control_nids[i]
            is_routed_seg = self.control_routed[i + 1]

            new_pts.append(u_pt)
            new_nids.append(u_nid)
            new_routed.append(self.control_routed[i])

            if is_routed_seg and len(seg) > 2:
                curr_sub = [seg[0]]
                acc_dist = 0.0
                for k in range(1, len(seg) - 1):
                    pt_k = seg[k]
                    curr_sub.append(pt_k)
                    acc_dist += haversine(seg[k - 1][0], seg[k - 1][1], pt_k[0], pt_k[1])

                    if acc_dist >= 5.0:
                        _, nid_k = self.graph.snap(pt_k[0], pt_k[1], max_dist_m=15.0)
                        is_junction = (nid_k is not None and len(self.graph.adj.get(nid_k, [])) > 2)
                        if is_junction:
                            new_pts.append(pt_k)
                            new_nids.append(nid_k)
                            new_routed.append(True)
                            new_segs.append(curr_sub)
                            curr_sub = [pt_k]
                            acc_dist = 0.0
                            added_count += 1

                curr_sub.append(seg[-1])
                new_segs.append(curr_sub)
            else:
                new_segs.append(list(seg))

        new_pts.append(self.control_pts[-1])
        new_nids.append(self.control_nids[-1])
        new_routed.append(self.control_routed[-1])

        if added_count > 0:
            self.control_pts = new_pts
            self.control_nids = new_nids
            self.control_routed = new_routed
            self.segment_paths = new_segs
            self._rebuild_full_track(recompute_all=False)
            self._update_track_plot(fast=False)
        else:
            self.undo_stack.pop()
        return added_count

    def _recompute_all_nodes(self):
        if len(self.points) < 2 or not self.graph.nodes:
            return 0
        self._save_state()
        temp = GPXEditor(
            self.graph, self.points, self.output_path, headless=True,
            track_name=self.track_name, track_desc=self.track_desc, track_color=self.track_color,
            gpx_links=self.gpx_links, trk_links=self.trk_links, skip_autoroute=False
        )
        self.control_pts = temp.control_pts
        self.control_nids = temp.control_nids
        self.control_routed = temp.control_routed
        self.segment_paths = temp.segment_paths
        self.points = temp.points
        self._update_track_plot(fast=False)
        return len(self.control_pts)

    def on_save(self, event):
        new_path, new_name, new_desc, new_color, add_nodes, all_nodes = prompt_gpx_metadata(
            init_path=self.output_path,
            init_name=self.track_name,
            init_desc=self.track_desc,
            init_color=self.track_color,
            ask_filename=True,
            default_add_nodes=True,
        )
        if new_name is None:
            return
        if new_path:
            self.output_path = new_path
        self.track_name = new_name
        self.track_desc = new_desc
        self.track_color = new_color

        extra_msg = ""
        if all_nodes:
            tot = self._recompute_all_nodes()
            extra_msg = f" (auto-routing: {tot} nodes)"
        elif add_nodes:
            added = self._add_missing_nodes()
            if added > 0:
                extra_msg = f" (+{added} junction nodes)"

        try:
            save_gpx(
                self.points,
                self.output_path,
                name=self.track_name,
                desc=self.track_desc,
                color=self.track_color,
                control_pts=self.control_pts,
                control_nids=self.control_nids,
                control_routed=self.control_routed,
                gpx_links=self.gpx_links,
                trk_links=self.trk_links,
            )
        except OSError as exc:
            messagebox.showerror(
                "Save Error",
                f"Unable to save GPX file to:\n{self.output_path}\n\nDetails: {exc}",
            )
            return

        self.ax.set_title(
            f"Saved to {os.path.basename(self.output_path)}{extra_msg}!",
            color="green",
            fontsize=11 * self.ui_scale,
        )
        self.fig.canvas.draw_idle()
        self._update_window_title()
def load_gpx_data(gpx_file):
    with open(gpx_file, 'r', encoding='utf-8') as f:
        gpx = gpxpy.parse(f)
    pts = list()
    name = ""
    desc = ""
    color = ""
    control_data = list()
    gpx_links = list(gpx.link) if getattr(gpx, "link", None) else list()
    trk_links = list()

    for track in gpx.tracks:
        if not name and track.name:
            name = track.name.strip()
        if not desc and track.description:
            desc = track.description.strip()
        if not trk_links and getattr(track, "link", None):
            trk_links = list(track.link)
        if track.extensions:
            for ext in track.extensions:
                for elem in ext.iter():
                    tag_clean = elem.tag.split("}")[-1].lower()
                    if not color and tag_clean in ("displaycolor", "color") and elem.text:
                        color = elem.text.strip()
                    elif tag_clean == "controlpoints" and elem.text and not control_data:
                        for item in elem.text.strip().split(";"):
                            parts = item.strip().split(",")
                            if len(parts) >= 3:
                                lat_v = float(parts[0])
                                lon_v = float(parts[1])
                                routed_v = (parts[2] == "1")
                                control_data.append(((lat_v, lon_v), None, routed_v))
        for segment in track.segments:
            for p in segment.points:
                pts.append((p.latitude, p.longitude))

    if not pts:
        for route in gpx.routes:
            if not name and route.name:
                name = route.name.strip()
            if not desc and route.description:
                desc = route.description.strip()
            for p in route.points:
                pts.append((p.latitude, p.longitude))

    if not name and gpx.name:
        name = gpx.name.strip()
    if not desc and gpx.description:
        desc = gpx.description.strip()

    return pts, name, desc, color, control_data, gpx_links, trk_links


def save_gpx(
    points, output_path, name="", desc="", color="",
    control_pts=None, control_nids=None, control_routed=None,
    gpx_links=None, trk_links=None
):
    gpx = gpxpy.gpx.GPX()
    gpx.creator = f"{APP_NAME} {APP_VERSION}"
    if name:
        gpx.name = name
    if desc:
        gpx.description = desc
    if gpx_links:
        gpx.link = list(gpx_links)

    gpx_track = gpxpy.gpx.GPXTrack()
    if name:
        gpx_track.name = name
    if desc:
        gpx_track.description = desc
    if trk_links:
        gpx_track.link = list(trk_links)

    if color:
        gpx.nsmap["gpxx"] = GPXX_NS
        ext_root = ET.Element(f"{{{GPXX_NS}}}TrackExtension")
        disp_color = ET.SubElement(ext_root, f"{{{GPXX_NS}}}DisplayColor")
        disp_color.text = color
        gpx_track.extensions.append(ext_root)

    if control_pts and control_routed:
        gpx.nsmap["gpxed"] = GPXED_NS
        ed_root = ET.Element(f"{{{GPXED_NS}}}TrackEditorExtension")
        ver_el = ET.SubElement(ed_root, f"{{{GPXED_NS}}}Version")
        ver_el.text = APP_VERSION
        cp_el = ET.SubElement(ed_root, f"{{{GPXED_NS}}}ControlPoints")
        entries = list()
        for pt, r_flag in zip(control_pts, control_routed):
            r_str = "1" if r_flag else "0"
            entries.append(f"{pt[0]:.7f},{pt[1]:.7f},{r_str}")
        cp_el.text = ";".join(entries)
        gpx_track.extensions.append(ed_root)

    gpx.tracks.append(gpx_track)

    gpx_segment = gpxpy.gpx.GPXTrackSegment()
    gpx_track.segments.append(gpx_segment)

    for lat, lon in points:
        gpx_segment.points.append(gpxpy.gpx.GPXTrackPoint(lat, lon))

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(gpx.to_xml())
    print(f"Track successfully saved to: {output_path}")
def main():
    valid_colors = [c for c in GARMIN_COLORS if c]
    parser = argparse.ArgumentParser(
        prog="gpx_editor",
        description=f"{APP_NAME} {APP_VERSION} - Interactive & batch GPX track auto-router and editor on local OSM data.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument('-help', action='help', help="Show this help message and exit")
    parser.add_argument('-v', '-version', action='version', version=f"{APP_NAME} {APP_VERSION}",
                        help="Show program version and exit")
    parser.add_argument('-inosm', required=False, default=None,
                        help="Optional path to local OpenStreetMap file (.osm / .osm.pbf)")
    parser.add_argument('-track', required=False, default=None,
                        help="Optional path to input GPX track (.gpx)")
    parser.add_argument('-origtrack', required=False, default=None,
                        help="Optional path to original reference GPX track to display in dashed red (GUI mode only)")
    parser.add_argument('-outtrack', required=False, default=None,
                        help="Headless batch mode: auto-route and save GPX directly without opening GUI")
    parser.add_argument('-color', required=False, default=None,
                        help=f"Garmin track color (e.g. {', '.join(valid_colors)})")
    args = parser.parse_args()

    cli_color = None
    if args.color is not None:
        if args.color.strip() == "":
            cli_color = ""
        else:
            matched = next((c for c in valid_colors if c.lower() == args.color.strip().lower()), None)
            if matched is None:
                parser.error(f"argument -color: invalid color '{args.color}'. Allowed values: {', '.join(valid_colors)}")
            cli_color = matched

    if args.inosm and not os.path.exists(args.inosm):
        sys.exit(f"Error: OSM file not found: {args.inosm}")

    if args.track:
        if not os.path.exists(args.track):
            sys.exit(f"Error: GPX file not found: {args.track}")
        track_pts, track_name, track_desc, track_color, control_data, gpx_links, trk_links = load_gpx_data(args.track)
        if not track_pts:
            sys.exit("Error: no track points found in GPX file.")
        lats = [p[0] for p in track_pts]
        lons = [p[1] for p in track_pts]
        margin = 0.03
        bbox = (min(lats) - margin, min(lons) - margin, max(lats) + margin, max(lons) + margin)
    else:
        track_pts = list()
        track_name = ""
        track_desc = ""
        track_color = ""
        control_data = list()
        gpx_links = list()
        trk_links = list()
        bbox = (-90.0, -180.0, 90.0, 180.0)

    if cli_color is not None:
        track_color = cli_color
        if track_color:
            print(f"Setting track color to {track_color}")
        else:
            print("Clearing track color")

    map_graph = MapGraph(args.inosm, bbox) if args.inosm else MapGraph()

    if args.outtrack:
        if not track_pts or not args.inosm:
            sys.exit("Error: -outtrack requires both -inosm and -track.")
        editor = GPXEditor(
            map_graph, track_pts, args.outtrack,
            headless=True, track_name=track_name, track_desc=track_desc, track_color=track_color,
            gpx_links=gpx_links, trk_links=trk_links
        )
        out_name = track_name or os.path.splitext(os.path.basename(args.outtrack))[0].replace("_", " ")
        save_gpx(
            editor.points, args.outtrack, name=out_name, desc=track_desc, color=track_color,
            control_pts=editor.control_pts, control_nids=editor.control_nids,
            control_routed=editor.control_routed, gpx_links=gpx_links, trk_links=trk_links
        )
    else:
        has_ed = bool(control_data)
        if args.track:
            if has_ed:
                output_gpx = args.track
            else:
                base, ext = os.path.splitext(args.track)
                output_gpx = f"{base}_osm{ext}"
        elif args.inosm:
            base, _ = os.path.splitext(args.inosm)
            output_gpx = f"{base}_new_track.gpx"
        else:
            output_gpx = "new_track.gpx"
        editor = GPXEditor(
            map_graph, track_pts, output_gpx,
            headless=False, track_name=track_name, track_desc=track_desc, track_color=track_color,
            control_data=control_data, gpx_links=gpx_links, trk_links=trk_links,
            skip_autoroute=has_ed
        )
        if args.origtrack:
            if not os.path.exists(args.origtrack):
                sys.exit(f"Error: Original GPX file not found: {args.origtrack}")
            editor.on_load_original_gpx(args.origtrack)
        plt.show()

if __name__ == '__main__':
    main()