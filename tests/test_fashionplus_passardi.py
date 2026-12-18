"""패션플러스 파사디: 판매자 텍스트(표)형 상세 수집 — 2026-12-18 실페이지 437086990(노원세이브존점) 저장본."""
import io,sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
from bs4 import BeautifulSoup
from PIL import Image
import fashionplus_passardi as c
D=ROOT/'tests/fixtures/fashionplus_passardi'
AI='https://cdn.fashn.ai/c0ad6909-30a2-4a61-8fb5-1138c813472a/product_to_model_0.jpeg'

def jpg(w,h):
    b=io.BytesIO();Image.new('RGB',(w,h),'gray').save(b,'JPEG');return b.getvalue()

class C:
    def __init__(self,fields):self.fields=fields;self.product_code='437086990';self.rows=[];self.unmapped=[];self.errors=[];self.logs=[]
    def checkpoint(self):pass
    def stage(self,*a):pass
    def log(self,m,level='INFO'):self.logs.append((level,m))
    def enabled(self,k):return k in self.fields
    def emit_result(self,r):self.rows.append(r)
    def emit_unmapped(self,*a,**kw):self.unmapped.append((a,kw))
    def fail_item(self,m):self.errors.append(m)

class Passardi(unittest.TestCase):
    def run_crawl(self,ai_ok=False,fields=('size','price','category','main_image','additional_images','detail_page')):
        requested=[]
        def fetch(ctx,url,limit=0):
            requested.append(url)
            if url.endswith('/description-iframe'):return (D/'437086990-description.html').read_bytes()
            if url.endswith('/fetch-option-data'):return (D/'437086990-options.json').read_bytes()
            if url.rstrip('/').endswith('/goods/detail/437086990'):return (D/'437086990.html').read_bytes()
            if 'plg722136_' in url:return jpg(800,1072)
            if 'product_img/722136/' in url:raise c.MissingResource('HTTP 404')
            if 'cdn.fashn.ai' in url:
                if ai_ok:return jpg(768,1024)
                raise c.CollectionError('요청 실패: '+url)
            raise AssertionError(url)
        ctx=C(list(fields))
        with patch.object(c,'fetch',side_effect=fetch):c.crawl(ctx)
        return ctx,requested

    def test_text_only_detail_is_collected_even_when_ai_image_fails(self):
        ctx,_=self.run_crawl()
        self.assertEqual(ctx.errors,[])
        self.assertEqual(len(ctx.unmapped),1)  # 3색상·사진 1장 → 색상 매핑
        (record,palette,photo),kw=ctx.unmapped[0]
        self.assertEqual([p['color_name'] for p in palette],['검정','모카','흰색'])
        self.assertEqual(record['size'],'95,100,105.110')  # '105.110' 합친 호칭도 사이즈로
        self.assertTrue(photo.split('?')[0].endswith('plg722136_Q25MTP057R.jpg'))
        html=kw['shared_detail_html'];text=BeautifulSoup(html,'html.parser').get_text(' | ',strip=True)
        for keep in ('상품 정보','품번 | Q25MTP057R','색상 | 검정, 모카, 흰색','세탁 및 취급 주의사항','30℃ 이하 찬물','상품 정보 제공고시','품질보증기준','반품지주소 | 서울 노원구 한글비석로 57 세이브존 노원점'):
            self.assertIn(keep,text)
        for gone in ('NOWON SAVEZONE','35,150','배송 및 교환','왕복 배송비','연출컷','fashn.ai','합리적인 아울렛 가격'):
            self.assertNotIn(gone,html)
        self.assertEqual(text.count('상품 정보 제공고시'),1)

    def test_ai_staged_image_never_used_even_if_it_loads(self):
        ctx,requested=self.run_crawl(ai_ok=True)
        (record,palette,photo),kw=ctx.unmapped[0]
        self.assertNotIn('fashn.ai',kw['shared_detail_html']+photo+record.get('전체 상품사진',''))
        self.assertFalse(any('fashn.ai' in u for u in requested))

    def test_page_notice_reference_values_are_not_duplicated(self):
        doc=BeautifulSoup((D/'437086990.html').read_text(encoding='utf-8'),'html.parser')
        rows=c.page_notice_rows(doc)
        self.assertTrue(rows)
        self.assertFalse(any(c.SKIP_VALUE.match(v) for k,v in rows))

if __name__=='__main__':unittest.main()
