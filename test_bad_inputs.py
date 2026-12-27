"""Makes a tiny fake dataset with planted bad rows and checks the responses."""
import csv, os, tempfile
from pathlib import Path
import duckdb
import pipeline, query, scan_leaks

def write(folder, name, rows):
    with open(folder / f"{name}.csv", "w", newline="") as f:
        header = pipeline.REQUIRED[name]
        if name == "patients":
            extra = ("SSN DRIVERS PASSPORT PREFIX FIRST LAST SUFFIX MAIDEN MARITAL BIRTHPLACE ADDRESS CITY STATE "
                     "COUNTY ZIP LAT LON HEALTHCARE_EXPENSES HEALTHCARE_COVERAGE").split()
            rows = [
                r + [f"999-11-{1000+i}", f"DL{90000+i}", f"PP{80000+i}", "Ms.",
                     f"FakeFirst{i}", f"FakeLast{i}", "", "", "S", "Testville",
                     f"{100+i} Evergreen Terrace", "Testville", "TS", "Test", "00000", "0", "0", "0", "0"]
                for i, r in enumerate(rows)
            ]
            header = header + extra
        csv.writer(f).writerows([header] + rows)

os.environ.setdefault("PIPELINE_SECRET", "test-only")
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    ids = [f"fake-{i}" for i in range(30)]
    write(d, "patients", [[i, "1970-03-01", "", "F", "white", "nonhispanic"] for i in ids])
    write(d, "conditions",
          [["2000-01-01", "", i, "44054006"] for i in ids[:15]]
          + [["2000-01-01", "", ids[0], "rare-code"]]
          + [["2000-01-01", "", i, "common-code"] for i in ids[:28]]
          + [["2000-01-01", "", i, "diff-a"] for i in ids[:15]]
          + [["2000-01-01", "", i, "diff-b"] for i in ids[:14]])
    write(d, "medications", [["2005-01-01T23:30:00Z", "", i, "860975",
          "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"] for i in ids[:15]])
    good = [["2006-01-01T00:00:00Z", i, "4548-4", "6.5", "%"] for i in ids[:15]]
    bad = [["2006-01-01", ids[20], "4548-4", "48", "mg/dL"],   # wrong unit
           ["2006-02-30", ids[21], "4548-4", "6.0", "%"],      # impossible date
           ["2006-01-01", "nobody", "4548-4", "6.0", "%"],     # unknown patient
           good[0],                                            # repeated row
           ["2006-01-01", ids[22], "4548-4", "48", "mmol/mol"]]  # convertible unit
    write(d, "observations", good + bad)
    pipeline.run(d, d / "out")
    db = d / "out" / "clinical.duckdb"
    log = duckdb.sql(f"SELECT reason FROM read_csv('{d}/out/rejects.csv')").fetchall()
    assert sorted(r for (r,) in log) == ["bad_date", "exact_duplicate", "hba1c_unknown_unit", "unknown_patient"]
    assert query.research_question(db) == 15
    assert query.by_drug(db, "metformin") == 15
    assert query.by_diagnosis(db, "rare-code") == query.REFUSED     # singles out 1 person
    assert query.by_diagnosis(db, "common-code") == query.REFUSED   # leaves only 2 people out
    assert query.by_diagnosis(db, "diff-a") == 15                   # allowed
    assert query.by_diagnosis(db, "diff-b") == query.REFUSED_DIFF   # 1-person difference blocked
    assert query.by_diagnosis(db, "diff-a") == 15                   # exact repeat still allowed
    assert scan_leaks.scan(d, d / "out") == []                      # zero raw PII leaks
    with duckdb.connect(str(db), read_only=True) as c:
        assert c.execute("SELECT count(*) FROM patients WHERE pid LIKE 'fake%'").fetchone()[0] == 0
    print("\nHow each bad input was handled:")
    print("  Lab result in mg/dL          -> rejected: hba1c_unknown_unit")
    print("  Date 2006-02-30              -> rejected: bad_date")
    print("  Unknown patient              -> rejected: unknown_patient")
    print("  Repeated row                 -> removed: exact_duplicate")
    print("  Lab result in mmol/mol       -> converted to %")
    print("  Query singling out 1 patient ->", query.by_diagnosis(db, "rare-code"))
    print("  Query leaving 2 patients out ->", query.by_diagnosis(db, "common-code"))
    print("  Differencing attack (15->14) ->", query.by_diagnosis(db, "diff-b"))
    print("  Repeat of allowed query (15) ->", query.by_diagnosis(db, "diff-a"))
    print("  Output PII leak scan         -> PASS: 0 leaks")
    print("All bad-input tests passed")
