"""Offline Naver Brand Store regressions. No personal browser or network is used."""
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from openpyxl import load_workbook
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'app'), str(ROOT/'brands')]
import color_mapping
import photo_exclusion
import renomashirts_naver_official as shirts
from crawler_sdk import CrawlContext
from registry import get_brand
from schema import preview
from storage import validate_input


KEY = 'renomashirts_naver_official'
CODE = 'RPFSL1-120'
NUMBER = '12345678901'
URL = shirts.SITE + '/products/' + NUMBER
CHANNEL = dict(brandUrl='renomashirts', channelUid='test-uid')
CDN = 'https://shop-phinf.pstatic.net/fixture/'
BODY = ('<div class="se-main-container"><p>슬림핏</p><img src="' + CDN + 'body.jpg">'
        '<img src="' + CDN + 'banner.jpg"><p>배송 안내</p><h3>사이즈표</h3><table><tr><td>어깨</td>'
        '<td>42</td></tr></table></div>')


def product(model=CODE+'-WH'):
    return dict(id=int(NUMBER), name='레노마 셔츠 ' + model, channel=CHANNEL,
                naverShoppingSearchInfo=dict(modelName=model), salePrice=98000,
                benefitsView=dict(discountedSalePrice=69000),
                category=dict(wholeCategoryName='남성의류 > 셔츠'),
                options=[dict(groupName='사이즈'), dict(groupName='색상')],
                optionCombinations=[
                    dict(optionName1='095', optionName2='화이트(WH)', price=0, stockQuantity=0),
                    dict(optionName1='100', optionName2='화이트(WH)', price=0, stockQuantity=5)],
                productInfoProvidedNoticeView={'basic':{'색상':'화이트', '제조국':'한국'}},
                productImages=[dict(imageType='OPTIONAL', url=CDN+'extra.jpg'),
                               dict(imageType='REPRESENTATIVE', url=CDN+'main.jpg'),
                               dict(imageType='OPTIONAL', url=CDN+'copy.jpg'),
                               dict(imageType='OPTIONAL', url=CDN+'a'*200+'.jpg')])


def item(data):
    return dict(product=data, source=BODY, number=NUMBER, url=URL)


def photo(url, **kwargs):
    with Image.new('RGB', (600, 600), 'navy' if url.endswith('main.jpg') else 'gray') as image:
        buf = io.BytesIO()
        image.save(buf, 'JPEG')
    return dict(status='accessible', data=buf.getvalue())


class BrowserTests(unittest.TestCase):
    def test_registration_and_input(self):
        brand = get_brand(KEY)
        self.assertEqual(brand['display_name'], '레노마셔츠 (네이버 공식)')
        self.assertTrue(brand['available'] and brand['photo_exclusion'] and brand['hybrid_mapping'])
        self.assertEqual(brand['execution_resources']['sites'], ['naver-shopping'])
        self.assertTrue(brand['execution_resources']['browser'])
        self.assertNotEqual(get_brand('renomashirts_official')['site_url'], brand['site_url'])
        codes = brand['guide']['examples'] + [NUMBER, URL+'?NaPm=abc']
        result, _, _ = validate_input({'codes':'\n'.join(codes)}, brand)
        self.assertTrue(result['valid'])
        self.assertFalse(result['warnings'])
        self.assertEqual(shirts.identifier(URL+'?NaPm=abc'), NUMBER)
        self.assertEqual(shirts.identifier('rpfsl1-120'), CODE)
        for value in [shirts.SITE, URL.replace('renomashirts','other'), URL.replace('.com/', '.com.evil/'),
                      URL.replace('https://', 'https://user@'), '1234', '']:
            with self.assertRaises(ValueError):
                shirts.identifier(value)

    def test_model_precedence_boundaries_and_shade(self):
        self.assertTrue(shirts.matches(product('RPFSL1120WH'), CODE))
        self.assertFalse(shirts.matches(product(CODE+'-GY'), 'RPFSL1120WH'))
        self.assertFalse(shirts.matches(dict(product(CODE+'0'), name=CODE), CODE))
        self.assertTrue(shirts.matches(dict(name='긴팔 셔츠 [RPFSL1-120-WH]'), CODE))
        self.assertFalse(shirts.matches(dict(name='셔츠 RPFSL1-1200'), CODE))
        self.assertFalse(shirts.matches(dict(name='RPFSL1-120 RPFSL1-121 모음'), CODE))

    def test_search_paging_and_validation(self):
        ctx, page = Mock(), Mock()
        def navigate(ctx, page, url):
            self.assertIn('ignoreExp=1', url)
            page.url = url
            row = product(CODE+'0') if 'page=1' in url else dict(product(), id=int(NUMBER)+1)
            return dict(channel=CHANNEL, keywordSearch=dict(keyword=CODE, totalCount=2, simpleProducts=[row]))
        with patch.object(shirts, 'navigate', side_effect=navigate) as nav:
            self.assertEqual(shirts.resolve(ctx, page, CODE), {str(int(NUMBER)+1): 'test-uid'})
            self.assertEqual(nav.call_count, 2)
            self.assertEqual(shirts.resolve(ctx, page, NUMBER), {NUMBER: None})
            self.assertEqual(nav.call_count, 2)

    def test_runtime_search_state_excludes_cached_lists(self):
        page = Mock(url=shirts.SITE+'/search?q='+CODE)
        def query(uid, number):
            return dict(queryKey=['keywordSearch','list',dict(channelUid=uid,keyword=CODE),1],
                        state=dict(data=dict(keyword=CODE,totalCount=1,simpleProducts=[dict(product(),id=number)])))
        state = dict(channel=CHANNEL, queries=[query('wrong',123456), query('test-uid',NUMBER)])
        with patch.object(shirts, 'navigate', return_value=state):
            self.assertEqual(shirts.resolve(Mock(), page, CODE), {NUMBER:'test-uid'})
        page.content.assert_not_called()

    def test_csr_fallback_ignores_unrelated_store_and_similar_codes(self):
        page = Mock()
        page.locator.return_value.inner_text.return_value = '검색'
        page.locator.return_value.evaluate_all.return_value = [
            dict(href=URL.replace('renomashirts', 'other'), name=CODE),
            dict(href=URL+'1', name=CODE+'0'), dict(href=URL, name=CODE+'-WH')]
        rows, _ = shirts.rendered_search(Mock(), page, CODE)
        self.assertEqual([r['id'] for r in rows], [NUMBER])

    def test_rate_limit_is_reported_without_searching_alternate_codes(self):
        page = Mock(url=shirts.SITE)
        page.goto.return_value = Mock(status=429, headers={'retry-after':'180'})
        with self.assertRaisesRegex(shirts.chrome.RateLimited, '429'):
            shirts.resolve(Mock(), page, CODE)
        page.goto.assert_called_once()

    def test_wrong_channel_and_wrong_tab_are_rejected(self):
        browser = Mock(pages=[Mock(url=shirts.SITE+'2'), Mock(url='about:blank')])
        with self.assertRaisesRegex(ValueError, '탭 필요'):
            shirts.collect_browser_items(Mock(), browser, CODE)
        browser.new_cdp_session.assert_not_called()
        page = Mock(url=URL)
        page.goto.return_value = Mock(status=200)
        page.evaluate.return_value = dict(channel=CHANNEL)
        with self.assertRaisesRegex(ValueError, '채널 불일치'):
            shirts.read_product(Mock(), page, NUMBER, 'other')
        page.remove_listener.assert_called_once()
        self.assertNotEqual(shirts.chrome.broker_folder(shirts.__file__), shirts.chrome.broker_folder())

    def test_public_product_response_and_detail_checked_together(self):
        page = Mock(url=URL)
        def load(*args, **kwargs):
            callback = page.on.call_args.args[1]
            for tail, data in [('', product()), ('/contents/PC', dict(renderContent=BODY))]:
                request = Mock(url='https://brand.naver.com/n/v2/channels/test-uid/products/'+NUMBER+tail)
                response = request.response.return_value
                response.status = 200
                response.body.return_value = json.dumps(data).encode()
                callback(request)
            return Mock(status=200)
        page.goto.side_effect = load
        page.content.return_value = ''
        page.evaluate.side_effect = [dict(channel=CHANNEL), {}]
        result = shirts.read_product(Mock(), page, NUMBER, 'test-uid')
        self.assertEqual(result['source'], BODY)
        self.assertEqual(result['product']['id'], int(NUMBER))
        self.assertNotIn('channel', result['product'])


class OutputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.brand = get_brand(KEY)
        self.events = []

    def run_sdk(self, data, selection, code=CODE):
        path = self.folder/'output.xlsx'
        ctx = CrawlContext('unused', path, 0, selection, self.brand['output_headers'], lambda:None,
                           lambda kind,**d: self.events.append(d) if kind == 'row' and not d['header'] else None,
                           input_item={'품번':code}, mapping_mode='manual')
        ctx.configure_collection(shirts.__file__)
        with patch.object(shirts, 'broker_collect', return_value=[item(data)]) as broker, \
                patch.object(shirts.naver, 'check_public_image', side_effect=photo) as fetch:
            shirts.crawl(ctx)
            ctx.finish()
        self.assertEqual(broker.call_args.args[1], shirts.identifier(code))
        self.fetched = [call.args[0] for call in fetch.call_args_list]
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            heads, *rows = list(book.active.values)
            return [dict(zip(heads, row)) for row in rows]
        finally:
            book.close()

    def test_direct_link_photo_exclusion_and_excel(self):
        selected = ['size','price','regular_price','category','main_image','additional_images','detail_page']
        row, = self.run_sdk(product(), selected, URL+'?NaPm=tracking')
        self.assertEqual((row['품번'],row['색상명'],row['색상코드'],row['사이즈']), (CODE,'화이트','WH','095,100'))
        self.assertEqual((row['판매가'],row['정상가'],row['상품 링크']), (69000,98000,URL))
        self.assertEqual(row['대표이미지'], CDN+'main.jpg')
        self.assertEqual(row['추가이미지'].split(','), [CDN+'extra.jpg']*5)
        self.assertFalse(any(len(url)>200 or 'banner' in url for url in self.fetched))
        for text in ('어깨','body.jpg','한국'):
            self.assertIn(text, row['상세페이지 HTML'])
        self.assertNotIn('배송', row['상세페이지 HTML'])
        raw = dict(zip(self.brand['output_headers'], self.events[0]['row']))
        entry = preview(list(raw), list(raw.values()), selected)
        entry.update(id='0', task_id='0', raw=raw)
        job = SimpleNamespace(brand=self.brand, dir=self.folder, selected=selected, items=[entry],
                              queue=[dict(id='0',status='SUCCESS',code=CODE)], state='completed',
                              data_lock=threading.RLock(), save_lock=threading.RLock(), checkpoint=lambda:None,
                              save=lambda:None)
        view = photo_exclusion.gallery(job, preview=True)
        self.assertEqual({p['url'] for p in view['photos']}, {CDN+'main.jpg', CDN+'extra.jpg'})
        self.assertTrue(all(p['thumbnail_url'] for p in view['photos']))
        no_remote_images = patch('detail_information.image_information', return_value=[])
        no_remote_images.start()
        self.addCleanup(no_remote_images.stop)
        first = next(p for p in view['photos'] if p['url'] == CDN+'main.jpg')
        saved = photo_exclusion.save(job, dict(expected_revision=view['revision'], excluded_ids=[first['id']]))
        current, = color_mapping.visible_items(job)
        self.assertEqual(current['raw']['대표이미지'], CDN+'extra.jpg')
        self.assertNotIn('main.jpg', current['raw']['추가이미지'])
        # A reviewed detail contains selected photos, size chart and disclosure.
        markup = current['raw']['상세페이지 HTML']
        self.assertIn('extra.jpg', markup)
        self.assertNotIn('main.jpg', markup)
        self.assertNotIn('body.jpg', markup)
        self.assertIn('어깨', markup)
        self.assertIn('한국', markup)
        photo_exclusion.save(job, dict(expected_revision=saved['revision'], excluded_ids=[]))
        restored, = color_mapping.visible_items(job)
        self.assertEqual(restored['raw']['대표이미지'], CDN+'main.jpg')
        self.assertEqual(restored['raw']['사이즈'], '095,100')

    def test_after_review_each_color_keeps_its_own_listing_and_price(self):
        selected = ['main_image','size','price']
        self.run_sdk(product(), selected)
        raw = dict(zip(self.brand['output_headers'], self.events[0]['row']))
        second = dict(raw, **{'상품명': '블랙 셔츠', '색상': '블랙', '색상명': '블랙', '색상코드': 'BK',
                             '대표이미지': CDN+'black.jpg', '상품 링크': URL+'2', '네이버 상품번호': NUMBER+'2',
                             '판매가': 85000, '사이즈': '105'})
        entries = []
        for i, values in enumerate((raw, second)):
            entry = preview(list(values), list(values.values()), selected)
            entry.update(id=str(i), task_id='0', raw=values)
            entries.append(entry)
        job = SimpleNamespace(brand=self.brand, dir=self.folder, selected=selected, items=entries,
                              queue=[dict(id='0',status='SUCCESS',code=CODE)], state='completed',
                              data_lock=threading.RLock(), save_lock=threading.RLock(), checkpoint=lambda:None,
                              save=lambda:None)
        photo_exclusion.save(job, dict(expected_revision=0, excluded_ids=[]))
        rows = {e['raw']['색상코드']:e['raw'] for e in color_mapping.visible_items(job)}
        self.assertEqual(rows['WH']['상품 링크'], URL)
        for field in ('상품 링크','네이버 상품번호','상품명','판매가','사이즈'):
            self.assertEqual(rows['BK'][field], second[field])

    def test_color_specific_sizes_and_manual_mapping_for_shared_images(self):
        data = product(CODE)
        data['optionCombinations'].append(dict(optionName1='105', optionName2='BK(블랙)', price=1000))
        rows = self.run_sdk(data, ['main_image','size','price'])
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[0]['판매가'])
        self.assertIsNone(rows[0]['사이즈'])
        choices = self.events[0]['unmapped']['colors']
        self.assertEqual([(c['color_code'],c['size']) for c in choices], [('WH','095,100'),('BK','105')])
        self.events.clear()
        self.run_sdk(data, ['main_image'], 'RPFSL1120BK')
        choices = self.events[0]['unmapped']['colors']
        self.assertEqual([c['color_code'] for c in choices], ['BK'])
        self.assertNotIn('size', choices[0])

    def test_no_photo_fetch_on_metadata_only_and_size_only_option(self):
        data = product()
        data['options'] = [dict(groupName='사이즈')]
        for row in data['optionCombinations']:
            row.pop('optionName2')
        data.pop('productInfoProvidedNoticeView')
        data.pop('benefitsView')
        row, = self.run_sdk(data, ['size','regular_price'])
        self.assertEqual(self.fetched, [])
        self.assertEqual(row['색상코드'], 'WH')
        self.assertEqual(row['사이즈'], '095,100')
        self.assertIsNone(row['정상가'])
        self.assertIsNone(row['판매가'])

    def test_unverified_combinations_are_not_multiplied_across_colors(self):
        data = product(CODE)
        data.pop('optionCombinations')
        data['optionStandards'] = [dict(optionGroupName=group, optionName=label)
                                   for group, values in [('색상',['WH 화이트','BK 블랙']), ('사이즈',['095','100'])]
                                   for label in values]
        with self.assertRaisesRegex(ValueError, '사이즈 조합'):
            self.run_sdk(data, ['size'])
        self.assertFalse(self.events)

    def test_no_silent_mismatch(self):
        with self.assertRaisesRegex(ValueError, '색상코드'):
            self.run_sdk(product(CODE+'-GY'), ['main_image'])
        self.assertFalse(self.events)


if __name__ == '__main__':
    unittest.main()
