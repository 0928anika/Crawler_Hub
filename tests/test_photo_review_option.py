"""새 크롤링의 '사진 제외하기 사용' 선택(2026-12-18): 끄면 사진 검수 단계 없이 기존 매핑·결과 흐름."""
from pathlib import Path
import json,sys,tempfile,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'tests')]
import automatic_photo_review
import color_mapping as mapping
import photo_exclusion as photos
import server
import storage
import tasks
from test_photo_workflow import fixture


class Option(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.home=Path(folder.name)
        for context in (patch.object(tasks,'HOME',self.home),patch('detail_information.source_text_sections',return_value={})):
            context.start();self.addCleanup(context.stop)
        self.job=fixture()

    def off(self):
        self.job.photo_review=False;self.job.checkpoint();return self.job

    def test_default_jobs_keep_photo_review(self):
        self.assertTrue(photos.enabled(self.job))
        self.assertTrue(self.job.summary()['photo_review'])

    def test_off_skips_photo_review_and_keeps_manual_mapping(self):
        job=self.off();summary=job.summary()
        self.assertFalse(summary['photo_review']);self.assertFalse(summary['photo_exclusion'])
        self.assertFalse(photos.enabled(job));self.assertFalse(automatic_photo_review.enabled(job))
        self.assertTrue(summary['color_mapping_required'])  # 수동 매핑 브랜드는 바로 색상 매핑
        with self.assertRaises(ValueError):photos.gallery(job)

    def test_off_survives_reload_and_history(self):
        self.off()
        loaded=tasks.Job.load(self.job.dir)
        self.assertFalse(loaded.photo_review);self.assertFalse(photos.enabled(loaded))
        record=next(r for r in tasks.history() if r['id']==self.job.id)
        self.assertFalse(record['photo_exclusion'])

    def test_old_job_without_option_keeps_photo_review(self):
        progress=self.job.dir/'progress.json';data=json.loads(progress.read_text(encoding='utf-8'));data.pop('photo_review',None)
        progress.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
        self.assertTrue(tasks.Job.load(self.job.dir).photo_review)

    def test_turn_on_later_only_before_mapping(self):
        job=self.off()
        result=server.set_photo_review(job,dict(enabled=True))
        self.assertTrue(result['job']['photo_review']);self.assertTrue(photos.enabled(job))
        self.assertTrue(json.loads((job.dir/'progress.json').read_text(encoding='utf-8'))['photo_review'])
        job.photo_review=False
        with patch.object(mapping,'read_state',return_value={'groups':{'g':{}}}):
            with self.assertRaisesRegex(ValueError,'바꿀 수 없습니다'):server.set_photo_review(job,dict(enabled=True))

    def test_last_choice_is_remembered(self):
        with patch.object(storage,'HOME',self.home):
            self.assertTrue(storage.save_settings(dict(photo_review=True))['photo_review'])
            self.assertFalse(storage.save_settings(dict(photo_review=False))['photo_review'])
            self.assertFalse(storage.save_settings(dict(selected=['main_image']))['photo_review'])


if __name__=='__main__':unittest.main()
