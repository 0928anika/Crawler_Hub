import sys,tempfile,unittest
from pathlib import Path
from PIL import Image
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'tests')]
import local_images
import color_mapping as m
import photo_exclusion as p
import detail_information as info
from test_hybrid_mapping import HybridMappingTests,item,HEADERS,PALETTE
class LocalPhotoRebuildTests(unittest.TestCase):
 def test_excluded_pixels_do_not_survive_in_local_detail_or_export(self):
  with tempfile.TemporaryDirectory(dir=ROOT/'tests') as folder:
   root=Path(folder);rows=[]
   for name,color in [('front',(20,40,210)),('model',(220,10,10)),('back',(10,200,10))]:
    path=local_images.save_candidate(root/'images/original',Image.new('RGB',(600,800),color),'0');relative=path.relative_to(root).as_posix()
    row=item(len(rows),'STYLE','60','https://unused/'+name+'.jpg',True);row['unmapped'].update(colors=[PALETTE[0]],asset_path=relative,image_url='local:'+relative,preassigned_color_id=PALETTE[0]['id'],detail_mode='site_shared');row['raw']['상세페이지 HTML']='<h3>상품정보고시</h3><table><tr><th>소재</th><td>면 100%</td></tr></table>';rows.append(row)
   rows[-1]['unmapped'].update(colors=[PALETTE[1]],preassigned_color_id=PALETTE[1]['id'])
   job=HybridMappingTests().job(folder,rows);job.id='c'*32;job.brand.update(id='generic_local',image_mode='local',output_headers=HEADERS+['상세페이지 HTML']);job.selected.append('detail_page')
   preview=p.gallery(job,preview=True)
   self.assertTrue(preview['progressive'])
   self.assertFalse(preview['details_pending'])
   self.assertEqual(preview['photos'],p.gallery(job)['photos'])
   # Match the immutable asset rather than assumptions about URL quoting.
   group=m.snapshot(job)['groups'][0];reject=[p.photo_key(group,x) for x in group['images'] if x['asset_path']==rows[1]['unmapped']['asset_path']]
   result=p.save(job,dict(expected_revision=0,excluded_ids=reject));self.assertEqual(result['rows'],2)
   state=m.read_state(job);export=job.dir/state['file_export']['folder'];details=list((export/'상세이미지').glob('*.jpg'));self.assertEqual(len(details),1)
   with Image.open(details[0]) as image:
    pixels=list(image.resize((50,100)).getdata());self.assertFalse(any(r>150 and g<60 and b<60 for r,g,b in pixels))
   visible=m.visible_items(job)
   self.assertEqual(len(visible),2)
   self.assertEqual({row['raw']['상세페이지 HTML'] for row in visible},{'STYLE_detail.jpg'})
   self.assertEqual(len({row['raw']['대표이미지'] for row in visible}),2)
   raw=visible[0]['raw'];self.assertTrue(raw['상세페이지 HTML'].endswith('_detail.jpg'));self.assertNotIn('/api/',raw['상세페이지 HTML'])
   p.save(job,dict(expected_revision=result['revision'],excluded_ids=[]));state=m.read_state(job);details=list((job.dir/state['file_export']['folder']/'상세이미지').glob('*.jpg'))
   with Image.open(details[0]) as image:self.assertTrue(any(r>150 and g<60 and b<60 for r,g,b in image.resize((50,100)).getdata()))
if __name__=='__main__':unittest.main()
