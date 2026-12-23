// 2026-12-23: 선택만 하고 저장하지 않은 모든 품번을 한 번의 요청으로 저장
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync('app/static/app.js','utf8'),store=new Map();
const group=(id,preset=[])=>({id,colors:[{id:'a'},{id:'b'}],original_colors:[{id:'a'},{id:'b'}],confirmed:[],images:[{id:'x',assigned_colors:preset},{id:'y',assigned_colors:[]}],orders:{}});
let calls=[],fail=false,answer=true,asked=0,renders=0,messages=[];
const S={};
const reset=groups=>{Object.assign(S,{jobId:'job',mapping:{revision:0,groups},mappingDrafts:{},mappingPending:{},mappingEdits:{},mappingDirty:new Set(),mappingActive:{},mappingBusy:false});calls=[];asked=0;renders=0;messages=[];fail=false;answer=true;store.clear();};
const ctx={S,localStorage:{setItem:(k,v)=>store.set(k,v),getItem:k=>store.get(k),removeItem:k=>store.delete(k)},toast:m=>messages.push(m),confirm:()=>{asked++;return answer},renderMapping:()=>{renders++},renderMappingProgress:()=>{},refreshMappingProduct:()=>{},mappingFilterView:()=>[],api:async(url,data)=>{assert(url.endsWith('/mapping/colors'));calls.push(JSON.parse(JSON.stringify(data)));if(fail)throw Error('offline');return {revision:S.mapping.revision+1,groups:JSON.parse(JSON.stringify(S.mapping.groups)),saved_colors:0,total_colors:0,finalized:false,unassigned:0,fingerprint:'f'};}};
vm.createContext(ctx);vm.runInContext(source.slice(source.indexOf('const mappingKey='),source.indexOf('async function openMapping(')),ctx);
ctx.mappingGroup=id=>S.mapping.groups.find(g=>g.id===id);
vm.runInContext(source.slice(source.indexOf('const mappingPendingKey='),source.indexOf('async function mappingEnter(')),ctx);
const pick=(gid,cid,...ids)=>{S.mappingDrafts[gid+':'+cid]=new Set(ids);S.mappingDirty.add(gid+':'+cid)};
(async()=>{
 // 여러 품번 + 이미 '선택 저장'으로 대기 중이던 옵션까지 요청 1번, 클릭 순서 유지
 reset([group('g1'),group('g2'),group('g3')]);pick('g1','a','y','x');await ctx.saveMappingColor('g1','a');pick('g2','a','y','x');pick('g2','b','x');S.mappingActive.g2='a';
 await ctx.saveAllMappingSelections();
 assert.equal(calls.length,1);assert.deepEqual(calls[0].entries.map(e=>e.group_id+e.color_id+e.image_ids.join('')).sort(),['g1ayx','g2ayx','g2bx']);
 assert.equal(asked,0);assert.equal(S.mappingDirty.size,0);assert.equal(Object.keys(S.mappingPending).length,0);assert.equal(store.size,0);assert.equal(renders,1);assert.equal(S.mappingActive.g2,undefined);assert(messages[0].includes('품번 2개'));
 assert.deepEqual(ctx.mappingGroup('g3').confirmed,[]);
 // 사진을 모두 뺀 옵션은 건너뛰고 나머지는 저장, 미저장 표시 유지
 reset([group('g1'),group('g2')]);pick('g1','a');pick('g2','a','x');await ctx.saveAllMappingSelections();
 assert.equal(calls[0].entries.length,1);assert(S.mappingDirty.has('g1:a'));assert(messages[0].includes('1개는 저장하지 않았습니다'));
 // 자동으로 미리 선택된 품번은 묻지 않고 그대로 둠(결과 재구성 때 확인)
 reset([group('g1',['a']),group('g2')]);pick('g2','a','x');await ctx.saveAllMappingSelections();assert.equal(asked,0);assert.deepEqual(calls[0].entries.map(e=>e.group_id),['g2']);
 // 옵션 삭제만 한 품번도 함께 저장
 reset([group('g1'),group('g2')]);S.mappingEdits.g1={group_id:'g1',colors:[{id:'a'}],reset:false};pick('g2','a','x');assert.equal(ctx.mappingChangedProducts(),2);await ctx.saveAllMappingSelections();assert.equal(calls.length,1);assert.equal(calls[0].option_edits.length,1);assert.equal(Object.keys(S.mappingEdits).length,0);assert(messages[0].includes('품번 2개'));
 // 실패해도 선택을 잃지 않고 다시 누르면 저장
 reset([group('g1')]);pick('g1','a','x');fail=true;await assert.rejects(ctx.saveAllMappingSelections(),/offline/);assert.equal(Object.keys(S.mappingPending).length,1);assert(store.size);assert(!S.mappingBusy);
 fail=false;await ctx.saveAllMappingSelections();assert.equal(calls.length,2);assert.equal(Object.keys(S.mappingPending).length,0);
 reset([group('g1')]);await ctx.saveAllMappingSelections();assert.equal(calls.length,0);
 console.log('Save-all mapping: one request, order kept, empty skipped, preset untouched, option edits, retry passed');
})().catch(e=>{console.error(e);process.exitCode=1});
