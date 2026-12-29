"""Transactional migration state machine for synthetic, local artifacts.

No network calls, DNS edits, production credentials, or customer data.
SQLite serializes writes; a single command changes state, audit and replay receipt atomically.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path
from contextlib import closing
from typing import Any

STATES = ('PENDING', 'FAILED', 'VERIFIED', 'APPROVED', 'CUTOVER', 'ROLLED_BACK')
READY = {'VERIFIED', 'APPROVED', 'CUTOVER'}
GENESIS = '0' * 64


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Conflict(Exception):
    pass


class NotFound(Exception):
    pass


class Engine:
    def __init__(self, db: Path | str):
        self.db = str(db)
        with closing(self.connect()) as conn:
            conn.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS jobs (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, source BLOB NOT NULL,
              source_hash TEXT NOT NULL, staged BLOB, stage_hash TEXT,
              dependency TEXT REFERENCES jobs(id), status TEXT NOT NULL
                CHECK(status IN ('PENDING','FAILED','VERIFIED','APPROVED','CUTOVER','ROLLED_BACK')),
              attempts INTEGER NOT NULL DEFAULT 0,
              inject_failure INTEGER NOT NULL DEFAULT 0,
              active_target TEXT NOT NULL DEFAULT 'source',
              approver TEXT, error TEXT, updated_ns INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit (
              seq INTEGER PRIMARY KEY AUTOINCREMENT, prev_hash TEXT NOT NULL,
              hash TEXT NOT NULL, payload TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN
              SELECT RAISE(ABORT, 'audit append only');
            END;
            CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN
              SELECT RAISE(ABORT, 'audit append only');
            END;
            CREATE TABLE IF NOT EXISTS receipts (
              key TEXT PRIMARY KEY, request TEXT NOT NULL, response TEXT NOT NULL
            );
            """)
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA busy_timeout=30000')
        return conn

    def _audit(self, conn, action, job, actor, before, after, detail=None):
        prev = conn.execute('SELECT hash FROM audit ORDER BY seq DESC LIMIT 1').fetchone()
        chain = prev['hash'] if prev else GENESIS
        payload = canonical(dict(action=action, job=job, actor=actor, before=before,
                                 after=after, detail=detail, timestamp_ns=time.time_ns()))
        conn.execute('INSERT INTO audit(prev_hash, hash, payload) VALUES (?,?,?)',
                     (chain, sha((chain + payload).encode()), payload))

    def seed(self, count=18, *, size=4096, failure=True):
        """Create synthetic artifacts in a graph of six dependency-depth layers."""
        if not (1 <= count <= 1000 and 256 <= size <= 262144):
            raise ValueError('count 1..1000; artifact size 256..262144 bytes')
        conn = self.connect()
        try:
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute('SELECT 1 FROM jobs LIMIT 1').fetchone():
                raise Conflict('Portfolio already exists. Use a fresh database for another scenario.')
            for i in range(count):
                job_id = f'site-{i+1:03}'
                dep = f'site-{i-2:03}' if i >= 3 else None
                source = (f'CloudShift synthetic snapshot {job_id}\n'.encode() *
                          (size // 32 + 1))[:size]
                conn.execute('INSERT INTO jobs(id,name,source,source_hash,dependency,status,inject_failure,updated_ns) VALUES(?,?,?,?,?,?,?,?)',
                             (job_id, f'Demo tenant {i+1:03}', source, sha(source), dep,
                              'PENDING', int(failure and i == 1), time.time_ns()))
            self._audit(conn, 'seed', None, 'fixture-loader', None, 'PENDING', {'count': count, 'artifact_bytes': size})
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _get(self, conn, job):
        row = conn.execute('SELECT * FROM jobs WHERE id=?', (job,)).fetchone()
        if row is None:
            raise NotFound(job)
        return row

    @staticmethod
    def _public(row):
        return {k: row[k] for k in row.keys() if k not in ('source', 'staged')}

    def _update(self, conn, job, **fields):
        fields['updated_ns'] = time.time_ns()
        conn.execute('UPDATE jobs SET ' + ','.join(f'{key}=?' for key in fields) + ' WHERE id=?',
                     (*fields.values(), job))

    def _stage(self, conn, row, actor):
        job = row['id']
        if row['status'] not in ('PENDING', 'FAILED', 'ROLLED_BACK'):
            raise Conflict('Job already staged; rollback before re-staging')
        if row['dependency'] and self._get(conn, row['dependency'])['status'] not in READY:
            raise Conflict('Dependency must be verified first')
        attempt = row['attempts'] + 1
        # A corrupted write is simulated only on the first attempt of one fixture.
        source = bytes(row['source'])
        staged = source + b'!corrupt' if row['inject_failure'] and attempt == 1 else source
        digest = sha(staged)
        if sha(source) != row['source_hash'] or digest != row['source_hash']:
            self._update(conn, job, status='FAILED', attempts=attempt, staged=None,
                         stage_hash=None, error='Checksum mismatch; staged bytes rejected', approver=None)
            self._audit(conn, 'stage_failed', job, actor, row['status'], 'FAILED', {'attempt': attempt})
        else:
            self._update(conn, job, status='VERIFIED', attempts=attempt, staged=staged,
                         stage_hash=digest, error=None, approver=None)
            self._audit(conn, 'stage_verified', job, actor, row['status'], 'VERIFIED',
                        {'attempt': attempt, 'sha256': digest, 'bytes': len(staged)})

    def _apply(self, conn, action, job, actor):
        row = self._get(conn, job)
        before = row['status']
        if action == 'stage':
            self._stage(conn, row, actor)
        elif action == 'approve':
            if before != 'VERIFIED':
                raise Conflict('Only verified snapshots can be approved')
            self._update(conn, job, status='APPROVED', approver=actor)
            self._audit(conn, action, job, actor, before, 'APPROVED')
        elif action == 'cutover':
            if before != 'APPROVED':
                raise Conflict('Approval required before cutover')
            if actor == row['approver']:
                raise Conflict('Cutover operator must differ from approver')
            if row['dependency'] and self._get(conn, row['dependency'])['status'] != 'CUTOVER':
                raise Conflict('Dependency must cut over first')
            if row['staged'] is None or sha(bytes(row['staged'])) != row['source_hash']:
                raise Conflict('Staged snapshot integrity check failed')
            self._update(conn, job, status='CUTOVER', active_target='staged')
            self._audit(conn, action, job, actor, before, 'CUTOVER', {'target': 'staged'})
        elif action == 'rollback':
            if before != 'CUTOVER':
                raise Conflict('Only cutover jobs can be rolled back')
            if conn.execute('SELECT 1 FROM jobs WHERE dependency=? AND status IN (\'CUTOVER\',\'APPROVED\')', (job,)).fetchone():
                raise Conflict('Rollback dependent jobs first (active or approved)')
            if sha(bytes(row['source'])) != row['source_hash']:
                raise Conflict('Source integrity check failed; manual recovery required')
            self._update(conn, job, status='ROLLED_BACK', active_target='source',
                         approver=None)
            self._audit(conn, action, job, actor, before, 'ROLLED_BACK', {'target': 'source'})
        else:
            raise ValueError('Unknown action')
        return self._public(self._get(conn, job))

    def command(self, action, actor, key, job=None):
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 80:
            raise ValueError('actor required, max 80 characters')
        if not isinstance(key, str) or not key.strip() or len(key) > 128:
            raise ValueError('idempotency key required, max 128 characters')
        if action not in ('stage','approve','cutover','rollback','stage_batch'):
            raise ValueError('unknown action')
        if action != 'stage_batch' and not isinstance(job, str):
            raise ValueError('job required')
        request = canonical({'action': action, 'actor': actor, 'job':job})
        conn = self.connect()
        try:
            conn.execute('BEGIN IMMEDIATE')
            receipt = conn.execute('SELECT request,response FROM receipts WHERE key=?',(key,)).fetchone()
            if receipt:
                if receipt['request'] != request:
                    raise Conflict('Idempotency key reused with different request')
                conn.commit()
                return json.loads(receipt['response'])
            if action == 'stage_batch':
                processed = []
                for row in conn.execute('SELECT id FROM jobs ORDER BY id').fetchall():
                    candidate = self._get(conn, row['id'])
                    if candidate['status'] not in ('PENDING','FAILED','ROLLED_BACK'):
                        continue
                    if candidate['dependency'] and self._get(conn, candidate['dependency'])['status'] not in READY:
                        continue
                    self._stage(conn, candidate, actor)
                    processed.append(self._public(self._get(conn,candidate['id'])))
                result = {'processed': processed, 'count': len(processed)}
            else:
                result = self._apply(conn, action, job, actor)
            conn.execute('INSERT INTO receipts VALUES(?,?,?)',(key, request, canonical(result)))
            conn.commit()
            return result
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def snapshot(self):
        with closing(self.connect()) as conn:
            conn.execute('BEGIN')
            jobs = [self._public(r) for r in conn.execute('SELECT * FROM jobs ORDER BY id')]
            counts = {s: sum(j['status'] == s for j in jobs) for s in STATES}
            valid, length = self._chain_valid(conn)
            recent = [{'seq': r['seq'], 'hash':r['hash'], **json.loads(r['payload'])}
                      for r in conn.execute('SELECT * FROM audit ORDER BY seq DESC LIMIT 30')]
            return dict(jobs=jobs, counts=counts, audit=recent, audit_verified=valid, audit_events=length)

    @staticmethod
    def _chain_valid(conn):
        expected, length = GENESIS, 0
        valid = True
        for row in conn.execute('SELECT * FROM audit ORDER BY seq'):
            length += 1
            if row['prev_hash'] != expected or row['hash'] != sha((expected+row['payload']).encode()) or row['seq'] != length:
                valid = False
            expected = row['hash']
        return valid, length
