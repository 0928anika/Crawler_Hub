import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
sys.path.insert(0, str(ROOT / 'brands'))

import color_mapping
import eland_integrated as crawler
import tasks
from crawler_sdk import CrawlContext
from registry import get_brand
from storage import parse_input, validate_input


FIRST = 'LV17008491'
SECOND = 'LV18012326'
OTHER = 'LV19015442'
CODE = 'TGTM26T01'


def search_html(total, pairs):
    cards = ''.join(f'<a class="ui-item__link" href="/i/item?itemNo={item}&amp;lowerVendNo={seller}"></a>'
                    for item, seller in pairs)
    return f'<em data-searchresult-total>{total}</em><div id="searchPageList">{cards}</div>'


def listing(item, seller, model=CODE):
    main = dict(itemNo=item, lowerVendNo=seller, modelNo=model, itemName='팬츠 ' + model,
                itemTcode='10', sellprice=39000, orgSellprice=49000, brandName='브랜드',
                itemImage=[dict(imagePath=f'{item}.jpg', imageDcode='010')])
    detail = dict(itemMain=main, itemDesc=dict(itemDescdocumentCon=f'<p>{seller} 상세</p>'))
    return '<script>const itemDetailJson = ' + json.dumps(dict(itemDetail=detail)) + ';</script>'


def option(item, seller, label, kind='10'):
    return dict(itemNo=item, lowerVendNo=seller, itemOptionNo='10', itemOptionTcode=kind,
                itemOptionName=label, sellPrice=39000)


def response(rows):
    return json.dumps(dict(resultCode='200', data=dict(itemOption=rows)))


class ElandIntegratedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.brand = get_brand('eland_integrated')

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        override = patch.object(tasks, 'HOME', self.root)
        override.start()
        self.addCleanup(override.stop)

    def test_seller_entry_and_worker_input(self):
        self.assertTrue(self.brand['available'])
        self.assertEqual((self.brand['collection_type'], self.brand['source_type']), ('seller', 'eland'))
        self.assertEqual(self.brand['execution_resources']['sites'], ['elandmall.co.kr'])
        values = dict(codes=CODE + '\nANJS26165', seller_id='lv17008491,\nCN003546; LV17008491  ' + SECOND)
        result, headers, rows = validate_input(values, self.brand)
        self.assertTrue(result['valid'])
        self.assertEqual(headers, ['품번', '판매자번호'])
        self.assertEqual([r[1] for r in rows], [f'{FIRST},CN003546,{SECOND}'] * 2)
        job = tasks.Job(self.brand, headers, rows, True)
        job.edit_targets({'add': 'A1\nA2\t' + OTHER})
        self.assertEqual([r[1] for r in job.rows], [rows[0][1]] * 4)
        self.assertEqual(tasks.Job.load(job.dir).rows, job.rows)

    def test_excel_cannot_replace_job_sellers(self):
        book = Workbook()
        book.active.append(['판매자번호', '품번'])
        book.active.append([OTHER, CODE])
        buf = io.BytesIO()
        book.save(buf)
        book.close()
        data = dict(file=base64.b64encode(buf.getvalue()).decode(), seller_id=FIRST + ' ' + SECOND)
        self.assertEqual(parse_input(data, self.brand)[1], [[CODE, FIRST + ',' + SECOND]])

    def test_empty_and_invalid_sellers_fail_closed(self):
        for bad in ('', ' , ', 'LV123', '블랙', FIRST + ',ALL', 'CN0035467'):
            with self.subTest(value=bad), self.assertRaisesRegex(ValueError, '판매자번호'):
                parse_input(dict(codes=CODE, seller_id=bad), self.brand)
            with self.assertRaises(crawler.CollectionError):
                crawler.seller_ids(bad)

    def test_search_pages_include_all_selected_sellers_only(self):
        pages = [search_html(3, [('1', OTHER), ('1', OTHER), ('2', FIRST)]),
                 search_html(3, [('2', FIRST), ('2', SECOND)])]
        with patch.object(crawler, 'get', side_effect=pages) as get:
            self.assertEqual(crawler.search(Mock(), CODE, [SECOND, FIRST]), [('2', SECOND), ('2', FIRST)])
            self.assertEqual(get.call_args.args[2]['from'], 2)

    def test_no_match_and_unreadable_search_have_distinct_job_errors(self):
        ctx = Mock(product_code=CODE, item={'판매자번호': FIRST})
        for page, reason in [(search_html(1, [('1', OTHER)]), '지정 판매자 상품 없음'),
                             (search_html(0, []), '검색 결과 0건'), ('<html/>', '검색 건수 확인 실패')]:
            with patch.object(crawler, 'get', return_value=page) as get:
                with self.assertRaisesRegex(crawler.CollectionError, reason):
                    crawler.crawl(ctx)
                self.assertIn(reason, ctx.fail_item.call_args.args[0])
                get.assert_called_once()
        ctx.emit_unmapped.assert_not_called()

    def test_details_recheck_item_seller_and_model_before_options(self):
        for detail in (listing('1', SECOND), listing('2', FIRST), listing('1', FIRST, CODE + 'A')):
            ctx = Mock(product_code=CODE, item={'판매자번호': FIRST + ',' + SECOND})
            with patch.object(crawler, 'get', side_effect=[search_html(1, [('1', FIRST)]), detail]) as get:
                with self.assertRaises(crawler.CollectionError):
                    crawler.crawl(ctx)
                self.assertEqual(get.call_count, 2)
                ctx.emit_unmapped.assert_not_called()

    def test_foreign_color_size_price_never_leak_to_metadata(self):
        events = []
        ctx = CrawlContext('unused', self.root/'worker.xlsx', 0,
                           ['size', 'price', 'regular_price'], self.brand['output_headers'], lambda: None,
                           lambda kind, **event: events.append(event), {'품번': CODE, '판매자번호': FIRST},
                           mapping_mode='manual')
        colors = [option('1', FIRST, 'BLACK (BK)'), option('1', OTHER, 'WT 화이트'),
                  option('1', FIRST, 'AA 대표칼라')]
        sizes = [option('1', FIRST, '090', '20'), dict(option('1', OTHER, '100', '20'), sellPrice=1)]
        pages = [search_html(2, [('1', FIRST), ('2', OTHER)]), listing('1', FIRST),
                 response(colors), response(sizes)]
        with patch.object(crawler, 'get', side_effect=pages), patch.object(crawler, 'gallery') as gallery:
            crawler.crawl(ctx)
            ctx.finish()
            gallery.assert_not_called()
        records = [dict(zip(self.brand['output_headers'], e['row'])) for e in events if e.get('header') is False]
        self.assertEqual(len(records), 1)
        self.assertEqual([records[0][key] for key in ['판매자번호', '색상코드', '사이즈', '판매가', '정상가']],
                         [FIRST, 'BK', '090', 39000, 49000])

    def test_mapping_uses_photo_seller_link_and_detail(self):
        headers, rows = parse_input(dict(codes=CODE, seller_id=FIRST + ',' + SECOND), self.brand)
        job = tasks.Job(self.brand, headers, rows, True, ['main_image', 'detail_page'])
        job.current_task = '0'
        local = {}
        ctx = CrawlContext('unused', self.root/'photos.xlsx', 0, job.selected, self.brand['output_headers'],
                           lambda: None, lambda kind, **event: job.accept(dict(event, kind=kind), local),
                           dict(zip(headers, rows[0])), mapping_mode='manual')
        pages = [search_html(2, [('1', FIRST), ('2', SECOND)]), listing('1', FIRST),
                 response([option('1', FIRST, '09 BLACK')]), listing('2', SECOND),
                 response([option('2', SECOND, '10 WHITE')])]
        check = dict(status='accessible', width=800, height=900, format='JPEG')
        with patch.object(crawler, 'get', side_effect=pages), patch.object(crawler, 'check_public_image', return_value=check):
            crawler.crawl(ctx)
            ctx.finish()
        job.queue[0]['status'] = 'SUCCESS'
        view = color_mapping.snapshot(job)
        result = color_mapping.final_items(job, view)
        self.assertEqual(len(result), 2)
        for row, seller in zip(result, [FIRST, SECOND]):
            self.assertEqual(row['raw']['판매자번호'], seller)
            self.assertIn(seller, row['source_url'])
            self.assertIn(seller, row['raw']['상세페이지 HTML'])
            self.assertNotIn(SECOND if seller == FIRST else FIRST, row['raw']['상세페이지 HTML'])
