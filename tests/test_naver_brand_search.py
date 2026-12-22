"""Regression cases for the public Naver brand search page and its cached lists."""
import importlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('app', 'brands')]
from naver_brand_search import search_results
import fahrenheit_naver_official as fahrenheit


def query(uid, code, rows, page=1):
    return {
        'queryKey': ['keywordSearch', 'list', {'channelUid': uid, 'keyword': code, 'pageSize': 40}, page],
        'state': {'status': 'success', 'data': {'keyword': code, 'simpleProducts': rows, 'totalCount': len(rows)}},
    }


def html(state, *queries):
    return ('<script>window.__PRELOADED_STATE__=' + json.dumps(state) + ';</script>'
            '<script>window.__QUERY_STATE__=' + json.dumps({'queries': queries}) + ';</script>')


class NaverSearchTests(unittest.TestCase):
    def test_official_search_reads_only_requested_store_and_model(self):
        # The first case mirrors the live FPFBH4204 page. Other adapters keep their own model rules.
        cases = [
            ('fahrenheit_naver_official', 'FPFBH4204', 'FPFBH4204', '13700094439'),
            ('crocs_naver_official', '202651-02S', '202651-02S', '5892438157'),
            ('palmsprings_naver_official', 'SKZM264353', 'SKZM264353', '13881889941'),
            ('bestibelli_official', 'BPDJX7626', 'BPDJX7626', '13763163321'),
            ('cindy_naver_official', 'CDTA26W01', 'CDTA26W01', '13760142231'),
            ('tandy_naver_official', 'HA18001', 'HA18001set', '4856118807'),
            ('castelbajac_official', 'BGFWDW702', 'BGFWDW702BK', '13828048787'),
            ('superior_naver_official', 'IW0FOJO40587', 'IW0FOJO40587', '12679161534'),
            ('venus_naver_official', 'VBR1823', 'VBR1823', '13706088384'),
        ]
        for name, code, model, number in cases:
            with self.subTest(brand=name):
                if not (ROOT / 'brands' / (name + '.py')).exists():
                    continue  # 오베론에 없는 브랜드(신디·탠디)는 디벨롭에서만 검사
                mod = importlib.import_module(name)
                uid = getattr(mod, 'CHANNEL_UID', 'official')
                state = dict(channel=dict(brandUrl=mod.STORE, channelUid=uid),
                             keywordSearch={}, keywordSearchCondition=dict(keyword=code))
                row = dict(id=int(number), name='상품 (' + model + ')', channel=dict(channelUid=uid),
                           naverShoppingSearchInfo=dict(modelName=model))
                other = dict(id=12345678, name='다른 상품', naverShoppingSearchInfo=dict(modelName='OTHER'))
                page = Mock(_castel_next_request=0)
                page.goto.return_value.status = 200
                page.url = mod.SITE + '/' + mod.STORE + '/search?q=' + code
                page.content.return_value = html(state, query('other', code, []), query(uid, code, [], 2),
                                                 query(uid, code, [row, other]))
                if mod is fahrenheit:
                    links, channel, exact = mod.resolve_product(Mock(), page, code)
                    self.assertEqual((channel, exact), (uid, code))
                    numbers = list(links)
                elif mod.STORE == 'crocs':
                    numbers = list(mod.discover(Mock(), page, code)[0])
                elif mod.STORE == 'castelbajac':
                    numbers = list(mod.discover(Mock(), page, code))
                elif mod.STORE == 'superior':
                    with patch.object(mod, 'existing_product_tab', return_value=page):
                        numbers = mod.resolve_numbers(Mock(), Mock(), code)
                else:
                    numbers = mod.resolve_numbers(Mock(), Mock(), code, page=page)
                self.assertEqual(numbers, [number])
                self.assertEqual(page.goto.call_count, 1)
                page.locator.assert_not_called()

    def test_empty_results_ignore_recommendations_and_normalization(self):
        state = dict(channel=dict(brandUrl='fahrenheit', channelUid='uid'))
        page = Mock()
        page.content.return_value = html(state, {'queryKey': ['keywordSearch','normalizedKeyword','FPFBH4204']},
                                         {'queryKey': ['recommended'], 'state': {'data': {'id': 12345}}},
                                         query('uid', 'FPFBH4204', []))
        with patch.object(fahrenheit, 'navigate'), self.assertRaisesRegex(fahrenheit.ProductNotFound, '검색 결과 0건'):
            fahrenheit.discover(Mock(), page, 'FPFBH4204')

    def test_incomplete_or_foreign_list_does_not_trigger_shorter_model(self):
        state = dict(channel=dict(brandUrl='fahrenheit', channelUid='uid'), keywordSearch={})
        incomplete = query('uid', 'FPFBH4204', [])
        incomplete['state']['data']['totalCount'] = 1
        for entry in (query('other','FPFBH4204', []), query('uid','FPFBH420', []),
                      query('uid','FPFBH4204', [], 2), incomplete,
                      query('uid','FPFBH4204', [{'id':123, 'channel':{'channelUid':'other'}}])):
            page = Mock()
            page.content.return_value = html(state, entry)
            with patch.object(fahrenheit, 'navigate') as nav, self.assertRaisesRegex(ValueError, '검색 응답 확인 실패'):
                fahrenheit.resolve_product(Mock(), page, 'FPFBH4204')
            self.assertEqual(nav.call_count, 1)

    def test_page_two_wins_over_empty_legacy_state_and_page_one(self):
        state = dict(channel=dict(channelUid='uid'), keywordSearch=dict(keyword='X', totalCount=0, simpleProducts=[]))
        source = html(state, query('uid','X', []), query('uid','X', [{'id':2,'name':'undefined'}], 2))
        self.assertEqual(search_results(source, state, 'X', '/search?q=X&page=2')['simpleProducts'],
                         [{'id':2,'name':'undefined'}])
