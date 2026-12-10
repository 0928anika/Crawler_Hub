import importlib.util,json,sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'app'))
s=importlib.util.spec_from_file_location('jdx_test',ROOT/'brands/jdx_official.py');c=importlib.util.module_from_spec(s);s.loader.exec_module(c)
class C:
 def checkpoint(self):pass
 def log(self,*a):pass
class JdxTests(unittest.TestCase):
 def setUp(self):self.text=(ROOT/'tests/fixtures/jdx/9009.html').read_text(encoding='utf-8');self.doc=c.soup(self.text)
 def test_actual_identity_without_brand_in_name(self):
  raw,base,color=c.identity(self.doc,self.text,'X1WDX4131',c.info_rows(self.doc))
  self.assertEqual((base,color),('X1WDX4131','WI'));self.assertIn('다운 점퍼',raw)
  self.assertIsNone(c.identity(self.doc,self.text,'X1WDX9999',c.info_rows(self.doc)))
 def test_soldout_hidden_size_is_preserved(self):
  options=c.page_colors(self.doc,self.text,{})
  self.assertEqual(options[0][0],'WI');self.assertEqual(options[0][1]['sizes'],['95','100','105','110'])
 def test_detail_contains_declared_product_body_without_common_top(self):
  urls,pairs,blocks=c.detail_parts(C(),self.doc,'https://jdx.co.kr/product/detail.html?product_no=9009','X1WDX4131')
  self.assertTrue(urls);self.assertFalse(any('/jdx/top.' in u or '/jdx/sign.' in u for u in urls))
 def test_sale_and_regular_are_independent(self):
  rows=dict(c.page_colors(self.doc,self.text,{}));self.assertEqual(rows['WI']['prices'],[289000]*4)
  from regular_price import extract_regular_price
  self.assertEqual(extract_regular_price(self.doc,'cafe24'),578000)
 def test_registry_code_hash_and_color_input_forms(self):
  import hashlib
  meta=json.loads((ROOT/'brands/jdx_official.json').read_text(encoding='utf-8'))
  self.assertEqual(meta['code_hash'],hashlib.sha256((ROOT/'brands/jdx_official.py').read_bytes()).hexdigest())
  self.assertTrue(meta['official_color_codes'])
  for code in ['X1WDX4131','X1WDX4131_BK','X1WDX4131BK']:self.assertRegex(code,meta['guide']['pattern'])
if __name__=='__main__':unittest.main()
