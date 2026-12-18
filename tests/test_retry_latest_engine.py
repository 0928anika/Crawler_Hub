"""Real workers: retry old failures with installed code, preserving successful rows."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from openpyxl import load_workbook

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
import tasks
import registry


class RetryLatestEngineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.app=self.root/'app';self.app.mkdir();self.brands=self.root/'brands';self.brands.mkdir()
        for path in (ROOT/'app').glob('*.py'):shutil.copy2(path,self.app/path.name)
        self.enterContext(patch.object(tasks,'ROOT',self.app))
        self.enterContext(patch.object(tasks,'HOME',self.root/'runtime'))
        self.enterContext(patch.dict(os.environ,CRAWLER_HUB_SOURCE_ROOT=str(self.app)))
        (self.app/'retry_shared.py').write_text("VALUE='shared-old'\n",'utf-8')
        (self.brands/'retry_brand_helper.py').write_text("VALUE='brand-old'\n",'utf-8')
        self.key='future_adapter';self.publish('old',fail=True)

    def publish(self,version,*,fail=False,script=None,extra_helper=False):
        filename=script or self.key+'.py'
        extra='from future_common_helper import VALUE as extra\n' if extra_helper else "extra=''\n"
        code="PORTAL_API_VERSION = 1\nfrom retry_shared import VALUE as shared\nfrom retry_brand_helper import VALUE as brand\n"+extra
        code+="def crawl(ctx):\n"
        if fail:code+="    if ctx.product_code!='GOOD':\n        ctx.fail_item('old code failure');return\n"
        code+="    ctx.emit_result(dict(product_code=ctx.product_code,product_name="+repr(version)+"+' '+shared+' '+brand+' '+extra,color='BLACK',product_url='https://example.test/'+ctx.product_code))\n"
        (self.brands/filename).write_bytes(code.encode())
        metadata=dict(id=self.key,name='미래 테스트 크롤러',script=filename,code_hash=hashlib.sha256(code.encode()).hexdigest(),output_headers=['품번','상품명','색상','상품 링크'],guide=dict(pattern='.+',required_columns=['품번']),interface='portal_v1',mapping_mode='automatic',image_mode='url',execution_level=1,crawl_source='테스트')
        (self.brands/(self.key+'.json')).write_text(json.dumps(metadata,ensure_ascii=False),'utf-8')
        return registry.get_brand(self.key)

    def old_job(self,codes=('GOOD','BAD')):
        job=tasks.Job(registry.get_brand(self.key),['품번'],[[code] for code in codes],False,selected=[],name='원래 작업명')
        job.run();self.assertEqual(job.queue[0]['status'],'SUCCESS',job.logs)
        self.assertTrue(all(q['status']=='FAILED' for q in job.queue[1:]),job.logs)
        return job

    def file_hashes(self,path):
        return {p.relative_to(path).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in path.rglob('*') if p.is_file() and '__pycache__' not in p.parts}

    def test_saved_failure_uses_latest_code_and_new_helpers_preserving_success_and_excel(self):
        job=self.old_job();old_engine=job.engine_root;old_files=self.file_hashes(old_engine)
        success=copy.deepcopy(job.items[0]);journal=(job.dir/'results.jsonl').read_bytes();selected=list(job.selected);rows=copy.deepcopy(job.rows)
        (self.app/'retry_shared.py').write_text("VALUE='shared-new'\n",'utf-8')
        package=self.app/'helper_package';package.mkdir();(package/'__init__.py').write_text('','utf-8')
        (package/'values.py').write_text("VALUE='new-helper'\n",'utf-8')
        (self.app/'future_common_helper.py').write_text('from helper_package.values import VALUE\n','utf-8')
        (self.brands/'retry_brand_helper.py').write_text("VALUE='brand-new'\n",'utf-8')
        self.publish('new',extra_helper=True)
        job=tasks.Job.load(job.dir);job.prepare_rerun('retry-failed')
        self.assertEqual([q['status'] for q in job.queue],['SUCCESS','WAITING'])
        self.assertEqual(job.rows,rows);self.assertEqual(job.selected,selected);self.assertEqual(job.name,'원래 작업명')
        self.assertEqual(job.items[0],success);self.assertEqual((job.dir/'results.jsonl').read_bytes(),journal)
        self.assertNotEqual(job.engine_root,old_engine);self.assertEqual(job.engine_root.parent,job.dir/'engine-versions')
        self.assertIn('future_common_helper.py',job.engine_manifest);self.assertIn('helper_package/values.py',job.engine_manifest);job.verify_engine()
        self.assertEqual(self.file_hashes(old_engine),old_files)
        job.run();self.assertEqual([q['status'] for q in job.queue],['SUCCESS','SUCCESS'],job.logs)
        self.assertEqual(job.items[0]['raw'],success['raw']);self.assertIn('new shared-new brand-new new-helper',job.items[1]['raw']['상품명'])
        book=load_workbook(job.dir/'result.xlsx',read_only=True,data_only=True);sheet=list(book['결과'].values);book.close()
        self.assertEqual(len(sheet),3);self.assertIn('old shared-old brand-old',sheet[1][1]);self.assertIn('new shared-new',sheet[2][1])
        loaded=tasks.Job.load(job.dir);self.assertEqual(loaded.engine_root,job.engine_root);loaded.verify_engine()
        self.assertEqual([q['status'] for q in loaded.queue],['SUCCESS','SUCCESS'])

    def test_shared_helper_only_update_is_used_without_a_crawler_hash_change(self):
        job=self.old_job();old_hash=job.crawler_hash;old_engine=job.engine_root
        # Make the old failure retryable without changing the adapter itself.
        (self.app/'retry_shared.py').write_text("VALUE='shared-new'\n",'utf-8')
        job.prepare_rerun('retry-failed');self.assertEqual(job.crawler_hash,old_hash)
        self.assertNotEqual(job.engine_root,old_engine);self.assertIn("shared-new",(job.engine_root/'retry_shared.py').read_text('utf-8'))

    def test_unchanged_installed_code_reuses_verified_snapshot(self):
        job=self.old_job();engine=job.engine_root;job.prepare_rerun('retry-failed')
        self.assertEqual(job.engine_root,engine);job.verify_engine()

    def test_corrupted_previous_snapshot_does_not_block_recovery_from_current_code(self):
        job=self.old_job();old_engine=job.engine_root;(old_engine/'retry_shared.py').write_text('broken','utf-8')
        job.prepare_rerun('retry-failed');self.assertNotEqual(job.engine_root,old_engine);job.verify_engine()

    def test_latest_registration_can_rename_the_script_without_reentering_inputs(self):
        job=self.old_job();self.publish('renamed',script='renamed_adapter.py');job.prepare_rerun('retry-failed');job.run()
        self.assertEqual(job.engine_script,'brands/renamed_adapter.py');self.assertEqual(job.queue[1]['status'],'SUCCESS',job.logs)

    def test_continue_uses_current_code_and_preserves_finished_results(self):
        job=self.old_job();job.queue[1]['status']='CANCELLED';self.publish('continued')
        job.prepare_rerun('continue');job.run()
        self.assertIn('old shared-old',job.items[0]['raw']['상품명']);self.assertIn('continued',job.items[1]['raw']['상품명'])

    def test_legacy_job_without_an_engine_can_retry_using_latest_registration(self):
        job=self.old_job();job.engine_root=None;job.engine_script=None;job.engine_manifest={};self.publish('recovered')
        job.prepare_rerun('retry-failed');job.run()
        self.assertEqual(job.queue[1]['status'],'SUCCESS',job.logs);self.assertIn('recovered',job.items[1]['raw']['상품명'])

    def test_active_job_is_not_replaced(self):
        job=self.old_job();self.publish('new');engine=job.engine_root;job.state='running'
        with self.assertRaisesRegex(ValueError,'진행 중'):job.prepare_rerun('retry-failed')
        self.assertEqual(job.engine_root,engine)

    def assert_failed_prepare_preserved(self,job,before):
        self.assertEqual(job.engine_root,before['engine']);self.assertEqual(job.brand,before['brand']);self.assertEqual(job.queue,before['queue'])
        self.assertEqual(job.state,'completed');self.assertEqual((job.dir/'progress.json').read_bytes(),before['progress'])
        self.assertEqual((job.dir/'results.jsonl').read_bytes(),before['journal'])

    def before(self,job):
        return dict(engine=job.engine_root,brand=copy.deepcopy(job.brand),queue=copy.deepcopy(job.queue),progress=(job.dir/'progress.json').read_bytes(),journal=(job.dir/'results.jsonl').read_bytes())

    def test_missing_or_invalid_latest_registration_never_falls_back_silently(self):
        job=self.old_job();before=self.before(job)
        (self.brands/(self.key+'.py')).write_text('changed without matching metadata','utf-8')
        with self.assertRaisesRegex(ValueError,'최신 크롤러'):job.prepare_rerun('retry-failed')
        self.assert_failed_prepare_preserved(job,before)
        (self.brands/(self.key+'.json')).unlink()
        with self.assertRaises(ValueError):job.prepare_rerun('retry-failed')
        self.assert_failed_prepare_preserved(job,before)

    def test_copy_failure_leaves_old_engine_and_retry_queue_unchanged(self):
        job=self.old_job();before=self.before(job);self.publish('new')
        with patch.object(tasks.shutil,'copy2',side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError,'disk full'):job.prepare_rerun('retry-failed')
        self.assert_failed_prepare_preserved(job,before);self.assertFalse(list(job.dir.glob('.engine-*')))

    def test_checkpoint_failure_rolls_back_job_and_keeps_previous_engine(self):
        job=self.old_job();before=self.before(job);self.publish('new')
        with patch.object(job,'checkpoint',side_effect=OSError('progress write failed')):
            with self.assertRaisesRegex(OSError,'progress write failed'):job.prepare_rerun('retry-failed')
        self.assert_failed_prepare_preserved(job,before);job.verify_engine()
        job.prepare_rerun('retry-failed');job.run();self.assertEqual(job.queue[1]['status'],'SUCCESS',job.logs)

    def test_new_revision_is_loaded_when_history_directory_moves(self):
        job=self.old_job();self.publish('new');job.prepare_rerun('retry-failed');job.run()
        moved=self.root/'moved'/job.id;moved.parent.mkdir();shutil.copytree(job.dir,moved)
        loaded=tasks.Job.load(moved);self.assertEqual(loaded.engine_root,moved/'engine-versions'/job.engine_root.name);loaded.verify_engine()


if __name__=='__main__':unittest.main()
