"""Bangbang composites must never reappear in a reviewed gallery or export."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app'), str(ROOT/'brands')]
import bangbang_official as bang
import color_mapping as mapping
import photo_exclusion as photos
import tasks
from color_palette import normalize_palette
from registry import get_brand
from schema import field_for


class CompositeTests(unittest.TestCase):
    def test_shortening_preserves_coordinates_and_drops_overflow(self):
        prefix = 'https://img.example/'
        self.assertEqual(bang.short_source(prefix+'a.jpg?utm_source=abc&id=3#abc'), prefix+'a.jpg?id=3')
        box = (0, 710, 900, 1520)
        base = prefix+'a.jpg'
        overhead = len(bang.crop_url(base, box, source_format='JPEG').replace('&q=95', '').replace('&cx=0', ''))
        source = prefix+'x'*(200-overhead)+'a.jpg'
        url = bang.crop_address(source, box, 'JPEG')
        self.assertEqual(len(url), 200)
        self.assertEqual(parse_qs(urlsplit(url).query),
                         dict(url=[source], cy=['710'], cw=['900'], ch=['810']))
        self.assertEqual(bang.crop_address(source+'x', box, 'JPEG'), '')

    def test_split_and_validate_each_response(self):
        sheet = Image.new('L', (900, 4000), 255)
        draw = ImageDraw.Draw(sheet)
        for y in (480, 550, 620, 690, 760, 820):
            draw.rectangle((63, y, 201, y+42), fill=0)
        draw.rectangle((0, 970, 899, 2269), fill=160)
        draw.rectangle((250, 2400, 650, 3119), fill=60)
        draw.rectangle((63, 3280, 837, 3819), fill=100)
        regions = bang.photo_regions(sheet)
        self.assertEqual([r for r, _ in regions], ['pose', 'product', 'product', 'notice'])
        pose, flat, close, notice = [box for _, box in regions]
        self.assertLessEqual(notice[3], pose[1])
        self.assertLessEqual(pose[3], flat[1])
        self.assertLessEqual(flat[3], close[1])
        buf = io.BytesIO()
        sheet.save(buf, 'PNG')
        original = dict(status='accessible', data=buf.getvalue(), digest='sheet',
                        width=900, height=4000, format='PNG')
        source = 'https://img.example/AB123.jpg'

        def response(ctx, url, *args):
            if url == source:
                return original
            params = parse_qs(urlsplit(url).query)
            return dict(original, digest=url, width=int(params['cw'][0]), height=int(params['ch'][0]))

        with patch.object(bang, 'inspect', side_effect=response):
            gallery, info = bang.collect_photos(Mock(), [], [source])
        self.assertEqual([r for r, _ in gallery], ['pose', 'product', 'product'])
        self.assertEqual([r for r, _ in info], ['notice'])
        with patch.object(bang, 'inspect', return_value=original):
            self.assertEqual(bang.collect_photos(Mock(), [], [source]), ([], []))


class ReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = patch.object(tasks, 'HOME', Path(folder.name))
        home.start()
        self.addCleanup(home.stop)
        job = self.job = tasks.Job(get_brand('bangbang_official'), ['품번'], [['NPMT92']], True,
                                   ['main_image', 'additional_images', 'detail_page'])
        gallery = [(role, 'https://img.example/'+role+'.jpg') for role in ('thumbnail', 'pose', 'product', 'detail')]
        info = [('size', 'https://img.example/AB_S.jpg'), ('notice', 'https://img.example/info.jpg')]
        self.urls = [url for _, url in gallery+info]
        markup = bang.build_detail(Mock(), gallery, info)
        headers = job.brand['output_headers']
        job.current_task = '0'
        job.accept(dict(kind='row', sheet='결과', header=True, row=headers), {})
        for _, url in gallery:
            values = dict(product_code='NPMT92', product_name='팬츠', product_url='https://bangbangmall.com/product/p/1/',
                          color='네이비', main_image=url, detail_page=markup)
            unmapped = dict(colors=normalize_palette([dict(color_name='네이비')]), image_url=url,
                            detail_mode='site_shared', shared_detail_html=markup)
            job.accept(dict(kind='row', sheet='결과', row=[values.get(field_for(h)) for h in headers],
                            header=False, unmapped=unmapped), {'결과': headers})
        job.current_task = None
        job.state = 'completed'
        job.queue[0]['status'] = 'SUCCESS'
        job.done = 1
        job.checkpoint()

    def check_detail(self, markup, expected):
        self.assertEqual([img['src'] for img in BeautifulSoup(markup, 'html.parser').select('img')], expected)

    def assign(self, url):
        view = mapping.snapshot(self.job)
        group = view['groups'][0]
        image_id = next(i['id'] for i in group['images'] if i['url'] == url)
        entry = dict(group_id=group['id'], color_id=group['colors'][0]['id'], image_ids=[image_id])
        saved = mapping.save_colors(self.job, dict(expected_revision=view['revision'], entries=[entry]))
        mapping.finalize(self.job, dict(expected_revision=saved['revision']))

    def test_exclude_then_assign(self):
        view = photos.gallery(self.job)
        self.assertEqual([i['url'] for i in view['photos']], self.urls[:4])
        photos.save(self.job, dict(expected_revision=view['revision'], map_next=True,
                                   excluded_ids=[i['id'] for i in view['photos'][:2]]))
        group = mapping.snapshot(self.job)['groups'][0]
        self.assertEqual([i['url'] for i in group['images']], self.urls[2:4])
        self.check_detail(mapping.detail_preview(self.job, group['id'])['html'], self.urls[2:])
        self.check_detail(mapping.visible_items(self.job)[0]['raw']['상세페이지 HTML'], self.urls[2:])
        self.assign(self.urls[2])
        row = mapping.visible_items(self.job)[0]['raw']
        self.assertEqual(row['대표이미지'], self.urls[2])
        self.assertEqual(row['추가이미지'].split(','), [self.urls[2]]*5)
        self.check_detail(row['상세페이지 HTML'], self.urls[2:])

    def test_no_review_uses_explicit_selection_only(self):
        self.assign(self.urls[3])
        self.check_detail(mapping.visible_items(self.job)[0]['raw']['상세페이지 HTML'], self.urls[3:])

    def test_no_oversize_manual_addition(self):
        with self.assertRaisesRegex(ValueError, '200자'):
            mapping.prepare_added_image(self.job, dict(url='https://img.example/'+'b'*200+'.jpg'))
