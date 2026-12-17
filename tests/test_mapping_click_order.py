"""색상 매핑에서 클릭한 순서 = 최종 대표(1번)·추가(2번~) 순서."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_hybrid_mapping as helper  # noqa: E402
import color_mapping as m  # noqa: E402
import local_images  # noqa: E402


class MappingClickOrderTests(unittest.TestCase):
    def job(self, folder):
        urls = ['https://img/a.jpg', 'https://img/b.jpg', 'https://img/c.jpg']
        return helper.HybridMappingTests().job(folder, [helper.item(n, 'STYLE', '60', url, True) for n, url in enumerate(urls)])

    def test_click_order_sets_main_then_additional_and_survives_reopen(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            job = self.job(folder)
            v = m.snapshot(job)
            g = v['groups'][0]
            ids = {i['url']: i['id'] for i in g['images']}
            red, blue = [c['id'] for c in g['colors']]
            clicked = [ids['https://img/c.jpg'], ids['https://img/a.jpg']]                 # 갤러리 순서와 반대로 클릭
            v = m.save_color(job, dict(group_id=g['id'], color_id=red, image_ids=clicked, expected_revision=v['revision']))
            self.assertEqual(v['groups'][0]['orders'][red], clicked)                       # 다시 열어도 클릭 순서 유지
            v = m.save_color(job, dict(group_id=g['id'], color_id=blue, image_ids=[ids['https://img/b.jpg']], expected_revision=v['revision']))
            v = m.finalize(job, dict(expected_revision=v['revision']))
            rows = {r['raw']['색상명'] or r['raw']['색상코드']: r['raw'] for r in m.final_items(job, v)}
            first = rows[g['colors'][0]['color_name'] or g['colors'][0]['color_code']]
            self.assertEqual(first['대표이미지'], 'https://img/c.jpg')
            self.assertEqual(first['추가이미지'].split(',')[0], 'https://img/a.jpg')

    def test_crop_urls_keep_first_selected_image_in_additional_only_export(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            job = self.job(folder)
            job.selected = ['additional_images']
            job.brand.update(hybrid_mapping=False, additional_only_from_first=True)
            view = m.snapshot(job)
            group = view['groups'][0]
            chosen = list(reversed(group['images']))
            for color in group['colors']:
                view = m.save_color(job, dict(group_id=group['id'], color_id=color['id'],
                                              image_ids=[i['id'] for i in chosen], expected_revision=view['revision']))
            m.finalize(job, dict(expected_revision=view['revision']))
            headers, *rows = m.export_sheet(job)
            expected = [i['url'] for i in chosen] + [chosen[-1]['url']] * 2
            self.assertEqual(len(rows), len(group['colors']))
            for row in rows:
                self.assertEqual(row[headers.index('추가이미지')].split(','), expected)

    def test_url_candidates_with_ocr_premapping_open_selected(self):
        # URL 크롭(크로커다일 등): emit_unmapped(mapped_color=…, review_required=False) → 매핑 화면에 처음부터 선택·확정
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            job = self.job(folder)
            job.brand.update(hybrid_mapping=False)
            palette = job.items[0]['unmapped']['colors']
            target = palette[0]
            job.items[1]['unmapped'].update(preassigned_color_id=target['id'], mapping_evidence='Windows OCR "Charcoal"', review_required=False)
            view = m.snapshot(job)
            group = view['groups'][0]
            image = next(i for i in group['images'] if i['url'] == 'https://img/b.jpg')
            color = next(c for c in group['colors'] if c['color_code'] == target['color_code'])
            self.assertEqual(image['assigned_colors'], [color['id']])
            others = [i for i in group['images'] if i['url'] != 'https://img/b.jpg']
            self.assertTrue(all(not i['assigned_colors'] for i in others))

    def test_saved_state_without_order_keeps_gallery_order(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as folder:
            job = self.job(folder)
            v = m.snapshot(job)
            g = v['groups'][0]
            ids = [i['id'] for i in g['images']]
            red, blue = [c['id'] for c in g['colors']]
            state = dict(revision=1, groups={g['id']: dict(assignments={ids[2]: [red], ids[0]: [red], ids[1]: [blue]},
                                                            confirmed=[red, blue], image_signature=g['signature'])})
            (job.dir / 'color_mapping.json').write_text(json.dumps(state), encoding='utf-8')
            v = m.finalize(job, dict(expected_revision=1))
            rows = m.final_items(job, v)
            red_row = next(r['raw'] for r in rows if r['raw']['대표이미지'] in ('https://img/a.jpg', 'https://img/c.jpg'))
            self.assertEqual(red_row['대표이미지'], 'https://img/a.jpg')                    # 예전 저장분: 갤러리 순서

    def test_local_file_names_follow_click_order(self):
        view = dict(groups=[dict(id='g', code='STYLE', orders={'a': ['z', 'x']},
                                 colors=[dict(id='a', color_code='01', color_name='red')],
                                 images=[dict(id=i, assigned_colors=['a'], asset_path=f'images/{i}.jpg') for i in ('x', 'y', 'z')])])
        entries = local_images.plan(view, ['main_image', 'additional_images'], 5)[('g', 'a')]
        self.assertEqual([(e['image_id'], e['filename']) for e in entries],
                         [('z', 'STYLE_01.jpg'), ('x', 'STYLE_01_02.jpg'), ('y', 'STYLE_01_03.jpg')])


if __name__ == '__main__':
    unittest.main()


class EmitUnmappedPremapTests(unittest.TestCase):
    def ctx(self, folder, events):
        from crawler_sdk import CrawlContext
        return CrawlContext('u', Path(folder) / 'r.xlsx', 0, ['main_image', 'additional_images'], ['품번', '상품명', '색상', '상품 링크', '대표이미지', '추가이미지'],
                            lambda: None, lambda kind, **data: events.append((kind, data)), input_item={'품번': 'X1'}, mapping_mode='manual', image_mode='url')

    def test_premapped_url_candidate_carries_color_and_evidence(self):
        events = []
        with tempfile.TemporaryDirectory() as folder:
            ctx = self.ctx(folder, events)
            palette = [{'color_name': '카키', 'color_code': '47'}, {'color_name': '다크그레이', 'color_code': '97'}]
            ctx.emit_unmapped({'product_name': 'P', 'product_url': 'https://a/p'}, palette, 'https://wsrv.nl/?url=https://a/1.jpg',
                              mapped_color=palette[1], mapping_evidence='Windows OCR "다크그레이 97"', review_required=False)
            ctx.emit_unmapped({'product_name': 'P', 'product_url': 'https://a/p'}, palette, 'https://wsrv.nl/?url=https://a/2.jpg')
            with self.assertRaises(ValueError):
                ctx.emit_unmapped({'product_name': 'P', 'product_url': 'https://a/p'}, palette, 'https://wsrv.nl/?url=https://a/3.jpg',
                                  mapped_color={'color_name': '레드', 'color_code': '10'}, mapping_evidence='x')
        rows = [d['unmapped'] for k, d in events if k == 'row' and d.get('unmapped')]
        self.assertEqual(len(rows), 2)
        chosen = next(c for c in rows[0]['colors'] if c['color_code'] == '97')
        self.assertEqual((rows[0]['preassigned_color_id'], rows[0]['review_required']), (chosen['id'], False))
        self.assertNotIn('preassigned_color_id', rows[1])
