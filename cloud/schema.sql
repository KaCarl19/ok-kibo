CREATE TABLE IF NOT EXISTS reports (
  id TEXT PRIMARY KEY,
  bucket INTEGER NOT NULL,
  report TEXT NOT NULL CHECK(json_valid(report))
);
CREATE INDEX IF NOT EXISTS reports_by_minute ON reports(bucket);
