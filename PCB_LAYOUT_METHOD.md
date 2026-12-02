# Scripted PCB layout and routing: how to do it

This is how the SELENO controller board was placed and routed, and how to reuse that method on a new project. The next one is the modular control deck: 10 different boards.

Read this first when starting a new board. The working reference code is in [SelenoController/v0.9/review/pcb_build/](SelenoController/v0.9/review/pcb_build/). It is still SELENO-specific: section 8 lists what to generalise before it can be reused.

---

## 1. The method in one paragraph

The layout is written as code, not drawn by hand. Parts are placed from a Python table. The critical copper (power loops, drivers, connectors) is written as exact polylines. A custom grid router does the rest: it is an A\* router that knows KiCad's clearance rules exactly and whose cost function is tuned to look like hand routing. The result goes into the board through `pcbnew`, then gets checked with `kicad-cli` DRC.

Because every step is a script, a change to the schematic or the placement means re-running a pipeline, not redoing the layout by hand. The look comes from three things:

1. Deliberate placement in logical blocks.
2. Hand-written copper wherever it matters.
3. A router that prefers 45° bends, one direction per layer and few vias.

Freerouting optimises mainly for finishing every connection, so its tracks wander. This method avoids that.

```
schematic ──netlist──► place.py ──► build.py ──► geom.json ──► plot.py (check ratsnest)
                                         │
                                         ▼
          hand.py + planes.py ──► route.py ──► route.py --ripup ──► manual fixes
                                                                       │
                                                                       ▼
                      apply.py ──► DRC ──► finish.py ──► DRC + schematic parity ──► install ──► JLC files
```

---

## 2. Reference files (SELENO)

| File | Role | Board-specific? |
|---|---|---|
| `common.py` | Paths, board origin and size, `rot()` (KiCad rotation convention), `load_netlist()` | **Yes**: constants |
| `parse_net.py` | S-expression parser for the KiCad netlist | No |
| `rules.py` | Net classes, net-name → class patterns, fab minimums; writes them into `.kicad_pro` | **Yes**: values |
| `place.py` | Every footprint's (u, v, rotation), block templates, mounting holes, test pads | **Yes**: all of it |
| `build.py` | Builds a fresh `.kicad_pcb` from netlist + `place.py`, links symbol paths, writes `geom.json` | Mostly no |
| `plot.py` | Draws `geom.json` (+ optional routes) to PNG; option `r` adds the ratsnest | No |
| `planes.py` | Zones: In1 GND, In2 power regions, keep-out areas | **Yes**: polygons |
| `hand.py` | Hand routes as polylines and vias, written relative to each block's origin | **Yes**: all of it |
| `field.py` | Exact clearance distance fields on a 0.1 mm grid | No |
| `ctx.py` | Routing context: pads, holes, edge, tracks and vias as obstacles | No (one bug, §7) |
| `conn.py` | Connectivity: which copper pieces of a net are joined | No |
| `route.py` | EP vias → plane fanout → signal A\* with rip-up and history cost → cleanup | Mostly no (§7) |
| `apply.py` | Writes `routes.json` (tracks, vias, zones, keep-outs) into the board and fills zones | Small fixes |
| `finish.py` | Silkscreen labels and the stackup block | **Yes** |
| `dangle.py`, `dbg.py`, `fpsizes.py`, `paddump.py` | Debug helpers and footprint geometry dumps | No |
| `../../jlcpcb/make_jlc_files.py` | BOM, CPL and gerbers for JLC, with per-part rotation corrections | Mostly no |

`lroute.py`, the local rip-up-and-reroute tool used for the last few nets, lived in a session scratch folder and is **lost**. Rewrite it as part of the package (§8). It is small: delete the listed tracks, then run `route_net` for those nets.

---

## 3. Conventions

- **Units:** mm everywhere.
- **Board-local coordinates:** `u` points right, `v` points down, origin at the board's top-left corner. KiCad absolute position = `(OX + u, OY + v)`. Scripts never work in absolute coordinates.
- **Rotation:** `common.rot(x, y, deg)` follows KiCad's convention: y points down and a positive angle turns counter-clockwise on screen. Use it for every pad offset.
- **Footprint geometry:** read it from the footprint (`paddump.py`, `fpsizes.py`), never from a datasheet drawing.
- **Python:** always KiCad's interpreter, which has `pcbnew`, numpy and PIL but no scipy or matplotlib:
  `C:\Users\alexg\AppData\Local\Programs\KiCad\10.0\bin\python.exe`
- **kicad-cli:** in the same `bin` folder.
- **Work in a scratch copy.** Copy `.kicad_pro`, every `.kicad_sch`, `fp-lib-table` and the `.pretty` library into a scratch folder, build there, and install into the project only after DRC is clean.
- **Time-box every run** (about 1–3 min). If a stage grinds, change the placement or the cost settings; more search time rarely helps.

---

## 4. Step by step

### 4.1 Netlist
```
kicad-cli sch export netlist -o <scratch>/final/<board>.net <board>.kicad_sch
```
The schematic must be final first: every footprint assigned, every net named. The net classes in `rules.py` match on net names, so name power nets and fat nets properly. Don't leave them as `Net-(U6-SW)`.

### 4.2 Rules: `rules.py`
- `CLASSES` sets the track width, clearance, via size and drill for each class. SELENO's classes:

  | Class | Track | Clearance |
  |---|---|---|
  | Default | 0.2 | 0.15 |
  | Power | 0.4 | — |
  | Motor | 0.6 | — |
  | +12 V | 1.0 | — |
  | Buck SW | 0.8 | — |

- `PATTERNS` holds `(fnmatch pattern, class)` pairs; the first match wins.
- `MIN` holds the fab minimums. For JLC, keep every drill at 0.3 mm or larger, because 0.2 mm holes cost extra.
- `PLANE_NETS` lists the nets that reach their plane through vias instead of being routed.
- `write_project()` copies all of this into `.kicad_pro`, so KiCad's DRC checks the same rules the router used.

### 4.3 Placement: `place.py`
This step decides how good the board will look.
- **Logical blocks.** Each functional group (driver, regulator, MCU and its decoupling, connector with its protection) is a template function placed at a block origin. Repeated blocks come out identical.
- **Decoupling caps** go right at their pins, in the order of the current path.
- **Signal flow.** Lay the board out so that most connections are short and don't cross. Check the ratsnest render: long diagonal ratsnest lines that cross each other mean the placement needs work, not the router.
- **Leave channels.** Keep 1–2 mm corridors between blocks where buses run, and keep large through-hole parts apart so tracks can pass between them.
- **Test pads and mounting holes** are placed here too (`TESTPADS`, `HOLES`).
- **All parts on the top side.** B.Cu then stays free for routing, and assembly is single-sided, which is cheaper.
- **Check placement before routing.** Courtyard overlaps and pad clearance must be clean first:
  `kicad-cli pcb drc --severity-all --format json`

### 4.4 Build and look: `build.py`, `plot.py`
- `build.py` creates the board from scratch:
  - outline;
  - footprints with symbol paths, sheet names and BOM/DNP flags (needed for schematic parity);
  - `geom.json`, every pad polygon with its net, which is the router's only input about the board.
- `plot.py geom.json out.png r` draws pads coloured by net plus the ratsnest. Look at it after every placement change.

### 4.5 Planes and keep-outs: `planes.py`
- **4-layer stackup:**

  | Layer | Use |
  |---|---|
  | F.Cu | Signals |
  | In1.Cu | Solid GND |
  | In2.Cu | Power only |
  | B.Cu | Signals |

- **In2 is split into regions.** The most widespread rail (+3V3) covers the whole layer at priority 0. The other rails are polygon islands at priority 1 (`ISLANDS`). Draw the islands so each one sits under the parts that use that rail; connect two areas of the same rail with narrow corridors.
- **No copper pours on F.Cu or B.Cu.** Every GND pad gets its own via to In1. This is cleaner and easier to check.
- `KEEPOUTS` are rule areas, for example "no F.Cu tracks or vias under the ESP32", whose underside is a bare GND pad.

### 4.6 Hand routes: `hand.py`
Write by hand anything whose geometry matters electrically:
- switching regulator loops (SW → inductor, boost cap, feedback divider);
- motor/driver outputs and sense resistors;
- the power input path;
- differential pairs (USB);
- crystals;
- QFN escapes where the pins are too dense for the grid.

Helpers:
- `h.t(net, layer, [(u, v), ...], width)` adds a polyline.
- `h.v(net, (u, v), size)` adds a via.
- `h.P('U7.21')` gives a pad position; `h.net('U7.21')` gives the pad's net.
- `R = rel(cx, cy)` turns block-relative coordinates into board coordinates. Write each block once, relative to its template origin, and both copies of the block get identical copper.

Neck tracks down (`NK` = 0.25 mm) where they leave a fine-pitch pad, then widen to the class width.

### 4.7 Autoroute: `route.py`
```
python.exe route.py geom.json routes.json                          # full run, about 2–3 min
python.exe route.py --ripup  geom.json routes.json routes2.json    # tear up blockers, 120 s
python.exe route.py --repair geom.json routes.json routes2.json    # finish what is still open
python.exe route.py --clean  geom.json routes.json routes2.json    # cleanup only
```
Stages in `main()`:
1. **Hand routes** go in first, from `hand.add_all`. The router treats them as fixed copper.
2. **Exposed-pad via grids** (`ep_vias`).
3. **Plane fanout.** Every pad of a plane net gets a short stub and a via to its plane. Power-net vias are placed only inside that net's In2 region. The tightest pads go first. There are three tries, each with more freedom: a narrow track and a small via close by, then wider search limits, then any distance.
4. **Signal nets.** Very short nets (under 5 mm) go first, because they have no alternative path; then the longest first. Two passes: nets that failed in pass 1 are routed first in pass 2, and the better pass is kept.
5. **Cleanup** removes duplicate vias, vias that connect fewer than two layers, and track ends that touch nothing.

SELENO result: 66 of 73 nets after the main run, 71 of 73 after `--ripup`, the rest by hand.

### 4.8 Last nets
Finish the last 2–5 nets with `lroute` (local rip-up and re-route), or by hand in KiCad.

**Check that no via sits inside an SMD pad.** On SELENO, five vias placed by hand in KiCad had to be moved off pads afterwards.

Once the installed board has manual edits, **edit it directly; never regenerate it from the scripts** (that wipes the manual work). Note in the board's log which state is installed.

### 4.9 Apply, finish, check, install
1. **Apply:** `apply.py routes.json board.kicad_pcb` writes tracks, vias, zones and keep-outs, fills the zones, and writes the net classes into `.kicad_pro`.
2. **Finish:** `finish.py` places the silkscreen labels (test pad names, connector pin-1 marks and names) and moves any that collide. It also writes the `(stackup …)` block by text, because the Python API does not expose the stackup; copy the block from an existing board file.
3. **Check:**
   ```
   kicad-cli pcb drc --severity-all --schematic-parity --refill-zones --format json
   ```
   The target is 0 errors, 0 unconnected and 0 parity issues.
4. **Install:** copy the board into the project, then commit.
5. **Fab files:** `make_jlc_files.py` writes the BOM, the CPL (with per-LCSC-part rotation corrections) and the gerbers.

---

## 5. How the router works, and its tuning knobs

**Grid.**
- Nodes are 0.1 mm apart on 2 layers (F.Cu, B.Cu), with through vias.
- The state is `node * 2 + layer`.
- Moves go in 8 directions (0° and 45° only).

**Exact clearance (`field.py`).**
- For each grid node and layer, the field stores the distance to the nearest copper and that copper's net.
- It also stores the distance to the nearest copper of a *different* net, with and without that obstacle's own clearance subtracted.
- From these, the router can test exactly whether a track of net N with half-width `hw` fits at a node, using KiCad's rule (the larger of the two nets' clearances, `max(clrA, clrB)`).
- A 0.022 mm margin covers the sampling error between nodes. This lets tracks pass close to obstacles legally, where a router that only checks coarse cells must leave a gap.

**Cost function** (in grid units, 1 unit = 0.1 mm of track):

| Knob | Value | Effect |
|---|---|---|
| `STEP` diagonal | ×1.15 | Small penalty for 45° runs, so they are used for bends rather than long diagonals |
| `STEP` against the layer's preferred direction | ×1.4 | F.Cu prefers vertical, B.Cu horizontal; stops long runs walling off pin rows |
| `TURN` 45° | +1.5 | Gentle bends are cheap |
| `TURN` 90° | +5.0 | Sharp corners are expensive, so 90° turns become two 45° bends |
| `TURN` 135° / 180° | forbidden | No zig-zags or hairpins |
| `VIA_COST` | 14 | A via must save about 1.4 mm of track to be worth it |
| `TIGHT_COST` | 0.6 | Extra cost for hugging obstacles at minimum clearance; keeps air where there's room |
| History cost | +6 per failed attempt, within 0.3 mm, max 200 | Cells that nets fought over get more expensive; spreads nets out of crowded channels |

**Search.**
- Weighted A\*, weight 1.5 then 1.15; plain A\* is too slow on long nets.
- For nets whose ends are more than 6 mm apart, a coarse corridor is planned first, and the detailed search runs only inside it, with a corridor radius of 2 cells, then 5. This is fast and avoids wild detours.
- Every net has a node limit (150 000 expanded nodes) and a 5 s budget.

**Rip-up (`--ripup`).**
1. For each net that is still open, route it on an empty board and record which already-routed nets it crosses: those are its blockers.
2. Tear the blockers up, route the stuck net first, then re-route the blockers.
3. Keep the change only if the number of open nets went down. Otherwise restore the board and raise the history cost along the clean path.

**Lessons from tuning.**
- Without the preferred directions, long F.Cu runs blocked the ESP32's bottom pin row.
- Without weighted A\*, long nets ran out of time.
- Long-first ordering, with very short nets placed even earlier, gave the best completion rate.

---

## 6. Rules learned on SELENO

1. **Placement does most of the work.** If the router struggles in one area, move parts there; don't keep tuning the router. Moving a test pad or a resistor by 1 mm fixed several stuck nets.
2. **Hand-route anything whose layout affects how the circuit behaves.** The router is for logic-level signals.
3. **Every GND pad gets its own via to the plane**, placed close to the pad. Don't daisy-chain GND on the outer layers.
4. **One preferred direction per signal layer.**
5. **Every drill at least 0.3 mm**, and the via sizes listed in one place: `rules.py`. Some sizes are still hard-coded in `hand.py` and `route.py` (see §7).
6. **Keep vias out of SMD pads** unless the via is deliberately in the pad and filled.
7. **Exposed pads need a via grid** (`ep_vias`). Watch for other vias landing too close to the EP's corners.
8. **Render a PNG after every stage** (placement, fanout, routing). Problems show up immediately.
9. **Keep a log per board** of the stage it is at, what was done by hand and what is installed. SELENO's are in `SelenoController/v0.9/review/`.
10. **No 3D renders in docs** unless every part has a 3D model.

---

## 7. Known limitations and bugs (fix before reuse)

- **`ctx.py` pad de-duplication.** Pads are de-duplicated by (pad number, position). An exposed pad that shares its number and centre with a thermal-via pad disappears from the router's view, so vias can land too close to it. Add the pad size to the key.
- **Hard-coded via sizes.** `hand.py` and `route.py` use the 0.45/0.3 and 0.5/0.3 via sizes directly; take them from `rules.py`.
- **Two signal layers only.** Inner layers are planes. A 6-layer board with inner signal layers needs extra layer states in the grid.
- **A 2-layer board isn't supported yet.** Fanout assumes In1/In2 planes. A 2-layer mode needs:
  - GND routed as a normal net (or a GND pour on B.Cu with stitching vias);
  - power routed as fat tracks with the Power class;
  - zones in `planes.py` moved to the outer layers.
- **Rectangular board only.** The grid spans `(0, 0)–(BW, BH)`. Odd shapes need the outline added to `ctx._base` as an obstacle.
- **No differential pairs, length matching or impedance control.** Do those by hand in `hand.py`.
- **0.1 mm grid.** Fine for 0.5 mm pitch; 0.4 mm-pitch parts and BGAs need hand-written escape routes or a finer grid.
- **Pure Python.** An 85×50 mm board routes in a few minutes; a board 4× that area needs the A\* inner loop optimised first, for example with numba or written in C.
- **SELENO names in the code.** `common.py` holds the paths, the origin and the board size; `apply.py` writes `SELENO.kicad_pro`; `finish.py` contains SELENO's labels and stackup.

---

## 8. Generalising into a reusable package

Do this once, before the first deck board.

```
pcb_autolayout/                 # generic core, shared by every board
  parse_net.py  field.py  ctx.py  conn.py  route.py  lroute.py
  build.py  apply.py  plot.py  drc.py  jlc.py
  run.py                        # python.exe run.py <board_dir> [place|route|ripup|apply|finish|drc|all]
boards/<name>/                  # one folder per board, only what is specific to that board
  board.py      # name, outline, origin, layer count, stackup, project paths
  rules.py      # net classes + patterns (import shared defaults, override as needed)
  place.py      # positions, block templates, holes, test pads
  planes.py     # zones and keep-outs
  hand.py       # hand routes
  finish.py     # silkscreen labels
  LOG.md        # what stage the board is at, manual edits, installed state
```

Changes to make:
1. Move every constant out of `common.py` into `board.py`, and read the paths from it, not from environment variables or a scratch folder.
2. `build.py` loads the board's `place.py` dynamically; `apply.py` and `finish.py` take the project name from `board.py`.
3. Read all via sizes and widths from `rules.py`.
4. Fix the pad de-duplication bug (§7).
5. Add a 2-layer mode if any deck board will be 2-layer (§7).
6. Rewrite `lroute.py`: given a list of nets (and optionally a window), delete their router tracks and re-route only them.
7. `run.py all` runs build → route → ripup → apply → finish → DRC and writes a PNG and a one-line result per stage, so all 10 boards can run in one batch.
8. Add a `--check` that fails when the installed board has manual edits the scripts would overwrite. Compare the track count and a hash against what the scripts last produced.

---

## 9. Plan for the control deck (10 boards)

### Decide once, for all boards (write it in a `DECK_STANDARD.md`)
- **Module grid.** Board widths and heights as multiples of one unit, a mounting hole pattern and an edge keep-out. Every panel then fits the same frame.
- **The module bus.** Choose:
  - the connector: one footprint, at the same position on every board;
  - the pinout;
  - the protocol and how each module gets its address;
  - the power rails and how much current each module may draw.

  Write the bus connector, its decoupling and its protection once, as a shared `place.py` template and `hand.py` block, and import them into every board.
- **One stackup and one fab house for all 10.** Choose between 2 and 4 layers once, because the router supports 4-layer as is and 2-layer needs the mode from §8. Compare JLC prices for the actual board sizes before choosing.
- **Shared net classes and a shared footprint library** (switches, encoders, displays, the bus connector).

### Placement comes from the front panel
On a control deck the operator decides where the controls go; the PCB follows.
- Keep the positions of every switch, button, encoder, LED and display in **one source of truth**, for example a `panel.json` per module or parameters exported from the Inventor panel model.
- Generate both the front-plate cutouts and the PCB placement from it, so they can't drift apart.
- `place.py` then places the panel parts from that file and arranges only the support parts (MCU, I/O expanders, LED drivers, passives) by hand around them.

### Routing notes for panel boards
- **Big through-hole parts** (toggles, arcade buttons, encoders, slide pots) block both layers at their pads. Leave routing channels between rows of controls when laying out the panel. This is a constraint for the panel design, not only for the PCB.
- **Scanning many inputs.** Put I/O expanders or shift registers next to the group of switches they read, so each switch line is short and local. A diode matrix also works but gives more nets that cross.
- **Addressable LED chains** (WS2812-style) are easy to route: one data line daisy-chained in panel order, plus power. Give their 5 V feed the Power class.
- **Displays and their ribbon or FFC connectors** go in `hand.py`.

### Order of work
1. Write `DECK_STANDARD.md` and build the generic package (§8).
2. **Start with the simplest board** (for example a plain switch/LED panel) to shake out the package and the shared bus block.
3. Next, the board with the main MCU, or the most complex module.
4. Then the rest, in batches: schematic → panel.json → place → `run.py all` → manual fixes → DRC → JLC files.
5. Keep one `LOG.md` per board, plus a deck-level table: board, stage, DRC result, installed version, ordered version.

### Per-board checklist
- [ ] Schematic final; nets named; footprints assigned.
- [ ] Panel positions taken from the shared panel file.
- [ ] Bus connector placed from the shared template, at the standard position.
- [ ] Placement DRC clean (courtyards, clearance); ratsnest render looks untangled.
- [ ] Planes and keep-outs defined.
- [ ] Hand routes for power, the bus and any sensitive parts.
- [ ] Route, then rip-up; under 5 nets left.
- [ ] Last nets done; no vias in SMD pads.
- [ ] Silkscreen: module name, version, connector pin 1, test pad names.
- [ ] DRC 0 / unconnected 0 / parity 0.
- [ ] JLC BOM/CPL rotations checked in JLC's preview.
- [ ] LOG.md updated; board installed and committed.
