# Mini Clinical Data Platform

**Demo video:** https://drive.google.com/file/d/1-edxxSaJyZgHV5HUnSzNhh2L9t3A32iY/view?usp=sharing

Setup and run:

```bash
pip install duckdb
python pipeline.py --data path/to/coherent-clinical-data-csv
python query.py --diagnosis 44054006
python query.py --lab 4548-4 --above 5.7
python query.py --diagnosis 44054006 --drug metformin --min-age 18 --lab 4548-4 --above 5.7 --after-drug
python test_bad_inputs.py
python scan_leaks.py --data path/to/coherent-clinical-data-csv --out out
```

Set `PIPELINE_SECRET` in your environment, or a `.secret` file is created on the first run. Don't upload `.secret`, `out/`, or the raw CSV folder.

## What's in here
- `pipeline.py` — loads the four CSVs into DuckDB, cleans and pseudonymises them, shifts dates per patient, and writes `out/clinical.duckdb`, `out/rejects.csv`, and `out/report.txt`.
- `query.py` — count-only query CLI. Refuses counts under 10, counts that leave fewer than 10 people out, and queries that differ from an earlier one by 1 to 9 patients.
- `scan_leaks.py` — checks `clinical.duckdb`, `rejects.csv`, and `report.txt` for any raw names, addresses, or IDs from `patients.csv`.
- `test_bad_inputs.py` — creates a fake dataset with bad rows, a single-person query, a near-total query, and a 15 -> 14 differencing attack, and checks how the pipeline responds.
- `check.py` — quick helper to inspect unit mismatches and rejected metformin rows.
- `WRITEUP.md` — design notes, cleaning counts, limits, bonuses, and AI log.

## Notes on limits
- The differencing check only tracks pairs of queries in a local file (`out/clinical.duckdb.audit.json`). A real multi-user deployment would also need query budgets, rate limits, and tighter access controls.
- Drug names are parsed from RxNorm text, so unusual pack names may not parse cleanly.
- Row numbers in `rejects.csv` can drift after a malformed CSV line.
- Output is pseudonymised, not fully anonymous, so keep `clinical.duckdb` restricted.
