import sys,tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'app'),str(ROOT/'tests')]
import color_mapping as m
import test_hybrid_mapping as h
item=h.item
from color_palette import normalize_palette
class Tests(unittest.TestCase):
 def job(self,folder):
  j=h.HybridMappingTests().job(folder,[item(i,'STYLE','60','https://img/'+str(i)+'.jpg',True) for i in range(3)])
  j.revision=1
  return j
 def entries(self,view):
  g=view['groups'][0];return [dict(group_id=g['id'],color_id=c['id'],image_ids=[g['images'][1]['id'],g['images'][0]['id']]) for c in g['colors']]
 def test_batch_writes_once_and_survives_reload_with_shared_photos_and_order(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);v=m.snapshot(j);entries=self.entries(v)
   with patch.object(m,'atomic_json',wraps=m.atomic_json) as write:
    result=m.save_colors(j,dict(expected_revision=v['revision'],entries=entries));self.assertEqual(write.call_count,1)
   self.assertEqual(result['revision'],1);self.assertEqual(len(result['groups']),1)
   self.assertNotIn('am_import',result)
   fresh=m._snapshot(j);self.assertEqual(m.snapshot(j),fresh);self.assertTrue(fresh['groups'][0]['complete'])
   for e in entries:self.assertEqual(fresh['groups'][0]['orders'][e['color_id']],e['image_ids'])
 def test_warm_batch_reuses_catalog_without_parsing_raw_rows(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);v=m.snapshot(j)
   with patch.object(m,'source_groups',side_effect=AssertionError('raw rows rebuilt')):
    result=m.save_colors(j,dict(expected_revision=v['revision'],entries=self.entries(v)))
   self.assertTrue(result['groups'][0]['complete'])
 def test_invalid_batch_does_not_write_partial_state(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);v=m.snapshot(j);entries=self.entries(v);entries[1]['image_ids']=['foreign']
   with self.assertRaises(ValueError):m.save_colors(j,dict(expected_revision=v['revision'],entries=entries))
   self.assertFalse((j.dir/'color_mapping.json').exists())
 def test_stale_revision_preserves_saved_bytes(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);v=m.snapshot(j);data=dict(expected_revision=v['revision'],entries=self.entries(v));m.save_colors(j,data);saved=(j.dir/'color_mapping.json').read_bytes()
   with self.assertRaisesRegex(ValueError,'다른 창'):m.save_colors(j,data)
   self.assertEqual(saved,(j.dir/'color_mapping.json').read_bytes())
 def test_am_batch_can_include_reference_without_losing_am_options(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);v=m.snapshot(j);original=v['groups'][0]['colors'][0]
   parsed=dict(needs_columns=False,products={'STYLE':normalize_palette([dict(color_name='AM WHITE'),dict(color_name='AM BLACK')])},option_count=2)
   with patch.object(m.am_requests,'parse_requests',return_value=parsed):v=m.import_am(j,dict(expected_revision=v['revision']))
   entries=self.entries(v);entries.append(dict(entries[0],color_id=original['id']))
   m.save_colors(j,dict(expected_revision=v['revision'],entries=entries));v=m._snapshot(j);self.assertEqual(len(v['groups'][0]['colors']),3);self.assertTrue(v['groups'][0]['complete'])
 def test_detail_order_is_independent_in_same_transaction(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);j.brand['mapping_detail_mode']='manual_ordered';v=m.snapshot(j);entries=self.entries(v);g=v['groups'][0]
   ids=[i['id'] for i in g['images']];entries.append(dict(group_id=g['id'],color_id=m.DETAIL_OPTION_ID,image_ids=ids[::-1]))
   m.save_colors(j,dict(expected_revision=v['revision'],entries=entries));v=m._snapshot(j);self.assertEqual(v['groups'][0]['detail']['selected'],ids[::-1]);self.assertTrue(v['groups'][0]['complete'])
 def test_one_revision_across_products_with_manual_option_and_deletions(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);j.items.extend([item(3,'KEEP','60','https://img/keep.jpg',True),item(4,'REMOVE','60','https://img/remove.jpg',True)])
   v=m.snapshot(j);a,b,c=v['groups']
   added=dict(id='new-1',color_name='새 색상',color_code='NEW')
   edits=[dict(group_id=a['id'],colors=[added]),dict(group_id=b['id'],colors=b['colors'][:1]),dict(group_id=c['id'],delete_product=True)]
   ordered=[a['images'][i]['id'] for i in (2,0,1)]
   entries=[dict(group_id=a['id'],color_id='new-1',image_ids=ordered),dict(group_id=b['id'],color_id=b['colors'][0]['id'],image_ids=[b['images'][0]['id']])]
   with patch.object(m,'atomic_json',wraps=m.atomic_json) as write:
    result=m.save_colors(j,dict(expected_revision=0,option_edits=edits,entries=entries))
    self.assertEqual(write.call_count,1)
   self.assertEqual(result['revision'],1);self.assertEqual(result,m._snapshot(j))
   self.assertEqual([g['code'] for g in result['groups']],['STYLE','KEEP'])
   self.assertEqual(result['saved_colors'],2);self.assertEqual(result['total_colors'],2)
   cid=normalize_palette([added])[0]['id']
   self.assertEqual(result['groups'][0]['orders'][cid],ordered)
   self.assertNotIn('new-1',(j.dir/'color_mapping.json').read_text('utf8'))
   done=m.finalize(j,dict(expected_revision=1))
   self.assertTrue(done['finalized']);self.assertEqual(len(m.final_items(j,done)),2)
 def test_options_only_and_rollback_on_bad_selection(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);g=m.snapshot(j)['groups'][0];gid=g['id']
   edit=dict(group_id=gid,colors=g['colors'][:1])
   data=dict(expected_revision=0,option_edits=[edit])
   with self.assertRaises(ValueError):m.save_colors(j,dict(data,entries=self.entries(m.snapshot(j))))
   self.assertFalse((j.dir/'color_mapping.json').exists())
   with self.assertRaises(ValueError):m.save_colors(j,dict(data,option_edits=[dict(edit,colors=[{'id':'invalid'}])]))
   v=m.save_colors(j,data)
   self.assertEqual(len(v['groups'][0]['colors']),1)
   with self.assertRaisesRegex(ValueError,'다른 창'):m.save_colors(j,data)
   done=m.save_colors(j,dict(expected_revision=1,option_edits=[dict(group_id=gid,colors=[])]))
   self.assertTrue(done['groups'][0]['complete'])
 def test_reset_and_hidden_color_restore_original_order(self):
  with tempfile.TemporaryDirectory() as f:
   j=self.job(f);v=m.snapshot(j);g=v['groups'][0];gid=g['id']
   entries=self.entries(v);m.save_colors(j,dict(expected_revision=0,entries=entries))
   v=m.save_colors(j,dict(expected_revision=1,option_edits=[dict(group_id=gid,colors=g['colors'][:1])]))
   hidden=v['groups'][0]['hidden_options'][0];self.assertTrue(hidden['confirmed'])
   self.assertEqual(hidden['image_ids'],entries[1]['image_ids'])
   v=m.save_colors(j,dict(expected_revision=2,option_edits=[dict(group_id=gid,reset=True,colors=g['colors'])]))
   self.assertTrue(v['groups'][0]['complete']);self.assertEqual(v['saved_colors'],2)
if __name__=='__main__':unittest.main()
