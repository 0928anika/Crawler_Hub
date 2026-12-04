const fs=require('fs'),vm=require('vm'),assert=require('assert');
const s=fs.readFileSync('app/static/app.js','utf8');
const piece=(start,end)=>s.slice(s.indexOf(start),s.indexOf(end));
(async()=>{
 const calls=[],toasts=[];let renders=0;
 const ctx={S:{jobId:'job',mapping:{revision:3,groups:[{id:'g'}]},mappingPhotoOpen:{g:true},mappingDrafts:{'g:a':new Set(['x','added'])},mappingBusy:false},
  renderMappingProgress(){},renderHeader(){},renderMapping(){renders++},flushMappingSelections:async()=>{},toast:(m,bad)=>toasts.push([m,!!bad]),
  FileReader:class{readAsDataURL(f){this.result='data:image/jpeg;base64,'+Buffer.from(f.bytes).toString('base64');this.onload()}},
  api:async(path,body)=>{calls.push([path,body]);if(!body)return {};if(body.url==='https://bad/x.jpg')throw Error('이미지 URL 확인 실패');return {revision:body.expected_revision+1,groups:[{id:'g'}]}}};
 vm.createContext(ctx);vm.runInContext(piece('function readImageFile(','function mappingProduct(group){'),ctx);
 await ctx.addMappingPhotos('g',['https://cdn/a.jpg','https://bad/x.jpg'],[{name:'p.jpg',size:4,bytes:[1,2,3,4]}]);
 const posts=calls.filter(c=>c[1]);
 assert.deepEqual(posts.map(c=>c[0]),Array(3).fill('/api/jobs/job/mapping/images'));
 assert.equal(posts[0][1].url,'https://cdn/a.jpg');assert.equal(posts[0][1].expected_revision,3);assert.equal(posts[0][1].action,'add');
 assert.equal(posts[2][1].file.name,'p.jpg');assert.equal(posts[2][1].file.data,Buffer.from([1,2,3,4]).toString('base64'));assert.equal(posts[2][1].expected_revision,4);
 assert.equal(ctx.S.mappingPhotoOpen.g,false);assert.equal(ctx.S.mappingBusy,false);assert(renders>0);
 assert(toasts.some(([m,bad])=>bad&&m.includes('1건')&&m.includes('https://bad/x.jpg')));
 await ctx.deleteMappingPhoto('g','added');
 const last=calls.filter(c=>c[1]).at(-1)[1];assert.equal(last.action,'delete');assert.equal(last.image_id,'added');assert(!ctx.S.mappingDrafts['g:a'].has('added'));
 assert(s.includes("button('＋ 사진 추가'"),'사진 추가 버튼');
 console.log('Mapping photo add posts URLs and files one by one, reports failures, and deletes added photos');
})().catch(e=>{console.error(e);process.exitCode=1});
