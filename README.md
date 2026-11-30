# USAID dashboards, rebuilt

Rebuilds of USAID's data dashboards from Wayback Machine captures, on the Wayback Labs studio:

| Site | Live | Service / port | Built from |
|---|---|---|---|
| Country Roadmaps (roadmaps.usaid.gov) | /usaid-roadmaps/ | usaid-roadmaps :8402 | data compiled into the app's JS bundle (FY 2022–2025 releases) + 3,255 roadmap PDFs |
| Dollars to Results (results.usaid.gov) | /usaid-results/ | usaid-results :8403 | the site's yearly data files `results/data/<year>.json` (FY 2014–2023) + full dataset zip |

- `tools/roadmaps.py inventory|copy|extract` → `$RM_DATA/rm.db` (Roadmaps was a single-page app: its CSV addresses
  return the app shell, so the data is read from the JSON modules inside each saved bundle version).
- `tools/results.py build` → `$DTR_DATA/dtr.db`.
- `app/roadmaps_app.py`, `app/results_app.py` (Flask; templates `rm_*`, `rs_*`), run with the usaid-archives venv.
- Source CDX lists go in `src/` (not committed).
