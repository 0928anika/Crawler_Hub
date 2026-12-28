/* One gallery for the whole job. Changes remain in memory until one bulk save. */
const PhotoReview=(()=>{
 let reviewJobId=null,data=null,excluded=new Set(),selected={keep:new Set(),trash:new Set()},dirty=false,busy=false,request=0;
 const paneIds={keep:'photoKeepGallery',trash:'photoTrashGallery'},limits={min:128,gap:12,row:222};
 const filters={keep:[],trash:[]};
 let drag=null,suppressClick=false;
 const previewFailures=new Map();
 let recovery=null,saveMessage='',detailError='';
 function canLeave(){
  if(busy||(dirty&&!confirm('저장하지 않은 사진 제외 변경이 있습니다. 저장하지 않고 나갈까요?')))return false;
  if(dirty)rememberPending(null);
  closeGallery();return true;
 }
 function isDirty(){return dirty}
 function status(){
  const total=data?.photos.length||0,removed=excluded.size;
  const blockSave=busy||!total||!!data?.details_pending;
  $('photoKeepCount').textContent=String(total-removed);$('photoTrashCount').textContent=String(removed);
  $('photoReviewStatus').textContent=saveMessage||(dirty?'변경사항 있음 · 마지막에 한 번 저장하세요':data?.draft?'중간 저장됨 · 최종 저장 시 결과에 적용':data?.finalized?(canMap(S.job)&&!S.job.mapping_finalized?'사진 제외 저장 완료 · 매핑 완료 시 최종 엑셀 생성':'저장 완료 · 결과에 반영됨'):'전체 사진을 검수한 뒤 저장하세요');
  $('photoReviewStatus').classList.toggle('is-dirty',dirty);
  $('photoReviewSave').disabled=blockSave;$('photoReviewSave').textContent=busy?'저장 중…':'저장 · 결과에 적용';
  hide('photoReviewMap',!canMap(S.job)||!!S.job.mapping_finalized);
  $('photoReviewMap').disabled=blockSave;
  if(canMap(S.job)&&!S.job.mapping_finalized&&!busy)$('photoReviewSave').textContent='사진 제외 저장';
  $('photoReviewExit').disabled=busy;$('photoReviewDraft').disabled=blockSave;
  $('photoTrashMove').textContent='선택한 사진 버리기'+(selected.keep.size?' ('+selected.keep.size+')':'')+' →';
  $('photoRestore').textContent='← 선택한 사진 복원'+(selected.trash.size?' ('+selected.trash.size+')':'');
  for(const id of ['photoKeepSelect','photoTrashSelect','photoReviewSearch'])$(id).disabled=busy||!data;
  $('photoTrashMove').disabled=busy||!selected.keep.size;$('photoRestore').disabled=busy||!selected.trash.size;
 }
 function filter(){
  const q=$('photoReviewSearch').value.trim().toLocaleLowerCase();filters.keep=[];filters.trash=[];
  for(const p of shown)if(!q||(p.code+' '+p.name+' '+p.colors).toLocaleLowerCase().includes(q))filters[excluded.has(p.id)?'trash':'keep'].push(p);
 }
 function renderPane(side,scrollOnly=false,appendOnly=false){
  const host=$(paneIds[side]),list=filters[side],width=host.clientWidth-28,cols=Math.max(1,Math.floor((width+limits.gap)/(limits.min+limits.gap)));
  const rows=Math.ceil(list.length/cols),height=rows*limits.row;
  if(host.scrollTop>height)host.scrollTop=Math.max(0,height-host.clientHeight);
  const start=Math.max(0,Math.floor(host.scrollTop/limits.row)-2),end=Math.min(rows,Math.ceil((host.scrollTop+host.clientHeight)/limits.row)+2);
  const range=start+':'+end+':'+cols;
  if(scrollOnly&&host.dataset.range===range)return;
  // Grow the existing grid without detaching a card under the pointer.
  const oldGrid=host.querySelector('.photo-gallery-grid');
  const extend=appendOnly&&oldGrid?.childElementCount&&host.dataset.range?.startsWith(start+':')&&host.dataset.range.endsWith(':'+cols);
  host.dataset.range=range;
  const canvas=extend?oldGrid.parentElement:el('div',undefined,'photo-gallery-canvas');
  canvas.style.height=Math.max(height,host.clientHeight-28)+'px';
  if(extend&&start*cols+oldGrid.childElementCount>=Math.min(list.length,end*cols))return;
  if(!list.length){const empty=el('div',undefined,'photo-gallery-empty');const loading=side==='keep'&&(finished<groupCount||(data?.details_pending&&!detailError&&!data.photos.length));empty.append(el('span',side==='keep'?'▧':'♲'),el('b',loading?'사진을 준비하고 있습니다':side==='keep'?'표시할 사진이 없습니다':'쓰레기통이 비어 있습니다'),el('p',loading?'준비가 끝난 품번부터 여기에 표시됩니다':side==='keep'?'검색어를 확인하거나 사진을 복원하세요':'왼쪽에서 제외할 사진을 선택해 옮겨주세요'));canvas.append(empty)}
  const grid=extend?oldGrid:el('div',undefined,'photo-gallery-grid');grid.style.gridTemplateColumns='repeat('+cols+', minmax(0, 1fr))';grid.style.top=start*limits.row+'px';
  const previous=new Map([...host.querySelectorAll('.photo-review-card')].map(card=>[card.dataset.photoId,card]));
  for(let index=start*cols+(extend?grid.childElementCount:0);index<Math.min(list.length,end*cols);index++){
   const p=list[index];
   const existing=previous.get(p.id);
   if(existing&&(previewFailures.has(p.id)||!existing.querySelector('.photo-thumbnail-error'))){
    const checked=selected[side].has(p.id);
    existing.classList.toggle('selected',checked);existing.setAttribute('aria-pressed',String(checked));
    existing.querySelector('.photo-review-check').textContent=checked?'✓':'';
    grid.append(existing);continue;
   }
   const card=button('',()=>toggle(side,p.id),'photo-review-card'+(selected[side].has(p.id)?' selected':''));card.dataset.photoId=p.id;card.setAttribute('aria-pressed',String(selected[side].has(p.id)));card.setAttribute('aria-label',p.code+' '+p.colors+' 사진 선택');
   const shot=el('div',undefined,'photo-review-shot');showPreview(shot,p);
   const check=el('span',selected[side].has(p.id)?'✓':'','photo-review-check');shot.append(check);card.append(shot,el('b',p.code),el('small',p.colors||'색상 미연결'));card.title=p.name+' · '+p.colors;
   card.oncontextmenu=e=>{e.preventDefault();zoom(p.url,p.code+' · '+p.colors)};grid.append(card);
  }
  if(!extend){
   // Release detached cards so viewport previews can be collected.
   for(const img of host.querySelectorAll('.photo-review-shot img'))img.remove();
   canvas.append(grid);host.replaceChildren(canvas);
  }
 }
 function render(appendOnly=false){filter();renderPane('keep',false,appendOnly);renderPane('trash',false,appendOnly);status()}
 function toggle(side,id){if(busy)return;const set=selected[side];set.has(id)?set.delete(id):set.add(id);const card=$(paneIds[side]).querySelector('[data-photo-id="'+id+'"]');if(card){card.classList.toggle('selected',set.has(id));card.setAttribute('aria-pressed',String(set.has(id)));card.querySelector('.photo-review-check').textContent=set.has(id)?'✓':''}status()}
 function selectAll(side){if(busy)return;const all=filters[side].every(p=>selected[side].has(p.id));for(const p of filters[side])all?selected[side].delete(p.id):selected[side].add(p.id);renderPane(side);status()}
 function move(side){if(busy||!selected[side].size)return;for(const id of selected[side])side==='keep'?excluded.add(id):excluded.delete(id);selected[side].clear();saveMessage='';dirty=true;render()}
 const prepared=new Map(),waiting=new Set(),shown=[];
 let groupCount=0,finished=0,paint=0,retrying=false;
 function closeGallery(){
  request++;cancelAnimationFrame(paint);paint=0;
  recovery?.close();
  for(const host of Object.values(paneIds))$(host).replaceChildren();
  for(const cancel of waiting)cancel();
  prepared.clear();shown.length=0;previewFailures.clear();
  groupCount=finished=0;retrying=false;detailError='';
 }
 function progress(){
  hide('photoPreviewLoading',!previewFailures.size&&!detailError);
  const first=previewFailures.values().next().value;
  $('photoPreviewLabel').textContent=detailError||(first?'미리보기 '+previewFailures.size+'장 표시 실패 · '+first.slice(0,160)+' · 사진은 수집 목록에 그대로 남아 있습니다.':'');
  $('photoPreviewRetry').disabled=retrying;
  $('photoPreviewRetry').textContent=detailError?'상세 사진 다시 확인':'실패한 미리보기 다시 보기';
  if(!data)return;
  const count=finished<groupCount?finished+' / '+groupCount+'개 품번 준비 완료 · 준비되는 대로 맨 아래에 추가됩니다':groupCount+'개 품번';
  $('photoReviewName').textContent=(S.job?.name||'')+' · '+count+' · '+data.photos.length+'장'+(data.details_pending&&!detailError?' · 상세 사진 확인 중 (완료 후 저장 가능)':'')+(data.excluded_tasks?' · 실패·미완료 '+data.excluded_tasks+'건 제외':'');
 }
 // A slow image host must leave local HTTP connections free for saving and navigation.
 // Share each recovery request across cards, including after scrolling or moving a photo.
 function createRecovery(){
  const controller=new AbortController(),requests=new Map(),sources=new Set();
  const queue=[];
  let running=0;
  function pump(){
   while(queue.length&&running<3){
    const {url,resolve,reject}=queue.shift();
    running++;
    fetchThumbnail(url).then(resolve,reject).finally(()=>{running--;pump()});
   }
  }
  async function fetchThumbnail(url){
   const {signal}=controller;
   if(signal.aborted)return;
   const response=await fetch(url,{signal,cache:'force-cache'});
   if(!response.ok||!response.headers.get('Content-Type')?.startsWith('image/')){
    const reason=await response.json().catch(()=>null);
    throw Error(reason?.error||'미리보기 응답 오류 · HTTP '+response.status);
   }
   const blob=await response.blob();
   if(signal.aborted)return;
   const src=URL.createObjectURL(blob);
   sources.add(src);
   return src;
  }
  return {
   signal:controller.signal,
   has:url=>requests.has(url),
   get(url){
    if(!url?.startsWith('/api/jobs/'+reviewJobId+'/photo-thumbnail?image='))throw Error('미리보기 주소를 확인할 수 없습니다.');
    if(!requests.has(url)){
     const task=new Promise((resolve,reject)=>queue.push({url,resolve,reject}));
     requests.set(url,task);
     task.catch(()=>requests.delete(url));
     pump();
    }
    return requests.get(url);
   },
   close(){
    controller.abort();
    for(const item of queue.splice(0))item.resolve();
    for(const src of sources)URL.revokeObjectURL(src);
    sources.clear();requests.clear();
   }
  };
 }
 function readImage(url,p){
  return new Promise((resolve,reject)=>{
   const img=el('img');
   img.decoding='async';img.alt=p.code+' '+p.colors;img.referrerPolicy='no-referrer';
   function finish(error){
    clearTimeout(timer);waiting.delete(cancel);img.onload=img.onerror=null;
    if(error){img.removeAttribute('src');reject(error)}else resolve(img);
   }
   const cancel=()=>finish(Error('미리보기 취소'));
   const timer=setTimeout(()=>finish(Error('이미지 응답 시간 초과')),15000);
   waiting.add(cancel);
   img.onload=()=>finish();
   img.onerror=()=>finish(Error('이미지를 표시할 수 없습니다.'));
   img.src=url;
  });
 }
 function previewSource(url){
  // Only resize known Wivis CDN URLs. Keep the collected URL for zoom, recovery and export.
  if(data.progressive&&/^https?:\/\/image\.wivismall\.com\/speedy_image-wivismall\/[^?#]+(?:\?width=\d+)?$/i.test(url)){
   return url.split('?')[0]+'?width=320';
  }
  return url;
 }
 async function loadImage(p,seq){
  if(!safeUrl(p.url))throw Error('수집한 사진 주소를 확인할 수 없습니다.');
  if(!recovery.has(p.thumbnail_url)){
   const preview=previewSource(p.url);
   if(preview!==p.url){
    try{return await readImage(preview,p)}catch{ /* Fall back to the collected URL. */ }
    if(seq!==request)return;
   }
   try{return await readImage(p.url,p)}catch{ /* Recover only the failed image below. */ }
  }
  if(seq!==request)return;
  const src=await recovery.get(p.thumbnail_url);
  if(src&&seq===request)return readImage(src,p);
 }
 async function showPreview(shot,p){
  const img=prepared.get(p.id);
  if(img){shot.append(img);return}
  if(data.progressive&&!previewFailures.has(p.id)){
   const seq=request;
   try{
    const preview=await loadImage(p,seq);
    if(preview&&seq===request&&shot.isConnected)shot.prepend(preview);
    return;
   }catch(error){
    if(seq!==request||!shot.isConnected)return;
    previewFailures.set(p.id,error.message||'미리보기 조회 실패');progress();
   }
  }
  shot.title=previewFailures.get(p.id)||'이미지를 표시할 수 없습니다.';
  shot.classList.add('photo-thumbnail-error');
  shot.append(el('span','미리보기 실패 · 우클릭으로 원본 확인','photo-thumbnail-label'));
 }
 function byCode(photos){
  const groups=new Map();
  for(const p of photos){
   const key=String(p.code||'').trim().toUpperCase()||p.id.split(':')[0];
   if(!groups.has(key))groups.set(key,[]);
   groups.get(key).push(p);
  }
  return [...groups.values()];
 }
 // Only append a complete product. Loading order never changes the collected data
 // or the order of the photos within that product.
 async function prepareGroups(groups,seq){
  const workers=Math.min(4,groups.length);
  let cursor=0;
  async function productWorker(){
   while(seq===request&&cursor<groups.length){
    const group=groups[cursor++],failures=new Map();
    let next=0;
    async function imageWorker(){
     while(seq===request&&next<group.length){
      const p=group[next++];
      if(prepared.has(p.id))continue;
      try{
       const img=await loadImage(p,seq);
       if(img&&seq===request)prepared.set(p.id,img);
      }catch(error){failures.set(p.id,error.message||'미리보기 조회 실패')}
     }
    }
    await Promise.all(Array.from({length:Math.min(group.length,Math.floor(8/workers))},imageWorker));
    if(seq!==request)return;
    for(const [id,reason] of failures)previewFailures.set(id,reason);
    shown.push(...group);finished++;
    if(!paint)paint=requestAnimationFrame(()=>{
     paint=0;
     if(seq!==request)return;
     progress();render(true);
    });
   }
  }
  await Promise.all(Array.from({length:workers},productWorker));
 }
 function showCollected(){
  // Keep each product together, but only request images in the virtual grid.
  const groups=byCode(data.photos);
  shown.length=0;
  for(const group of groups)shown.push(...group);
  groupCount=finished=groups.length;
  progress();render();
 }
 async function finishDetails(seq){
  detailError='';progress();
  try{
   const result=await api('/api/jobs/'+reviewJobId+'/photo-review',undefined,recovery.signal);
   if(seq!==request||S.page!=='photos')return;
   if(result.revision!==data.revision)throw Error('다른 창에서 저장되었습니다. 사진 제외 화면을 다시 열어주세요.');
   // Reconcile by stable photo ID. Never reset a choice made during the background check.
   const changes=data.photos.filter(p=>!!p.excluded!==excluded.has(p.id));
   const valid=new Set(result.photos.map(p=>p.id));
   for(const set of [selected.keep,selected.trash,previewFailures]){
    for(const id of set.keys())if(!valid.has(id))set.delete(id);
   }
   setGallery({...result,progressive:true});
   for(const p of changes)if(valid.has(p.id))p.excluded?excluded.delete(p.id):excluded.add(p.id);
   showCollected();
  }catch(error){
   if(seq!==request||S.page!=='photos')return;
   detailError='상세 사진 확인 실패 · '+error.message+' · 선택은 유지됩니다.';progress();
  }
 }
 async function retryFailed(){
  if(retrying)return;
  if(data?.progressive){
   previewFailures.clear();progress();render();
   if(detailError)await finishDetails(request);
   return;
  }
  if(!previewFailures.size)return;
  const seq=request;
  const groups=byCode(shown).filter(group=>group.some(p=>previewFailures.has(p.id)));
  const pending=new Set(groups.flat());
  const keep=shown.filter(p=>!pending.has(p));
  shown.length=0;shown.push(...keep);finished-=groups.length;
  retrying=true;previewFailures.clear();progress();render();
  try{await prepareGroups(groups,seq)}
  finally{if(seq===request){retrying=false;progress()}}
 }
 function setGallery(result){
  data=result;
  excluded=new Set(data.photos.filter(p=>p.excluded).map(p=>p.id));
  // A pending save can refer to a detail photo missing from the first response.
  if(!data.details_pending)restorePending();
 }
 async function load(){
  closeGallery();
  const seq=request;
  recovery=createRecovery();reviewJobId=S.jobId;data=null;dirty=false;saveMessage='';
  selected={keep:new Set(),trash:new Set()};excluded=new Set();$('photoReviewName').textContent=S.job?.name||'';$('photoReviewSearch').value='';
  filters.keep=[];filters.trash=[];drag=null;status();progress();
  for(const id of Object.values(paneIds))skeleton($(id));
  $('photoReviewStatus').textContent='수집된 사진을 불러오고 있습니다…';
  try{
   const result=await api('/api/jobs/'+reviewJobId+'/photo-review?preview=1');
   if(seq!==request||S.page!=='photos')return;
   setGallery(result);
   for(const id of Object.values(paneIds))$(id).scrollTop=0;
   if(data.progressive){
    showCollected();
    if(data.details_pending)void finishDetails(seq);
    return;
   }
   const groups=byCode(data.photos);groupCount=groups.length;
   progress();render();
   void prepareGroups(groups,seq);
  }catch(e){
   if(seq!==request||S.page!=='photos')return;
   for(const id of Object.values(paneIds)){empty($(id),'사진을 불러오지 못했습니다',e.message);$(id).append(button('다시 불러오기',load))}
   throw e;
  }
 }
 function pendingKey(){return 'crawlerPhotoSave:'+reviewJobId}
 function rememberPending(payload){
  try{
   if(payload)localStorage.setItem(pendingKey(),JSON.stringify(payload));
   else localStorage.removeItem(pendingKey());
  }catch{} // 브라우저 저장 공간이 부족해도 서버 저장은 계속한다.
 }
 function restorePending(){
  let saved;
  try{saved=JSON.parse(localStorage.getItem(pendingKey()))}catch{return}
  if(!saved)return;
  const valid=new Set(data.photos.map(p=>p.id));
  if(saved.expected_revision!==data.revision||!Array.isArray(saved.excluded_ids)||saved.excluded_ids.some(id=>!valid.has(id))){
   rememberPending(null);return;
  }
  const pending=new Set(saved.excluded_ids);
  if((pending.size===excluded.size&&[...pending].every(id=>excluded.has(id)))||
     !confirm('이 브라우저에 저장 완료를 확인하지 못한 사진 제외 목록이 있습니다. '+pending.size+'장 제외 상태로 복구할까요?')){
   rememberPending(null);return;
  }
  excluded=pending;dirty=true;
 }
 async function saveReview(payload){
  const path='/api/jobs/'+reviewJobId+'/photo-review',controller=new AbortController();
  let done=false,timer,deadline,last='';
  function show(message){
   if(!message||message===last)return;
   last=message;saveMessage=message;status();
   clearTimeout(deadline);
   deadline=setTimeout(()=>controller.abort(),60000);
  }
  async function progress(){
   try{
    const result=await api(path+'/save-progress');
    if(!done)show(result.message);
   }catch{} // 진행 조회 실패가 실제 저장 요청을 취소하지 않도록 한다.
   if(!done)timer=setTimeout(progress,1500);
  }
  show('사진 제외 저장 요청 중');
  timer=setTimeout(progress,1000);
  try{return await api(path,payload,controller.signal)}
  catch(e){
   if(controller.signal.aborted)throw Error(last+' 단계에서 60초 동안 진행을 확인하지 못했습니다. 선택은 유지됩니다. 다른 탭에서 같은 작업의 저장 여부를 확인하세요.');
   throw e;
  }finally{done=true;clearTimeout(timer);clearTimeout(deadline)}
 }
 async function save(draft=false,mapNext=false){
  if(busy||!data||data.details_pending)return;
  const payload={expected_revision:data.revision,excluded_ids:[...excluded],draft,map_next:mapNext};
  busy=true;rememberPending(payload);
  try{
   const result=await saveReview(payload);
   data.revision=result.revision;data.finalized=!draft;data.draft=draft;dirty=false;
   rememberPending(null);
   S.reviewId=null;S.item=null;S.reviewKey='';
   if(!draft){
    S.reviewOffset=0;
    S.job={...S.job,mapping_revision:result.revision,mapping_finalized:result.finalized,
     color_mapping_required:result.color_mapping_required??S.job.color_mapping_required};
   }
   renderHeader();
   saveMessage='';
   const omitted=[result.omitted_products&&result.omitted_products+'개 품번',result.omitted_colors&&result.omitted_colors+'개 색상'].filter(Boolean);
   const notice=omitted.length?' · 사진이 없어 제외된 항목 '+omitted.join(', '):'';
   toast(draft?'중간 저장했습니다. 사진 제외하기에서 이어서 작업하세요.':!result.finalized?'사진 제외를 저장했습니다.'+notice+' 남은 사진으로 색상을 매핑하세요.':'저장 완료 · '+result.kept+'장 사용 / '+result.excluded+'장 제외.'+notice);
  }catch(e){saveMessage=e.message;throw e}
  finally{busy=false;status()}
  if(mapNext&&canMap(S.job))await navigate('mapping');
  else if(draft)await navigate('review');
 }
 function cancelSelection(){selected.keep.clear();selected.trash.clear();drag=null;for(const id of Object.values(paneIds))$(id).classList.remove('photo-dragging');render()}
 function pointerDown(side,e){if(busy||e.button!==0||e.isPrimary===false)return;const card=e.target.closest('.photo-review-card');if(!card)return;drag={side,id:card.dataset.photoId,pointer:e.pointerId,startX:e.clientX,startY:e.clientY,x:e.clientX,y:e.clientY,remove:selected[side].has(card.dataset.photoId),moved:false}}
 function pointerMove(e){if(!drag||e.pointerId!==drag.pointer||busy)return;if(!drag.moved&&Math.hypot(e.clientX-drag.startX,e.clientY-drag.startY)<5)return;e.preventDefault();const host=$(paneIds[drag.side]);if(!drag.moved){drag.moved=true;host.setPointerCapture?.(e.pointerId);host.classList.add('photo-dragging')}
  const selection=selected[drag.side];for(const card of host.querySelectorAll('.photo-review-card')){if(!segmentHitsPhoto(drag.x,drag.y,e.clientX,e.clientY,card.getBoundingClientRect())&&card.dataset.photoId!==drag.id)continue;const id=card.dataset.photoId;drag.remove?selection.delete(id):selection.add(id);card.classList.toggle('selected',!drag.remove);card.setAttribute('aria-pressed',String(!drag.remove));card.querySelector('.photo-review-check').textContent=drag.remove?'':'✓'}drag.x=e.clientX;drag.y=e.clientY;status();
 }
 function pointerEnd(e){if(!drag||e&&e.pointerId!==undefined&&e.pointerId!==drag.pointer)return;const host=$(paneIds[drag.side]);if(drag.moved){suppressClick=true;setTimeout(()=>suppressClick=false,0)}if(host.hasPointerCapture?.(drag.pointer))host.releasePointerCapture(drag.pointer);host.classList.remove('photo-dragging');drag=null}
 for(const side of ['keep','trash']){const host=$(paneIds[side]);host.addEventListener('pointerdown',e=>pointerDown(side,e));host.addEventListener('pointermove',pointerMove);host.addEventListener('click',e=>{if(suppressClick){e.preventDefault();e.stopImmediatePropagation();suppressClick=false}},true);host.addEventListener('dragstart',e=>e.preventDefault())}
 document.addEventListener('pointerup',pointerEnd);document.addEventListener('pointercancel',pointerEnd);window.addEventListener('blur',()=>pointerEnd());
 for(const side of ['keep','trash']){let frame=null;$(paneIds[side]).addEventListener('scroll',()=>{if(!data||S.page!=='photos'||frame)return;frame=requestAnimationFrame(()=>{frame=null;if(data&&S.page==='photos')renderPane(side,true)})},{passive:true})}
 let searchFrame=null;$('photoReviewSearch').oninput=()=>{cancelAnimationFrame(searchFrame);searchFrame=requestAnimationFrame(()=>{if(!data||S.page!=='photos')return;for(const id of Object.values(paneIds))$(id).scrollTop=0;render()})};
 $('photoPreviewRetry').onclick=run(retryFailed);
 $('photoKeepSelect').onclick=()=>selectAll('keep');$('photoTrashSelect').onclick=()=>selectAll('trash');$('photoTrashMove').onclick=()=>move('keep');$('photoRestore').onclick=()=>move('trash');$('photoReviewSave').onclick=run(()=>save(false));$('photoReviewMap').onclick=run(()=>save(false,true));$('photoReviewDraft').onclick=run(()=>save(true));$('photoReviewExit').onclick=run(()=>navigate('review'));
 new ResizeObserver(()=>{if(S.page==='photos'&&data){renderPane('keep',true);renderPane('trash',true)}}).observe($('photoKeepGallery'));
 window.addEventListener('beforeunload',e=>{if(dirty||busy){e.preventDefault();e.returnValue=''}});
 document.addEventListener('keydown',e=>{if(S.page!=='photos'||busy||document.querySelector('dialog[open]'))return;if(e.key==='Escape'){e.preventDefault();pointerEnd();cancelSelection();return}if(e.target.closest('input,textarea,select,[contenteditable=true]'))return;if(e.key==='Enter'&&!e.repeat){e.preventDefault();move(selected.keep.size?'keep':'trash')}});
 return {load,canLeave,isDirty};
})();
