import concurrent.futures
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from cloudshift.engine import Engine, Conflict
from cloudshift.server import make_server


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/'test.db'
        self.e=Engine(self.db)
        self.e.seed(12)
    def tearDown(self): self.tmp.cleanup()
    def run_cmd(self, action, job, key, actor='operator'):
        return self.e.command(action,actor,key,job)
    def test_failure_retry_and_dependency(self):
        with self.assertRaises(Conflict):
            self.run_cmd('stage','site-004','blocked')
        result=self.run_cmd('stage','site-002','fail')
        self.assertEqual(result['status'],'FAILED')
        self.assertEqual(self.run_cmd('stage','site-002','fail'),result)
        result=self.run_cmd('stage','site-002','retry')
        self.assertEqual((result['status'],result['attempts']),('VERIFIED',2))
        self.assertEqual(result['source_hash'],result['stage_hash'])
    def test_batch_dependency_order_and_replay(self):
        first=self.e.command('stage_batch','op','batch')
        self.assertEqual(first['count'],9)
        self.assertEqual(self.e.command('stage_batch','op','batch'),first)
        self.assertEqual(self.e.command('stage_batch','op','batch2')['count'],4)
        self.assertEqual(self.e.snapshot()['counts']['VERIFIED'],12)
        with self.assertRaises(Conflict):
            self.e.command('stage_batch','other','batch2')
    def test_approve_cutover_rollback(self):
        with self.assertRaises(Conflict):
            self.run_cmd('cutover','site-001','no')
        for job in ('site-001','site-004'):
            self.run_cmd('stage',job,job+'-stage')
            self.run_cmd('approve',job,job+'-approval','approver')
        with self.assertRaises(Conflict): self.run_cmd('cutover','site-004','blocked')
        with self.assertRaises(Conflict): self.run_cmd('cutover','site-001','same','approver')
        for job in ('site-001','site-004'):
            self.assertEqual(self.run_cmd('cutover',job,job+'-cut')['active_target'],'staged')
        with self.assertRaises(Conflict): self.run_cmd('rollback','site-001','badrollback')
        for job in ('site-004','site-001'):
            self.assertEqual(self.run_cmd('rollback',job,job+'-rollback')['active_target'],'source')
        self.assertEqual(Engine(self.db).snapshot()['counts']['ROLLED_BACK'],2)
        self.assertTrue(self.e.snapshot()['audit_verified'])
    def test_checksum_tamper_prevents_cutover(self):
        self.run_cmd('stage','site-001','stage')
        self.run_cmd('approve','site-001','approve','reviewer')
        with self.e.connect() as c: c.execute("UPDATE jobs SET staged=? WHERE id='site-001'",(b'bad',))
        with self.assertRaises(Conflict): self.run_cmd('cutover','site-001','cut')
        self.assertEqual(self.e.snapshot()['counts']['APPROVED'],1)
    def test_concurrent_duplicate_is_once(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _:self.run_cmd('stage','site-001','dup'),range(24)))
        self.assertTrue(all(r==results[0] for r in results))
        self.assertEqual(self.e.snapshot()['audit_events'],2)
        self.assertEqual(results[0]['attempts'],1)
    def test_audit_database_guards_and_tamper(self):
        self.run_cmd('stage','site-001','stage')
        with self.e.connect() as c:
            with self.assertRaises(sqlite3.DatabaseError): c.execute("UPDATE audit SET payload='{}'")
            with self.assertRaises(sqlite3.DatabaseError): c.execute('DELETE FROM audit')
            c.execute('DROP TRIGGER audit_no_update')
            c.execute("UPDATE audit SET payload='{}' WHERE seq=1")
        self.assertFalse(self.e.snapshot()['audit_verified'])
    def test_http_contract(self):
        server=make_server(self.e,port=0)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        url=f'http://127.0.0.1:{server.server_port}'
        def go(path,data=None,heads=None):
            with urlopen(Request(url+path,data=data,headers=heads or {}),timeout=3) as r: return r.read()
        try:
            self.assertIn(b'CloudShift',go('/'))
            self.assertEqual(len(json.loads(go('/api/snapshot'))['jobs']),12)
            token=json.loads(go('/api/session'))['token']
            data=json.dumps(dict(action='stage',job='site-001',actor='operator')).encode()
            with self.assertRaises(HTTPError) as x: go('/api/commands',data)
            self.assertEqual(x.exception.code,403)
            result=json.loads(go('/api/commands', data, {'X-CloudShift-Token':token,'Idempotency-Key':'test'}))
            self.assertEqual(result['status'],'VERIFIED')
            with self.assertRaises(HTTPError) as x: go('/api/commands',data,{'X-CloudShift-Token':token,'Idempotency-Key':'other'})
            self.assertEqual(x.exception.code,409)
        finally:
            server.shutdown();server.server_close();thread.join()


if __name__=='__main__': unittest.main()
