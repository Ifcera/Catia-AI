# Changelog

All versions are **alpha** (pre-beta).

## Unreleased

### Added
- **Inspect (İncele):** all dimensions in mm on the part, face letters usable in requests, hole positions from the left/bottom
  edge of a face (`from_left_bottom`).
- **Parametric parts** (`define_parameters`, `link_parameters`), **part library** with its own window, **`edit_feature`**.
- **Technical drawing** (`create_drawing`): CATDrawing + PDF.
- **Surfaces (GSD)** and **blueprint tools** (`blueprint_contours`, `blueprint_zoom`, `save_curves`, `section_family`).
- Work mode selector (Auto / Quick / Deep); attached images are passed with their file path.
- `scripts/benchmark.py` (14 measured tasks) and `scripts/compat_check.py` (other CATIA releases).
- 73 tools in total.

### Fixed
- The plan could be bypassed: tools are now locked until you answer it.
- A failed `add_to_sketch` left half of its geometry behind.
- A new hole inherited "through all", thread and type from the previous hole.
- Outward direction of step faces, pocket floors and blind-hole floors could be reversed.
- Holes made by a pattern were not recognised, and their edges shared one id.
- Undoing `apply_material` removed the material instead of restoring the previous one.
- Blueprint outline extraction failed on drawings with a white margin.
- Unknown names in formulas are rejected (CATIA silently treats them as 0).

### Safety
- Unsaved documents of the user are never closed; saving over a different existing file keeps a copy in `yedekler/`.
- CATIA's own file warnings are only silenced while a tool runs.
- Steps that cannot be undone are reported.

## v0.2.0-alpha — 2026-11-17

### Added
- **Helical features:** one-call compression springs (closed/ground ends), helix + sweep (rib/slot),
  straight / cross / diagonal knurling.
- **Threads:** ISO metric cosmetic threaded holes, plus the new `model_thread` tool for real (modelled) ISO thread
  geometry — internal and external, also on inclined axes, visible in STL exports.
- **Materials** from the CATIA catalogue (brass, steel, aluminium…) and mass calculation.
- Feature tools can check results in the same call (`expect`), take an inline sketch (`profile`),
  drill several holes at once (`positions`), and export STL/STEP while saving.
- Example outputs: compression spring, M2 brass heat-set insert, 45° elbow hose fitting
  (real M20×1.5 thread, softened hexagon).

### Changed
- Token optimisation: the fixed part sent with every request is ~22% smaller; for the same job,
  cache writes dropped ~73% and cache reads ~22%.
- 51 tools in total; 100 tests (including real CATIA R20 tests) pass.

### Fixed
- Blind hole depth is now applied correctly (it used to stay at 10 mm).
- Edge length units.
- Bounding-box measurement on curved bodies.

## v0.1.0-alpha — 2026-11-13

- First public alpha: Part Design + Assembly tools (44), local MCP server, Claude Code bridge,
  Claude / OpenAI / Gemini API providers, PySide6 UI (Türkçe / English), Windows `.exe` build.
