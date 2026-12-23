// Exercise the same Enter, option and save handlers as the mapping screen.
const fs=require('fs'),vm=require('vm'),assert=require('node:assert/strict');
const src=fs.readFileSync('app/static/app.js','utf8');
const group=id=>({id,code:id,confirmed:[],colors:[{id:'a',color_name:'red'},{id:'b',color_name:'blue'}],
 original_colors:[{id:'a',color_name:'red'},{id:'b',color_name:'blue'}],
 images:[{id:'x',assigned_colors:[]},{id:'y',assigned_colors:[]}],orders:{}});
const store=new Map(),calls=[];
const S={};
function reset(){
 Object.assign(S,{page:'mapping',jobId:'job',mapping:{groups:[group('one'),group('two'),group('three')],revision:0},
 mappingDrafts:{},mappingDirty:new Set(),mappingActive:{},mappingPending:{},mappingEdits:{},mappingAddOpen:{},mappingFocused:'one',mappingBusy:false});
}
const event=()=>({key:'Enter',target:{closest:()=>null},preventDefault(){}});
const ctx={S,document:{querySelector:()=>null},$:()=>null,toast(){},refreshMappingProduct(){},renderMappingProgress(){},
 mappingFilterView:()=>S.mapping.groups,localStorage:{setItem:(k,v)=>store.set(k,v),getItem:k=>store.get(k),removeItem:k=>store.delete(k)},
 api:async(url,data)=>{
  calls.push({url,body:JSON.parse(JSON.stringify(data))});
  assert(url.endsWith('/mapping/colors'));
  if(calls.length===1)throw Error('offline');
  return {...S.mapping,revision:1};
 }};
vm.createContext(ctx);
for(const [start,end] of [['const mappingKey=','async function openMapping('],['function mappingGroup(','function mappingManualOptionForm('],
 ['function acceptMappingGallery(','async function addMappingPhotos('],['const mappingPendingKey=','function segmentHitsPhoto('],['async function saveMappingDrafts(','function displayMappingFinish('],
 ['function nextMappingProductAfterDelete(','/* 대상 품번 수정']]){
 vm.runInContext(src.slice(src.indexOf(start),src.indexOf(end)),ctx);
}
(async()=>{
 reset();
 const pick=(g,c,...ids)=>{for(const id of ids)ctx.toggleMappingPhoto(ctx.mappingGroup(g),c,id)};
 pick('one','a','y','x');
 await ctx.mappingEnter(event());
 assert.equal(S.mappingActive.one,'b');
 await ctx.changeMappingOptions('one','delete-unsaved');
 assert.deepEqual(Array.from(ctx.mappingGroup('one').colors,c=>c.id),['a']);
 assert.equal(S.mappingFocused,'two');
 await ctx.changeMappingOptions('two','add',{color_name:'black',color_code:'BK'});
 await assert.rejects(ctx.changeMappingOptions('two','add',{color_name:'Black'}),/이미/);
 const cid=S.mappingActive.two;
 pick('two',cid,'x','y');
 await ctx.mappingEnter(event());
 await ctx.changeMappingOptions('two','delete-unsaved');
 assert.equal(S.mappingFocused,'three');
 assert.equal(S.mapping.saved_colors,2);
 assert.equal(calls.length,0);
 // Restore final palettes before recovering choices, including new temporary IDs.
 reset();ctx.restoreMappingPending();
 assert.deepEqual(Array.from(ctx.mappingGroup('one').colors,c=>c.id),['a']);
 assert.deepEqual(Array.from(ctx.mappingGroup('two').orders[cid]),['x','y']);
 pick('one','a','y'); // unconfirmed edit supersedes the earlier Enter
 pick('three','a','x');
 await ctx.changeMappingOptions('three','delete',{color_id:'b'});
 ctx.mappingFilterView=()=>[ctx.mappingGroup('three')];
 assert.equal(calls.length,0);
 await assert.rejects(ctx.saveMappingDrafts(),/offline/);
 assert(!S.mappingBusy);assert(store.size);
 await ctx.saveMappingDrafts();
 assert.equal(calls.length,2);
 assert.deepEqual(calls[0],calls[1]);
 assert.equal(calls[1].body.expected_revision,0);
 assert.equal(calls[1].body.option_edits.length,3);
 assert.deepEqual(calls[1].body.entries.map(e=>[e.group_id,e.color_id,...e.image_ids]),
  [['one','a','x'],['two',cid,'x','y'],['three','a','x']]);
 assert.equal(store.size,0);assert(!ctx.mappingHasChanges());
 await ctx.saveMappingDrafts();assert.equal(calls.length,2);
 reset();
 await ctx.changeMappingOptions('one','delete',{color_id:'a'});
 await ctx.changeMappingOptions('one','reset');
 assert.equal(ctx.mappingGroup('one').colors.length,2);
 await ctx.saveMappingDrafts();
 assert.equal(calls[2].body.entries.length,0);assert.equal(calls[2].body.option_edits[0].reset,true);
 reset();
 await ctx.changeMappingOptions('one','add',{color_name:'grey'});
 pick('one',S.mappingActive.one,'x');
 await ctx.saveMappingOption('one',S.mappingActive.one);
 const fresh=group('one');
 fresh.images.push({id:'z',assigned_colors:[]});
 ctx.acceptMappingGallery({revision:8,groups:[fresh]},'one');
 assert.equal(calls.length,3);
 assert.equal(ctx.mappingGroup('one').images.length,3);
 assert.equal(ctx.mappingGroup('one').colors.length,3);
 await ctx.saveMappingDrafts();
 assert.equal(calls[3].body.expected_revision,8);
 assert.equal(calls[3].body.entries[0].color_id,'new-1');
 reset();
 ctx.mappingGroup('one').images[0].assigned_colors=['a'];
 ctx.confirm=()=>false;
 assert.equal(await ctx.saveMappingDrafts(true),false);assert.equal(calls.length,4);
 ctx.confirm=()=>true;
 await ctx.saveMappingDrafts(true);
 assert.equal(calls[4].body.entries[0].color_id,'a');
 reset();
 ctx.mappingGroup('one').colors.push({id:'saved-custom',color_name:'grey'});
 await ctx.changeMappingOptions('one','reset');
 await ctx.changeMappingOptions('one','add',{color_name:'grey'});
 assert.match(S.mappingActive.one,/^new-/);
 console.log('Deferred Enter, add, delete, reset, filtered drafts, restore and single batch retry passed');
})().catch(e=>{console.error(e);process.exitCode=1});
