const fs=require('fs'),vm=require('vm'),assert=require('assert');
const s=fs.readFileSync('app/static/app.js','utf8');
(async()=>{
 const before={id:'a',code:'DELETE',colors:[{id:'c'}],confirmed:[]},after={id:'b',code:'KEEP',colors:[{id:'d'}],confirmed:[]};let scroll=0,calls=0;
 const target={style:{},focus(){},scrollIntoView(){scroll++}};
 const ctx={S:{jobId:'job',mapping:{revision:1,groups:[before,after]},mappingDrafts:{'a:c':new Set(['delete']),'b:d':new Set(['keep'])},mappingDirty:new Set(['a:c','b:d']),mappingActive:{a:'c'},mappingAddOpen:{},mappingFocused:'a'},mappingKey:(g,c)=>g+':'+c,confirm:()=>false,renderMappingProgress(){},renderMapping(){},renderHeader(){},refreshMappingProduct(){},mappingFilterView:()=>[after],$:()=>target};
 ctx.mappingGroup=id=>ctx.S.mapping.groups.find(g=>g.id===id);
 ctx.api=async()=>{calls++;throw Error('Unexpected network')};
 ctx.S.mappingPending={};ctx.S.mappingEdits={};ctx.S.mappingBusy=false;ctx.localStorage={setItem(){},removeItem(){}};
 vm.createContext(ctx);
 vm.runInContext(s.slice(s.indexOf('function mappingRequiredOptions('),s.indexOf('function mappingDraft(')),ctx);
 vm.runInContext(s.slice(s.indexOf('const mappingPendingKey='),s.indexOf('async function saveMappingColor(')),ctx);
 vm.runInContext(s.slice(s.indexOf('function nextMappingProductAfterDelete('),s.indexOf('/* 대상 품번 수정')),ctx);
 await ctx.deleteMappingProduct('a');assert.equal(calls,0);
 ctx.confirm=()=>true;await ctx.deleteMappingProduct('a');
 assert.equal(calls,0);assert(ctx.S.mappingEdits.a.delete_product);assert.equal(ctx.S.mapping.groups.length,1);assert(!ctx.S.mappingDirty.has('a:c'));assert(!('a:c' in ctx.S.mappingDrafts));assert.deepEqual([...ctx.S.mappingDrafts['b:d']],['keep']);
 assert.equal(ctx.S.mappingFocused,'b');assert.equal(scroll,1);assert.equal(ctx.S.mappingBusy,false);
 assert(s.includes("button('품번 삭제'"));console.log('Product deletion removes only its drafts, preserves other selections, and scrolls to next product.');
})().catch(e=>{console.error(e);process.exitCode=1});
