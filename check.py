"""Run after pipeline.py: python check.py FOLDER"""
import sys
import duckdb

folder = sys.argv[1].replace("'", "''")
db = duckdb.connect()
read = lambda path: f"read_csv('{path}', all_varchar=true, header=true)"

print("Units for tests that have more than one:")
for row in db.execute(f"""
    WITH u AS (SELECT CODE, any_value(DESCRIPTION) AS test, UNITS, count(*) AS n
               FROM {read(folder + '/observations.csv')}
               WHERE TRY_CAST(VALUE AS DOUBLE) IS NOT NULL GROUP BY CODE, UNITS)
    SELECT * FROM u WHERE CODE IN (SELECT CODE FROM u GROUP BY CODE HAVING count(*) > 1)
    ORDER BY CODE, n DESC""").fetchall():
    print("  ", row)

print("Metformin rows among the rejected medications:")
print("  ", db.execute(f"""
    WITH m AS (SELECT row_number() OVER () AS row_no, * FROM {read(folder + '/medications.csv')})
    SELECT count(*) FROM m JOIN {read('out/rejects.csv')} r
      ON r.file = 'medications' AND CAST(r.row_no AS BIGINT) = m.row_no
    WHERE m.DESCRIPTION ILIKE '%metformin%'""").fetchone()[0])
