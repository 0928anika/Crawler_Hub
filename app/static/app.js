const $=id=>document.getElementById(id);
const S={concurrency:null,page:'new',brands:[],fields:{},required:[],optional:[],settings:{},brand:'',step:1,selected:[],file:null,inputMode:'excel',validation:null,wizardBusy:false,jobId:localStorage.getItem('crawlerJob'),job:null,history:[],queue:[],queueOffset:0,reviewRows:[],reviewOffset:0,item:null,reviewId:null,reviewTab:'images',queueTask:null,queueKey:'',reviewKey:'',busy:false,logOffset:0};
const titles={new:'새 크롤링',monitor:'실행 모니터',review:'결과 검수',history:'작업 이력',requests:'요청 목록 변환',admin:'관리자',mapping:'색상 매핑',photos:'사진 제외하기'};
const stateNames={saving:'결과 저장 중',running:'수집 중',pausing:'일시정지 대기',paused:'일시정지',stopping:'중지 중',stopped:'중지됨',completed:'완료',error:'오류',interrupted:'중단됨',WAITING:'대기',RUNNING:'수집 중',SUCCESS:'성공',FAILED:'실패',CANCELLED:'중지',SKIPPED:'제외',mapping:'매핑 대기',normal:'정상',warning:'확인 필요'};
const icons={new:'<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M12 8v8m-4-4h8"/>',monitor:'<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4m-7-11h4l2-3 3 6 2-3h3"/>',review:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="m8 8 2 2 5-4m-7 9h8m-8 3h5"/>',history:'<path d="M3 11a9 9 0 1 1 3 8M3 4v7h7m2-5v6l4 2"/>',requests:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h4m3 0 2 2 3-4"/>',settings:'<path d="m9 3-1 3-3 1-2 4 2 3v3l4 3 3-1 3 1 4-3v-3l2-3-2-4-3-1-1-3Z"/><circle cx="12" cy="12" r="3"/>'};
const active=()=>S.job&&['running','pausing','paused','stopping','saving'].includes(S.job.state);
function el(tag,text,cls){let n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n}
function hide(id,value){$(id).classList.toggle('hidden',value)}
function toast(message,error=false){$('toast').textContent=message;$('toast').className='toast'+(error?' error':'');clearTimeout(toast.timer);toast.timer=setTimeout(()=>hide('toast',true),5500)}
async function api(path,data){const controller=new AbortController(),timer=data===undefined?setTimeout(()=>controller.abort(),30000):null;try{const r=await fetch(path,data===undefined?{signal:controller.signal}:{method:'POST',headers:{'Content-Type':'application/json','X-Portal-Token':window.PORTAL_TOKEN},body:JSON.stringify(data)});let d;try{d=await r.json()}catch{throw Error('서버 응답을 읽을 수 없습니다. Crawler Hub 실행 상태를 확인하세요.')}if(!r.ok)throw Error(d.error||'요청에 실패했습니다.');return d}catch(e){if(controller.signal.aborted)throw Error('조회 응답이 지연되고 있습니다. 잠시 후 다시 시도해주세요.');throw e}finally{if(timer!==null)clearTimeout(timer)}}
function run(fn){return async(...args)=>{try{return await fn(...args)}catch(e){toast(e.message,true)}}}
function status(value){const type=['completed','SUCCESS','normal'].includes(value)?'success':['error','FAILED'].includes(value)?'error':['warning','paused','pausing','interrupted'].includes(value)?'warning':['WAITING','CANCELLED','SKIPPED','stopped'].includes(value)?'subtle':'';return el('span',stateNames[value]||value,'status '+type)}
function time(seconds){if(seconds===null||seconds===undefined)return '—';seconds=Math.round(seconds);return seconds<60?seconds+'초':Math.floor(seconds/60)+'분 '+seconds%60+'초'}
function date(value){if(!value)return '이전 버전 작업';return new Date(value).toLocaleString('ko-KR',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})}
function brandLabel(b){if(!b)return '';const source=(b.crawl_source||'소스 미지정').replace(/\s*[·|]\s*수동 매핑 샘플/g,'').trim();return b.name+' ('+source+')'}
function brand(){return S.brands.find(b=>b.id===S.brand)||S.brands[0]}
function link(url,label,cls='secondary'){const a=el('a',label,cls);a.href=url;if(/^\/api\/jobs\/[a-f0-9]{32}\/(?:export|download|original)$/.test(url)){a.download=''}else{a.target='_blank';a.rel='noopener noreferrer'}return a}
function safeUrl(url){if(/^\/api\/jobs\/[a-f0-9]{32}\/image\?path=/.test(url))return true;return /^https?:\/\//i.test(url)||/^\/sample\/\d+\/\d+$/.test(url)}
function button(text,fn,cls='secondary'){const b=el('button',text,cls);b.onclick=run(fn);return b}
function metric(label,value,note='',cls=''){const d=el('div',undefined,'metric '+cls);d.append(el('span',label),el('strong',value),el('small',note));return d}
function empty(container,title,description){const d=el('div',undefined,'empty-state');d.append(el('span','▧'),el('h2',title),el('p',description));container.replaceChildren(d)}
function skeleton(container){container.replaceChildren(el('div',undefined,'skeleton'),el('div',undefined,'skeleton'),el('div',undefined,'skeleton'))}
async function navigate(page){if(S.mappingFinishing){toast('결과 저장이 끝나면 화면을 이동할 수 있습니다.');return}if(S.page==='photos'&&page!=='photos'&&!PhotoReview.canLeave())return;if(S.page==='mapping'&&page!=='mapping')await saveMappingDrafts();if(!titles[page])page='new';S.page=page;Object.keys(titles).forEach(k=>hide('page-'+k,k!==page));$('pageTitle').textContent=titles[page];document.querySelectorAll('#navigation button').forEach(b=>b.classList.toggle('active',b.dataset.page===page));history.replaceState(null,'','#'+page);if(page==='history')await loadHistory();if(page==='new'){await refreshBrands();renderWizard();}if(page==='admin')await loadAdmin();if(page==='requests')await loadRequestJobs();if(page==='mapping')await loadMapping();if(page==='photos')await PhotoReview.load();if(page==='monitor'){await openMonitorPage();}if(page==='review'){await loadJobChoices('review');S.reviewKey='';await loadReview(true)} }
function navigation(){for(const [key,title] of Object.entries(titles)){if(['mapping','photos'].includes(key))continue;const b=el('button');b.dataset.page=key;b.setAttribute('aria-label',title);b.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+(icons[key]||icons[key==='logs'?'history':'settings'])+'</svg>';b.append(el('span',title));b.onclick=run(()=>navigate(key));$('navigation').append(b)}document.querySelectorAll('[data-go]').forEach(b=>b.onclick=run(()=>navigate(b.dataset.go)))}
async function refreshBrands(){const meta=await api('/api/brands');S.brands=meta.brands;S.concurrency=meta.concurrency;renderConcurrency();if(!S.brands.some(b=>b.id===S.brand))S.brand=S.brands[0]?.id||'';}
async function loadHistory(){await refreshConcurrency();S.history=await api('/api/history');renderHistory()}
function renderHistory(){const search=$('historySearch').value.trim().toLowerCase();const rows=S.history.filter(x=>(x.brand+' '+x.name).toLowerCase().includes(search));$('historyCount').textContent=rows.length+'개 작업';$('historyRows').replaceChildren();for(const j of rows){let tr=el('tr'),title=el('td'),b=el('b',j.name||j.brand+' 수집');title.append(b,el('small',date(j.created_at)+(j.demo?' · 샘플':'')));const state=el('td');state.append(status(j.state));let fields=el('td',(j.selected||[]).map(k=>S.fields[k]).join(' · ')||'필수 항목','history-fields');let actions=el('td'),wrap=el('div',undefined,'history-actions');const continueButton=button('이어하기',async()=>{await jobAction('continue',j.id);await openJob(j.id,'monitor')}),retryButton=button('실패 재실행',async()=>{await jobAction('retry-failed',j.id);await openJob(j.id,'monitor')});const reason=S.concurrency?.availability?.[j.brand_id]?.reason||'';continueButton.disabled=!!reason||!j.can_continue||['running','paused','pausing','saving','stopping'].includes(j.state);retryButton.disabled=!!reason||!j.can_retry||['running','paused','pausing','saving','stopping'].includes(j.state);continueButton.title=retryButton.title=reason;const requestButton=button('요청 목록',()=>addJobToRequest(j.id));requestButton.title='이 작업 결과를 요청 목록 변환 화면에 추가';requestButton.disabled=['running','paused','pausing','saving','stopping'].includes(j.state)||(j.mapping_mode==='manual'&&!j.mapping_finalized);wrap.append(continueButton,retryButton,button('검수',()=>openJob(j.id,'review')),requestButton,link('/api/jobs/'+j.id+'/export','엑셀 ↓'),button('폴더 ↗',()=>jobAction('open-folder',j.id)));const busy=['running','paused','pausing','saving','stopping'].includes(j.state);
if(hasPhotos(j)){const photos=button(j.photo_exclusion===false?'사진 제외 켜기':'사진 제외하기',()=>openPhotos(j.id));photos.disabled=busy;wrap.append(photos)}
if(canMap(j)){const map=button(j.mapping_finalized?'✓ 매핑 완료 · 수정':'색상 매핑하기',()=>openMapping(j.id));map.disabled=busy;wrap.append(map)}const del=button('삭제',()=>deleteJob(j),'danger');del.disabled=['running','paused','pausing','saving','stopping'].includes(j.state);del.title=del.disabled?'진행 중인 작업은 중지한 뒤 삭제하세요':'이 작업 기록과 결과 엑셀·이미지를 삭제합니다(30일간 휴지통 보관)';wrap.append(del);actions.append(wrap);tr.append(title,el('td',j.brand),state,el('td',String(j.total)),el('td',(j.success??Math.max(0,(j.done||0)-(j.failed||0)))+' / '+(j.failed||0)),fields,el('td',time(j.elapsed)),actions);$('historyRows').append(tr)}if(!rows.length){const tr=el('tr'),td=el('td','표시할 작업이 없습니다.');td.colSpan=8;tr.append(td);$('historyRows').append(tr)}}
function brandBlockReason(b=brand()){if(!b)return '브랜드를 선택해주세요.';if(!b.available)return '크롤러 파일을 확인해주세요.';return S.concurrency?.availability?.[b.id]?.reason||(S.concurrency?'':'실행 가능 상태 확인 중입니다.')}
function renderConcurrency(){
 const data=S.concurrency;if(!data)return;
 for(const id of ['newConcurrencyPanel','monitorConcurrencyPanel']){const panel=$(id);if(!panel)continue;panel.replaceChildren();const head=el('div',undefined,'execution-heading');head.append(el('strong','동시 실행 '+data.active.length+' / '+data.limit),el('span','같은 사이트·크롬 사용 중복은 자동으로 제한됩니다.','description'));panel.append(head);const list=el('div',undefined,'execution-jobs');for(const job of data.active){const item=button('',()=>openJob(job.id,'monitor'),'execution-job'+(job.id===S.jobId?' selected':''));item.append(el('b',job.name),el('small',job.brand+' · '+(stateNames[job.state]||job.state)));list.append(item)}if(data.active.length)panel.append(list);else panel.append(el('p','지금 새 작업을 시작할 수 있습니다.','description'));if(data.active.some(j=>['paused','pausing','stopping'].includes(j.state)))panel.append(el('p','일시정지·중지 처리 중인 작업도 사용 중으로 계산합니다. 작업이 완전히 끝나면 제한이 해제됩니다.','description'));}
 const reason=brandBlockReason();if($('newExecutionBlock')){$('newExecutionBlock').textContent=reason;hide('newExecutionBlock',!reason)}
}
async function refreshConcurrency(){const data=await api('/api/concurrency'),changed=JSON.stringify(data.availability)!==JSON.stringify(S.concurrency?.availability);S.concurrency=data;renderConcurrency();if(S.page==='new'){if(changed)renderBrands();$('nextStep').disabled=!!S.wizardBusy||!!brandBlockReason();}if(S.page==='history'&&changed)renderHistory();}
function selectBrand(id){const reason=brandBlockReason(S.brands.find(b=>b.id===id));if(reason){toast(reason,true);return}S.brand=id;S.validation=null;renderBrands();renderGuide();renderSummary();renderFields();renderConcurrency();$('nextStep').disabled=!!brandBlockReason()}
function renderBrands(){const query=$('brandSearch').value.toLowerCase(),recent=S.settings.recent_brands||[];let rows=[...S.brands].sort((a,b)=>{const ai=recent.indexOf(a.id),bi=recent.indexOf(b.id);return (ai<0?99:ai)-(bi<0?99:bi)});$('brandCards').replaceChildren();if(!S.brands.length){empty($('brandCards'),'등록된 브랜드가 없습니다','관리자에서 새 브랜드를 추가하세요.');$('brandCards').append(button('브랜드 등록하기',()=>navigate('admin'),'primary'));}for(const b of rows.filter(b=>brandLabel(b).toLowerCase().includes(query))){let n=button('',()=>selectBrand(b.id),'brand-card'+(b.id===S.brand?' selected':''));const reason=brandBlockReason(b);n.disabled=!!reason;n.title=reason;if(b.fields?.barcode?.supported)n.append(el('span','바코드 가능','barcode-supported-badge'));if(b.image_mode==='local')n.append(el('span','이미지 저장','image-save-badge'));if(b.mapping_mode==='manual')n.append(el('span','색상 매핑 지원','mapping-required-badge'));if(b.mapping_detail_mode==='manual_ordered')n.append(el('span','상세페이지 매핑 필요','detail-mapping-required-badge'));n.append(el('b',brandLabel(b)),el('small',reason||b.category,reason?'execution-block-reason':''));if(recent.includes(b.id))n.append(el('span','최근 사용','recent-label'));$('brandCards').append(n)}}
function renderGuide(){const b=brand();hide('storeInput',!b?.store_input);if(b?.store_input&&!$('storeUrl').value)$('storeUrl').value=b.default_store_url||'';if(!b){$('collectionLevel').textContent='브랜드 등록 필요';$('guideShort').replaceChildren(el('p','등록된 브랜드가 없습니다. 관리자에서 새 브랜드를 등록하세요.'));$('guideDetail').replaceChildren(el('p','브랜드 등록 후 입력 가이드가 표시됩니다.'));return}const g=b.guide;$('collectionLevel').textContent=b.interface==='portal_v1'?'LEVEL 1 · 선택 항목 실제 수집':'기존 샘플 · 교체 대상';$('collectionNotice').textContent=b.interface==='portal_v1'?'선택 항목을 크롤러에 전달합니다. 미선택 항목의 요청·파싱·이미지 처리·상세 생성은 SDK 크롤러가 단계별로 생략합니다.':'기존 크롤러 호환 모드는 전체 수집 후 출력에 선택 항목을 적용합니다. 실제 수집 생략은 관리자에서 새 Level 1 규약으로 수정한 브랜드부터 지원합니다.';$('guideShort').replaceChildren();let detail=el('div');detail.append(el('strong',brandLabel(b)+' 입력 가이드'),el('div',g.format),el('code',g.example));$('guideShort').append(el('b','ⓘ'),detail);$('guideDetail').replaceChildren(el('p',g.format));$('guideDetail').append(button(g.example,()=>{addExample(g.example);S.step=2;renderWizard()},'text-button'));$('guideDetail').append(el('p',g.notes),el('p',g.method),el('p','필수 열 · '+g.required_columns.join(', ')),el('p','잘못된 예 · '+g.invalid_examples.join(', ')),el('p',g.validation_note));}
function inputData(){if(!brand())throw Error('관리자에서 브랜드를 먼저 등록하세요.');if(S.inputMode==='excel'&&!S.file)throw Error('엑셀 파일을 먼저 선택해주세요.');return {store_url:brand().store_input?$('storeUrl').value:'',brand:S.brand,codes:$('codes').value,file:S.inputMode==='excel'?S.file:null,demo:false,selected:S.selected,name:$('jobName').value,photo_review:photoReviewChosen()}}
function photoReviewAvailable(){return S.selected.some(k=>['main_image','additional_images','detail_page'].includes(k))}
function photoReviewChosen(){return photoReviewAvailable()&&$('photoReviewToggle').checked}
function renderPhotoReviewOption(){const show=!!brand()&&photoReviewAvailable();hide('photoReviewOption',!show);if(!$('photoReviewToggle').dataset.touched)$('photoReviewToggle').checked=!!S.settings?.photo_review}
function addExample(code){$('codes').value=[$('codes').value.trim(),code].filter(Boolean).join('\n');S.inputMode='direct';renderInputMode();inputChanged()}
function inputChanged(){S.validation=null;const codes=$('codes').value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);$('inputCount').textContent=codes.length+'개 품번 · 중복 '+(codes.length-new Set(codes).size)+'개';$('deduplicateCodes').disabled=codes.length===new Set(codes).size;$('deduplicateFile').disabled=true;$('validationResult').replaceChildren();renderSummary()}
function renderInputMode(reset=true){hide('directInput',S.inputMode!=='direct');hide('excelInput',S.inputMode!=='excel');$('directTab').classList.toggle('selected',S.inputMode==='direct');$('uploadTab').classList.toggle('selected',S.inputMode==='excel');if(reset)S.validation=null;renderSummary()}
async function validate(){const result=await api('/api/validate',inputData());S.validation=result;$('deduplicateFile').disabled=!result.duplicates;let box=el('div',undefined,result.valid?'success-box':'warning-box');box.append(el('b',result.total+'개 품번 · 중복 '+result.duplicates+'개 · 형식 주의 '+result.warning_count+'개'));if(result.missing_columns.length)box.append(el('p','필수 열 없음: '+result.missing_columns.join(', ')));for(const row of [...result.errors,...result.warnings].slice(0,6))box.append(el('div',row.row+'행 / '+row.code+' · '+row.message));box.append(el('div',result.notice));$('validationResult').replaceChildren(box);renderSummary();return result}
function renderWizard(){renderInputMode(false);for(let i=1;i<=3;i++)hide('step'+i,S.step!==i);$('stepper').replaceChildren();['브랜드 선택','품번 입력 및 검증','수집 항목 및 실행'].forEach((title,i)=>{const d=el('div',undefined,i+1===S.step?'current':i+1<S.step?'complete':'');d.append(el('b',i+1<S.step?'✓':String(i+1)),el('span',title));$('stepper').append(d)});$('prevStep').disabled=S.step===1;$('nextStep').textContent=S.wizardBusy?'처리 중…':S.step===3?'크롤링 시작 →':'다음 단계 →';$('nextStep').disabled=!!S.wizardBusy||!!brandBlockReason();$('stepHint').textContent=S.step+' / 3 단계';renderBrands();renderGuide();renderFields();renderSummary();renderConcurrency()}
function renderFields(){const b=brand();if(!b){$('requiredFields').replaceChildren();$('optionalFields').replaceChildren();$('columnPreview').replaceChildren();return}S.selected=[...new Set([...S.selected,...(b.required_optional_fields||[])])];const dependencies=new Set(Object.entries(b.field_dependencies||{}).filter(([key])=>S.selected.includes(key)&&b.fields[key]?.supported).flatMap(([,deps])=>deps));S.selected=[...new Set([...S.selected,...dependencies])];for(const [keys,id,required] of [[S.required,'requiredFields',true],[S.optional,'optionalFields',false]]){$(id).replaceChildren();for(const key of keys){const cap=b.fields[key],mandatory=required||(b.required_optional_fields||[]).includes(key)||dependencies.has(key),label=el('label',undefined,'field-option'+(!cap.supported?' unsupported':'')),c=el('input');c.type='checkbox';c.checked=mandatory||S.selected.includes(key)&&cap.supported;c.disabled=mandatory||!cap.supported;c.onchange=()=>{S.selected=c.checked?[...new Set([...S.selected,key])]:S.selected.filter(x=>x!==key);S.validation=null;renderFields();renderSummary();renderColumns();persistSelection()};const text=el('span',S.fields[key]+(mandatory?' · 필수':''));text.append(el('small',!cap.supported?'수집 불가 · '+(cap.reason||'독립 결과 컬럼 없음'):key==='barcode'?'선택하면 사이즈별 행으로 전개 · GTIN 수집':dependencies.has(key)?'바코드 수집을 위해 자동 선택':'결과 컬럼 지원 · 상품별 누락 가능'));label.append(c,text);$(id).append(label)}}renderColumns();renderPhotoReviewOption()}
function renderColumns(){const b=brand();if(!b)return;const keys=[...S.required,...S.selected.filter(k=>b.fields[k].supported)],headers=b.output_headers.filter(h=>keys.includes(b.column_fields[h])||b.extensions.includes(h));for(const k of S.required)if(!headers.some(h=>b.column_fields[h]===k))headers.push(S.fields[k]);$('columnPreview').replaceChildren(...headers.map(h=>el('span',h)));const missing=S.required.filter(k=>!b.fields[k].supported);$('unsupportedWarning').replaceChildren();if(missing.length)$('unsupportedWarning').append(el('div','필수 항목 미지원: '+missing.map(k=>S.fields[k]).join(', ')+' · 값을 임의로 만들지 않으며 결과에는 빈 셀과 누락 안내를 제공합니다.','warning-box'))}
function renderSummary(){const b=brand();if(!b){$('creationSummary').replaceChildren();$('newDirectory').textContent='';return}const sites=[...new Set((b.execution_resources?.sites||[]).map(site=>site==='naver-shopping'?'shopping.naver.com':site))];$('summaryMode').textContent='실제 크롤링';const list=[['브랜드',b.name],['사이트 이름',b.crawl_source||'미등록'],['사이트 링크',sites],['수집 항목',S.required.concat(S.selected.filter(k=>b.fields[k].supported)).map(k=>S.fields[k]).join(' · ')]];if(photoReviewAvailable())list.push(['사진 제외하기',photoReviewChosen()?'사용 · 크롤링 후 사진 검수':'사용 안 함 · 바로 매핑/결과']);$('creationSummary').replaceChildren();for(const [key,value] of list){const dd=el('dd');if(Array.isArray(value)){if(!value.length)dd.textContent='등록된 링크 없음';for(const site of value){if(/^[a-z0-9.-]+\.[a-z]{2,}$/i.test(site))dd.append(link('https://'+site,site+' ↗','crawler-site-link'));}}else dd.textContent=value;$('creationSummary').append(el('dt',key),dd)}$('newDirectory').textContent=S.settings.directory||''}
async function deduplicateInput(){if(S.inputMode==='direct'){const codes=$('codes').value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean),unique=[...new Set(codes)];$('codes').value=unique.join('\n');inputChanged();toast('중복 품번 '+(codes.length-unique.length)+'개를 제거했습니다.');return}const result=await api('/api/deduplicate',inputData());S.file=result.file;S.validation=null;await validate();toast('중복 품번 '+result.removed+'개를 제거했습니다. 첫 번째 행의 데이터를 유지합니다.')}

async function nextStep(){if(S.wizardBusy)return;S.wizardBusy=true;$('nextStep').disabled=true;$('nextStep').textContent='처리 중…';try{return await advanceStep()}finally{S.wizardBusy=false;$('nextStep').textContent=S.step===3?'크롤링 시작 →':'다음 단계 →';$('nextStep').disabled=!!brandBlockReason()}}
async function advanceStep(){if(S.step===3)await refreshConcurrency();const reason=brandBlockReason();if(reason)throw Error(reason);if(S.step===1){S.step=2;renderWizard();return}if(S.step===2){const v=S.validation||await validate();if(!v.valid)return toast('입력 오류와 필수 열을 확인해주세요.',true);S.step=3;renderWizard();return}const v=S.validation||await validate();if(!v.valid)throw Error('입력 데이터를 다시 확인해주세요.');$('nextStep').disabled=true;try{const d=await api('/api/jobs',inputData());S.settings=await api('/api/settings');resetNewForm();await openJob(d.id,'monitor');toast('크롤링 작업을 시작했습니다.')}finally{await refreshConcurrency().catch(()=>{});$('nextStep').disabled=!!brandBlockReason()}}
async function openJob(id,page='review'){const request=S.openJobRequest=(S.openJobRequest||0)+1;S.jobId=id;localStorage.setItem('crawlerJob',id);S.reviewId=null;S.item=null;$('reviewSearch').value='';$('reviewFilter').value='';S.reviewOffset=S.queueOffset=S.logOffset=0;S.queueKey=S.reviewKey='';const job=await api('/api/jobs/'+id);if(request!==S.openJobRequest||id!==S.jobId)return;S.job=job;if(page==='monitor')S.monitorRequestedId=id;renderHeader();await navigate(page)}
function renderHeader(){const local=S.job?.image_mode==='local'&&S.job?.mapping_finalized;hide('reviewMainImageFolder',!local);hide('reviewAdditionalImageFolder',!local);hide('reviewDetailImageFolder',!local||!S.job?.detail_image_ready);const localJob=S.job?.image_mode==='local',zip=$('reviewImagesZip');hide('reviewImagesZip',!localJob);if(local){zip.href='/api/jobs/'+S.jobId+'/images-zip';zip.removeAttribute('aria-disabled');zip.title='등록용 대표·추가 이미지와 결과 엑셀을 한 번에 받습니다';}else{zip.removeAttribute('href');zip.setAttribute('aria-disabled','true');zip.title='색상 매핑하기에서 매핑을 완료하면 받을 수 있어요';}for(const prefix of ['review','monitor']){
 const map=prefix+'Mapping',photos=prefix+'Photos';
 hide(photos,!hasPhotos(S.job));$(photos).disabled=!!active();$(photos).textContent=S.job?.photo_review===false?'사진 제외 켜기':'사진 제외하기';
 hide(map,!canMap(S.job));$(map).disabled=!!active();
 $(map).textContent=S.job?.mapping_finalized?'✓ 매핑 완료 · 수정':'색상 매핑하기';
} $('headerBrand').textContent=S.job?.brand||'';$('headerState').replaceWith(Object.assign(status(S.job?.state||'WAITING'),{id:'headerState'}))}
function renderMonitor(){hide('monitorEmpty',!!S.job);hide('monitorBody',!S.job);if(!S.job){$('monitorName').textContent='실행 모니터';$('monitorSubtitle').textContent='현재 진행 중인 작업이 없습니다. 작업을 검색하면 과거 내역과 로그를 볼 수 있습니다.';return}const j=S.job;$('monitorName').textContent=j.name;$('monitorSubtitle').textContent=j.brand+' · '+(j.demo?'샘플 실행':'실제 크롤링')+' · '+date(j.created_at);$('monitorState').replaceWith(Object.assign(status(j.state),{id:'monitorState'}));const percent=Math.floor(j.done/Math.max(j.total,1)*100);$('monitorPercent').textContent=percent+'%';$('progress').value=percent;$('monitorStage').textContent=j.stage;$('monitorStats').replaceChildren(metric('전체 품번',j.total,j.skipped?'제외 '+j.skipped+'개 빼고':'입력 행 기준'),metric('성공',j.success,'결과 생성 완료','success'),metric('실패',j.failed,'오류 / 결과 없음','warning'),metric('대기',j.waiting,'미처리 품번'),metric('경과 시간',time(j.elapsed),'평균 '+time(j.average)),metric('예상 잔여',j.eta===null?'—':time(j.eta),j.eta===null?'3개 처리 후 추정':'최근 처리 속도 기준'));$('pause').disabled=!['running','pausing','paused'].includes(j.state);$('editTargets').disabled=!j.editable_targets;$('pause').textContent=['pausing','paused'].includes(j.state)?'▶ 재개':'Ⅱ 일시정지';$('stop').disabled=!['running','pausing','paused'].includes(j.state);const startReason=S.concurrency?.availability?.[j.brand_id]?.reason||'';$('continueJob').disabled=active()||!j.can_continue||!!startReason;$('retryFailed').disabled=active()||!j.can_retry||!!startReason;$('continueJob').title=$('retryFailed').title=active()?'':startReason;$('saveStatus').textContent=j.save_error|| (j.saved_at?'엑셀 저장 완료 · '+date(j.saved_at):'수신 행은 로컬 저널에 즉시 보존 · 엑셀 저장 대기');$('saveStatus').style.color=j.save_error?'#c34c4c':'';$('logDownload').href='/api/jobs/'+S.jobId+'/log-file'}
function pager(id,total,offset,limit,onPage){$(id).replaceChildren();$(id).append(el('span',total?Math.min(offset+1,total)+'–'+Math.min(offset+limit,total)+' / '+total:'0개'));const actions=el('div');const prev=button('이전',()=>onPage(Math.max(0,offset-limit))),next=button('다음',()=>onPage(offset+limit));prev.disabled=offset===0;next.disabled=offset+limit>=total;actions.append(prev,next);$(id).append(actions)}
async function loadQueue(force=false){if(!S.jobId)return;const key=[S.job?.queue_revision,S.job?.revision,$('queueSearch').value,$('queueFilter').value,S.queueOffset].join(':');if(!force&&key===S.queueKey)return;S.queueKey=key;const jid=S.jobId;const q=new URLSearchParams({search:$('queueSearch').value,status:$('queueFilter').value,offset:S.queueOffset,limit:50});const d=await api('/api/jobs/'+jid+'/queue?'+q);if(jid!==S.jobId||key!==S.queueKey)return;S.queue=d.rows;$('queueCount').textContent=d.total;$('queueRows').replaceChildren();for(const r of d.rows){let tr=el('tr',undefined,'clickable'+(S.queueTask===r.id?' selected':'')),cell=el('td');cell.append(status(r.status));tr.append(el('td',String(r.source_row??'—')),el('td',r.code),cell,el('td',r.result_ids.length+'개'),el('td',r.duration?time(r.duration):'—'));tr.onclick=run(()=>selectQueue(r));$('queueRows').append(tr)}if(!d.total){const tr=el('tr'),td=el('td','조건에 맞는 품번이 없습니다.');td.colSpan=5;tr.append(td);$('queueRows').append(tr)}pager('queuePager',d.total,S.queueOffset,50,async n=>{S.queueOffset=n;await loadQueue(true)});if(S.queueTask!==null){const r=d.rows.find(x=>x.id===S.queueTask);if(r)await selectQueue(r,false)}}
async function selectQueue(r,redraw=true){const jid=S.jobId;S.queueTask=r.id;$('monitorContext').replaceChildren();$('monitorContext').className='context-info';$('monitorContext').append(el('b',r.code),document.createElement('br'),status(r.status));if(r.error)$('monitorContext').append(el('p',r.error));if(r.result_ids.length){const item=await api('/api/jobs/'+S.jobId+'/items/'+r.result_ids[0]);if(jid!==S.jobId||S.queueTask!==r.id)return;if(item.main_images[0]){const img=el('img',undefined,'context-thumb');img.src=item.main_images[0];img.alt='대표이미지';img.referrerPolicy='no-referrer';$('monitorContext').append(img)}$('monitorContext').append(el('p',item.name||'상품명 미수집'),el('p','수집 결과 '+r.result_ids.length+'개'),button('결과 검수에서 열기 ↗',async()=>{S.reviewId=r.result_ids[0];S.reviewOffset=Math.floor(Number(S.reviewId)/50)*50;await navigate('review')}))}else $('monitorContext').append(el('p','아직 생성된 결과가 없습니다.'));if(redraw)S.queueKey=''}
async function jobAction(action,id=S.jobId){if(!id)throw Error('먼저 작업을 선택해주세요.');const d=await api('/api/jobs/'+id+'/'+action,{});if(['continue','retry-failed'].includes(action)){S.reviewId=null;S.item=null;S.queueKey=S.reviewKey='';toast(action==='continue'?'완료한 품번은 제외하고 이어 실행합니다.':'실패한 품번만 다시 실행합니다.');}if(action==='save')toast('처리로그를 포함한 엑셀을 로컬 폴더에 저장했습니다.');if(id===S.jobId){const job=await api('/api/jobs/'+id);if(id===S.jobId){S.job=job;renderHeader();renderMonitor()}}await refreshConcurrency();return d}
async function loadLogs(){if(!S.jobId||!$('logPanel').open)return;const jid=S.jobId;const q=new URLSearchParams({search:$('logSearch').value,level:$('logFilter').value,offset:S.logOffset,limit:100});const d=await api('/api/jobs/'+jid+'/logs?'+q);if(jid!==S.jobId)return;$('logs').replaceChildren(...d.rows.map(r=>{const line=el('div',undefined,'log-line');line.append(el('time',date(r.time)),el('span',r.level||'INFO','log-level '+r.level),el('span',r.text));return line}));pager('logPager',d.total,S.logOffset,100,async n=>{S.logOffset=n;await loadLogs()})}
async function loadReview(force=false){if(!S.jobId){empty($('reviewRows'),'작업을 선택하세요','작업 이력에서 결과를 열 수 있습니다.');return}const key=[S.job?.revision,S.job?.state,S.job?.queue_revision,S.job?.mapping_revision,$('reviewSearch').value,$('reviewFilter').value,S.reviewOffset].join(':');if(!force&&key===S.reviewKey)return;S.reviewKey=key;const jid=S.jobId,request=S.reviewRequest=(S.reviewRequest||0)+1;try{const q=new URLSearchParams({search:$('reviewSearch').value,status:$('reviewFilter').value,offset:S.reviewOffset,limit:50});const d=await api('/api/jobs/'+jid+'/items?'+q);if(jid!==S.jobId||key!==S.reviewKey||request!==S.reviewRequest)return;S.reviewRows=d.rows;S.reviewTotal=d.total;$('reviewTotal').textContent=d.total;$('reviewRows').replaceChildren();for(const r of d.rows){const b=button('',()=>selectResult(r.id),'review-row'+(r.id===S.reviewId?' selected':''));b.append(el('span',r.code,'code'),el('span',r.name||'상품명 미수집','name'));const meta=el('span',undefined,'meta');meta.append(status(r.status),el('span',r.image_count+'개 이미지'));if(S.job?.selected.includes('barcode'))b.append(el('small',[r.color,r.size,r.barcode||'바코드 미수집'].filter(Boolean).join(' · ')));b.append(meta);$('reviewRows').append(b)}pager('reviewPager',d.total,S.reviewOffset,50,async n=>{S.reviewOffset=n;S.reviewId=null;await loadReview(true)});if(!d.total){empty($('reviewRows'),'표시할 결과가 없어요','검색어·필터 또는 실행 상태를 확인하세요.');if(!S.reviewId){S.item=null;$('reviewName').textContent='표시할 결과 없음';$('reviewCode').textContent='수집 결과';$('reviewInfo').replaceChildren();empty($('reviewContent'),'표시할 결과가 없어요','생성된 상품 결과가 이곳에 표시됩니다.')}}else if(!S.reviewId||!S.item){await selectResult(S.reviewRows.find(x=>x.id===S.reviewId)?.id||S.reviewRows[0].id)}updateReviewNav()}catch(e){if(jid===S.jobId&&request===S.reviewRequest){S.reviewKey='';empty($('reviewRows'),'결과 조회 실패',e.message);$('reviewRows').append(button('다시 조회',()=>loadReview(true)));}throw e}}
function updateReviewNav(){const idx=S.reviewRows.findIndex(x=>x.id===S.reviewId);$('previousProduct').disabled=idx<=0&&S.reviewOffset===0;$('nextProduct').disabled=idx<0||idx>=S.reviewRows.length-1&&S.reviewOffset+S.reviewRows.length>=S.reviewTotal;$('reviewExport').disabled=!S.jobId}
async function selectResult(id){const requestJob=S.jobId;S.reviewId=id;skeleton($('reviewContent'));const item=await api('/api/jobs/'+S.jobId+'/items/'+id);if(id!==S.reviewId||requestJob!==S.jobId)return;S.item=item;$('reviewCode').textContent=item.code||'품번 미수집';$('reviewName').textContent=item.name||'상품명 미수집';$('reviewBadge').replaceWith(Object.assign(status(item.review_status),{id:'reviewBadge'}));document.querySelectorAll('.review-row').forEach((n,i)=>n.classList.toggle('selected',S.reviewRows[i]?.id===id));renderInfo();await renderResult();updateReviewNav()}
function renderInfo(){const item=S.item;const info=$('reviewInfo');info.className='';info.replaceChildren();if(!item)return;for(const warning of item.warnings||[])info.append(el('p',warning,'warning-box'));if(item.missing.length)info.append(el('div','필수 항목 미수집: '+item.missing.join(', ')+'. 임의 값으로 채우지 않았습니다.','warning-box'));for(const [title,keys] of [['필수 상품 정보',S.required],['선택 수집 정보',['size','barcode','price','regular_price','category']]]){const block=el('section',undefined,'field-section');block.append(el('h3',title));const dl=el('dl');for(const key of keys){if(!S.required.includes(key)&&!S.job.selected.includes(key))continue;const value=item.normalized[key];dl.append(el('dt',S.fields[key]),el('dd',value||'미수집',value?'':'missing'))}block.append(dl);info.append(block)}if(Object.keys(item.extra_fields||{}).length){const extras=el('section',undefined,'field-section'),list=el('dl');extras.append(el('h3','추가 수집 정보'));for(const [key,value] of Object.entries(item.extra_fields)){list.append(el('dt',key),el('dd',value==null?'':String(value)))}extras.append(list);info.append(extras)}const block=el('section',undefined,'field-section');block.append(el('h3','이미지 수집 현황'));const dl=el('dl');for(const [k,v] of [['대표이미지',item.main_images.length+'장'],['추가이미지',item.additional_images.length+'장'],['고유 / 중복',item.unique_additional+' / '+item.duplicate_count]])dl.append(el('dt',k),el('dd',v));block.append(dl);info.append(block);if(item.image_mode==='local')info.append(el('p','이미지는 이 PC에 저장됩니다. 매핑 완료 후 등록용 폴더나 ZIP을 이용하세요.','description'));if(item.image_mode==='local'&&item.image_files){const files=el('section',undefined,'field-section');files.append(el('h3','이미지 파일명'),el('p',item.image_files.main||'대표 미선택','local-image-filename'),el('p',(item.image_files.additional||[]).join(', '),'local-image-filename'));info.append(files)}if(item.source_url)info.append(link(item.source_url,'상품 원본 열기 ↗'));}
async function copyUrl(url){try{await navigator.clipboard.writeText(url);toast(/^https?:|^\/api\//.test(url)?'이미지 URL을 복사했습니다.':'이미지 파일명을 복사했습니다.')}catch{throw Error('클립보드 접근이 허용되지 않았습니다. 원본 이미지 열기를 이용해주세요.')}}
function zoom(url,title,filename=''){if(!safeUrl(url))return;$('largeImage').src=url;$('lightboxTitle').textContent=title;$('largeOriginal').href=url;$('largeCopy').textContent=filename?'파일명 복사':'URL 복사';$('largeCopy').onclick=run(()=>copyUrl(filename||url));$('lightbox').showModal()}
function closeLightboxOnBackdrop(e,allowRight=false){if((e.button!==0&&!(allowRight&&e.button===2))||e.target!==e.currentTarget)return;const dialog=e.currentTarget,r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>=r.right||e.clientY<r.top||e.clientY>=r.bottom){if(e.button===2)e.preventDefault();dialog.close()}}
function imageTile(slot,kind){const tile=el('div',undefined,'image-tile'),head=el('div',undefined,'slot-heading');head.append(el('span',kind+' '+slot.slot));if(slot.duplicate)head.append(el('span','중복','duplicate-badge'));const img=el('img'),load=el('span','로딩 중','image-loading');img.alt=kind+' '+slot.slot;img.referrerPolicy='no-referrer';img.onload=()=>{load.textContent='✓ '+img.naturalWidth+' × '+img.naturalHeight};img.onerror=()=>{load.textContent='로딩 실패';load.classList.add('failed')};img.onclick=()=>zoom(slot.url,kind+' '+slot.slot,slot.filename||'');if(safeUrl(slot.url))img.src=slot.url;const actions=el('div',undefined,'image-actions');actions.append(link(slot.url,'원본 ↗',''),button(slot.filename?'파일명 복사':'복사',()=>copyUrl(slot.filename||slot.url),''));tile.append(head,img,load,actions);if(slot.filename)tile.append(el('small',slot.filename,'local-image-filename'));if(slot.duplicate)tile.append(el('small',slot.duplicate_of+'번 재사용','slot-reuse'));return tile}
async function renderResult(){const item=S.item;if(!item)return;$('imagesTab').classList.toggle('selected',S.reviewTab==='images');$('detailTab').classList.toggle('selected',S.reviewTab==='detail');$('rawTab').classList.toggle('selected',S.reviewTab==='raw');const container=$('reviewContent');container.replaceChildren();if(S.reviewTab==='raw'){skeleton(container);const id=S.reviewId,jid=S.jobId,raw=await api('/api/jobs/'+jid+'/items/'+id+'/raw');if(jid!==S.jobId||id!==S.reviewId||S.reviewTab!=='raw')return;container.replaceChildren(el('p','브랜드 크롤러가 생성한 전체 원본입니다. 선택 출력에서 제외한 항목도 이곳에서만 확인할 수 있습니다.','description'),el('pre',JSON.stringify(raw,null,2),'raw-data'));return}if(S.reviewTab==='detail'){if(item.detail_image_file){container.append(el('p',item.detail_image_file,'local-image-filename'),button('상세이미지 파일명 복사',()=>copyUrl(item.detail_image_file),'secondary'));}if(!S.job.selected.includes('detail_page'))return container.append(el('div','이 작업에서는 상세페이지 출력을 선택하지 않았습니다.','disabled-field'));if(item.detail_notice){const notice=el('div',item.detail_notice,'disabled-field');notice.setAttribute('role','status');container.append(notice);}for(const warning of item.warnings||[])container.append(el('p',warning,'warning-box'));if(!item.html){container.append(el('div',item.detail_overflow?'상세 HTML이 Excel 셀 한도를 초과했습니다. 상세 수집 코드를 줄인 뒤 다시 실행하세요.':'현재 결과에 상세 HTML이 없습니다.','disabled-field'));return}const iframe=el('iframe',undefined,'detail-frame');iframe.title='상세페이지 미리보기';iframe.setAttribute('sandbox','');iframe.referrerPolicy='no-referrer';iframe.srcdoc='<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src http: https:; style-src \'unsafe-inline\'"><style>body{font:13px/1.8 Arial,sans-serif;color:#405674;padding:12px}img{max-width:100%;height:auto;display:block;margin:12px auto}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:8px}</style></head><body>'+item.html+'</body></html>';container.append(iframe);return}
const mainTitle=el('h3','대표이미지','image-section-title');mainTitle.append(el('small',item.main_images.length+'장'));container.append(mainTitle);if(!S.job.selected.includes('main_image'))container.append(el('div','대표이미지 출력 미선택','disabled-field'));else if(item.main_images.length){item.main_images.forEach((url,i)=>{const wrap=el('div',undefined,'main-image-wrap'),img=el('img'),tag=el('span','대표이미지','image-tag'),load=el('span','로딩 중','image-loading main-image-size');img.alt='대표이미지 '+(i+1);img.referrerPolicy='no-referrer';img.onload=()=>{load.textContent='✓ '+img.naturalWidth+' × '+img.naturalHeight};img.onerror=()=>{tag.textContent='대표이미지 · 로딩 실패';load.textContent='로딩 실패';load.classList.add('failed')};img.onclick=()=>zoom(url,'대표이미지',item.image_files?.main||'');img.src=url;wrap.append(tag,img,load);container.append(wrap)});const actions=el('div',undefined,'image-actions');actions.append(link(item.main_images[0],'원본 이미지 열기 ↗',''),button(item.image_mode==='local'?'파일명 복사':'URL 복사',()=>copyUrl(item.image_files?.main||item.main_images[0]),''));container.append(actions)}else container.append(el('div','대표이미지 없음','image-none'));
const heading=el('h3','추가이미지','image-section-title');heading.style.marginTop='24px';container.append(heading);if(!S.job.selected.includes('additional_images'))container.append(el('div','추가이미지 출력 미선택 또는 브랜드 미지원','disabled-field'));else{const grid=el('div',undefined,'additional-grid');for(let i=0;i<Math.max(5,item.additional_slots.length);i++){const slot=item.additional_slots[i];if(slot)grid.append(imageTile(slot,'추가이미지'));else{const blank=el('div',undefined,'empty-slot');blank.append(el('strong',String(i+1)),el('span','미수집'));grid.append(blank)}}container.append(grid,el('div','추가이미지 '+item.additional_images.length+'장 · 고유 이미지 '+item.unique_additional+'장 · 중복 '+item.duplicate_count+'장','image-summary'))}if(Object.hasOwn(item.fields,'GTIN')){const table=el('table'),body=el('tbody');for(const key of ['사이즈','SKU','GTIN']){if(!Object.hasOwn(item.fields,key))continue;let tr=el('tr');tr.append(el('th',key),el('td',item.fields[key]||'미수집'));body.append(tr)}table.append(body);container.append(table)}}

async function poll(){if(S.page==='new'&&S.wizardBusy||S.busy)return;S.busy=true;try{if(['new','monitor','history'].includes(S.page)&&Date.now()-(S.concurrencyAt||0)>=3000){S.concurrencyAt=Date.now();await refreshConcurrency()}if(S.page==='monitor'&&!S.monitorManual)await refreshCurrentMonitor();if(!S.jobId)return;const id=S.jobId,job=await api('/api/jobs/'+id);if(id!==S.jobId)return;S.job=job;S.pollError=false;renderHeader();if(S.page==='monitor'){renderMonitor();await loadQueue();await loadLogs()}if(S.page==='review')await loadReview()}catch(e){if(!S.pollError)toast('로컬 서버 연결을 확인 중입니다. 연결되면 자동으로 갱신합니다.',true);S.pollError=true}finally{S.busy=false}}
function debounce(fn){let timer;return()=>{clearTimeout(timer);timer=setTimeout(run(fn),250)}}
function bind(){
$('reviewImagesZip').addEventListener('click',e=>{if(e.currentTarget.getAttribute('aria-disabled')==='true'){e.preventDefault();toast('이미지+엑셀 ZIP은 색상 매핑하기에서 매핑을 완료한 뒤 받을 수 있어요.')}});$('deduplicateCodes').onclick=run(deduplicateInput);$('deduplicateFile').onclick=run(deduplicateInput);$('brandSearch').oninput=renderBrands;$('codes').oninput=inputChanged;$('insertExample').onclick=() => brand()&&addExample(brand().guide.example);$('directTab').onclick=()=>{S.inputMode='direct';renderInputMode()};$('uploadTab').onclick=()=>{S.inputMode='excel';renderInputMode()};$('file').onchange=run(async()=>{const f=$('file').files[0];if(!f)return;if(f.size>10*1024*1024)throw Error('10MB 이하의 엑셀을 선택하세요.');S.file=await new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(r.result.split(',')[1]);r.onerror=reject;r.readAsDataURL(f)});$('fileName').textContent=f.name;S.validation=null;await validate()});$('validate').onclick=run(validate);$('prevStep').onclick=()=>{S.step=Math.max(1,S.step-1);renderWizard()};$('nextStep').onclick=run(nextStep);$('photoReviewToggle').onchange=run(async()=>{const t=$('photoReviewToggle');t.dataset.touched='1';renderSummary();S.settings=Object.assign(S.settings||{},await api('/api/settings',{selected:S.selected,photo_review:t.checked}))});$('resetSelection').onclick=()=>{S.selected=['main_image','additional_images','detail_page'];S.validation=null;renderFields();renderSummary();persistSelection()};$('pause').onclick=run(()=>jobAction(['paused','pausing'].includes(S.job.state)?'resume':'pause'));$('stop').onclick=run(()=>jobAction('stop'));$('save').onclick=run(()=>jobAction('save'));$('openFolder').onclick=run(()=>jobAction('open-folder'));$('queueSearch').oninput=debounce(()=>{S.queueOffset=0;return loadQueue(true)});$('queueFilter').onchange=run(()=>{S.queueOffset=0;return loadQueue(true)});$('reviewSearch').oninput=debounce(()=>{S.reviewOffset=0;S.reviewId=null;S.item=null;return loadReview(true)});$('reviewFilter').onchange=run(()=>{S.reviewOffset=0;S.reviewId=null;S.item=null;return loadReview(true)});$('historySearch').oninput=renderHistory;$('refreshHistory').onclick=run(loadHistory);$('logPanel').ontoggle=run(loadLogs);$('logSearch').oninput=debounce(()=>{S.logOffset=0;return loadLogs()});$('logFilter').onchange=run(()=>{S.logOffset=0;return loadLogs()});for(const [id,tab] of [['imagesTab','images'],['detailTab','detail'],['rawTab','raw']])$(id).onclick=run(()=>{S.reviewTab=tab;return renderResult()});async function move(delta){const idx=S.reviewRows.findIndex(x=>x.id===S.reviewId),next=S.reviewRows[idx+delta];if(next)await selectResult(next.id);else if(delta>0&&S.reviewOffset+S.reviewRows.length<S.reviewTotal){S.reviewOffset+=50;S.reviewId=null;S.item=null;await loadReview(true)}else if(delta<0&&S.reviewOffset>0){S.reviewOffset-=50;S.reviewId=null;S.item=null;await loadReview(true);const last=S.reviewRows.at(-1);if(last)await selectResult(last.id)}}$('previousProduct').onclick=run(()=>move(-1));$('nextProduct').onclick=run(()=>move(1));document.addEventListener('keydown',run(async e=>{if(S.page!=='review'||['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName)||$('lightbox').open)return;if(e.key==='ArrowLeft')await move(-1);if(e.key==='ArrowRight')await move(1)}));$('reviewMainImageFolder').onclick=run(()=>jobAction('open-main-images'));$('reviewAdditionalImageFolder').onclick=run(()=>jobAction('open-additional-images'));$('reviewDetailImageFolder').onclick=run(()=>jobAction('open-detail-images'));$('reviewExport').onclick=()=>{if(S.jobId){const a=link('/api/jobs/'+S.jobId+'/export','');document.body.append(a);a.click();a.remove()}};$('closeLightbox').onclick=()=>$('lightbox').close();$('lightbox').addEventListener('click',closeLightboxOnBackdrop);bindV03();bindMapping();
}
function showPhoneAccess(s){if(!s.phone_urls)return;const box=document.querySelector('.local-indicator');if(!box)return;const urls=s.phone_urls.length?s.phone_urls.map(u=>u.replace('http://','')).join(' / '):'IP 확인 불가';box.textContent='📱 휴대폰: '+urls+' · PIN '+s.phone_pin;box.title='휴대폰 크롬 주소창에 http:// 주소를 입력하세요. 127.0.0.1은 휴대폰에서 열리지 않습니다.';box.style.cssText='background:#eef3ff;color:#2d62e6;padding:6px 10px;border-radius:7px;font-weight:700;font-size:12px;white-space:normal'}
(async()=>{navigation();bind();try{const [meta,settings]=await Promise.all([api('/api/brands'),api('/api/settings')]);S.brands=meta.brands;S.concurrency=meta.concurrency;S.fields=meta.fields;S.required=meta.required;S.optional=meta.optional;S.settings=settings;S.selected=[...(settings.selected||[])];showPhoneAccess(settings);S.brand=S.brands.find(b=>(settings.recent_brands||[]).includes(b.id))?.id||S.brands[0]?.id||'';$('sidebarVersion').textContent='v'+meta.version;$('headerVersion').textContent='v'+meta.version;renderWizard();if(S.jobId){try{S.job=await api('/api/jobs/'+S.jobId);renderHeader()}catch{S.jobId=null;localStorage.removeItem('crawlerJob')}}await navigate(location.hash.slice(1)||'new');setInterval(poll,1000)}catch(e){toast(e.message,true);empty($('brandCards'),'연결할 수 없습니다','Crawler Hub가 실행 중인지 확인하세요.')}})();

function persistSelection(){run(async()=>{await api('/api/settings',{selected:S.selected});S.settings.selected=[...S.selected]})()}
window.addEventListener('hashchange',run(()=>{const page=location.hash.slice(1);if(page!==S.page)return navigate(page)}));

function resetNewForm(){delete $('photoReviewToggle').dataset.touched;S.step=1;S.file=null;S.validation=null;S.inputMode='excel';$('codes').value='';$('file').value='';$('fileName').textContent='';$('jobName').value='';$('validationResult').replaceChildren();inputChanged();renderWizard()}
async function loadJobChoices(kind){
 const jobs=await api('/api/history');S.history=jobs;
 const query=$(kind+'JobSearch').value.trim().toLowerCase(),select=$(kind+'JobSelect'),chosen=S.jobId;
 select.replaceChildren(new Option('작업을 검색해서 선택하세요',''));
 jobs.filter(j=>(j.name+' '+j.brand+' '+date(j.created_at)).toLowerCase().includes(query)).forEach(j=>select.add(new Option((j.name?j.name+' · '+j.brand:j.brand)+' · '+date(j.created_at)+' · '+(stateNames[j.state]||j.state),j.id)));
 if([...select.options].some(o=>o.value===chosen))select.value=chosen;
}
async function openMonitorPage(){
 const requested=S.monitorRequestedId;S.monitorRequestedId=null;
 if(requested){S.jobId=requested;S.job=await api('/api/jobs/'+requested);S.monitorManual=true;}
 else{S.monitorManual=false;await refreshCurrentMonitor();}
 await loadJobChoices('monitor');renderHeader();renderMonitor();await loadQueue(true);await loadLogs();
}
async function refreshCurrentMonitor(){
 try{if(!S.concurrency)await refreshConcurrency();const current=S.concurrency.active.find(j=>j.id===S.jobId)||S.concurrency.active[0];
  if(current?.id!==S.jobId){S.queueKey='';S.queueOffset=0;S.queueTask=null;S.logOffset=0;$('monitorContext').replaceChildren();S.jobId=current?.id||null;S.job=current?await api('/api/jobs/'+current.id):null;}
  if(current&&[...$('monitorJobSelect').options].some(o=>o.value===current.id))$('monitorJobSelect').value=current.id;
  renderHeader();renderMonitor();renderConcurrency();
 }catch(e){if(!S.pollError)toast('로컬 서버 연결을 확인 중입니다.',true);S.pollError=true;}
}
async function loadAdmin(){S.admin=await api('/api/admin');$('adminSource').replaceChildren(el('b','소스 폴더 · '+S.admin.source_root));$('adminSource').className=S.admin.writable?'info-box':'warning-box';$('adminSave').disabled=!S.admin.writable;renderAdminList()}
function renderAdminList(){const q=$('adminSearch').value.toLowerCase();$('adminBrands').replaceChildren();for(const b of S.admin.brands.filter(b=>brandLabel(b).toLowerCase().includes(q))){const btn=button('',async()=>{const d=await api('/api/admin/brands/'+b.id);fillAdmin(d.metadata,d.code,d.hash,d.registry_hash)},'admin-brand');if(b.fields?.barcode?.supported)btn.append(el('span','바코드 가능','barcode-supported-badge'));if(b.image_mode==='local')btn.append(el('span','이미지 저장','image-save-badge'));if(b.mapping_mode==='manual')btn.append(el('span','색상 매핑 필요','mapping-required-badge'));if(b.mapping_detail_mode==='manual_ordered')btn.append(el('span','상세페이지 매핑 필요','detail-mapping-required-badge'));btn.append(el('b',brandLabel(b)),el('small',(b.interface==='portal_v1'?'Level 1':'기존 샘플')+' · '+b.script));$('adminBrands').append(btn)}}
function fillAdmin(meta,code,hash='',registryHash=''){
 S.adminEditing=structuredClone(meta);S.adminHash=hash;S.adminRegistryHash=registryHash;
 $('adminId').value=meta.id;$('adminId').disabled=!!hash;$('adminName').value=meta.name;$('adminCategory').value=meta.category;$('adminCrawlSource').value=meta.crawl_source||'';$('adminCode').value=code;$('adminNotes').value=meta.notes||'';$('adminNotesSave').disabled=!hash||!S.admin?.writable;
 $('adminMetadata').value=JSON.stringify({script:meta.script,execution_level:meta.execution_level,output_headers:meta.output_headers,extensions:meta.extensions||[],mapping_mode:meta.mapping_mode||'automatic',image_mode:meta.image_mode||'url',additional_image_count:meta.additional_image_count||9,capabilities:meta.capabilities||{},official_color_codes:meta.official_color_codes||false,image_color_mapping:meta.image_color_mapping||"unverified",guide:meta.guide},null,2);
 $('adminStatus').textContent=hash?'소스 폴더에서 불러왔습니다.':'새 브랜드 · 실제 사이트 수집 코드를 구현한 뒤 저장하세요.';
}
function adminData(){if(!S.adminEditing)throw Error('브랜드를 선택하거나 새 브랜드를 만드세요.');const metadata={...JSON.parse($('adminMetadata').value),id:$('adminId').value.trim(),name:$('adminName').value.trim(),category:$('adminCategory').value.trim(),crawl_source:$('adminCrawlSource').value.trim(),notes:$('adminNotes').value};metadata.script=S.adminHash?S.adminEditing.script:metadata.id+'.py';return {metadata,code:$('adminCode').value,expected_hash:S.adminHash,registry_hash:S.adminRegistryHash}}
function bindV03(){
 $('continueJob').onclick=run(()=>jobAction('continue'));$('retryFailed').onclick=run(()=>jobAction('retry-failed'));
 $('reviewJobSearch').oninput=debounce(()=>loadJobChoices('review'));$('reviewJobOpen').onclick=run(async()=>{const id=$('reviewJobSelect').value;if(!id)throw Error('검수할 작업을 선택해주세요.');await openJob(id,'review')});
 $('monitorJobSearch').oninput=debounce(()=>loadJobChoices('monitor'));
 $('monitorJobOpen').onclick=run(async()=>{const id=$('monitorJobSelect').value;if(!id)throw Error('확인할 작업을 선택해주세요.');await openJob(id,'monitor')});
 $('monitorCurrent').onclick=run(()=>{S.monitorRequestedId=null;return openMonitorPage()});
 $('adminSearch').oninput=()=>{if(S.admin)renderAdminList()};
 $('adminNew').onclick=run(async()=>{await loadAdmin();fillAdmin(S.admin.metadata_template,S.admin.template,'',S.admin.registry_hash||'')});
 $('adminTemplate').onclick=()=>{if(!S.admin)return;if(!S.adminEditing)fillAdmin(S.admin.metadata_template,S.admin.template);else{$('adminCode').value=S.admin.template;const d=JSON.parse($('adminMetadata').value);d.execution_level=1;$('adminMetadata').value=JSON.stringify(d,null,2)}};
 $('adminValidate').onclick=run(async()=>{await api('/api/admin/validate',adminData());$('adminStatus').textContent='문법·인터페이스 검사 통과 · 실사이트 수집 검증은 별도입니다.';toast('문법·인터페이스 검사 통과')});
 $('adminNotesSave').onclick=run(async()=>{if(!S.adminHash)throw Error('브랜드를 먼저 소스 폴더에 저장하세요.');const d=await api('/api/admin/notes',{id:S.adminEditing.id,notes:$('adminNotes').value,registry_hash:S.adminRegistryHash});S.adminRegistryHash=d.registry_hash;S.adminEditing.notes=d.notes;$('adminStatus').textContent='메모 저장 완료 · GitHub에 변경 내용을 올려 공유하세요.';toast('브랜드 JSON에 메모를 저장했습니다.');});
 $('adminSave').onclick=run(async()=>{const result=await api('/api/admin/save',adminData());S.adminHash=result.hash;toast('브랜드 JSON과 Python을 저장했습니다.');await loadAdmin();await refreshBrands();const d=await api('/api/admin/brands/'+$('adminId').value);fillAdmin(d.metadata,d.code,d.hash,d.registry_hash);$('adminStatus').textContent='소스 저장 완료 · 새 작업에 적용됩니다. 다른 PC에 전달하려면 GitHub에 변경 내용을 올리세요.'});
}


S.mappingEdits={};S.mappingPending={};S.mapping=null;S.mappingDrafts={};S.mappingDirty=new Set();S.mappingActive={};S.mappingFocused=null;S.mappingDrag=null;S.mappingSuppressClick=false;S.mappingBusy=false;S.mappingAddOpen={};S.mappingPhotoOpen={};
const mappingKey=(gid,cid)=>gid+':'+cid;
function mappingRequiredOptions(group){return [...(group.detail?[group.detail]:[]),...group.colors]}
function mappingConfirmed(group,cid){return group.detail?.id===cid?group.detail.confirmed:(group.confirmed||[]).includes(cid)}
function mappingDraft(group,cid){const key=mappingKey(group.id,cid);if(S.mappingDrafts[key])return S.mappingDrafts[key];if(group.detail?.id===cid)return S.mappingDrafts[key]=new Set(group.detail.selected);const chosen=group.images.filter(i=>(i.assigned_colors||[i.assigned_to]).includes(cid)).map(i=>i.id);/* 저장된 클릭 순서(1번=대표) 먼저, 순서 정보가 없던 선택은 갤러리 순서 */return S.mappingDrafts[key]=new Set([...(group.orders?.[cid]||[]).filter(id=>chosen.includes(id)),...chosen])}
function mappingDisplayColors(group){return [...(group.detail?[group.detail]:[]),...(group.am_mode?[...group.colors,...(group.original_colors||[]).filter(c=>!group.colors.some(v=>v.id===c.id))]:group.colors)]}
function mappingOwners(group,iid){const detail=!!group.detail&&group.detail.id===S.mappingActive?.[group.id];return mappingDisplayColors(group).filter(c=>(c.id===group.detail?.id)===detail&&mappingDraft(group,c.id).has(iid))}
function mappingPhotoBadge(group,cid,iid,selected){if(group.detail?.id===cid)return selected?String([...mappingDraft(group,cid)].indexOf(iid)+1):'상세 미선택';const owners=mappingOwners(group,iid);return (selected?'✓ ':'')+(owners.length?owners.map(c=>c.label).join(' · '):'미선택 · 완료 시 제외')}
function mappingOwner(group,iid){return mappingOwners(group,iid)[0]?.id||null}
function toggleMappingPhoto(group,cid,iid){const draft=mappingDraft(group,cid);if(draft.has(iid))draft.delete(iid);else draft.add(iid);S.mappingDirty.add(mappingKey(group.id,cid))}
function selectRemainingMappingPhotos(group,cid){const draft=mappingDraft(group,cid);for(const image of group.images){const owners=mappingOwners(group,image.id);if(!owners.length||owners.some(c=>c.id===cid))draft.add(image.id)}S.mappingDirty.add(mappingKey(group.id,cid))}
function hasPhotos(job){return !!job?.selected?.some(k=>['main_image','additional_images','detail_page'].includes(k))}
function canMap(job){return hasPhotos(job)&&(job.color_mapping_required??(job.mapping_mode==='manual'&&!job.photo_exclusion))}
async function openPhotoTool(id,page){
 const job=await api('/api/jobs/'+id);
 if(!hasPhotos(job))throw Error('사진이나 상세페이지를 수집한 작업에서 사용할 수 있습니다.');
 if(['running','pausing','paused','stopping','saving'].includes(job.state))throw Error('수집을 마친 뒤 사용하세요.');
 S.jobId=id;S.job=job;localStorage.setItem('crawlerJob',id);renderHeader();
 await navigate(page==='mapping'&&!canMap(job)?'photos':page);
}
async function openMapping(id=S.jobId){await openPhotoTool(id,'mapping')}
async function openPhotos(id=S.jobId){const job=await api('/api/jobs/'+id);if(job.photo_review===false){if(!confirm('이 작업은 사진 제외하기를 끄고 크롤링했습니다.\n지금 켤까요? 사진 미리보기를 불러오느라 시간이 걸릴 수 있어요.\n(색상 매핑을 시작하기 전까지만 켤 수 있습니다)'))return;await api('/api/jobs/'+id+'/photo-review-mode',{enabled:true});toast('사진 제외하기를 켰습니다.')}await openPhotoTool(id,'photos')}
async function loadMapping(){if(!S.jobId)throw Error('먼저 매핑할 작업을 선택하세요.');S.mapping=await api('/api/jobs/'+S.jobId+'/mapping');S.mappingDrafts={};S.mappingDirty=new Set();S.mappingActive={};S.mappingFocused=null;S.mappingDrag=null;S.mappingSuppressClick=false;S.mappingAddOpen={};S.mappingPhotoOpen={};document.querySelector('#page-mapping h1').textContent=S.mapping.groups.some(g=>g.detail)?'상세페이지 · 색상 매핑하기':'색상 매핑하기';$('mappingName').textContent=(S.job?.name||'')+' · '+(S.job?.brand||'');$('mappingFilter').value='all';if(typeof resetAmMappingForJob==='function')resetAmMappingForJob(true);restoreMappingPending();renderMapping()}
function mappingGroup(gid){return S.mapping.groups.find(g=>g.id===gid)}
function mappingManualOptionForm(group){
 const form=el('form',undefined,'mapping-option-form mapping-manual-form'),intro=el('div',undefined,'mapping-manual-intro');intro.append(el('strong','수기 옵션 추가'),el('span','색상명 또는 색상코드를 직접 입력하세요.'));form.append(intro);
 const name=el('input'),code=el('input');name.placeholder='예: 화이트';name.setAttribute('aria-label','추가할 색상명');code.placeholder='예: WH';code.setAttribute('aria-label','추가할 색상코드');name.maxLength=code.maxLength=80;
 for(const [title,input] of [['색상명',name],['색상코드 · 선택',code]]){const label=el('label',undefined,'mapping-manual-field');label.append(el('span',title),input);form.append(label);}
 const actions=el('div',undefined,'mapping-manual-actions'),cancel=button('취소',()=>{S.mappingAddOpen[group.id]=false;refreshMappingProduct(group.id)}),submit=el('button','옵션 추가','primary');cancel.type='button';submit.type='submit';submit.disabled=S.mappingBusy;actions.append(cancel,submit);form.append(actions);
 form.onsubmit=run(async e=>{e.preventDefault();const color_name=name.value.trim(),color_code=code.value.trim();if(!color_name&&!color_code)throw Error('색상명 또는 색상코드를 입력하세요.');await changeMappingOptions(group.id,'add',{color_name,color_code})});return form;
}
function mappingPhotoForm(group){
 const local=S.mapping?.image_mode==='local',form=el('form',undefined,'mapping-option-form mapping-manual-form mapping-photo-form'),intro=el('div',undefined,'mapping-manual-intro');
 intro.append(el('strong','사진 추가'),el('span',local?'이미지 URL(한 줄에 하나) 또는 이미지 파일을 넣으면 이 품번 사진 목록 끝에 추가됩니다.':'이미지 URL(한 줄에 하나)을 넣으면 이 품번 사진 목록 끝에 추가됩니다. 이 브랜드는 결과에 이미지 URL이 들어가서 파일은 추가할 수 없습니다.'));form.append(intro);
 const urls=el('textarea');urls.rows=2;urls.placeholder='https://…/image.jpg';urls.setAttribute('aria-label','추가할 이미지 URL');const urlField=el('label',undefined,'mapping-manual-field');urlField.append(el('span','이미지 URL'),urls);form.append(urlField);
 const files=el('input');files.type='file';files.accept='image/*';files.multiple=true;files.disabled=!local;files.setAttribute('aria-label','추가할 이미지 파일');const fileField=el('label',undefined,'mapping-manual-field');fileField.append(el('span',local?'이미지 파일 · 여러 장 가능':'이미지 파일 · 이미지 저장 브랜드만'),files);form.append(fileField);
 const actions=el('div',undefined,'mapping-manual-actions'),cancel=button('취소',()=>{S.mappingPhotoOpen[group.id]=false;refreshMappingProduct(group.id)}),submit=el('button','사진 추가','primary');cancel.type='button';submit.type='submit';submit.disabled=S.mappingBusy;actions.append(cancel,submit);form.append(actions);
 form.onsubmit=run(async e=>{e.preventDefault();const list=urls.value.split(/\s+/).map(v=>v.trim()).filter(Boolean),picked=[...(files.files||[])];if(!list.length&&!picked.length)throw Error('이미지 URL 또는 파일을 넣어주세요.');await addMappingPhotos(group.id,list,picked)});return form;
}
function readImageFile(file){return new Promise((resolve,reject)=>{if(file.size>20*1024*1024){reject(Error(file.name+': 20MB 이하 이미지만 추가할 수 있습니다.'));return}const reader=new FileReader();reader.onload=()=>resolve({name:file.name,data:String(reader.result).split(',').pop()});reader.onerror=()=>reject(Error(file.name+': 파일을 읽지 못했습니다.'));reader.readAsDataURL(file)})}
// Photo uploads change the gallery on the server, not the pending palettes.
function acceptMappingGallery(view,gid,removed){
 if(!S.mappingDirty||!mappingHasChanges()){S.mapping=view;return;}
 const group=mappingGroup(gid),fresh=view.groups.find(g=>g.id===gid);
 if(!fresh)throw Error('변경한 품번을 찾을 수 없습니다.');
 const current=new Map(group.images.map(i=>[i.id,i]));
 group.images=fresh.images.map(i=>current.get(i.id)||i);
 S.mapping.revision=view.revision;
 S.mapping.fingerprint=view.fingerprint;
 if(removed){
  for(const color of mappingRequiredOptions(group)){
   const key=mappingKey(gid,color.id),entry=S.mappingPending[key];
   if(entry){
    entry.image_ids=entry.image_ids.filter(id=>id!==removed);
    if(!entry.image_ids.length)delete S.mappingPending[key];
   }
   if(group.detail?.id===color.id){
    group.detail.selected=group.detail.selected.filter(id=>id!==removed);
    if(!group.detail.selected.length)group.detail.confirmed=false;
   }else if(!group.images.some(i=>i.assigned_colors?.includes(color.id))){
    group.confirmed=group.confirmed.filter(cid=>cid!==color.id);
   }
  }
  for(const prior of group.hidden_options||[])prior.image_ids=prior.image_ids.filter(id=>id!==removed);
 }
 updateMappingTotals();
 persistMappingPending();
}
async function addMappingPhotos(gid,urls,files){if(S.mappingBusy)throw Error('저장 중입니다. 잠시 기다려주세요.');S.mappingBusy=true;renderMappingProgress();const failed=[];let added=0;
 try{for(const source of [...urls.map(url=>({url})),...files.map(file=>({file}))]){try{const body=source.file?{file:await readImageFile(source.file)}:{url:source.url};acceptMappingGallery(await api('/api/jobs/'+S.jobId+'/mapping/images',{group_id:gid,action:'add',...body,expected_revision:S.mapping.revision}),gid);added++}catch(e){failed.push((source.url||source.file.name)+' · '+e.message)}}
  if(added)S.mappingPhotoOpen[gid]=false;S.job=await api('/api/jobs/'+S.jobId);renderHeader();renderMapping();
  if(failed.length)toast('추가 실패 '+failed.length+'건: '+failed.join(' / '),true);else toast('사진 '+added+'장을 추가했습니다. 색상을 고르고 사진을 선택해 저장하세요.');
 }finally{S.mappingBusy=false;renderMappingProgress()}}
async function deleteMappingPhoto(gid,iid){if(S.mappingBusy)throw Error('저장 중입니다. 잠시 기다려주세요.');S.mappingBusy=true;renderMappingProgress();try{acceptMappingGallery(await api('/api/jobs/'+S.jobId+'/mapping/images',{group_id:gid,action:'delete',image_id:iid,expected_revision:S.mapping.revision}),gid,iid);for(const key of Object.keys(S.mappingDrafts))if(key.startsWith(gid+':'))S.mappingDrafts[key].delete(iid);S.job=await api('/api/jobs/'+S.jobId);renderHeader();renderMapping();toast('직접 추가한 사진을 삭제했습니다.')}finally{S.mappingBusy=false;renderMappingProgress()}}
function mappingProduct(group){
 const box=el('section',undefined,'mapping-product panel');box.id='mapping-product-'+group.id;box.dataset.mappingGroup=group.id;
 let cid=S.mappingActive[group.id]||mappingRequiredOptions(group).find(c=>!mappingConfirmed(group,c.id))?.id||mappingRequiredOptions(group)[0]?.id;S.mappingActive[group.id]=cid;
 const chosen=mappingDisplayColors(group).find(c=>c.id===cid),draft=chosen?mappingDraft(group,cid):new Set();
 const head=el('div',undefined,'mapping-product-head'),title=el('div',undefined,'mapping-product-title');title.append(el('span',group.code,'eyebrow'),el('h2',group.name),el('p',group.images.length+'장 · '+(group.confirmed.length+(group.detail?.confirmed?1:0))+'/'+(group.colors.length+(group.detail?1:0))+(group.detail?'개 항목 반영':'개 색상 반영'),'description'));if(group.ai_note)title.append(el('p','🤖 '+group.ai_note,'ai-note'+(group.ai_auto?' is-auto':'')));head.append(title);if(S.mapping.image_mode==='local')head.append(el('p','이미지 저장 · 대표: 품번_색상코드.jpg / 추가: _02부터. 색상코드가 없으면 색상명을 사용합니다. 사전 매핑된 사진은 저장된 선택으로 표시되며 직접 수정할 수 있습니다.','description'));
 const colors=el('div',undefined,'mapping-colors');
 if(group.detail){const detail=group.detail,pill=button('▤ 상세페이지 · '+mappingDraft(group,detail.id).size+'장'+(detail.confirmed&&!S.mappingDirty.has(mappingKey(group.id,detail.id))?' · 반영됨':''),()=>{S.mappingActive[group.id]=detail.id;refreshMappingProduct(group.id)},'mapping-detail-option'+(cid===detail.id?' selected':''));pill.setAttribute('aria-pressed',String(cid===detail.id));pill.title='선택한 순서대로 공통 상세페이지 구성 · 삭제 불가';colors.append(pill)}
 const optionPill=(color,reference=false)=>{const key=mappingKey(group.id,color.id),enabled=group.colors.some(c=>c.id===color.id),saved=group.confirmed.includes(color.id)&&!S.mappingDirty.has(key),inactive=reference&&!group.confirmed.includes(color.id),b=button(color.label+' · '+mappingDraft(group,color.id).size+'장',()=>{S.mappingActive[group.id]=color.id;refreshMappingProduct(group.id)},'mapping-color '+(inactive?'is-reference':saved?'is-saved':group.confirmed.includes(color.id)?'is-modified':'is-unsaved')+(color.id===cid?' selected':''));b.setAttribute('aria-pressed',String(color.id===cid));if(inactive)b.title='사진을 선택하고 저장하면 활성화됩니다.';const pill=el('div',undefined,'mapping-option');pill.append(b);if(enabled&&(!reference||!(group.am_options||[]).some(c=>c.id===color.id))){const remove=button('×',()=>changeMappingOptions(group.id,'delete',{color_id:color.id}),'mapping-option-remove');remove.setAttribute('aria-label',color.label+' 삭제');pill.append(remove);}return pill;};
 if(group.am_mode){
  const crawl=el('div',undefined,'mapping-option-row mapping-crawl-row');crawl.append(el('span','크롤링 옵션','mapping-option-row-label'));for(const color of group.original_colors)crawl.append(optionPill(color,true));colors.append(crawl);
  const amColors=group.colors.filter(c=>(group.am_options||[]).some(v=>v.id===c.id)),manualColors=group.colors.filter(c=>!(group.am_options||[]).some(v=>v.id===c.id)&&!group.original_colors.some(v=>v.id===c.id));
  const am=el('div',undefined,'mapping-option-row mapping-am-row');am.append(el('span','AM 옵션','mapping-option-row-label'));for(const color of amColors)am.append(optionPill(color));if(!amColors.length)am.append(el('span','남은 요청 옵션 없음','description'));colors.append(am);
  if(manualColors.length){const manual=el('div',undefined,'mapping-option-row mapping-manual-row');manual.append(el('span','수기 옵션','mapping-option-row-label'));for(const color of manualColors)manual.append(optionPill(color));colors.append(manual);}
 }else for(const color of group.colors)colors.append(optionPill(color));
 const optionTools=el('div',undefined,'inline mapping-option-tools'),unsaved=group.colors.filter(c=>!group.confirmed.includes(c.id)),bulkDelete=button('미저장 옵션 삭제 ('+unsaved.length+'개)',()=>changeMappingOptions(group.id,'delete-unsaved'),'danger');bulkDelete.dataset.noUnsavedOptions=String(!unsaved.length);bulkDelete.disabled=S.mappingBusy||!unsaved.length;bulkDelete.title='이 품번에서 한 번도 저장하지 않은 옵션만 삭제합니다. 저장했던 옵션과 사진은 보존됩니다.';const add=button('＋ 수기 옵션 추가',()=>{S.mappingAddOpen[group.id]=!S.mappingAddOpen[group.id];refreshMappingProduct(group.id)},'mapping-add-toggle');add.setAttribute('aria-expanded',String(!!S.mappingAddOpen[group.id]));const addPhoto=button('＋ 사진 추가',()=>{S.mappingPhotoOpen[group.id]=!S.mappingPhotoOpen[group.id];refreshMappingProduct(group.id)},'mapping-add-toggle');addPhoto.setAttribute('aria-expanded',String(!!S.mappingPhotoOpen[group.id]));addPhoto.title='이 품번에 이미지 URL'+(S.mapping?.image_mode==='local'?'·파일':'')+'로 사진 추가';optionTools.append(add,addPhoto,bulkDelete);if(group.am_mode)optionTools.append(button('크롤링 옵션 추가',()=>{const reference=group.original_colors.find(c=>!group.confirmed.includes(c.id));if(reference)S.mappingActive[group.id]=reference.id;refreshMappingProduct(group.id)}));optionTools.append(button('옵션 초기화',()=>changeMappingOptions(group.id,'reset')),button('상세페이지 보기',()=>showMappingDetail(group.id)),button('품번 삭제',()=>deleteMappingProduct(group.id),'danger'));head.append(optionTools);
 if(S.mappingAddOpen[group.id])head.append(mappingManualOptionForm(group));if(S.mappingPhotoOpen[group.id])head.append(mappingPhotoForm(group));head.append(colors);box.append(head);
 if(!chosen){box.append(el('p','모든 옵션을 삭제해 이 품번의 선택이 완료되었습니다. 사진은 보존되며 필요하면 옵션을 다시 추가할 수 있습니다.','description'));}
 if(chosen){const tools=el('div',undefined,'mapping-product-tools');
 const actions=el('div',undefined,'inline');
 const remaining=mappingRequiredOptions(group).filter(c=>!mappingConfirmed(group,c.id)||S.mappingDirty.has(mappingKey(group.id,c.id)));
 if(group.detail?.id===cid||group.colors.length===1||(remaining.length===1&&remaining[0].id===cid))actions.append(button('남은 사진 모두 선택',()=>{selectRemainingMappingPhotos(mappingGroup(group.id),cid);refreshMappingProduct(group.id)},'secondary'));
 const save=button('선택 저장 ('+draft.size+'장)',()=>saveMappingOption(group.id,cid),'primary');save.classList.add('mapping-save');save.dataset.emptySelection=String(!draft.size);save.disabled=S.mappingBusy||!draft.size;actions.append(save);if(group.detail?.id!==cid)actions.append(el('small',(S.mapping?.image_order==='source'?'이 브랜드는 공식 사진 순서대로(앞쪽 사진이 1번) · ':'클릭한 순서대로 · ')+((S.job?.selected||[]).includes('main_image')?'1번 = 대표이미지, 2번부터 = 추가이미지':'추가이미지 1번부터'),'mapping-order-hint'));tools.append(actions);head.append(tools);
 }
 if(chosen&&!draft.size)box.append(el('p','사진을 최소 1장 선택해야 저장할 수 있습니다. 사용하지 않는 색상은 옵션을 삭제하세요.','description'));
 const grid=el('div',undefined,'mapping-photo-grid'+(group.detail?.id===cid?' mapping-detail-grid':''));
 const order=S.mapping?.image_order==='source'?group.images.map(i=>i.id).filter(id=>draft.has(id)):[...draft],mainPicked=(S.job?.selected||[]).includes('main_image'),colorPick=group.detail?.id!==cid;
 for(const [index,image] of group.images.entries()){
  const owner=mappingOwner(group,image.id),color=mappingDisplayColors(group).find(c=>c.id===owner),selected=draft.has(image.id),tile=button('',()=>{if(!chosen){toast('색상 옵션을 먼저 추가해주세요.',true);return;}
   toggleMappingPhoto(group,cid,image.id);
   refreshMappingProduct(group.id);
  },'mapping-photo'+(selected?' selected':'')+(owner&&owner!==cid&&!selected?' assigned-other':''));
  tile.dataset.mappingImage=image.id;if(group.detail?.id===cid)tile.dataset.selectionOrder=selected?String([...draft].indexOf(image.id)+1):'';tile.oncontextmenu=e=>{e.preventDefault();S.mappingFocused=group.id;zoom(image.url,group.code+' 사진 '+(index+1),image.asset_path?.split('/').at(-1)||'')};tile.setAttribute('aria-pressed',String(selected));tile.setAttribute('aria-label',group.code+' 사진 '+(index+1)+' 선택');
  if(image.mapping_evidence){tile.title='사전 매핑 근거: '+image.mapping_evidence;}const img=el('img');img.draggable=false;img.alt=group.code+' 사진 '+(index+1);img.loading='lazy';img.referrerPolicy='no-referrer';const size=el('small','로딩 중','mapping-photo-size');img.onload=()=>size.textContent=img.naturalWidth+' × '+img.naturalHeight;img.onerror=()=>size.textContent='이미지 로딩 실패';if(safeUrl(image.url))img.src=image.url;
  if(selected&&colorPick){const n=order.indexOf(image.id)+1,badge=el('span',n+(mainPicked?(n===1?' 대표':' 추가'):' 추가'),'mapping-order'+(mainPicked&&n===1?' main':''));badge.setAttribute('aria-label',n+'번째 선택 '+(mainPicked&&n===1?'대표이미지':'추가이미지'));tile.append(badge)}
  if(image.added){const tag=el('span','직접 추가','mapping-photo-added'),remove=el('span','×','mapping-photo-remove');remove.setAttribute('role','button');remove.title='직접 추가한 사진 삭제';remove.setAttribute('aria-label','직접 추가한 사진 삭제');remove.onclick=e=>{e.stopPropagation();e.preventDefault();run(()=>deleteMappingPhoto(group.id,image.id))()};tile.append(tag,remove)}tile.append(img,el('span',mappingPhotoBadge(group,cid,image.id,selected),'mapping-photo-badge'),size);grid.append(tile);
 }
 box.append(grid);return box;
}
function refreshMappingProduct(gid){if(!S.mapping.groups.length){renderMapping();return;}S.mappingStatuses?.delete(mappingGroup(gid));const visible=mappingFilterView(),current=$('mapping-product-'+gid);if(current){if(visible.some(g=>g.id===gid))current.replaceWith(mappingProduct(mappingGroup(gid)));else current.remove()}if(!visible.length)empty($('mappingProducts'),'조건에 맞는 품번이 없습니다','상단 필터를 전체로 바꾸면 모든 품번을 볼 수 있습니다.');renderMappingProgress()}
function renderMappingProgress(){
 const view=S.mapping;if(!view)return;
 if(typeof renderAmSummary==='function')renderAmSummary();
 if(S.mappingButtonsBusy!==S.mappingBusy){
  document.querySelectorAll('#mappingProducts button').forEach(b=>b.disabled=S.mappingBusy||b.dataset.emptySelection==='true'||b.dataset.noUnsavedOptions==='true');
  S.mappingButtonsBusy=S.mappingBusy;
 }
 const toolbar=$('mappingProgress').closest('.mapping-toolbar');
 if(toolbar)document.documentElement.style.setProperty('--mapping-sticky-top',(64+toolbar.offsetHeight+10)+'px');
 $('mappingProgress').textContent=view.groups.length+'개 품번 · '+view.saved_colors+'/'+view.total_colors+(view.groups.some(g=>g.detail)?'개 항목 반영':'개 색상 반영')+(view.excluded_tasks?.length?' · 실패·미완료 '+view.excluded_tasks.length+'건 제외':'')+(view.deleted_groups?.length?' · 품번 삭제 '+view.deleted_groups.length+'건':'');
 $('mappingSaveState').textContent=mappingHasChanges()?
  (S.mappingStorageError?'브라우저 임시 보관 실패 · 창을 닫기 전에 중간 저장하세요.':'선택과 옵션 변경은 모두 저장 · 중간 저장 · 결과 재구성 시 한 번에 저장됩니다.'):
  view.finalized&&view.groups.some(g=>g.folder_import)?'결과를 다시 저장하면 대표·추가 사진은 색상별로 유지하고, 상세이미지는 품번별로 통일합니다.':
  view.finalized?'색상별 최종 결과가 생성되었습니다. 다시 편집할 수 있습니다.':'사진 선택 후 Enter로 반영 · 선택이 없으면 Enter로 남은 사진 모두 선택 · 드래그로 여러 장 선택 · 우클릭으로 확대';
 $('mappingFinish').textContent=view.finalized?'매핑 완료 · 결과 다시 저장':'매핑 완료 · 결과 재구성';
 $('mappingFinish').disabled=S.mappingBusy||(!view.groups.length&&!view.deleted_groups?.length);
 $('mappingExit').disabled=S.mappingBusy;
 const changed=mappingChangedProducts();
 $('mappingSaveAll').textContent='선택한 품번 모두 저장'+(changed?' ('+changed+'개)':'');
 $('mappingSaveAll').disabled=S.mappingBusy||!changed;
 $('mappingFilter').disabled=S.mappingBusy;
 if(S.mappingFinishing)displayMappingFinish(S.mappingFinishing);
}
function mappingFilterView(){const filter=$('mappingFilter').value,groups=S.mapping.groups;
 const states=S.mappingStatuses??=new WeakMap();
 for(const g of groups)if(!states.has(g))states.set(g,MappingFilters.status(g,S.mappingDrafts,S.mappingDirty));
 const labels={all:'전체',incomplete:'매핑 미완료',unselected:'미선택 사진 존재',complete:'완료'};
 for(const option of $('mappingFilter').options)option.textContent=labels[option.value]+' ('+groups.filter(g=>MappingFilters.matches(states.get(g),option.value)).length+')';
 const visible=groups.filter(g=>MappingFilters.matches(states.get(g),filter));
 $('mappingFilterCount').textContent=visible.length+' / '+groups.length+'개 품번';return visible}
function renderMapping(){S.mappingStatuses=new WeakMap();const y=window.scrollY,groups=S.mapping.groups,visible=mappingFilterView();$('mappingProducts').replaceChildren(...visible.map(mappingProduct));
 if(!groups.length)empty($('mappingProducts'),S.mapping.deleted_groups?.length?'모든 품번을 삭제했습니다':'매핑할 수집 성공 품번이 없습니다',S.mapping.deleted_groups?.length?'매핑 완료를 누르면 삭제한 품번을 제외한 결과를 저장합니다.':'실패·미완료 품번은 제외됩니다. 필요한 품번을 재실행한 후 다시 열어주세요.');
 else if(!visible.length)empty($('mappingProducts'),'조건에 맞는 품번이 없습니다','상단 필터를 전체로 바꾸면 모든 품번을 볼 수 있습니다.');
 renderMappingProgress();window.scrollTo({top:y})}
const mappingPendingKey=()=> 'crawlerMappingPending:'+S.jobId;
function mappingHasChanges(){
 return S.mappingDirty.size||Object.keys(S.mappingPending).length||Object.keys(S.mappingEdits||{}).length;
}
function persistMappingPending(){
 try{
  const entries=Object.values(S.mappingPending),option_edits=Object.values(S.mappingEdits||{});
  if(entries.length||option_edits.length)localStorage.setItem(mappingPendingKey(),JSON.stringify({revision:S.mapping.revision,entries,option_edits}));
  else localStorage.removeItem(mappingPendingKey());
  S.mappingStorageError=false;
 }catch{
  if(!S.mappingStorageError)toast('브라우저 임시 보관에 실패했습니다. 창을 닫기 전에 중간 저장하세요.',true);
  S.mappingStorageError=true;
 }
}
function updateMappingTotals(){
 const view=S.mapping;
 view.finalized=false;
 view.saved_colors=view.groups.reduce((n,g)=>n+g.confirmed.length+(g.detail?.confirmed?1:0),0);
 view.total_colors=view.groups.reduce((n,g)=>n+g.colors.length+(g.detail?1:0),0);
}
function applyMappingSelection(entry){
 const group=mappingGroup(entry.group_id),cid=entry.color_id,ids=new Set(entry.image_ids);
 if(group.detail?.id===cid){
  group.detail.selected=[...ids];group.detail.confirmed=true;
 }else{
  if(!group.colors.some(c=>c.id===cid)){
   const reference=group.original_colors.find(c=>c.id===cid);
   if(reference)group.colors.push({...reference});
  }
  for(const image of group.images){
   image.assigned_colors=(image.assigned_colors||[]).filter(c=>c!==cid);
   if(ids.has(image.id))image.assigned_colors.push(cid);
   image.assigned_to=image.assigned_colors[0]||null;
  }
  group.orders=group.orders||{};group.orders[cid]=[...ids];
  if(!group.confirmed.includes(cid))group.confirmed.push(cid);
 }
 group.complete=mappingRequiredOptions(group).every(c=>mappingConfirmed(group,c.id));
}
function stageMappingSelection(entry){
 const key=mappingKey(entry.group_id,entry.color_id);
 S.mappingPending[key]=entry;
 S.mappingDirty.delete(key);
 applyMappingSelection(entry);
}
function restoreMappingPending(){
 S.mappingPending={};S.mappingEdits={};S.mappingStorageError=false;
 try{
  const raw=localStorage.getItem(mappingPendingKey());if(!raw)return;
  const saved=JSON.parse(raw);
  if(saved.revision!==S.mapping.revision){toast('이전 임시 선택과 서버 버전이 달라 자동 복원하지 않았습니다.',true);return;}
  for(const edit of saved.option_edits||[]){
   const group=mappingGroup(edit.group_id);
   if(group)applyMappingPalette(group,edit);
  }
  for(const entry of saved.entries){
   const g=mappingGroup(entry.group_id);
   if(!g||!mappingDisplayColors(g).some(c=>c.id===entry.color_id)||!entry.image_ids.length||entry.image_ids.some(id=>!g.images.some(i=>i.id===id)))continue;
   S.mappingDrafts[mappingKey(g.id,entry.color_id)]=new Set(entry.image_ids);
   stageMappingSelection(entry);
  }
  if(mappingHasChanges()){updateMappingTotals();toast('임시 보관한 옵션 변경과 사진 선택을 복원했습니다.');}
 }catch{toast('브라우저 임시 선택을 읽지 못했습니다.',true);}
}
async function saveMappingColor(gid,cid){
 if(S.mappingBusy)throw Error('저장 중입니다. 잠시 기다려주세요.');
 const group=mappingGroup(gid),ids=[...mappingDraft(group,cid)];
 if(!ids.length)throw Error('사진을 최소 1장 선택한 뒤 저장하세요.');
 stageMappingSelection({group_id:gid,color_id:cid,image_ids:ids});
 updateMappingTotals();
 persistMappingPending();
}
async function flushMappingSelections(){
 const entries=Object.values(S.mappingPending),option_edits=Object.values(S.mappingEdits||{});
 if(!entries.length&&!option_edits.length)return;
 if(S.mappingBusy)throw Error('저장 중입니다. 잠시 기다려주세요.');
 S.mappingBusy=true;
 renderMappingProgress();
 try{
  const result=await api('/api/jobs/'+S.jobId+'/mapping/colors',{entries,option_edits,expected_revision:S.mapping.revision});
  if(option_edits.length){
   // The server assigns permanent IDs to new options. Drop cached temporary IDs.
   S.mapping=result;
   for(const edit of option_edits)delete S.mappingActive[edit.group_id];
  }else{
   const changed=new Map(result.groups.map(g=>[g.id,g]));
   S.mapping.groups=S.mapping.groups.map(g=>changed.get(g.id)||g);
   for(const key of ['revision','saved_colors','total_colors','finalized','unassigned','fingerprint'])S.mapping[key]=result[key];
  }
  S.mappingPending={};S.mappingEdits={};
  for(const key of Object.keys(S.mappingDrafts))if(!S.mappingDirty.has(key))delete S.mappingDrafts[key];
  persistMappingPending();
 }finally{S.mappingBusy=false;renderMappingProgress();}
}
async function saveMappingOption(gid,cid){
 await saveMappingColor(gid,cid);
 const current=mappingGroup(gid),pending=g=>mappingRequiredOptions(g).find(c=>!mappingConfirmed(g,c.id)||S.mappingDirty.has(mappingKey(g.id,c.id)));
 const remaining=pending(current);
 S.mappingFocused=gid;S.mappingActive[gid]=remaining?.id||cid;
 refreshMappingProduct(gid);
 if(!remaining&&mappingRequiredOptions(current).length){
  const groups=S.mapping.groups,index=groups.findIndex(g=>g.id===gid),next=[...groups.slice(index+1),...groups.slice(0,index)].find(g=>pending(g));
  if(next){
   S.mappingFocused=next.id;S.mappingActive[next.id]=pending(next).id;
   if(!mappingFilterView().some(g=>g.id===next.id)){$('mappingFilter').value='incomplete';renderMapping();}else refreshMappingProduct(next.id);
   const target=$('mapping-product-'+next.id);if(target){target.tabIndex=-1;target.style.scrollMarginTop='var(--mapping-sticky-top, 150px)';target.focus({preventScroll:true});target.scrollIntoView({behavior:'smooth',block:'start'});}
  }
 }
}
// 화면을 나가지 않고 지금까지의 선택·옵션 변경을 한 번에 저장. 미리 선택된 사진은 결과 재구성 때 확인합니다.
function mappingChangedProducts(){return new Set([...[...S.mappingDirty].map(key=>key.split(':')[0]),...Object.values(S.mappingPending).map(e=>e.group_id),...Object.keys(S.mappingEdits)]).size}
async function saveAllMappingSelections(){
 if(S.mappingBusy)throw Error('저장 중입니다. 잠시 기다려주세요.');
 const empty=[];
 for(const key of [...S.mappingDirty]){
  const [gid,cid]=key.split(':'),group=mappingGroup(gid);if(!group)continue;
  const ids=[...mappingDraft(group,cid)];
  if(ids.length){stageMappingSelection({group_id:gid,color_id:cid,image_ids:ids});if(S.mappingActive[gid]===cid)delete S.mappingActive[gid];}
  else if(mappingRequiredOptions(group).some(c=>c.id===cid))empty.push(gid);
  else{S.mappingDirty.delete(key);delete S.mappingDrafts[key];}
 }
 if(!Object.keys(S.mappingPending).length&&!Object.keys(S.mappingEdits).length){toast(empty.length?'사진을 모두 뺀 옵션은 저장할 수 없습니다. 사진을 고르거나 옵션을 삭제하세요.':'저장할 선택이 없습니다.',!!empty.length);return;}
 const saved=new Set([...Object.values(S.mappingPending).map(e=>e.group_id),...Object.keys(S.mappingEdits)]).size;
 updateMappingTotals();persistMappingPending();
 try{await flushMappingSelections();}finally{renderMapping();}
 toast('품번 '+saved+'개의 변경을 저장했습니다.'+(empty.length?' 사진을 모두 뺀 옵션 '+empty.length+'개는 저장하지 않았습니다.':''));
}
async function mappingEnter(e){
 if(S.page!=='mapping'||!S.mapping||!['Enter','Escape'].includes(e.key)||e.defaultPrevented||e.isComposing||e.keyCode===229||e.ctrlKey||e.altKey||e.metaKey||e.shiftKey)return;
 const target=e.target;
 if(target?.closest?.('input,textarea,select,form,[contenteditable]:not([contenteditable="false"])')||document.querySelector('dialog[open]'))return;
 const control=target?.closest?.('button,a');if(control&&!control.matches('.mapping-photo,.mapping-save'))return;
 const product=target?.closest?.('.mapping-product'),visible=mappingFilterView();
 const gid=product?.dataset.mappingGroup||visible.find(g=>g.id===S.mappingFocused)?.id||visible[0]?.id;
 const group=visible.find(g=>g.id===gid);if(!group)return;
 e.preventDefault();if(S.mappingBusy||S.mappingDrag||e.repeat)return;
 const cid=S.mappingActive[gid]||mappingRequiredOptions(group).find(c=>!mappingConfirmed(group,c.id))?.id||mappingRequiredOptions(group)[0]?.id;if(!cid)return;
 S.mappingFocused=gid;S.mappingActive[gid]=cid;
 if(e.key==='Escape'){S.mappingDrafts[mappingKey(gid,cid)]=new Set();S.mappingDirty.add(mappingKey(gid,cid));refreshMappingProduct(gid);toast('현재 옵션의 사진 선택을 모두 해제했습니다.');return;}
 if(!mappingDraft(group,cid).size){selectRemainingMappingPhotos(group,cid);refreshMappingProduct(gid);if(!mappingDraft(group,cid).size)toast('선택할 남은 사진이 없습니다. 사진을 직접 선택해주세요.',true);return;}
 if(mappingConfirmed(group,cid)&&!S.mappingDirty.has(mappingKey(gid,cid)))return;
 await saveMappingOption(gid,cid);
}
function segmentHitsPhoto(x0,y0,x1,y1,rect){let near=0,far=1;for(const [a,b,min,max] of [[x0,x1,rect.left,rect.right],[y0,y1,rect.top,rect.bottom]]){const delta=b-a;if(Math.abs(delta)<.00001){if(a<min||a>max)return false;continue}const first=(min-a)/delta,last=(max-a)/delta;near=Math.max(near,Math.min(first,last));far=Math.min(far,Math.max(first,last));if(near>far)return false}return true;}
function mappingPointerDown(e){if(S.page!=='mapping'||S.mappingBusy||e.button!==0||e.pointerType==='touch'||e.target.classList?.contains('mapping-photo-remove'))return;const tile=e.target.closest('.mapping-photo'),product=tile?.closest('.mapping-product');if(!product)return;const group=mappingGroup(product.dataset.mappingGroup),cid=S.mappingActive[group.id];if(!cid)return;S.mappingFocused=group.id;S.mappingDrag={gid:group.id,cid,pointerId:e.pointerId,x:e.clientX,y:e.clientY,startX:e.clientX,startY:e.clientY,mode:mappingDraft(group,cid).has(tile.dataset.mappingImage)?'remove':'add',dragged:false};}
function mappingPointerMove(e){const drag=S.mappingDrag;if(!drag||e.pointerId!==drag.pointerId||S.mappingBusy)return;if(!drag.dragged&&Math.hypot(e.clientX-drag.startX,e.clientY-drag.startY)<5)return;e.preventDefault();const container=$('mappingProducts');if(!drag.dragged){drag.dragged=true;container.setPointerCapture?.(e.pointerId);container.classList.add('mapping-dragging')}const group=mappingGroup(drag.gid),product=$('mapping-product-'+drag.gid);if(!group||!product)return;const draft=mappingDraft(group,drag.cid);for(const tile of product.querySelectorAll('.mapping-photo')){if(!segmentHitsPhoto(drag.x,drag.y,e.clientX,e.clientY,tile.getBoundingClientRect()))continue;const iid=tile.dataset.mappingImage;const remove=drag.mode==='remove';if(remove?!draft.has(iid):draft.has(iid)||mappingOwners(group,iid).some(color=>color.id!==drag.cid))continue;if(remove)draft.delete(iid);else draft.add(iid);S.mappingDirty.add(mappingKey(drag.gid,drag.cid));const owners=mappingOwners(group,iid);if(remove)tile.classList.remove('selected');else tile.classList.add('selected');if(remove&&owners.length)tile.classList.add('assigned-other');else tile.classList.remove('assigned-other');tile.setAttribute('aria-pressed',String(!remove));tile.querySelector('.mapping-photo-badge').textContent=mappingPhotoBadge(group,drag.cid,iid,!remove)}if(group.detail?.id===drag.cid)for(const tile of product.querySelectorAll('.mapping-photo')){const id=tile.dataset.mappingImage;tile.dataset.selectionOrder=draft.has(id)?String([...draft].indexOf(id)+1):'';tile.querySelector('.mapping-photo-badge').textContent=mappingPhotoBadge(group,drag.cid,id,draft.has(id))}const save=product.querySelector('.mapping-save');if(save){save.textContent='선택 저장 ('+draft.size+'장)';save.dataset.emptySelection=String(!draft.size);save.disabled=!draft.size}drag.x=e.clientX;drag.y=e.clientY;}
function mappingPointerEnd(e){const drag=S.mappingDrag;if(!drag||e.pointerId!==undefined&&e.pointerId!==drag.pointerId)return;S.mappingDrag=null;const container=$('mappingProducts');container.classList.remove('mapping-dragging');if(container.hasPointerCapture?.(drag.pointerId))container.releasePointerCapture(drag.pointerId);if(drag.dragged){S.mappingSuppressClick=true;setTimeout(()=>{S.mappingSuppressClick=false},0);if(S.page==='mapping')refreshMappingProduct(drag.gid);}}
async function showMappingDetail(gid){const jid=S.jobId,request=S.mappingDetailRequest=(S.mappingDetailRequest||0)+1,dialog=$('mappingDetailDialog'),content=$('mappingDetailContent');$('mappingDetailTitle').textContent=mappingGroup(gid).code+' 상세페이지';hide('mappingDetailOriginal',true);content.replaceChildren(el('p','상세페이지를 불러오는 중입니다.','description'));if(!dialog.open)dialog.showModal();try{const data=await api('/api/jobs/'+jid+'/mapping/detail?group_id='+encodeURIComponent(gid));if(request!==S.mappingDetailRequest||jid!==S.jobId||!dialog.open)return;content.replaceChildren();if(data.notice)content.append(el('p',data.notice,'info-box'));if(data.html){const frame=el('iframe',undefined,'mapping-detail-frame');frame.title=data.code+' 수집된 상세페이지';frame.setAttribute('sandbox','');frame.referrerPolicy='no-referrer';frame.srcdoc='<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src http: https:; style-src \'unsafe-inline\'"><style>body{font:14px/1.8 Arial,sans-serif;padding:12px}img{max-width:100%;height:auto;display:block;margin:12px auto}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ddd;padding:8px}</style></head><body>'+data.html+'</body></html>';content.append(frame)}if(/^https?:\/\//i.test(data.product_url)){$('mappingDetailOriginal').href=data.product_url;hide('mappingDetailOriginal',false)}}catch(e){if(request===S.mappingDetailRequest&&dialog.open)content.replaceChildren(el('p',e.message,'warning-box'));}}
async function saveMappingDrafts(finishing=false){
 if(!S.mapping||(!finishing&&!mappingHasChanges()))return;
 if(S.mappingBusy)throw Error('저장 중입니다. 잠시 기다려주세요.');
 const drafts=[];
 for(const key of [...S.mappingDirty]){
  const [gid,cid]=key.split(':'),group=mappingGroup(gid);
  if(!group)continue;
  const ids=[...mappingDraft(group,cid)];
  if(!ids.length){
   if(!mappingRequiredOptions(group).some(c=>c.id===cid)){S.mappingDirty.delete(key);delete S.mappingDrafts[key];continue;}
   throw Error(group.code+' · '+mappingRequiredOptions(group).find(c=>c.id===cid).label+' 사진을 최소 1장 선택하거나 사용하지 않는 옵션을 삭제하세요.');
  }
  drafts.push({group_id:gid,color_id:cid,image_ids:ids});
 }
 // Untouched suggestions still require the operator's approval.
 if(finishing){
  const suggested=[];
  for(const group of S.mapping.groups)for(const c of mappingRequiredOptions(group)){
   if(mappingConfirmed(group,c.id)||S.mappingDirty.has(mappingKey(group.id,c.id)))continue;
   const ids=[...mappingDraft(group,c.id)];
   if(ids.length)suggested.push({group_id:group.id,color_id:c.id,image_ids:ids});
  }
  if(suggested.length){
   if(!confirm('자동으로 미리 선택된 옵션 '+suggested.length+'개도 함께 저장하고 결과를 재구성할까요?'))return false;
   drafts.push(...suggested);
  }
 }
 for(const entry of drafts)stageMappingSelection(entry);
 if(drafts.length){updateMappingTotals();persistMappingPending();}
 await flushMappingSelections();
}
function displayMappingFinish(state){
 $('mappingSaveState').textContent=state.message;
 $('mappingFinish').textContent=state.label;
 $('mappingFinish').disabled=true;
}
async function finishMapping(){
 if(S.mappingFinishing||S.mappingBusy)return;
 const jid=S.jobId,path='/api/jobs/'+jid+'/mapping',state={label:'저장 중…',message:'선택한 사진을 저장하고 있습니다.'};
 let timer,problem='',saved=false;
 async function progress(){
  try{
   const status=await api(path+'/finish-progress');
   if(S.mappingFinishing!==state||saved)return;
   if(status.stage==='building'){
    state.label='결과 재구성 중 · '+status.index+'/'+status.total;
    state.message=status.code+' · 사진과 상세페이지를 확인하고 있습니다.';
   }else if(status.stage==='saving'){
    state.label='결과 저장 중…';
    state.message='최종 이미지와 엑셀 파일을 저장하고 있습니다.';
   }
   displayMappingFinish(state);
  }catch{} // A failed status check must not interrupt the save request.
  if(S.mappingFinishing===state&&!saved)timer=setTimeout(progress,1500);
 }
 S.mappingFinishing=state;
 displayMappingFinish(state);
 try{
  if(await saveMappingDrafts(true)===false)return;
  S.mappingBusy=true;
  state.label='결과 재구성 중…';
  state.message='저장한 매핑으로 품번별 결과를 만들고 있습니다.';
  renderMappingProgress();
  timer=setTimeout(progress,1000);
  S.mapping=await api(path+'/finish',{expected_revision:S.mapping.revision});
  saved=true;
  state.message='저장을 마쳤습니다. 결과 화면을 불러오고 있습니다.';
  state.label='결과 불러오는 중…';
  displayMappingFinish(state);
  S.job=await api('/api/jobs/'+jid);
 }catch(e){
  problem=(saved?'결과 저장 완료 · 화면을 불러오지 못했습니다. ':'매핑 완료 실패 · ')+e.message;
  throw Error(problem);
 }finally{
  clearTimeout(timer);
  S.mappingFinishing=null;
  S.mappingBusy=false;
  renderMappingProgress();
  if(problem)$('mappingSaveState').textContent=problem;
 }
 renderHeader();S.reviewId=null;S.item=null;S.reviewKey='';
 await navigate('review');
 toast('색상별 결과를 재구성했습니다. 선택하지 않은 사진은 제외했습니다.');
}
function bindMapping(){if(typeof bindAmMapping==='function')bindAmMapping();const photos=$('mappingProducts');photos.addEventListener('pointerdown',mappingPointerDown);photos.addEventListener('pointermove',mappingPointerMove);document.addEventListener('pointerup',mappingPointerEnd);document.addEventListener('pointercancel',mappingPointerEnd);window.addEventListener('blur',mappingPointerEnd);photos.addEventListener('dragstart',e=>{if(e.target.closest('.mapping-photo'))e.preventDefault()});photos.addEventListener('click',e=>{if(S.mappingSuppressClick){e.preventDefault();e.stopImmediatePropagation();S.mappingSuppressClick=false}},true);$('mappingDetailClose').onclick=()=>$('mappingDetailDialog').close();$('mappingDetailDialog').addEventListener('click',closeLightboxOnBackdrop);$('mappingDetailDialog').addEventListener('contextmenu',e=>closeLightboxOnBackdrop(e,true));$('mappingDetailDialog').addEventListener('close',()=>{S.mappingDetailRequest=(S.mappingDetailRequest||0)+1;$('mappingDetailContent').replaceChildren()});for(const event of ['pointerdown','focusin'])$('mappingProducts').addEventListener(event,e=>{const product=e.target.closest('.mapping-product');if(product&&!S.mappingBusy)S.mappingFocused=product.dataset.mappingGroup;});document.addEventListener('keydown',run(mappingEnter));$('mappingFilter').onchange=()=>{renderMapping();window.scrollTo({top:0})};window.addEventListener('resize',renderMappingProgress);for(const id of ['reviewMapping','monitorMapping'])$(id).onclick=run(()=>openMapping());for(const id of ['reviewPhotos','monitorPhotos'])$(id).onclick=run(()=>openPhotos());$('mappingExit').onclick=run(async()=>{await saveMappingDrafts();await navigate('review');toast('중간 저장했습니다. 색상 매핑하기로 다시 이어갈 수 있습니다.');});$('mappingSaveAll').onclick=run(saveAllMappingSelections);$('mappingFinish').onclick=run(finishMapping);window.addEventListener('beforeunload',e=>{if(S.mappingFinishing||mappingHasChanges()){e.preventDefault();e.returnValue=''}})}

function nextMappingProductAfterDelete(gid,previousOrder){const groups=S.mapping.groups,byId=new Map(groups.map(g=>[g.id,g])),pending=g=>mappingRequiredOptions(g).find(c=>!mappingConfirmed(g,c.id)||S.mappingDirty.has(mappingKey(g.id,c.id))),order=previousOrder||groups.map(g=>g.id),index=order.indexOf(gid),next=[...order.slice(index+1),...order.slice(0,index)].map(id=>byId.get(id)).find(g=>g&&g.id!==gid&&pending(g));if(!next)return;S.mappingFocused=next.id;S.mappingActive[next.id]=pending(next).id;if(!mappingFilterView().some(g=>g.id===next.id)){$('mappingFilter').value='incomplete';renderMapping()}else refreshMappingProduct(next.id);const target=$('mapping-product-'+next.id);if(target){target.tabIndex=-1;target.style.scrollMarginTop='var(--mapping-sticky-top, 150px)';target.focus({preventScroll:true});target.scrollIntoView({behavior:'smooth',block:'start'})}}
async function deleteMappingProduct(gid){const group=mappingGroup(gid);if(!group||S.mappingBusy)return;if(!confirm(group.code+' 품번 전체를 삭제할까요? 이 작업의 모든 색상·사진과 최종 엑셀에서 제외됩니다.'))return;await changeMappingOptions(gid,'delete-product');}
function mappingSameColor(a,b){
 const ac=(a.color_code||'').toLowerCase(),bc=(b.color_code||'').toLowerCase();
 if(ac&&bc)return ac===bc;
 return !!a.color_name&&a.color_name.toLowerCase()===(b.color_name||'').toLowerCase();
}
function mappingAddedColor(group,extra){
 const name=extra.color_name?.trim()||'',code=extra.color_code?.trim()||'';
 if(!name&&!code)throw Error('색상명 또는 색상코드를 입력하세요.');
 if(name.length>80||code.length>80)throw Error('색상명·코드는 각각 80자 이하로 입력하세요.');
 if(group.detail&&(name||code).replaceAll(' ','')==='상세페이지')throw Error('상세페이지 옵션은 항상 맨 앞에 고정되어 있습니다.');
 const color={color_name:name,color_code:code,label:name&&code?name+' ('+code+')':name||code,manual:true};
 if(group.colors.some(c=>mappingSameColor(c,color)))throw Error('같은 색상 옵션이 이미 있습니다.');
 const known=[...(group.original_colors||[]),...(group.hidden_options||[]).map(h=>h.color)];
 const existing=known.find(c=>mappingSameColor(c,color));
 if(existing)return existing;
 let i=1;
 while([...group.colors,...known].some(c=>c.id==='new-'+i))i++;
 return {...color,id:'new-'+i};
}
// Keep only the final palette for each edited product, including across reloads.
function applyMappingPalette(group,edit){
 const gid=group.id;
 S.mappingEdits[gid]=edit;
 if(edit.delete_product){
  S.mapping.groups=S.mapping.groups.filter(g=>g.id!==gid);
  (S.mapping.deleted_groups??=[]).push({id:gid,code:group.code,name:group.name});
  delete S.mappingActive[gid];
  if(S.mappingFocused===gid)S.mappingFocused=null;
 }else{
  const next=new Set(edit.colors.map(c=>c.id));
  const hidden=new Map((group.hidden_options||[]).map(h=>[h.color.id,h]));
  for(const color of group.colors){
   if(next.has(color.id))continue;
   const key=mappingKey(gid,color.id);
   const ids=S.mappingPending[key]?.image_ids||group.orders?.[color.id]||(group.images||[]).filter(i=>i.assigned_colors?.includes(color.id)).map(i=>i.id);
   hidden.set(color.id,{color,image_ids:ids,confirmed:group.confirmed.includes(color.id),pending:!!S.mappingPending[key]});
   if(group.orders)delete group.orders[color.id];
  }
  group.colors=edit.colors.map(c=>({...c}));
  group.confirmed=group.confirmed.filter(id=>next.has(id));
  for(const image of group.images||[]){
   image.assigned_colors=(image.assigned_colors||[]).filter(id=>next.has(id));
   image.assigned_to=image.assigned_colors[0]||null;
  }
  for(const color of group.colors){
   const prior=hidden.get(color.id);
   if(!prior)continue;
   hidden.delete(color.id);
   if(!prior.image_ids.length)continue;
   const key=mappingKey(gid,color.id);
   if(!S.mappingDirty.has(key))S.mappingDrafts[key]=new Set(prior.image_ids);
   const entry={group_id:gid,color_id:color.id,image_ids:prior.image_ids};
   if(prior.pending)stageMappingSelection(entry);
   else if(prior.confirmed)applyMappingSelection(entry);
  }
  // A non-AM reset also discards previously added manual options on the server.
  group.hidden_options=[...hidden.values()].filter(h=>!edit.reset||group.am_mode||group.original_colors.some(c=>c.id===h.color.id));
  group.complete=mappingRequiredOptions(group).every(c=>mappingConfirmed(group,c.id));
 }
 const valid=new Set(edit.delete_product?[]:mappingRequiredOptions(group).map(c=>mappingKey(gid,c.id)));
 if(!edit.delete_product&&group.am_mode){
  for(const c of group.original_colors){
   const key=mappingKey(gid,c.id);
   if(S.mappingDirty.has(key)&&!S.mappingPending[key]&&!group.hidden_options.some(h=>h.color.id===c.id))valid.add(key);
  }
 }
 for(const key of Object.keys(S.mappingDrafts)){
  if(key.startsWith(gid+':')&&!valid.has(key)){
   delete S.mappingDrafts[key];delete S.mappingPending[key];S.mappingDirty.delete(key);
  }
 }
}
async function changeMappingOptions(gid,action,extra={}){
 if(S.mappingBusy)throw Error('저장 중입니다. 잠시 기다려주세요.');
 const g=mappingGroup(gid);if(!g)return;
 const previousOrder=S.mapping.groups.map(g=>g.id);
 let colors=g.colors,active=null;
 if(action==='add'){
  const added=mappingAddedColor(g,extra);
  colors=[...colors,added];active=added.id;
 }else if(action==='delete'){
  colors=colors.filter(c=>c.id!==extra.color_id);
 }else if(action==='delete-unsaved'){
  colors=colors.filter(c=>g.confirmed.includes(c.id));
 }else if(action==='reset'){
  colors=g.am_mode?g.am_options:g.original_colors;
 }else if(action!=='delete-product')throw Error('지원하지 않는 옵션 작업입니다.');
 const edit=action==='delete-product'?{group_id:gid,delete_product:true}:
  {group_id:gid,colors:colors.map(c=>({...c})),reset:action==='reset'||!!S.mappingEdits[gid]?.reset};
 applyMappingPalette(g,edit);
 if(!edit.delete_product){
  const options=mappingRequiredOptions(g);
  S.mappingActive[gid]=active||options.find(c=>c.id===S.mappingActive[gid])?.id||options.find(c=>!mappingConfirmed(g,c.id))?.id||options[0]?.id;
 }
 S.mappingAddOpen[gid]=false;
 updateMappingTotals();
 persistMappingPending();
 refreshMappingProduct(gid);
 if(edit.delete_product)nextMappingProductAfterDelete(gid,previousOrder);
 else if(['delete','delete-unsaved'].includes(action)&&!mappingRequiredOptions(g).some(c=>!mappingConfirmed(g,c.id)||S.mappingDirty.has(mappingKey(gid,c.id))))nextMappingProductAfterDelete(gid);
}

/* 대상 품번 수정: 대기·실패·중지·제외 품번만 수정/제외/복원, 새 품번 추가. 수집 중·완료 품번은 그대로. */
const T={rows:[],edits:{},skip:new Set(),restore:new Set()};
function targetsPending(){const add=$('targetsAdd').value.split('\n').filter(x=>x.trim()).length;const edit=Object.keys(T.edits).length;return {add,edit,skip:T.skip.size,restore:T.restore.size,any:add+edit+T.skip.size+T.restore.size>0}}
function renderTargetsSummary(){const p=targetsPending();$('targetsSummary').textContent=p.any?['추가 입력 '+p.add+'줄','수정 '+p.edit,'제외 '+p.skip,'복원 '+p.restore].filter(x=>!/ 0(줄)?$/.test(x)).join(' · ')+' · 저장 전':'바뀐 내용 없음';$('targetsSave').disabled=!p.any}
function renderTargets(){const term=$('targetsSearch').value.trim().toLowerCase(),filter=$('targetsFilter').value;
 const rows=T.rows.filter(r=>(!term||r.code.toLowerCase().includes(term)||(T.edits[r.id]||'').toLowerCase().includes(term))&&(filter==='editable'?r.editable&&r.status!=='SKIPPED':!filter||r.status===filter));
 $('targetsCount').textContent=rows.length;$('targetsRows').replaceChildren();
 for(const r of rows.slice(0,300)){const tr=el('tr'),codeCell=el('td'),stateCell=el('td'),actionCell=el('td');
  const skipped=(r.status==='SKIPPED'&&!T.restore.has(r.id))||T.skip.has(r.id);
  if(r.editable&&!skipped){const input=el('input');input.type='text';input.value=T.edits[r.id]??r.code;input.setAttribute('aria-label',r.code+' 품번 수정');input.className='targets-code'+(T.edits[r.id]!==undefined?' changed':'');
   input.oninput=()=>{const v=input.value.replace(/\s+/g,'');if(v&&v!==r.code)T.edits[r.id]=v;else delete T.edits[r.id];input.classList.toggle('changed',T.edits[r.id]!==undefined);renderTargetsSummary()};codeCell.append(input)}
  else codeCell.append(el('span',r.code,skipped?'targets-struck':''));
  stateCell.append(status(T.skip.has(r.id)?'SKIPPED':T.restore.has(r.id)?'WAITING':r.status));if(r.error&&r.status!=='SKIPPED')stateCell.title=r.error;
  if(r.editable){const b=skipped?button('복원',()=>{if(r.status==='SKIPPED')T.restore.add(r.id);T.skip.delete(r.id);renderTargets();renderTargetsSummary()}):button('제외',()=>{if(r.status==='SKIPPED')T.restore.delete(r.id);else T.skip.add(r.id);delete T.edits[r.id];renderTargets();renderTargetsSummary()});b.className='secondary targets-action';actionCell.append(b)}
  else actionCell.append(el('small',r.status==='RUNNING'?'수집 중 · 수정 불가':'완료 · 결과 보존','targets-locked'));
  tr.append(el('td',String(r.source_row??'—')),codeCell,stateCell,actionCell);$('targetsRows').append(tr)}
 if(rows.length>300){const tr=el('tr'),td=el('td','검색으로 범위를 좁혀주세요 · '+rows.length+'개 중 300개 표시');td.colSpan=4;tr.append(td);$('targetsRows').append(tr)}
 if(!rows.length){const tr=el('tr'),td=el('td','조건에 맞는 품번이 없습니다.');td.colSpan=4;tr.append(td);$('targetsRows').append(tr)}}
async function openTargets(){if(!S.jobId)throw Error('먼저 작업을 선택해주세요.');const d=await api('/api/jobs/'+S.jobId+'/targets');T.rows=d.rows;T.edits={};T.skip=new Set();T.restore=new Set();$('targetsAdd').value='';$('targetsSearch').value='';$('targetsFilter').value='editable';
 const j=d.job,running=['running','pausing'].includes(j.state);
 $('targetsNotice').textContent=(j.state==='paused'?'일시정지 중입니다. 저장한 뒤 ▶ 재개하면 바뀐 목록으로 이어서 수집합니다.':running?'수집 중에도 아직 시작하지 않은 품번은 바꿀 수 있습니다. 안전하게 고치려면 먼저 일시정지하세요.':'작업이 끝난 상태입니다. 저장한 뒤 [남은 품번 이어하기]로 새 품번·수정한 품번만 수집합니다.')+' 수집 중인 품번과 완료된 품번은 그대로 둡니다. 실패·중지 품번을 고치면 이전 부분 결과는 지우고 다시 수집합니다.';
 $('targetsAddHint').textContent=(d.headers?.length>1?'엑셀에서 '+d.headers.join(' / ')+' 열을 그대로 복사해 붙여 넣기(탭 구분)':'한 줄에 하나씩')+' · 이미 목록에 있는 품번은 건너뜀';
 renderTargets();renderTargetsSummary();$('targetsDialog').showModal()}
async function saveTargets(){const p=targetsPending();if(!p.any)return;if(p.skip&&!confirm('제외한 품번 '+p.skip+'개는 수집하지 않습니다. 실패·중지 품번의 부분 결과도 지웁니다. 계속할까요?'))return;
 $('targetsSave').disabled=true;try{const d=await api('/api/jobs/'+S.jobId+'/targets',{add:$('targetsAdd').value,edit:Object.entries(T.edits).map(([id,code])=>({id,code})),skip:[...T.skip],restore:[...T.restore]});
  S.job=d.job;T.rows=d.rows;$('targetsDialog').close();renderHeader();renderMonitor();S.queueKey='';await loadQueue(true);
  const parts=[d.added&&'추가 '+d.added,d.edited&&'수정 '+d.edited,d.skipped&&'제외 '+d.skipped,d.restored&&'복원 '+d.restored].filter(Boolean).join(' · ');
  toast('대상 품번 저장 · '+parts+(d.duplicates.length?' · 중복 '+d.duplicates.length+'개 건너뜀':'')+(d.warnings.length?' · 형식 확인 필요 '+d.warnings.length+'개(로그)':'')+(['completed','stopped','interrupted','error'].includes(d.job.state)&&d.waiting?' · [남은 품번 이어하기]로 실행하세요':''))}
 finally{renderTargetsSummary()}}
$('editTargets').onclick=run(openTargets);$('targetsSave').onclick=run(saveTargets);$('targetsClose').onclick=$('targetsCancel').onclick=()=>$('targetsDialog').close();
$('targetsSearch').oninput=renderTargets;$('targetsFilter').onchange=renderTargets;$('targetsAdd').oninput=renderTargetsSummary;

/* 요청 목록 변환: 결과 엑셀(양식 달라도 머리글로 감지) → 3P Listing 요청 목록(사이즈별 1행) */
const REQ_FIELDS=[['code','품번'],['name','상품명'],['brand','브랜드 열'],['size','사이즈'],['color','색상'],['color_code','색상코드'],['price','판매가'],['regular','정상가'],['main','대표이미지'],['detail','상세페이지(HTML)'],['extra','추가이미지'],['extra2','추가이미지(2)'],['category','카테고리'],['url','상품 링크']];
const R={files:[]};
function readBase64(file){return new Promise((ok,fail)=>{const r=new FileReader();r.onload=()=>ok(String(r.result).split(',')[1]||'');r.onerror=()=>fail(Error(file.name+' 파일을 읽을 수 없습니다.'));r.readAsDataURL(file)})}
async function addRequestFiles(list){const files=[...list].filter(f=>/\.xlsx$/i.test(f.name));if(!files.length)throw Error('.xlsx 엑셀 파일을 올려주세요.');const payload=[];for(const f of files){if(f.size>10*1024*1024)throw Error(f.name+': 10MB 이하 파일만 올릴 수 있습니다.');payload.push({name:f.name,file:await readBase64(f)})}
 const d=await api('/api/request-list/inspect',{files:payload});d.files.forEach((info,i)=>R.files.push({file:payload[i].file,info,brand:info.brand,mapping:{...info.mapping}}));renderRequest();toast(d.files.length+'개 파일의 양식을 확인했습니다.')}
async function addJobToRequest(id){const info=await api('/api/jobs/'+id+'/request-source');R.files=R.files.filter(f=>f.job!==id);R.files.push({job:id,info,brand:info.brand,mapping:{...info.mapping}});if(S.page!=='requests')await navigate('requests');renderRequest();toast(info.name+' 을(를) 요청 목록 변환에 추가했습니다.')}
function renderRequest(){const list=$('requestList');list.replaceChildren();$('requestResult').textContent='';hide('requestDrop',R.files.length>0);$('requestBuild').disabled=!R.files.length;$('requestClear').disabled=!R.files.length;$('requestBuild').textContent=R.files.length>1?'전체 '+R.files.length+'개 합쳐서 만들기':'요청 목록 만들기';
 R.files.forEach((f,n)=>{const card=el('div',undefined,'request-card'),head=el('div',undefined,'request-card-head'),title=el('div');title.append(el('b',f.info.name),el('span',f.info.kind,'status '+(f.info.kind==='기타 양식'?'warning':'')));title.append(el('small','시트 '+f.info.sheet+' · 머리글 '+f.info.header_row+'행 · '+f.info.rows+'행'+(f.job?' · 작업 이력':'')));
  const brand=el('input');brand.type='text';brand.value=f.brand||'';brand.placeholder='브랜드명 (등록상품명 앞에 붙음)';brand.setAttribute('aria-label',f.info.name+' 브랜드명');brand.oninput=()=>{f.brand=brand.value};
  const one=button('요청 목록 만들기',()=>buildRequest([f],one),'secondary request-one');one.title='이 결과만 따로 요청 목록 파일로 만들기';
  const remove=button('×',()=>{R.files.splice(n,1);renderRequest()});remove.title='목록에서 빼기';head.append(title,brand,one,remove);card.append(head);
  if(f.done)card.append(el('p',f.done,'request-done'));
  for(const w of f.info.warnings||[])card.append(el('p',w,'request-warning'));
  const details=el('details');details.append(el('summary','항목 연결 확인·수정 ('+Object.keys(f.mapping).filter(k=>f.mapping[k]).length+'개 연결)'));const grid=el('div',undefined,'request-map');
  for(const [key,label] of REQ_FIELDS){const wrap=el('label',undefined,'request-field');wrap.append(el('span',label));const sel=el('select');sel.append(new Option('(없음)',''));for(const h of f.info.headers.filter(Boolean))sel.append(new Option(h,h));sel.value=f.mapping[key]||'';sel.onchange=()=>{f.mapping[key]=sel.value;details.querySelector('summary').textContent='항목 연결 확인·수정 ('+Object.keys(f.mapping).filter(k=>f.mapping[k]).length+'개 연결)'};wrap.append(sel);grid.append(wrap)}
  if(!f.mapping.code||(f.info.warnings||[]).length)details.open=true;details.append(grid);card.append(details);list.append(card)})}
function downloadBase64(b64,name){const bytes=Uint8Array.from(atob(b64),c=>c.charCodeAt(0));const url=URL.createObjectURL(new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));const a=el('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),5000)}
async function buildRequest(files=R.files,trigger=$('requestBuild')){if(!files.length)throw Error('변환할 파일을 먼저 올려주세요.');if(files.some(f=>!f.mapping.code))throw Error('품번 열이 연결되지 않은 파일이 있습니다. 항목 연결에서 품번을 골라주세요.');
 const noBrand=files.filter(f=>!f.brand&&!f.mapping.brand&&!/^등록상품명$/.test(f.mapping.name||''));if(noBrand.length&&!confirm('브랜드명이 비어 있는 파일이 '+noBrand.length+'개 있습니다. 등록상품명에 브랜드 없이 만들까요?'))return;
 trigger.disabled=true;try{const d=await api('/api/request-list/build',{fill_blank_price:$('requestFillPrice').checked,files:files.map(f=>({name:f.info.name,file:f.file,job:f.job,sheet:f.info.sheet,header_row:f.info.header_row,mapping:f.mapping,brand:f.brand}))});
  downloadBase64(d.file,d.name);const notes=d.summary.files.map(x=>x.name+': '+(x['요청 행']||0)+'행'+['사이즈 없음','판매가 빈칸','대표이미지 빈칸','중복 제외','품번 없음'].filter(k=>x[k]).map(k=>' · '+k+' '+x[k]).join(''));
  const line='요청 목록 '+d.summary.rows+'행 저장('+d.name+') · '+notes.join(' / ');
  if(files.length===1&&R.files.length>1){files[0].done='✓ '+line;renderRequest()}else $('requestResult').textContent=line;toast(d.name+' 을(를) 내려받았습니다.')}finally{trigger.disabled=false;$('requestBuild').disabled=!R.files.length}}
async function loadRequestJobs(){const rows=await api('/api/history'),sel=$('requestJob');sel.replaceChildren(new Option('작업 이력에서 고르기',''));
 for(const j of rows){const busy=['running','paused','pausing','saving','stopping'].includes(j.state),waiting=j.mapping_mode==='manual'&&!j.mapping_finalized,o=new Option((j.name||j.brand_name)+' · '+(j.success??0)+'/'+(j.total??0)+(busy?' · 수집 중':waiting?' · 매핑 완료 전':''),j.id);o.disabled=busy||waiting;sel.append(o)}$('requestAddJob').disabled=!sel.value}
$('requestJob').onchange=()=>{$('requestAddJob').disabled=!$('requestJob').value};$('requestAddJob').onclick=run(async()=>{const id=$('requestJob').value;if(!id)throw Error('작업을 골라주세요.');await addJobToRequest(id);$('requestJob').value='';$('requestAddJob').disabled=true});
$('requestFiles').onchange=run(async e=>{try{await addRequestFiles(e.target.files)}finally{e.target.value=''}});$('requestBuild').onclick=run(()=>buildRequest());$('requestClear').onclick=()=>{R.files=[];renderRequest()};
$('requestDrop').ondragover=e=>{e.preventDefault();$('requestDrop').classList.add('over')};$('requestDrop').ondragleave=()=>$('requestDrop').classList.remove('over');$('requestDrop').ondrop=run(async e=>{e.preventDefault();$('requestDrop').classList.remove('over');await addRequestFiles(e.dataTransfer.files)});
renderRequest();

// ───────── AI 색상 자동 매핑 (Claude API, 키는 이 PC에만 저장) ─────────
async function aiSettingsDialog(){const s=await api('/api/ai-mapping/settings');
 const key=prompt(s.has_key?'저장된 Claude API 키: '+s.key_hint+'\n바꾸려면 새 키를 붙여넣고, 그대로 쓰려면 비워둔 채 확인':'Claude API 키(sk-ant-로 시작)를 붙여넣으세요. 이 PC에만 저장되고 화면에는 끝 4자리만 보입니다.','');if(key===null)return s;
 const model=prompt('모델 ('+s.models.join(' / ')+')\n정확도·비용: opus > sonnet > haiku. 기본은 sonnet',s.model);if(model===null)return s;
 const auto=confirm('수집이 끝나면 AI 자동 매핑을 바로 실행할까요?\n확인 = 자동 실행 / 취소 = 버튼을 눌렀을 때만');
 const r=await api('/api/ai-mapping/settings',{api_key:key.trim(),model:model.trim(),auto});toast('AI 설정 저장'+(r.has_key?' · 키 '+r.key_hint+' · '+r.model+(r.auto?' · 수집 후 자동 실행':''):' · 키 없음'));return r}
async function pollAiMapping(){if(S.aiPolling)return;S.aiPolling=true;const button=$('mappingAi');button.disabled=true;
 try{for(;;){const st=await api('/api/jobs/'+S.jobId+'/mapping/ai');if(st.state==='idle')break;$('mappingSaveState').textContent='🤖 '+(st.message||'AI 판정 중')+(st.total?' · '+st.done+'/'+st.total:'');
  if(st.state!=='running'){S.job=await api('/api/jobs/'+S.jobId);renderHeader();await loadMapping();toast('🤖 '+st.message+(st.errors?.length?' · '+st.errors.slice(0,2).join(' / '):''),st.state==='error');break}
  await new Promise(r=>setTimeout(r,2000))}}
 finally{S.aiPolling=false;button.disabled=false}}
$('mappingAiSettings').onclick=run(aiSettingsDialog);
$('mappingAi').onclick=run(async()=>{let s=await api('/api/ai-mapping/settings');if(!s.has_key){s=await aiSettingsDialog();if(!s.has_key)return}
 await saveMappingDrafts();await api('/api/jobs/'+S.jobId+'/mapping/ai',{});pollAiMapping()});
// 수집 직후 자동 실행 중이면 매핑 화면을 열었을 때 진행 상황을 이어서 보여줌
const _loadMappingAi=loadMapping;loadMapping=async function(){await _loadMappingAi();if(!S.aiPolling&&S.jobId)api('/api/jobs/'+S.jobId+'/mapping/ai').then(st=>{if(st.state==='running')pollAiMapping()}).catch(()=>{})};

// ───────── 작업 이력 삭제 (휴지통 jobs-trash에 30일 보관) ─────────
const deleteJob=run(async j=>{const label=(j.name||j.brand+' 수집')+' · '+date(j.created_at);
 if(!confirm('작업 이력을 삭제할까요?\n\n'+label+'\n\n결과 엑셀·저장 이미지·매핑 기록도 함께 지워집니다.\n(30일 동안 jobs-trash 폴더에 보관되어 그 안에서는 복구할 수 있습니다)'))return;
 await api('/api/jobs/'+j.id+'/delete',{});if(S.jobId===j.id){S.jobId=null;S.job=null;S.mapping=null;localStorage.removeItem('crawlerJob')}
 S.history=(S.history||[]).filter(x=>x.id!==j.id);renderHistory();toast('작업 이력을 삭제했습니다. 30일 동안 jobs-trash 폴더에 보관됩니다.')});
// 허브 실행 중 [업데이트]: 크롤러는 바로 적용, 허브 본체가 바뀌면 같은 창에서 재시작 후 화면 자동 새로고침
async function hubRestart(){await api('/api/hub/restart',{});toast('허브를 다시 켜는 중… 화면이 자동으로 새로고침돼요');const old=window.PORTAL_TOKEN,t0=Date.now();while(Date.now()-t0<180000){await new Promise(r=>setTimeout(r,1000));try{const r=await fetch('/',{cache:'no-store'});if(r.ok){const html=await r.text();const m=html.match(/PORTAL_TOKEN='([^']+)'/);if(m&&m[1]!==old){location.reload();return}}}catch{}}toast('재시작 확인이 늦어요. 허브 창을 확인한 뒤 새로고침(F5)해주세요.',true)}
$('hubUpdate').onclick=async()=>{const b=$('hubUpdate');if(b.disabled)return;b.disabled=true;b.textContent='업데이트 중…';try{const r=await api('/api/hub/update',{});if(r.brands&&r.brands.length){try{await refreshBrands()}catch{}}const needRestart=r.core_changed||r.restart_pending;let msg=r.up_to_date?'이미 최신 버전이에요 ('+r.branch+')':'업데이트 완료 · 바뀐 파일 '+r.changed+'개'+(r.brands.length?' · 크롤러 '+r.brands.length+'개('+r.brands.slice(0,4).join(', ')+(r.brands.length>4?' 외':'')+') 바로 적용':'');if(!needRestart){toast(msg+(r.up_to_date?'':' · 재시작 필요 없음'));return}if(!r.restart_supported){toast(msg+' · 허브 본체가 바뀌어 허브 창을 닫고 다시 켜야 해요',true);return}if(!confirm(msg+'\n\n허브 본체(화면·공통 기능)가 바뀌어 재시작이 필요해요. 지금 재시작할까요?\n· 진행 중인 작업이 있으면 끝난 뒤에 [업데이트]를 다시 눌러주세요\n· 크롤러 업데이트는 재시작 없이 이미 적용됐어요')){toast(msg+' · 재시작은 나중에 [업데이트]를 다시 누르면 물어봐요');return}await hubRestart()}catch(e){toast(e.message,true)}finally{b.disabled=false;b.textContent='⟳ 업데이트'}};
