"""runtime.db: retrieval receipts only (10-minute TTL). Separate from every knowledge release.

A receipt stores the retrieval id, the consumer profile, the release the retrieval was pinned to,
timestamps and the returned citations (document_id, content_hash, text_hash). Query texts are
never stored.
"""
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone

from basira_canonical.hashing import canonical_json

RECEIPT_TTL = timedelta(minutes=10)
SCHEMA = '''CREATE TABLE IF NOT EXISTS receipts(
  retrieval_id TEXT PRIMARY KEY,
  release_id   TEXT NOT NULL,
  profile      TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  expires_at   TEXT NOT NULL,
  citations    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS receipts_expiry ON receipts(expires_at);'''


class RuntimeStore:
    def __init__(self, path):
        self.path = path
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=NORMAL')
        return db

    def issue(self, release_id, profile, citations, clock=None):
        clock = clock or datetime.now(timezone.utc)
        rid = 'basira-' + uuid.uuid4().hex
        expires = (clock + RECEIPT_TTL).isoformat()
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM receipts WHERE expires_at<=?', (clock.isoformat(),))
            db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?)',
                       (rid, release_id, profile, clock.isoformat(), expires, canonical_json(citations)))
            db.execute('COMMIT')
        return rid, expires

    def get(self, retrieval_id):
        with closing(self._connect()) as db:
            row = db.execute('SELECT * FROM receipts WHERE retrieval_id=?', (retrieval_id,)).fetchone()
        if not row:
            return None
        out = dict(row)
        out['citations'] = json.loads(out['citations'])
        return out

    @staticmethod
    def expired(receipt, clock=None):
        return datetime.fromisoformat(receipt['expires_at']) <= (clock or datetime.now(timezone.utc))

    def count(self):
        with closing(self._connect()) as db:
            return db.execute('SELECT count(*) FROM receipts').fetchone()[0]
