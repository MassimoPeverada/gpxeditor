<p align="center">
  <img src="assets/gpx_editor.jpg" alt="OSM GPX Router banner" width="100%">
</p>

# OSM GPX Router (`gpx_editor`)

**Interactive & Batch GPX Track Auto-Router and Topological Editor on Local OpenStreetMap Data**

Utility by **Massimo Peverada** to snap, auto-route, create, and edit GPX tracks directly on local OpenStreetMap files (`.osm` / `.osm.pbf`) without external web APIs. Designed as a companion tool to [`osm2topopdf`](https://github.com/MassimoPeverada/osm2topopdf) and developed in Python with the help of Gemini.

Released under the **GNU General Public License v3.0 (GPLv3)**.

---

## Features

- **Offline Map-Matching & Auto-Routing (Dynamic Programming):** Automatically snaps raw GPS recordings to the local OpenStreetMap road/trail network using a `cKDTree` spatial index and a shortest-path Dynamic Programming solver that balances proximity and segment length, filtering out minor GPS jitter and dead-end loops (`< 35 m`).
- **Topological Junction Anchoring:** Automatically places control nodes at real road/trail intersections (`degree > 2`), locking the routed path onto the chosen roads and trails so it never takes unintended shortcuts when reopened or edited.
- **Coordinate-Only Control Point Persistence (`<gpxed:ControlPoints>`):** Saves control points inside GPX `<extensions>` using high-precision WGS 84 coordinates (`lat,lon,routed` at 7 decimal places) without relying on internal OSM node IDs—ensuring full compatibility across clipped OSM sections (such as `osm2topopdf -fast2bound` outputs with renumbered IDs) and full regional Geofabrik `.osm.pbf` extracts.
- **Hybrid `Routing` & `P2P` (Point-to-Point) Editing:** Toggle between network-snapped routing (`Mode: Routing`, 50 m snap radius) and free off-trail straight-line segments (`Mode: P2P`) at any point along the same track.
- **Interactive Visual Editor with Reference Overlay:**
  - Displays the original GPX track as a dashed red reference line beneath the semi-transparent blue routed track (`ALPHA_ROUTE = 0.42`) so any deviation is immediately visible.
  - Drag control points (`Move: ON`) with automatic duplicate merging when dropping one node onto another, double-click to insert deviations, right-click to delete nodes, and full `Undo` / `Redo` history.
  - Switch between fast high-DPI pre-rendered **Raster** base map (`300 DPI` cached) and native **Vector** rendering (`Map: Raster` / `Map: Vector`).
- **Smart Save Options (`Add missing nodes` & `Add all nodes`):** Set track `Name`, `Description`, and Garmin `<gpxx:DisplayColor>`, with one-click checkboxes to lock intermediate junctions (`Add missing nodes`) or re-run full auto-routing before saving (`Add all nodes`).
- **Headless / Batch CLI Mode (`-outtrack`):** Process and auto-route GPX tracks directly from the command line or `.bat` / shell scripts without opening the GUI.
- **Cross-Platform & HiDPI / 4K Ready:** Forces Matplotlib's `TkAgg` backend (avoiding Qt/QGIS backend conflicts) with dynamic pixel-based UI scaling across Windows, Linux, macOS, and Raspberry Pi 5 displays.

---

## Installation

### Running from Python Source (Windows, Linux, macOS & Raspberry Pi 5)

Requires **Python 3.10 or higher** (tested on Python 3.12 / 3.13).

1. **Download the repository:**
   * **ZIP download (no Git required):** Click the green **Code** button at the top of the GitHub page -> **Download ZIP**, extract it to a local folder (e.g., `C:\gpxeditor` or `~/gpxeditor`), and open a terminal inside that folder.
   * **Using Git:**
     ```bash
     git clone https://github.com/MassimoPeverada/gpxeditor.git
     cd gpxeditor
     ```

2. *(Recommended)* **Create and activate a virtual environment:**
   * **Windows (Command Prompt):**
     ```cmd
     python -m venv venv
     venv\Scripts\activate
     ```
   * **Linux / macOS / Raspberry Pi OS:**
     ```bash
     python3 -m venv venv
     source venv/bin/activate
     ```
     *(Note for Debian/Ubuntu/Mint/Raspberry Pi OS: ensure Tkinter and venv are installed via `sudo apt update && sudo apt install python3-tk python3-venv python3-pip`.)*

3. **Install the required Python libraries:**
   ```bash
   pip install osmium gpxpy numpy scipy matplotlib shapely
   ```

> [!TIP]
> **Running directly without activating `venv`:** You can invoke the virtual environment's Python interpreter directly inside `.bat` scripts or shell aliases:
> * **Windows:** `<venv_dir>\Scripts\python gpx_editor.py ...`
> * **Linux / macOS:** `<venv_dir>/bin/python gpx_editor.py ...`

---

## Quick Start

*(Note: On Linux/macOS, replace `python` with `python3` if you are not running inside an activated virtual environment.)*

### 1. Launch the interactive GUI (load maps and tracks from the `File` menu)
```bash
python gpx_editor.py
```

### 2. Open a local `.osm` / `.osm.pbf` map and auto-route a raw GPX track
```bash
python gpx_editor.py -inosm area.osm -track raw_hike.gpx
```

### 3. Reopen a previously saved routed GPX track for manual editing
```bash
python gpx_editor.py -inosm area.osm -track raw_hike_osm.gpx
```

### 4. Batch / Headless auto-routing (`-outtrack`) with Garmin track color
```bash
python gpx_editor.py -inosm region-latest.osm.pbf -track raw_hike.gpx -outtrack routed_hike.gpx -color DarkBlue
```

---

> [!TIP]
> **Generate Topographic Georeferenced PDF Maps from Your Routed GPX Tracks:**
> Once your track is snapped and saved, you can use [**osm2topopdf**](https://github.com/MassimoPeverada/osm2topopdf) (a companion offline cartographic PDF generator) to render your GPX routes (including Garmin `<gpxx:DisplayColor>`) over OpenStreetMap features and DTM contour lines into a printable, georeferenced topographic PDF map.

---

> [!WARNING]
> **Routing Behavior & Safe Usage Guidelines:**
> * **Do Not Plan Unknown Routes From Scratch:** This tool should **not** be used to manually design brand-new itineraries in unfamiliar terrain; manual drawing (`Close GPX`) is intended only for reconstructing routes that are already known and verified as safe.
> * **Access Restrictions, One-Ways & Trail Difficulty:** The auto-router builds an undirected graph of available roads, tracks, and paths (excluding only motorways and roads under construction, which are inaccessible on foot or by bicycle) and selects the shortest path matching your GPS recording. It **does not enforce one-way streets (`oneway`), private or restricted access tags (`access=private`, `foot=no`, `bicycle=no`), or hiking/MTB difficulty ratings (`sac_scale`, `mtb:scale`)**.
> * **Unmapped Trails & Off-Trail Sections:** If your original recording includes **trails or shortcuts not yet mapped in OpenStreetMap**, automatic routing (`Load GPX (Auto-Routing)` or `-outtrack`) will detour onto the nearest mapped ways whenever they lie within **`55 m`** of the original track (configurable via `SNAP_MAX_DIST_M` in `gpx_editor.py`; beyond this distance, unmapped GPX segments are preserved as direct connections).
> * **Always Inspect Visually:** Review the output in the GUI against the dashed red reference track and adjust any discrepant segments manually (using **`Mode: Routing`** to force specific roads/trails or **`Mode: P2P`** for unmapped sections).

---

## Command-Line Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `-inosm <file>` | *(none)* | Optional path to local OpenStreetMap file (`.osm` or `.osm.pbf`). Automatically cropped to a `0.03°` margin around `-track` when provided. |
| `-track <file>` | *(none)* | Optional path to input `.gpx` file. If it contains `<gpxed:ControlPoints>` metadata, it opens directly in edit mode without re-running auto-routing. |
| `-origtrack <file>` | *(none)* | Optional path to original reference `.gpx` track to overlay as a dashed red line beneath the active track (interactive GUI mode only). |
| `-outtrack <file>` | *(none)* | Headless batch mode: auto-routes `-track` on `-inosm` and saves the output `.gpx` directly without opening the GUI. |
| `-color <name>` | *(from GPX)* | Sets or clears (`""`) Garmin `<gpxx:DisplayColor>` (`Black`, `DarkRed`, `DarkGreen`, `DarkYellow`, `DarkBlue`, `DarkMagenta`, `DarkCyan`, `LightGray`, `DarkGray`, `Red`, `Green`, `Yellow`, `Blue`, `Magenta`, `Cyan`, `White`). |
| `-v`, `-version` | — | Prints program version and exits. |
| `-help` | — | Shows command-line help message and exits. |

---

## Interactive GUI Guide

<p align="center">
  <img src="assets/screenshot_gui.png" alt="OSM GPX Router Interactive GUI" width="100%">
</p>

### Menu Bar (`File` / `File ▾`)
- **Load OSM...**: Loads a local `.osm` or `.osm.pbf` map file (automatically snapping any already-loaded control points to the new map).
- **Load GPX (Auto-Routing)...**: Imports a raw GPX track, runs the Dynamic Programming map-matcher, places control points at all intermediate junctions, and sets output filename to `<name>_osm.gpx`.
- **Load GPX Routed (Edit)...**: Opens an existing routed GPX file preserving its exact saved geometry and control points without recalculating segments.
- **Load Original GPX...**: Overlays any raw GPX track as a dashed red reference line beneath the active routed track for visual inspection without altering control points.
- **Close GPX**: Clears the active track from the canvas so you can draw a brand-new route from scratch.
- **Save GPX...**: Opens the save dialog with metadata and node-locking options.

### Bottom Toolbar Controls
- **`Map: Raster` / `Map: Vector`**: Toggles between the fast pre-rendered 300 DPI raster base map (recommended for smooth panning/zooming) and direct vector rendering.
- **`Mode: Routing` / `Mode: P2P`**:
  - **`Mode: Routing`**: Snaps inserted or dragged points to the nearest OSM node within `50 m` and routes along the network.
  - **`Mode: P2P`**: Places points at exact cursor coordinates without snapping, creating straight off-trail segments locked against auto-routing.
- **`Move: OFF` / `Move: ON`**: Enables dragging existing control points. Dropping an intermediate control point onto (or within `3 m` of) another node merges them into one, whereas overlapping `Start` and `Finish` closes a loop track with a split green/red marker (preferring `Finish` when dragged again).
- **`Undo` / `Redo`**: Full `Undo` and `Redo` stack for all point insertions, moves, merges, and deletions.
- **`Save GPX`**: Opens the save confirmation dialog.

### Mouse Actions on Map Canvas
- **Double Left-Click**: Appends a new point (when drawing from scratch) or inserts a deviation along the nearest track segment.
- **Left-Click & Drag** *(with `Move: ON`)*: Moves an existing control point and recalculates only its two adjacent segments.
- **Right-Click on a Control Point**: Deletes the control point and reconnects the adjacent segments.

> [!NOTE]
> **Matplotlib Navigation Toolbar:** Zoom and Pan tools are located on the bottom-left bar. Make sure both Zoom and Pan are toggled off before inserting or dragging track points (a red warning banner will appear in the title bar if a navigation tool is still active).

### Save Dialog Options
- **File GPX to save**: Output `.gpx` path (with `Browse...` file picker).
- **Track name (required)**: Written to `<gpx><name>` and `<trk><name>`.
- **Description / Copyright (optional)**: Written to `<gpx><desc>` and `<trk><desc>`.
- **Garmin Track Color (optional)**: Embedded as `<gpxx:DisplayColor>` for Garmin devices and `osm2topopdf -trackcolor yes`.
- **`Add missing nodes (locks all intermediate junctions)`** *(checked by default)*: Scans all routed segments along the current track and inserts control points at every intermediate OSM junction (`degree > 2`) without altering the existing path—preventing future accidental shortcuts when the file is reopened.
- **`Add all nodes (re-runs auto-routing before saving)`** *(unchecked by default)*: Re-runs full Dynamic Programming auto-routing across the entire track before saving, snapping all segments back to the OSM network.

---

## GPX Extensions Format

`OSM GPX Router` stores editor state inside standard GPX `<extensions>` on `<trk>` so files remain 100% compliant with Garmin devices, GPS apps, and `osm2topopdf`:

```xml
<extensions>
  <gpxx:TrackExtension>
    <gpxx:DisplayColor>DarkBlue</gpxx:DisplayColor>
  </gpxx:TrackExtension>
  <gpxed:TrackEditorExtension>
    <gpxed:Version>v0.2-beta</gpxed:Version>
    <gpxed:ControlPoints>45.2841230,7.1456780,1;45.2859012,7.1482345,1;45.2870045,7.1501120,0</gpxed:ControlPoints>
  </gpxed:TrackEditorExtension>
</extensions>
```

Each semicolon-separated entry in `<gpxed:ControlPoints>` stores `latitude,longitude,routed_flag` (`1` = snapped/routed on OSM network, `0` = locked P2P coordinate).

---

## Integration Workflow with `osm2topopdf`

1. **Extract a local OSM area** from a regional `.osm.pbf` file using `osm2topopdf`:
   ```bash
   python osm2topopdf.py -track raw_track.gpx -inosm italy-nord-ovest-latest.osm.pbf -outosm area.osm -fast2bound -outosmonly
   ```

2. **Snap, clean, and refine the GPX track** on `area.osm` with `gpx_editor`:
   ```bash
   python gpx_editor.py -inosm area.osm -track raw_track.gpx
   ```

3. **Generate the final georeferenced topographic PDF** using the routed GPX (including its `<gpxx:DisplayColor>`):
   ```bash
   python osm2topopdf.py -track raw_track_osm.gpx -outosm area.osm -dtm ./dtm_folder -trackcolor yes -outpdf final_map.pdf
   ```

---

## License & Data Attribution

- **Software:** Licensed under the GNU General Public License v3.0 (GPLv3).
- **OpenStreetMap Data:** Map features and routing networks come from OpenStreetMap (`© OpenStreetMap contributors`, licensed under the ODbL).

---

## Disclaimer

**Use this utility at your own risk.**  
This software is provided "as is", without warranty of any kind, express or implied, in accordance with the GNU General Public License v3.0 (GPLv3).

OSM GPX Router relies on crowd-sourced OpenStreetMap data, which may contain inaccuracies, missing trails, or outdated road conditions. **Do not rely solely on these maps for navigation, mountaineering, or outdoor safety.** Always verify routes on the ground and carry official cartography and proper navigation equipment. The author assumes no responsibility or liability for any accidents, injuries, damages, or losses resulting from the use of this software.

**No Affiliation:** `OSM GPX Router` is an independent open-source project and is not affiliated with, endorsed by, or sponsored by the OpenStreetMap Foundation (OSMF), Garmin Ltd., Google LLC, or the Free Software Foundation (FSF). All trademarks and registered trademarks are the property of their respective owners.

---

## Changelog

### v0.4-beta (2026-12-20)
- **Navigable Open Areas (Parking Lots & Pedestrian Squares):**
  - Added extraction and map rendering for parking areas (`amenity=parking`) and closed navigable areas (`area=yes`), generating direct straight-line interior chords between perimeter nodes (validated inside the polygon boundary) so auto-routing cuts cleanly from entry to exit without detouring or getting stuck.
- **Out-and-Back Trail Tip Preservation:**
  - Added sharp U-turn detection during GPX sampling and restricted short spur-loop pruning (`< 35 m`) strictly to actual network junctions (`degree > 2`), preventing the auto-router from truncating the far end of out-and-back hikes.
- **Closed-Loop Track Editing & Split Start/Finish Marker:**
  - Allowed `Start` and `Finish` control points to overlap (`< 3 m`) on closed-loop tracks without deleting either endpoint, displaying a split green/red circle marker when closed and prioritizing `Finish` when dragging or clicking overlapped endpoints.


### v0.3-beta (2026-12-19 — source only)
- **Reference GPX Overlay (`Load Original GPX...` & `-origtrack`):**
  - Added `File -> Load Original GPX...` menu action and `-origtrack <file>` CLI option (interactive GUI mode) to overlay any raw GPX track as a dashed red reference line beneath the active routed track without modifying control points or recalculating segments.
- **Automatic 4K / HiDPI Scaling & Global UI Multiplier:**
  - Automatically doubles line widths, control-point marker sizes, snap radius, and top info/legend fonts when the window width exceeds `2560 px` (`HIDPI_WIDTH_THRESHOLD` / `HIDPI_SCALE_FACTOR = 2.0`), plus a configurable `BASE_UI_SCALE` global multiplier for custom sizing across all displays.


### v0.2-beta (2026-12-18)
- **First public beta release:**
  - Offline Dynamic Programming map-matching and shortest-path routing (`cKDTree` + Dijkstra) on local `.osm` and `.osm.pbf` files.
  - Topological junction control-point placement (`degree > 2`) with coordinate-only `<gpxed:ControlPoints>` persistence (`lat,lon,routed`), independent of OSM node IDs.
  - Interactive `TkAgg` GUI with Raster/Vector map toggle, `Routing` / `P2P` modes, node dragging with automatic duplicate merging, `Undo`/`Redo`, and HiDPI/4K adaptive layout.
  - Save dialog with Garmin `DisplayColor` selector and `Add missing nodes` / `Add all nodes` options, plus `-outtrack` headless batch CLI mode.