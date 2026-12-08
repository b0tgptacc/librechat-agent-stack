"""Local verified-segment checkpoints. No cache sharing across job directories."""
import hashlib
import json
import sqlite3

PIPELINE_VERSION = 'core-v2'

def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

class Ledger:
    def __init__(self, path, scope):
        self.path = str(path)
        self.scope = scope
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS verified (key TEXT PRIMARY KEY, result TEXT NOT NULL)')

    def key(self, segment):
        return digest([self.scope, getattr(segment, 'coordinate', '') or str(segment.id), segment.source])

    def get(self, segment):
        with sqlite3.connect(self.path) as db:
            row = db.execute('SELECT result FROM verified WHERE key=?',(self.key(segment),)).fetchone()
        return row[0] if row else None

    def discard(self, segment):
        with sqlite3.connect(self.path) as db:
            db.execute('DELETE FROM verified WHERE key=?', (self.key(segment),))

    def put_batch(self, segments):
        with sqlite3.connect(self.path) as db:
            db.executemany('INSERT OR REPLACE INTO verified VALUES (?,?)',[(self.key(s),s.result) for s in segments])
