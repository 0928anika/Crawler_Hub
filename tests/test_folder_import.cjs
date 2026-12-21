const {strict:assert}=require('node:assert');
const {test}=require('node:test');
const {stem,extract,invalid,overlap}=require('../app/static/folder-import.js');

test('drag both fields, preserve leading zeroes and adjust for variable lengths',()=>{
  const rule={sample:'AB12345_BK_01',code:[0,7],color:[8,10]};
  const result=extract(rule,stem('X9_001_10.WEBP'));
  assert.equal(result.code,'X9');
  assert.equal(result.color,'001');
  assert.deepEqual(result.ranges,{code:[0,2],color:[3,6]});
  assert.equal(result.issue,'');
  assert.equal(extract(rule,'X9_BK').color,'BK');
  assert.equal(extract(rule,'X9_01').issue,'형식 확인');
  assert.equal(extract(rule,'X9_01').color,'');
  assert.ok(extract(rule,'X9-001-01').issue);
  assert.ok(extract(rule,'배너').issue);
});

test('color is optional, a serial number stays out of the palette',()=>{
  const rule={sample:'AB12345_01',code:[0,7]};
  for (const file of ['ZX2_2','ZX2_10','ZX2_100']) {
    const result=extract(rule,file);
    assert.equal(result.code,'ZX2');
    assert.equal(result.color,'');
    assert.equal(result.issue,'');
  }
});

test('fixed positions without a separator and codes containing hyphens',()=>{
  const rule={sample:'AB123BK01',code:[0,5],color:[5,7]};
  assert.equal(extract(rule,'ZX901WH02').color,'WH');
  assert.ok(extract(rule,'ZX901200WH02').issue);
  const result=extract({sample:'ABC-123_블랙_1',code:[0,7],color:[8,10]},'ZX-78901_아이보리_02');
  assert.equal(result.code,'ZX-78901');
  assert.equal(result.color,'아이보리');
  assert.equal(overlap([0,3],[3,5]),false);
  assert.equal(overlap([0,4],[3,5]),true);
});

test('review invalid Windows or empty filenames before import',()=>{
  for(const code of ['','../X','CON','X,Y','A*1','=F']) {
    assert.ok(invalid({code,color:'',file:{size:123}}));
  }
});
