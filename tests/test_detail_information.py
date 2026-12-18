import sys,unittest,tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
import detail_information as d
class DetailInformationTests(unittest.TestCase):
 def test_placeholder_rows_and_header_only_table_are_omitted(self):
  raw='<h3>상품정보고시</h3><table><tr><th>항목</th><th>내용</th></tr><tr><th>소재</th><td>상세페이지 참조</td></tr><tr><th>제조국</th><td>상세 설명 참조</td></tr></table>'
  self.assertEqual(d.text_sections(raw)['notice'],[])
  for value in ('상세페이지 참조','상품 상세정보 참조','해당없음','상세설명에 표시','-'):self.assertFalse(d.meaningful(value),value)
 def test_real_rows_preserved_but_placeholder_removed(self):
  raw='<h3>상품정보고시</h3><table><tr><th>소재</th><td>상세페이지 참조</td></tr><tr><th>제조국</th><td>한국</td></tr></table>'
  result=''.join(d.text_sections(raw)['notice']);self.assertIn('한국',result);self.assertNotIn('상세페이지 참조',result)
 def test_image_is_preferred_and_long_crop_url_falls_back_to_native_table(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder:
   job=SimpleNamespace(dir=Path(folder),brand={});url='https://img.test/size.jpg';raw={'raw':{'상품 링크':'https://shop.test/p/1','상세페이지 HTML':'<img src="'+url+'"><h3>사이즈표</h3><table><tr><th>사이즈</th><th>총장</th></tr><tr><td>95</td><td>70</td></tr></table>'}}
   with patch.object(d,'image_information',return_value=[dict(kind='size',url=url)]):result=d.sections(job,[raw])
   self.assertIn(url,result);self.assertNotIn('<table',result)
   with patch.object(d,'image_information',return_value=[]):result=d.sections(job,[raw])
   self.assertIn('<table',result);self.assertIn('70',result)
   self.assertEqual(d.crop_url('https://img.test/'+('x'*200)+'.jpg',[0,100,800,300]),'')
   self.assertLessEqual(len(d.crop_url('https://img.test/a.jpg',[0,100,800,300])),200)
 def test_measurement_diagram_does_not_replace_actual_size_values(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder:
   job=SimpleNamespace(dir=Path(folder),brand={});url='https://img.test/diagram.jpg';raw={'raw':{'상세페이지 HTML':'<img src="'+url+'"><h3>사이즈표</h3><table><tr><th>사이즈</th><td>95</td></tr><tr><th>총장</th><td>72</td></tr></table>'}}
   with patch.object(d,'image_information',return_value=[dict(kind='diagram',url=url)]):result=d.sections(job,[raw])
   self.assertIn(url,result);self.assertIn('72',result);self.assertIn('<table',result)
 def test_explicitly_excluded_source_is_not_reintroduced_as_information(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder,patch.object(d,'image_information') as inspect:
   job=SimpleNamespace(dir=Path(folder),brand={});url='https://img.test/size.jpg';self.assertEqual(d.sections(job,[{'raw':{'상세페이지 HTML':'<img src="'+url+'">'}}],[url]),'');inspect.assert_not_called()
 def test_ocr_region_stops_before_delivery_banner(self):
  lines=[dict(text='사이즈표',top=100,bottom=125),dict(text='95 100 105 110',top=150,bottom=180),dict(text='총장 70 72 74',top=200,bottom=230),dict(text='배송안내',top=300,bottom=330)]
  regions=d.regions(lines,800,1200);self.assertEqual(len(regions),1);self.assertLessEqual(regions[0]['rect'][1]+regions[0]['rect'][3],300)
if __name__=='__main__':unittest.main()
