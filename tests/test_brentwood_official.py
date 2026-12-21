"""브렌우드(코오롱몰) — 2026-12-21 실사이트 BRVAW26411(BRX/GYD) 데이터로 만든 fixture."""
import json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'tests'),str(ROOT/'app'),str(ROOT/'brands')]
import test_oberon_brands as T
F=ROOT/'tests/fixtures/brentwood_official'
SITE='https://www.kolonmall.com/Brands/BRENTWOOD/'
def routes():
    return {SITE+'Search?keyword=BRVAW26411':(F/'search_BRVAW26411.html').read_text(encoding='utf-8'),
            SITE+'Product/BRVAW26411BRX':(F/'BRVAW26411BRX.html').read_text(encoding='utf-8'),
            SITE+'Product/BRVAW26411GYD':(F/'BRVAW26411GYD.html').read_text(encoding='utf-8')}
class BrentwoodLiveTests(unittest.TestCase):
    def setUp(self):
        self.m=T.load('brentwood_official')
        self.rows,self.failures,self.error,self.net=T.run(self.m,'brentwood_official','BRVAW26411',T.ALL,routes())
    def test_two_colours_with_official_fields(self):
        self.assertIsNone(self.error,self.failures)
        by={r['색상코드']:r for r in self.rows}
        self.assertEqual(set(by),{'BRX','GYD'})
        brx=by['BRX']
        self.assertEqual((brx['품번'],brx['상품명'],brx['색상명'],brx['사이즈'],brx['판매가'],brx['정상가']),('BRVAW26411','코듀로이 베스트','브라운','95,100,105,110',80000,160000))
        self.assertEqual(brx['카테고리'],'남성 > 아우터 > 다운/패딩')
        self.assertTrue(brx['대표이미지'].endswith('BRVAW26411BRX_LZ1.jpg'))
        extras=brx['추가이미지'].split(',');self.assertEqual(len(extras),5);self.assertTrue(all('BRVAW26411BRX_LZ' in u for u in extras))
        self.assertTrue(all('BRVAW26411GYD' in u for u in [by['GYD']['대표이미지']]+by['GYD']['추가이미지'].split(',')))
    def test_detail_notice_once_and_no_empty_size_rows(self):
        detail=next(r for r in self.rows if r['색상코드']=='GYD')['상세페이지 HTML']
        self.assertEqual(detail.count('겉감: 폴리에스터 100%'),1)          # 사이트 소재 문구 중복
        self.assertNotIn('허리둘레',detail)                                  # 0,0,0,0 행
        self.assertIn('<td>가슴둘레</td><td>106</td>',detail);self.assertIn('제조국',detail)
        self.assertEqual(detail.count('BRVAW26411GYD_LZ'),18)
    def test_each_image_downloaded_once(self):
        self.assertEqual(len(self.net.images),len(set(self.net.images)))
    def test_free_size_and_fabric_helpers(self):
        self.assertEqual(self.m.size_label('XXX'),'FREE');self.assertEqual(self.m.size_label('95'),'95')
        self.assertEqual(self.m.fabric_text('면 100%면 100%'),'면 100%');self.assertEqual(self.m.fabric_text('울 50% 울 50%x'),'울 50% 울 50%x')
if __name__=='__main__':unittest.main()
