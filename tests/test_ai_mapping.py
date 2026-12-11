"""AI 색상 자동 매핑: 확신 높은 품번은 저장(완료), 애매하면 미리 선택만, 사람이 저장한 품번은 그대로, 전부 완료면 결과 재구성."""
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_hybrid_mapping as helper  # noqa: E402
import color_mapping as m  # noqa: E402
import ai_mapping as ai  # noqa: E402


def jpeg():
    out = io.BytesIO()
    Image.new('RGB', (800, 800), 'gray').save(out, 'JPEG')
    return out.getvalue()


class AiMappingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / 'tests')
        self.home = patch.object(ai, 'HOME', Path(self.tmp.name))
        self.home.start()
        ai.save_settings(dict(api_key='sk-ant-' + 'x' * 40, model='claude-sonnet-5-5', auto=True))

    def tearDown(self):
        self.home.stop()
        self.tmp.cleanup()

    def job(self, codes):
        items, n = [], 0
        for code, urls in codes.items():
            for url in urls:
                items.append(helper.item(n, code, '60', url, True))
                n += 1
        job = helper.HybridMappingTests().job(self.tmp.name, items)
        job.brand['hybrid_mapping'] = False
        job.id, job.logs = 'job1', []
        job.log = lambda text, level='INFO': job.logs.append((level, text))
        job.queue = [dict(id='0', status='SUCCESS', code=c) for c in codes]
        return job

    def run_ai(self, job, answers):
        """answers: {품번: (photos, main)} — 사진 번호·색상 번호는 1부터(색상 1=Charcoal, 2=Gray)."""
        calls = []

        def fake_call(job_, key, model, content):
            code = next(b['text'] for b in content if b['type'] == 'text').split('품번: ')[1].split('\n')[0]
            calls.append((code, model, sum(b['type'] == 'image' for b in content)))
            photos, main = answers[code]
            return dict(photos=photos, main=main), dict(input_tokens=1000, output_tokens=100)
        ai.RUNS[job.id] = dict(state='running', done=0, total=0, auto_completed=0, review=0, skipped=0, errors=[], message='')
        with patch.object(ai, '_call', fake_call), patch.object(ai, '_image_bytes', lambda job_, image: jpeg()):
            ai.run(job)
        return calls, ai.status(job)

    def test_confident_group_completes_and_finalizes(self):
        job = self.job({'STYLE': ['https://img/charcoal.jpg', 'https://img/gray.jpg', 'https://img/size.jpg']})
        calls, status = self.run_ai(job, {'STYLE': ([
            dict(photo=1, kind='product', colors=[1], confidence='high'),
            dict(photo=2, kind='product', colors=[2], confidence='high'),
            dict(photo=3, kind='not_product', colors=[], confidence='high')], [dict(color=1, photo=1), dict(color=2, photo=2)])})
        self.assertEqual(calls, [('STYLE', 'claude-sonnet-5-5', 3)])
        view = m.snapshot(job)
        group = view['groups'][0]
        self.assertTrue(group['complete'])
        self.assertTrue(group['ai_auto'])
        self.assertTrue(view['finalized'])  # 전부 완료 → 결과 재구성까지
        self.assertTrue(status['finalized'])
        rows = {r['raw']['색상코드']: r['raw'] for r in m.final_items(job, view)}
        self.assertEqual(rows['60']['대표이미지'], 'https://img/charcoal.jpg')
        self.assertEqual(rows['AC']['대표이미지'], 'https://img/gray.jpg')
        self.assertNotIn('size.jpg', rows['60']['추가이미지'] + rows['AC']['추가이미지'])

    def test_unsure_group_is_only_preselected(self):
        job = self.job({'STYLE': ['https://img/a.jpg', 'https://img/b.jpg']})
        self.run_ai(job, {'STYLE': ([
            dict(photo=1, kind='product', colors=[1], confidence='high'),
            dict(photo=2, kind='product', colors=[2], confidence='medium', reason='그레이/차콜 애매')], [])})
        view = m.snapshot(job)
        group = view['groups'][0]
        self.assertFalse(group['complete'])
        self.assertEqual(group['confirmed'], [])                       # 저장 안 함
        self.assertEqual([len(i['assigned_colors']) for i in group['images']], [1, 1])  # 미리 선택
        self.assertIn('검토 필요', group['ai_note'])
        self.assertFalse(view['finalized'])

    def test_colour_without_confident_photo_needs_review(self):
        job = self.job({'STYLE': ['https://img/a.jpg']})
        self.run_ai(job, {'STYLE': ([dict(photo=1, kind='product', colors=[1], confidence='high')], [])})
        group = m.snapshot(job)['groups'][0]
        self.assertFalse(group['complete'])
        self.assertIn('사진 없는 색상', group['ai_note'])

    def test_human_saved_group_is_left_alone(self):
        job = self.job({'STYLE': ['https://img/a.jpg', 'https://img/b.jpg'], 'OTHER': ['https://img/c.jpg', 'https://img/d.jpg']})
        view = m.snapshot(job)
        style = next(g for g in view['groups'] if g['code'] == 'STYLE')
        m.save_color(job, dict(group_id=style['id'], color_id=style['colors'][0]['id'], image_ids=[style['images'][1]['id']], expected_revision=view['revision']))
        both = ([dict(photo=1, kind='product', colors=[1], confidence='high'), dict(photo=2, kind='product', colors=[2], confidence='high')], [])
        calls, status = self.run_ai(job, {'STYLE': both, 'OTHER': both})
        self.assertEqual([c[0] for c in calls], ['OTHER'])            # 사람이 저장한 STYLE은 판정 안 함
        groups = {g['code']: g for g in m.snapshot(job)['groups']}
        self.assertEqual(groups['STYLE']['confirmed'], [style['colors'][0]['id']])
        self.assertTrue(groups['OTHER']['complete'])
        self.assertEqual(status['auto_completed'], 1)

    def test_settings_hide_key_and_reject_bad_key(self):
        settings = ai.public_settings()
        self.assertTrue(settings['has_key'])
        self.assertEqual(settings['key_hint'], '…xxxx')
        self.assertNotIn('api_key', settings)
        with self.assertRaises(ValueError):
            ai.save_settings(dict(api_key='not-a-key'))

    def test_auto_start_after_crawl_only_when_enabled(self):
        self.assertTrue(ai.enabled_for_auto())
        ai.save_settings(dict(auto=False))
        self.assertFalse(ai.enabled_for_auto())


if __name__ == '__main__':
    unittest.main()
