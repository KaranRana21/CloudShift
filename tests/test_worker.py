import hashlib
import io
import unittest
from aws.worker import process, ValidationError


class FakeS3:
    def __init__(self):
        self.objects={('source/site-001/snapshot','v1'):b'synthetic bytes'}
        self.versions=1
    def get_object(self,Bucket,Key,VersionId):
        data=self.objects[(Key,VersionId)]
        return {'ContentLength':len(data),'Body':io.BytesIO(data)}
    def put_object(self,Bucket,Key,Body,ServerSideEncryption):
        self.versions+=1
        version='v'+str(self.versions)
        self.objects[(Key,version)]=Body
        return {'VersionId':version}


class FakeDDB:
    class exceptions:
        class ConditionalCheckFailedException(Exception): pass
    def __init__(self): self.items={}
    def get_item(self,TableName,Key,ConsistentRead):
        item=self.items.get(Key['job_id']['S'])
        return {'Item':item} if item else {}
    def put_item(self,TableName,Item,ConditionExpression):
        job=Item['job_id']['S']
        if job in self.items: raise self.exceptions.ConditionalCheckFailedException()
        self.items[job]=Item


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.s3,self.ddb=FakeS3(),FakeDDB()
        self.body={'job_id':'site-001','sha256':hashlib.sha256(b'synthetic bytes').hexdigest(),'source_version':'v1'}
    def run_worker(self): return process(self.body,self.s3,self.ddb,'fake','fake')
    def test_stage_idempotent_replay(self):
        self.assertEqual(self.run_worker(),'verified')
        self.assertEqual(self.run_worker(),'replayed')
        self.assertEqual(self.s3.versions,2)
    def test_bad_source_hash(self):
        self.body['sha256']='a'*64
        with self.assertRaises(ValidationError): self.run_worker()
        self.assertEqual(self.ddb.items,{})
    def test_reuse_different_snapshot(self):
        self.run_worker()
        self.body['sha256']='a'*64
        with self.assertRaises(ValidationError): self.run_worker()
    def test_replay_tamper(self):
        self.run_worker()
        self.s3.objects[(f"staged/site-001/{self.body['sha256']}",'v2')]=b'bad'
        with self.assertRaises(ValidationError): self.run_worker()
    def test_reject_path_traversal(self):
        self.body['job_id']='../outside'
        with self.assertRaises(ValidationError): self.run_worker()

if __name__=='__main__': unittest.main()
