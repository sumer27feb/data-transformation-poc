import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from botocore.exceptions import ClientError
from app.execution.workspace_manager import WorkspaceManager
from app.execution.result_persistence import (
    ResultPersistence, ResultConflictError, ResultIntegrityError,
    ResultNotFoundError, ResultStateError,
)
from app.models.job_execution import JobExecution, ExecutionStatus, ExecutionSummary
from app.services.s3_service import S3Service
from test_job_execution import make_execution


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ResultPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s3 = S3Service()
        cls.run_id = uuid4()
        print(f'Live S3 bucket: {cls.s3.bucket}')
        print(f'Test run: {cls.run_id}')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager = WorkspaceManager(s3_service=self.s3, workspace_root=Path(self.temp.name))
        data = make_execution(ExecutionStatus.PERSISTING)
        if isinstance(data, JobExecution):
            data = data.model_dump(mode='python')
        data['summary'] = None
        self.execution = JobExecution.model_validate(data)
        self.w = self.manager.create_workspace(self.execution.execution_id)
        self.p = ResultPersistence(s3_service=self.s3)
        # Keep live test objects separate from normal execution discovery.
        self.p.processed_prefix += f'_result_tests/{self.run_id}/'
        self.p.execution_prefix += f'_result_tests/{self.run_id}/'
        self.fixture()

    def fixture(self, accepted=6, rejected=4):
        self.w.input_path.write_bytes(b'{"source":1}\n' * (accepted + rejected))
        self.w.log_path.write_bytes(b'Spark completed\n')
        for directory in (self.w.accepted_dir, self.w.rejected_dir, self.w.summary_dir):
            directory.mkdir(parents=True, exist_ok=True)
            for path in directory.glob('part-*.json'):
                path.unlink()
            (directory / '_SUCCESS').touch()
        (self.w.accepted_dir / 'part-00000.json').write_bytes(b'{"id":1}\n' * accepted)
        (self.w.rejected_dir / 'part-00000.json').write_bytes(b'{"raw_record":"bad"}\n' * rejected)
        (self.w.summary_dir / 'part-00000.json').write_text(json.dumps(dict(input_count=accepted+rejected, accepted_count=accepted, rejected_count=rejected))+'\n', encoding='utf-8')

    def consolidate(self):
        return self.p.consolidate_results(self.execution, self.w)

    def test_normal_consolidation(self):
        r = self.consolidate()
        self.assertEqual(r.summary, ExecutionSummary(input_count=10, accepted_count=6, rejected_count=4))
        for f in (r.accepted, r.rejected, r.summary_file):
            self.assertEqual(f.size_bytes, len(f.path.read_bytes()))
            self.assertEqual(f.checksum, sha(f.path.read_bytes()))
        self.assertEqual(r.accepted.record_count, 6)
        self.assertEqual(r.rejected.record_count, 4)

    def test_missing_success_marker(self):
        (self.w.accepted_dir / '_SUCCESS').unlink()
        with self.assertRaises(ResultNotFoundError): self.consolidate()

    def test_missing_output_directory(self):
        import shutil
        shutil.rmtree(self.w.rejected_dir)
        with self.assertRaises(ResultNotFoundError): self.consolidate()

    def test_ignore_nonpartition_files(self):
        (self.w.accepted_dir / '.part-00000.json.crc').write_bytes(b'invalid')
        (self.w.accepted_dir / 'other.json').write_bytes(b'invalid')
        self.assertEqual(self.consolidate().accepted.record_count, 6)

    def test_multiple_partitions_and_duplicates(self):
        (self.w.accepted_dir / 'part-00000.json').write_bytes(b'{"id":1}\r\n'*3)
        (self.w.accepted_dir / 'part-00001.json').write_bytes(b'{"id":1}\n'*2+b'{"id":1}')
        r = self.consolidate()
        self.assertEqual(r.accepted.path.read_bytes(), b'{"id":1}\n'*6)

    def test_invalid_json(self):
        (self.w.accepted_dir / 'part-00000.json').write_bytes(b'{bad}\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()
        self.assertFalse(self.w.accepted_path.exists())
        self.assertFalse(list(self.w.consolidated_dir.glob('*.part')))

    def test_nonobject_json(self):
        (self.w.accepted_dir / 'part-00000.json').write_bytes(b'[]\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_nonstandard_number(self):
        (self.w.accepted_dir / 'part-00000.json').write_bytes(b'{"x":NaN}\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_invalid_utf8(self):
        (self.w.accepted_dir / 'part-00000.json').write_bytes(b'{"x":"\xff"}\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_blank_output_line(self):
        (self.w.accepted_dir / 'part-00000.json').write_bytes(b'\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_input_count_mismatch(self):
        self.w.input_path.write_bytes(b'{}\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_accepted_count_mismatch(self):
        (self.w.accepted_dir / 'part-00000.json').write_bytes(b'{}\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()
        self.assertFalse(self.w.summary_path.exists())

    def test_rejected_count_mismatch(self):
        (self.w.rejected_dir / 'part-00000.json').write_bytes(b'{}\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_missing_summary_record(self):
        (self.w.summary_dir / 'part-00000.json').write_bytes(b'')
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_duplicate_summary_record(self):
        path = self.w.summary_dir / 'part-00000.json'
        path.write_bytes(path.read_bytes()*2)
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_invalid_summary_counts(self):
        (self.w.summary_dir / 'part-00000.json').write_bytes(b'{"input_count":10,"accepted_count":6,"rejected_count":3}\n')
        with self.assertRaises(ResultIntegrityError): self.consolidate()

    def test_empty_input(self):
        self.fixture(0,0)
        r = self.consolidate()
        self.assertEqual(r.accepted.size_bytes,0)
        self.assertEqual(r.rejected.size_bytes,0)
        self.assertEqual(r.accepted.checksum,sha(b''))

    def test_all_rejected(self):
        self.fixture(0,10)
        self.assertEqual(self.consolidate().accepted.size_bytes,0)

    def test_all_accepted(self):
        self.fixture(10,0)
        self.assertEqual(self.consolidate().rejected.size_bytes,0)

    def test_existing_destination(self):
        self.w.accepted_path.write_bytes(b'original')
        with self.assertRaises(ResultConflictError): self.consolidate()
        self.assertEqual(self.w.accepted_path.read_bytes(),b'original')

    def test_wrong_state(self):
        execution = self.execution.model_copy(update={'status':ExecutionStatus.RUNNING})
        with self.assertRaises(ResultStateError): self.p.consolidate_results(execution,self.w)

    def test_workspace_identity_mismatch(self):
        execution = self.execution.model_copy(update={'execution_id':uuid4()})
        with self.assertRaises(ResultIntegrityError): self.p.consolidate_results(execution,self.w)

    def test_live_complete_persistence(self):
        r = self.p.persist_results(self.execution,self.w)
        self.assertEqual(r.summary.input_count,10)
        for metadata,path in ((r.outputs.accepted,self.w.accepted_path),(r.outputs.rejected,self.w.rejected_path),(r.outputs.summary,self.w.summary_path),(r.log_file,self.w.log_path)):
            verified = self.s3.verify_uploaded_file(metadata.key,expected_size_bytes=metadata.size_bytes,expected_checksum=metadata.checksum,expected_content_type=metadata.content_type)
            self.assertEqual(verified['checksum'],sha(path.read_bytes()))
            with self.s3.client.get_object(Bucket=self.s3.bucket,Key=metadata.key)['Body'] as body:
                self.assertEqual(body.read(),path.read_bytes())

    def test_live_empty_outputs(self):
        self.fixture(0,0)
        r = self.p.persist_results(self.execution,self.w)
        self.assertEqual(r.outputs.accepted.size_bytes,0)
        self.assertEqual(r.outputs.rejected.size_bytes,0)
        self.assertEqual(r.outputs.accepted.checksum,sha(b''))

    def test_live_immutable_upload(self):
        r = self.consolidate()
        key = self.p.build_output_keys(self.execution)['accepted']
        self.p.upload_result_file(key,r.accepted)
        with self.assertRaises(ResultConflictError): self.p.upload_result_file(key,r.accepted)

    def test_local_checksum_mismatch(self):
        r = self.consolidate()
        with self.assertRaises(ResultIntegrityError):
            self.p.upload_result_file(self.p.build_output_keys(self.execution)['accepted'],replace(r.accepted,checksum='0'*64))

    def test_local_size_mismatch(self):
        r = self.consolidate()
        with self.assertRaises(ResultIntegrityError):
            self.p.upload_result_file(self.p.build_output_keys(self.execution)['accepted'],replace(r.accepted,size_bytes=r.accepted.size_bytes+1))

    def test_live_wrong_remote_checksum(self):
        r = self.p.persist_execution_log(self.execution,self.w)
        with self.assertRaises(ValueError):
            self.s3.verify_uploaded_file(r.key,expected_size_bytes=r.size_bytes,expected_checksum='0'*64)

    def test_live_independent_log(self):
        r = self.p.persist_execution_log(self.execution,self.w)
        self.assertEqual(r.checksum,sha(self.w.log_path.read_bytes()))
        self.assertEqual(r.key,self.p.build_output_keys(self.execution)['log'])

    def test_missing_log(self):
        self.w.log_path.unlink()
        with self.assertRaises(ResultNotFoundError): self.p.persist_results(self.execution,self.w)
        self.assertEqual(self.s3.list_object_keys(self.p.processed_prefix+str(self.execution.execution_id)+'/'),[])

    def test_live_partial_upload_conflict(self):
        r = self.consolidate()
        keys = self.p.build_output_keys(self.execution)
        self.p.upload_result_file(keys['rejected'],r.rejected)
        with self.assertRaises(ResultConflictError): self.p.persist_consolidated_results(self.execution,self.w,r)
        keys_found = self.s3.list_object_keys(self.p.processed_prefix+str(self.execution.execution_id)+'/')
        self.assertIn(keys['accepted'],keys_found)
        self.assertNotIn(keys['summary'],keys_found)


if __name__ == '__main__':
    unittest.main(verbosity=2)
