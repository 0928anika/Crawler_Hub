const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('app/static/app.js','utf8');
const part=source.slice(source.indexOf('function displayMappingFinish('),source.indexOf('function bindMapping('));
const S={jobId:'job',mapping:{revision:2},mappingBusy:false};
const elements={mappingFinish:{},mappingSaveState:{}};
let tick,resolveSave,posts=0,page='mapping',status={stage:'building',index:2,total:7,code:'LBCK24TZ2'};
const ctx={
 S,$:id=>elements[id],setTimeout:fn=>tick=fn,clearTimeout:()=>{tick=null},
 saveMappingDrafts:async()=>{S.mapping.revision=3},
 renderMappingProgress:()=>{
  if(S.mappingFinishing)ctx.displayMappingFinish(S.mappingFinishing);
  else elements.mappingFinish.disabled=false;
 },
 api:async(path,payload)=>{
  if(path.endsWith('/finish-progress'))return status;
  if(path.endsWith('/finish')){
   posts++;
   assert.equal(payload.expected_revision,3);
   return new Promise(resolve=>{resolveSave=resolve});
  }
  return {};
 },
 navigate:async value=>{page=value},renderHeader:()=>{},toast:()=>{}
};
vm.createContext(ctx);
vm.runInContext(part,ctx);
async function main(){
 const done=ctx.finishMapping();
 assert.equal(elements.mappingFinish.disabled,true);
 await ctx.finishMapping();
 assert.equal(posts,1);
 await tick();
 assert.match(elements.mappingFinish.textContent,/2\/7/);
 assert.match(elements.mappingSaveState.textContent,/LBCK24TZ2/);
 status={stage:'saving'};
 await tick();
 assert.match(elements.mappingSaveState.textContent,/엑셀/);
 resolveSave({revision:4,finalized:true});
 await done;
 assert.equal(page,'review');
 assert.equal(tick,null);
 assert.equal(S.mappingBusy,false);
 assert.equal(S.mapping.finalized,true);
 page='mapping';
 ctx.api=async()=>{throw Error('엑셀 저장 실패')};
 await assert.rejects(ctx.finishMapping(),/엑셀 저장 실패/);
 assert.equal(elements.mappingFinish.disabled,false);
 assert.match(elements.mappingSaveState.textContent,/엑셀 저장 실패/);
 assert.equal(page,'mapping');
 assert.equal(tick,null);
 console.log('Mapping finish progress, single submission, review and retry after failure passed.');
}
main().catch(e=>{console.error(e);process.exitCode=1});
