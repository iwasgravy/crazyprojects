# dsg-mlevents-auto

Minimal scaffold for the `dsg-mlevents-auto` Python package.

Quick start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # PowerShell
# or
.\.venv\Scripts\activate.bat   # cmd
pip install -r requirements.txt
python -m playwright install
python -m dsg_mlevents_auto
```

Files created by the scaffold:
- `src/dsg_mlevents_auto`
- `tests`
- `requirements.txt`
- `.gitignore`

Automation

```powershell
python -m dsg_mlevents_auto search
```

Context

This project automates a virtual store that supports two search modes:
- `Search`: enter a term in the search box to run a keyword search.
- `Browse`: navigate directly to a URL that represents a Family Page.

This will:
- Open `https://preview.dickssportinggoods.com/homr`
- Show a "Test Data" modal to collect Store, Search Type, and input data
- Find the search box
- Search for the provided `term` (or navigate to the provided `family page` if Browse is selected)
- Capture `ml/v1/events` requests (only `fetch` entries) and save each payload as JSON under `./artifacts/YYYY-MM-DD/`

Optional flags:
- `--url "https://..."` to override the Store URL
- `--headed` to see the browser
- `--slow-mo 200` to slow actions for debugging
