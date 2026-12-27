# Mini Clinical Data Platform — Write-Up

**Demo video:** https://drive.google.com/file/d/1-edxxSaJyZgHV5HUnSzNhh2L9t3A32iY/view?usp=sharing

## Overview and result
I built a DuckDB pipeline that ingests the four raw CSVs (~1.89M rows, ~340 MB) into a single pseudonymised store (`out/clinical.duckdb`), logs every removed row in `out/rejects.csv` (`file, row_no, reason`), and writes a run summary to `out/report.txt`. One command runs the whole thing on any folder with the same layout:

```bash
python pipeline.py --data path/to/folder [--out out]
```

**Research question answer: 66 patients** aged 18 or older when they first started metformin, diagnosed with type 2 diabetes (SNOMED `44054006`), who had at least one HbA1c (LOINC `4548-4`) above 5.7% on a strictly later calendar day.

To avoid trusting only my own pipeline, I cross-checked the answer with a separate plain-Python script using `csv.DictReader` directly on the raw files:
- 3,539 patients -> 382 with `44054006` (any date) -> 215 prescribed metformin (`28,065` rows, all one RxNorm description: `24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet`) -> all 215 were 18+ at their earliest metformin `START` date -> **66** had at least one HbA1c `> 5.7%` with `obs_date > first_metformin_date`.
- Boundary checks: excluding bad-stop-date rows still gives 66 (0 of the 70 rejected medication rows are metformin). Using `obs_date >= first_met` would add 4 patients (70); using `value >= 5.7` would add 2 (68). I also verified DuckDB's `date_sub('year', birth, d)` returns completed years (`17` on `2018-06-14` for `2000-06-15`, `18` on `2018-06-15`).

## Ingestion, cleaning, and normalization
All four CSVs are loaded with `all_varchar=true` and `store_rejects=true` into an **in-memory** DuckDB instance first, so raw names, addresses, and IDs never touch disk in the output database. Malformed CSV lines go to `rejects.csv` as `malformed_csv_line`. Exact duplicates are identified via `row_number() OVER (PARTITION BY <all raw columns> ORDER BY row_no)` and logged as `exact_duplicate`. Every rejected row is recorded once under the first rule it fails.

| File | Read | Kept | Removed |
|---|---:|---:|---|
| `patients.csv` | 3,539 | 3,539 | 0 |
| `conditions.csv` | 35,874 | 35,874 | 0 |
| `medications.csv` | 371,210 | 371,140 | 70 (`bad_stop_date`, `STOP < START`, none metformin) |
| `observations.csv` | 1,480,409 | 1,479,160 | 1,249 (`exact_duplicate`) |

Validation checks also enforce non-null unique `Id` in `patients`, valid `BIRTHDATE`/`DEATHDATE` ordering, foreign-key integrity (`PATIENT IN (SELECT Id FROM s_patients)`), non-null `CODE`, no future dates or dates before birth, and `STOP >= START`.

Normalization rules and exact impact:
- **Calendar dates:** Parsed from `left(col, 10)` via `try_strptime` (`%Y-%m-%d`, fallback `%d-%m-%Y`) and cast to `DATE`, ignoring timezone offsets so timestamps near midnight stay on the written calendar day.
- **Generic drug names:** `generic_names()` lowercases the RxNorm `DESCRIPTION`, strips `[bracketed]` brand tags, release modifiers (`24 hr`, `ml`, `actuat`, etc.), and dosages, splits combinations on ` / `, and drops ` hydrochloride`. Combination drugs emit one row per ingredient via `drug_map`; `query.py` uses `SELECT DISTINCT pid` so patients aren't double-counted.
- **Lab units:** HbA1c (`4548-4`) has 31,234 rows in this dataset, all already in `%` and all numeric (range check keeps `2 <= num <= 25`). For unseen datasets, `mmol/mol` rows are converted with the IFCC formula `round(0.09148 * num + 2.152, 2)`, and any other unit is rejected as `hba1c_unknown_unit`. For other labs, the modal unit per `CODE` is kept after two targeted fixes:
  - **14,670 rows respelled** instead of dropped: `[iU]/L` -> `U/L`, and eGFR (`33914-3`) `mL/min` -> `mL/min/{1.73_m2}`.
  - **12,773 globulin rows (`10834-0`) relabeled** from `g/L` to `g/dL` where `num < 10`, since the values sit in the `g/dL` range.
- **Free-text observations:** 108,308 non-numeric rows (`num IS NULL OR NOT isfinite(num)`) are excluded from `o.observations` because free text can carry identifying notes; the count is recorded in `report.txt`.

Blank values in the raw CSVs:
- `patients.csv`: `DEATHDATE` 2,000, `DRIVERS` 55, `PASSPORT` 104, `PREFIX` 60, `SUFFIX` 3,477, `MAIDEN` 2,424, `MARITAL` 292, `ZIP` 1,660.
- `conditions.csv`: `STOP` 22,007.
- `medications.csv`: `STOP` 11,819, `REASONCODE` 83,270, `REASONDESCRIPTION` 83,270.
- `observations.csv`: `ENCOUNTER` 69,531, `UNITS` 51,831.
- Zero blanks in `Id`, `BIRTHDATE`, `PATIENT`, `START`, `DATE`, `CODE`, `VALUE`, and `DESCRIPTION`.

## Privacy, query safeguards, and bonuses
All direct identifiers (`FIRST`, `LAST`, `MAIDEN`, `ADDRESS`, `SSN`, `DRIVERS`, `PASSPORT`, raw `Id`, etc.) are dropped. Each patient `Id` is mapped to a stable pseudonym `P-<16 hex>` using `HMAC-SHA256(key, "id:" + Id)`, where `key` comes from `PIPELINE_SECRET` (or a local `.secret` file that is gitignored and never submitted). Ages are top-coded at 90, and `birth_date` is set to `NULL` for patients aged 90 or older.

- **Date shifting (bonus):** Each patient gets a deterministic offset `offset_days(Id) = (int(HMAC-SHA256(key, "shift:" + Id)[:8], 16) % 365) + 1`, applied identically to all dates across `patients`, `conditions`, `medications`, and `observations`. Because `age_at_start` and `age_at_metformin` are computed before shifting, the cohort and answer (66) don't change.
- **Count-only query API (`query.py`):** Filters (`--diagnosis`, `--drug`, `--min-age`, `--lab`, `--above`, `--below`, `--after-drug`) compose with parameterized SQL (`?` placeholders) and return only `len(rows)` from `SELECT DISTINCT pid`. `guarded_count()` refuses `n < 10` (small-cell suppression) and `0 < total - n < 10` (complementary suppression).
- **Differencing guard (my own feature):** The prompt only asked for a written explanation of multi-query attacks, not code. After seeing how two valid queries (say 15 and 14) still leak one person, I added pairwise tracking in `query.py`. After passing the small-cell checks, each matching pseudonym is hashed (`sha256(pid)[:16]`) and saved privately in `<db>.audit.json`. If a new query has symmetric difference `0 < len(current ^ prev) < 10` against any earlier allowed query, it returns `refused: query differs too little from an earlier query`. Exact repeats (`diff == 0`) remain allowed, and rebuilding the DB in `pipeline.py` resets the audit file.
- **Leak scanner (`scan_leaks.py`):** Loads raw `Id`, `SSN`, `DRIVERS`, `PASSPORT`, `ADDRESS`, `FIRST`, `LAST`, and `MAIDEN` values (length >= 4) from `patients.csv` and checks every column of every table in `clinical.duckdb` plus the text of `rejects.csv` and `report.txt`. It never prints the leaked values themselves. Verified on the full dataset: `PASS: 0 identifying values leaked across clinical.duckdb, rejects.csv, and report.txt`.
- **Bad-input tests (`test_bad_inputs.py`):** Builds a 30-patient synthetic dataset with realistic fake PII and checks: `mg/dL` HbA1c -> `hba1c_unknown_unit`, `2006-02-30` -> `bad_date`, unknown patient -> `unknown_patient`, duplicate row -> `exact_duplicate`, `mmol/mol` HbA1c -> converted to `%`, 1-patient query -> refused, 28/30 complementary query -> refused, `15 -> 14` differencing attack -> refused while repeating `15` still returns `15`, and `scan_leaks.py` returns 0 leaks.

## Limits and what I left out
- The differencing guard checks pairwise symmetric differences in a single local JSON file; a multi-user deployment would also need a fixed filter allowlist, per-user query budgets/rate limits, server-side isolation of the audit store, and optionally rounding or differential-privacy noise for higher-order query combinations.
- `scan_leaks.py` skips tokens shorter than 4 characters to avoid false positives on short abbreviations and checks exact matches rather than fuzzy/edit-distance variants.
- `generic_names()` is regex-based over RxNorm text, so unusual pack formats can still parse imperfectly.
- `row_no` in `rejects.csv` reflects record order (`row_number() OVER ()`) and can drift after a malformed CSV line.
- The output is pseudonymised, not truly anonymous; quasi-identifiers remain, so `clinical.duckdb` needs restricted access and `.secret` must never be shared.
- `o.patients` still includes unused helper columns (`age_at_metformin`, `first_metformin`). `query.py` computes `first_use` dynamically from `medications`, so those columns could be removed to keep the schema completely question-agnostic.

## AI log
I used AI tools while building and reviewing `pipeline.py`, `query.py`, `test_bad_inputs.py`, `scan_leaks.py`, `check.py`, `README.md`, and this write-up, as well as to run the independent plain-Python check of 66 and the blank-value counts.

What went wrong and what I changed:
1. First pipeline run crashed on a column name clash in staging; fixed the aliasing.
2. The original unit-consistency rule wrongly dropped 14,670 valid rows (`[iU]/L` vs `U/L` and eGFR `mL/min`); changed it to respell matching units before taking the modal unit.
3. Globulin (`10834-0`) had 12,773 rows labeled `g/L` holding `g/dL`-sized values (`< 10`); fixed the label instead of rejecting them.
4. The first `query.py` couldn't combine filters; rewrote `count_patients()` to compose optional flags with parameterized SQL through `guarded_count()`.
5. `README.md` still had outdated positional CLI examples (`diagnosis 44054006`) after `query.py` moved to flags; updated them during review.
6. Instead of trusting the pipeline's own `66`, I verified it with a separate `csv.DictReader` script and checked DuckDB's `date_sub('year', ...)` on a birthday boundary.
