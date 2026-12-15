CREATE TABLE IF NOT EXISTS releases (
  slug TEXT NOT NULL,
  version INTEGER NOT NULL CHECK(version > 0),
  name TEXT NOT NULL,
  note TEXT NOT NULL,
  definition TEXT,
  created_at INTEGER NOT NULL DEFAULT (unixepoch()),
  PRIMARY KEY(slug, version)
);
CREATE TABLE IF NOT EXISTS catalog (
  slug TEXT PRIMARY KEY,
  version INTEGER NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
  FOREIGN KEY(slug,version) REFERENCES releases(slug,version)
);
INSERT OR IGNORE INTO releases(slug,version,name,note) VALUES('z-image-turbo',1,'Z-Image Turbo','内置文生图模板');
INSERT OR IGNORE INTO catalog(slug,version) VALUES('z-image-turbo',1);
CREATE INDEX IF NOT EXISTS jobs_recent ON jobs(created_at DESC);
