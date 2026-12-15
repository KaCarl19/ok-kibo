CREATE TABLE IF NOT EXISTS reports (
  id TEXT PRIMARY KEY,
  bucket INTEGER NOT NULL,
  report TEXT NOT NULL CHECK(json_valid(report))
);
CREATE INDEX IF NOT EXISTS reports_by_minute ON reports(bucket);
CREATE TABLE IF NOT EXISTS public_progress (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  at INTEGER NOT NULL,
  changed INTEGER NOT NULL,
  payload TEXT NOT NULL
);
