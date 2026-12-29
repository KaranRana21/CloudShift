"""AWS staging worker; deploy with Terraform only after review and explicit approval.

Stage-only adapter, not the complete local control plane. SQS partial batch responses.
S3 source version must be pinned. S3 destination is deterministic per job and digest.
"""
import hashlib
import json
import os
import re

JOB = re.compile(r'^[a-zA-Z0-9_-]{1,80}$')
DIGEST = re.compile(r'^[a-f0-9]{64}$')
MAX_BYTES = 10 * 1024 * 1024


class ValidationError(Exception):
    pass


def process(body, s3, ddb, bucket, table):
    if not isinstance(body,dict):
        raise ValidationError('object required')
    job, digest, version = (body.get(k) for k in ('job_id','sha256','source_version'))
    if not (isinstance(job,str) and JOB.fullmatch(job) and isinstance(digest,str) and DIGEST.fullmatch(digest) and isinstance(version,str) and version and len(version)<=1024):
        raise ValidationError('valid job_id, sha256 and source_version required')
    key = {'job_id':{'S':job}}
    response = ddb.get_item(TableName=table,Key=key,ConsistentRead=True)
    if response.get('Item'):
        old=response['Item']
        if old['sha256']['S'] != digest or old['source_version']['S'] != version:
            raise ValidationError('job ID already used for a different snapshot')
        staged=s3.get_object(Bucket=bucket,Key=old['dest_key']['S'],VersionId=old['dest_version']['S'])
        if staged['ContentLength']>MAX_BYTES or hashlib.sha256(staged['Body'].read(MAX_BYTES+1)).hexdigest()!=digest:
            raise ValidationError('recorded version integrity check failed')
        return 'replayed'
    source=s3.get_object(Bucket=bucket,Key=f'source/{job}/snapshot',VersionId=version)
    if source['ContentLength']>MAX_BYTES:
        raise ValidationError('source object exceeds 10 MiB staging limit')
    data=source['Body'].read(MAX_BYTES+1)
    if len(data)>MAX_BYTES or hashlib.sha256(data).hexdigest()!=digest:
        raise ValidationError('source checksum mismatch')
    dest=f'staged/{job}/{digest}'
    result=s3.put_object(Bucket=bucket,Key=dest,Body=data,ServerSideEncryption='AES256')
    dest_version=result['VersionId']
    staged=s3.get_object(Bucket=bucket,Key=dest,VersionId=dest_version)
    if hashlib.sha256(staged['Body'].read(MAX_BYTES+1)).hexdigest()!=digest:
        raise ValidationError('staged checksum mismatch')
    try:
        ddb.put_item(TableName=table,Item={**key,'sha256':{'S':digest},'source_version':{'S':version},'dest_key':{'S':dest},'dest_version':{'S':dest_version},'status':{'S':'VERIFIED'}},ConditionExpression='attribute_not_exists(job_id)')
    except ddb.exceptions.ConditionalCheckFailedException:
        # Concurrent delivery may create an extra S3 version, but only one logical receipt.
        return process(body,s3,ddb,bucket,table)
    return 'verified'


def handler(event, context):
    import boto3
    s3, ddb = boto3.client('s3'), boto3.client('dynamodb')
    failures=[]
    for msg in event['Records']:
        try:
            result=process(json.loads(msg['body']),s3,ddb,os.environ['BUCKET'],os.environ['TABLE'])
            print(json.dumps({'message_id':msg['messageId'],'result':result}))
        except Exception as exc:
            # No bodies or credentials in logs. Persistent invalid jobs expire into DLQ.
            print(json.dumps({'message_id':msg['messageId'],'error':type(exc).__name__}))
            failures.append({'itemIdentifier':msg['messageId']})
    return {'batchItemFailures':failures}
