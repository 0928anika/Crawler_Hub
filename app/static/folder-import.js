/* Filename ranges use the browser's UTF-16 selection offsets, without the extension. */
(() => {
  'use strict';
  const stem = name => name.replace(/\.[^.]+$/, '');
  const tokens = text => Array.from(text.matchAll(/[\p{L}\p{N}\p{M}]+/gu),
    m => ({start:m.index, end:m.index+m[0].length}));
  const overlap = (a,b) => a && b && a[0]<b[1] && b[0]<a[1];
  const fields = ['code','color'];

  function extract(rule, text) {
    const base=rule.sample, src=tokens(base), dest=tokens(text);
    const values={code:'',color:'',ranges:{},issue:''};
    if (!rule.code) return {...values,issue:'품번 지정 필요'};
    const separator=(s,t,n)=>s.slice(n ? t[n-1].end : 0,t[n].start);
    for (const field of fields) {
      if (!rule[field]) continue;
      const [start,end]=rule[field];
      const first=src.findIndex(t=>t.start<=start && start<t.end);
      const last=src.findIndex(t=>t.start<end && end<=t.end);
      const mismatch=()=>{ values.issue='형식 확인'; return values; };
      if (first<0 || last<first || !dest[last]) return mismatch();
      for (let n=0;n<=last;n++) {
        if (separator(base,src,n)!==separator(text,dest,n)) return mismatch();
      }
      // Whole tokens tolerate different lengths. Within an undelimited token
      // only use the demonstrated positions when its width matches exactly.
      const left=start-src[first].start, right=src[last].end-end;
      const changed=n=>src[n].end-src[n].start!==dest[n].end-dest[n].start;
      if ((left && changed(first)) || (right && changed(last))) return mismatch();
      if (src[last+1] && dest[last+1] &&
          separator(base,src,last+1)!==separator(text,dest,last+1)) return mismatch();
      if (src[last+1] && !dest[last+1]) {
        const trailingNumber=/^\d+$/.test(base.slice(src[last+1].start,src[last+1].end));
        const sameType=/^\d+$/.test(base.slice(start,end))===
          /^\d+$/.test(text.slice(dest[first].start+left,dest[last].end-right));
        if (!trailingNumber || !sameType || (field==='color' && /^\d+$/.test(base.slice(start,end)))) return mismatch();
      }
      const a=dest[first].start+left, b=dest[last].end-right;
      if (a>=b) return mismatch();
      values[field]=text.slice(a,b).toUpperCase();
      values.ranges[field]=[a,b];
    }
    return values;
  }

  function invalid(row) {
    if (!row.file.size || row.file.size>64*1024*1024) return '파일 크기 확인';
    if (!row.code.trim()) return '품번 필요';
    for (const k of fields) {
      const text=row[k].trim();
      if (text.length>80 || /[<>:"/\\|?*,\x00-\x1f]|^[=+@-]|\.$|^(?:CON|AUX|PRN|NUL|(?:COM|LPT)\d)(?:\.|$)/i.test(text))
        return '입력값 확인';
    }
    return row.issue;
  }
  if (typeof module!=='undefined' && module.exports) {
    module.exports={stem,tokens,extract,overlap,invalid};
    return;
  }

  const get=id=>document.getElementById('fi-'+id);
  const show=(id,on)=>get(id).classList.toggle('hidden',!on);
  const alertUser=text=>{get('alert').textContent=text;show('alert',!!text)};
  const presetsKey='crawler.folder.rules.v1';
  let presets=[];
  try {presets=JSON.parse(localStorage.getItem(presetsKey)||'[]')} catch {}
  const perPage=50, collator=new Intl.Collator('ko',{numeric:true,sensitivity:'base'});
  let files=[],rows=[],sample=0,rule={},target='code',page=0,issuesOnly=false;
  let previewUrl='',busy=false,jobId='',refreshTimer;
  function refreshPresets(name='') {
    const select=get('presets');
    select.replaceChildren(new Option('브랜드 규칙 불러오기',''));
    for (const p of presets) select.add(new Option(p.name,p.name));
    select.value=name;
    show('remove',!!name);
  }
  function savePresets(next,name) {
    try {localStorage.setItem(presetsKey,JSON.stringify(next))}
    catch {alertUser('이 브라우저에서 규칙을 저장할 수 없습니다.');return}
    presets=next;
    refreshPresets(name);
  }
  function activate(mode) {
    target=mode;
    for (const k of fields) {
      const label=k==='code'?'품번':'색상코드';
      const value=rule[k]?rule.sample.slice(...rule[k]):k==='code'?'필수':'선택 안 함';
      get(k).textContent=label+'  ·  '+value;
      get(k).setAttribute('aria-pressed',String(k===mode));
    }
    show('clear',!!rule.color);
    get('guide').textContent=mode==='code'?'파일명에서 품번을 드래그하세요.':
      mode==='color'?'색상코드가 있으면 드래그하세요. 없으면 이대로 진행하세요.':
      '범위를 바꾸려면 아래 항목을 선택하고 다시 드래그하세요.';
  }

  function draw() {
    const file=files[sample], text=stem(file.name), node=get('sample');
    const matches=rule.sample===text?rule:extract(rule,text).ranges;
    node.replaceChildren();
    let pos=0;
    for (const k of fields.filter(k=>matches[k]).sort((a,b)=>matches[a][0]-matches[b][0])) {
      const [a,b]=matches[k];
      node.append(text.slice(pos,a));
      const mark=document.createElement('mark');
      mark.className='fi-'+k+'-mark';
      mark.textContent=text.slice(a,b);node.append(mark);pos=b;
    }
    node.append(text.slice(pos));
    get('ext').textContent=file.name.slice(text.length);
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl=URL.createObjectURL(file);
    get('thumb').src=previewUrl;
    activate(target);
  }
  function stats() {
    const included=rows.filter(r=>r.keep), errors=rows.filter(invalid);
    const good=included.filter(r=>!invalid(r));
    const codes=new Set(good.map(r=>r.code.trim().toUpperCase()));
    const combinations=new Set(good.map(r=>JSON.stringify(fields.map(k=>r[k].trim().toUpperCase()))));
    get('count').textContent=rule.code?
      codes.size+'개 품번 · '+combinations.size+'개 조합 · '+good.length+'장 포함 · '+(rows.length-good.length)+'장 제외':
      rows.length+'장';
    get('filter').textContent=issuesOnly?'전체 보기':'확인 필요 '+(rule.code?errors.length:0);
    get('filter').disabled=!issuesOnly && (!rule.code || !errors.length);
    get('filter').setAttribute('aria-pressed',String(issuesOnly));
    get('start').disabled=busy || !rule.code || !good.length || included.length!==good.length || codes.size>3000;
    if (codes.size>3000) alertUser('한 작업에 품번을 3,000개까지 넣을 수 있습니다.');
  }

  function render() {
    const list=issuesOnly?rows.filter(invalid):rows;
    const pages=Math.max(1,Math.ceil(list.length/perPage));
    page=Math.min(Math.max(page,0),pages-1);
    get('page').textContent=(page+1)+' / '+pages;
    get('prev').disabled=!page;get('next').disabled=page>=pages-1;
    const table=get('rows');
    table.replaceChildren();
    for (const row of list.slice(page*perPage,(page+1)*perPage)) {
      const tr=table.insertRow(), check=document.createElement('input');
      check.type='checkbox';check.checked=row.keep;check.disabled=!rule.code;
      check.setAttribute('aria-label',row.file.name+' 포함');
      tr.insertCell().append(check);
      const file=document.createElement('button');
      file.className='text-button';file.textContent=row.file.name;file.title=row.file.webkitRelativePath||row.file.name;
      file.onclick=()=>{
        sample=row.index;
        if (!rule.code) rule={sample:stem(row.file.name)};
        draw();render();
      };
      tr.insertCell().append(file);
      for (const k of fields) {
        const input=document.createElement('input');
        input.type='text';input.value=row[k];input.placeholder='—';input.maxLength=80;input.disabled=!rule.code;
        input.setAttribute('aria-label',row.file.name+(k==='code'?' 품번':' 색상코드'));
        input.oninput=()=>{
          row[k]=input.value;row.edited=true;row.issue='';
          check.checked=row.keep=!invalid(row);
          update();stats();
        };
        tr.insertCell().append(input);
      }
      const status=tr.insertCell();
      function update() {
        const error=rule.code?invalid(row):'';
        status.textContent=!rule.code?'대기':error || (!row.keep?'제외':row.edited?'직접 수정':'적용');
        tr.classList.toggle('fi-issue',!!error);
        tr.classList.toggle('fi-excluded',!!rule.code && !row.keep && !error);
        tr.classList.toggle('fi-current',sample===row.index);
      }
      check.onchange=()=>{row.keep=check.checked;update();stats()};
      update();
    }
    stats();
  }

  function rebuild() {
    alertUser('');
    rows=files.map((file,index)=>{
      const row={file,index,...extract(rule,stem(file.name))};
      row.keep=!invalid(row);
      return row;
    });
    issuesOnly=false;page=0;
    draw();render();
  }

  function selectRange() {
    const selection=window.getSelection(), node=get('sample');
    if (!selection.rangeCount || selection.isCollapsed || busy) return;
    const range=selection.getRangeAt(0);
    if (!range.intersectsNode(node)) return;
    if (!node.contains(range.startContainer)) range.setStart(node,0);
    if (!node.contains(range.endContainer)) range.setEnd(node,node.childNodes.length);
    const prefix=range.cloneRange();
    prefix.selectNodeContents(node);prefix.setEnd(range.startContainer,range.startOffset);
    let start=prefix.toString().length,end=start+range.toString().length;
    const name=stem(files[sample].name);
    // Exclude accidental delimiter selections at either edge.
    while (start<end && /[\s_.()-]/.test(name[start])) start++;
    while (end>start && /[\s_.()-]/.test(name[end-1])) end--;
    if (start===end) return;
    const k=target||'code', other=k==='code'?'color':'code';
    const prev=name===rule.sample?rule:extract(rule,name).ranges;
    if (overlap([start,end],prev[other])) {
      alertUser('품번과 색상코드 범위가 겹칩니다. 수정할 항목을 선택하고 다시 드래그하세요.');return;
    }
    rule={sample:name,[k]:[start,end],[other]:prev[other]||null};
    selection.removeAllRanges();
    target=!rule.code?'code':rule.color?null:'color';
    refreshPresets();rebuild();
  }
  get('sample').addEventListener('mousedown',()=>{
    document.addEventListener('mouseup',selectRange,{once:true});
  });
  get('sample').addEventListener('keyup',e=>{if (e.key==='Shift') selectRange()});
  for (const k of fields) get(k).onclick=()=>activate(k);
  get('reset').onclick=()=>{
    rule={sample:stem(files[sample].name)};target='code';refreshPresets();rebuild();
  };
  get('clear').onclick=()=>{rule.color=null;target='color';refreshPresets();rebuild()};
  get('filter').onclick=()=>{issuesOnly=!issuesOnly;page=0;render()};
  get('prev').onclick=()=>{page--;render()};
  get('next').onclick=()=>{page++;render()};

  get('presets').onchange=()=>{
    const stored=presets.find(p=>p.name===get('presets').value);
    if (!stored) {get('reset').click();return}
    rule={...stored.rule};target=rule.color?null:'color';
    const compatible=files.findIndex(file=>!extract(rule,stem(file.name)).issue);
    if (compatible>=0) sample=compatible;
    show('remove',true);rebuild();
    if (compatible<0) alertUser('이 규칙과 일치하는 파일이 없습니다. 범위를 다시 지정하세요.');
  };
  get('save').onclick=()=>{
    if (!rule.code) {alertUser('먼저 품번을 드래그해 주세요.');return}
    const name=prompt('다음에도 사용할 브랜드 규칙 이름',get('presets').value||get('directory').textContent)?.trim();
    if (!name) return;
    if (presets.some(p=>p.name===name) && !confirm('같은 이름의 규칙을 바꿀까요?')) return;
    savePresets([...presets.filter(p=>p.name!==name),{name,rule:{...rule}}],name);
  };
  get('remove').onclick=()=>{
    const name=get('presets').value;
    if (name && confirm(name+' 규칙을 삭제할까요?')) savePresets(presets.filter(p=>p.name!==name),'');
  };
  get('choose').onclick=get('browse').onclick=()=>get('files').click();
  get('files').onchange=()=>{
    const all=Array.from(get('files').files);
    get('files').value='';
    const images=all.filter(f=>/\.(jpe?g|jfif|png|webp|bmp|tiff?)$/i.test(f.name) && !f.name.startsWith('._'));
    if (!images.length) {alertUser('선택한 폴더에 JPG, PNG, WebP, BMP, TIFF 사진이 없습니다.');return}
    files=images.sort((a,b)=>collator.compare(a.name,b.name));
    get('directory').textContent=files[0].webkitRelativePath?.split('/')[0]||'내 사진';
    show('empty',false);show('work',true);sample=0;
    get('reset').click();
    if (all.length>images.length) alertUser('이미지 형식이 아닌 파일 '+(all.length-images.length)+'개를 건너뛰었습니다.');
  };

  function action(label,fn,primary=false) {
    const button=document.createElement('button');
    button.textContent=label;button.onclick=run(fn);
    if (primary) button.className='primary';
    return button;
  }
  function link(label,path) {
    const anchor=document.createElement('a');
    anchor.className='primary';anchor.textContent=label;
    anchor.href=path;anchor.download='';
    return anchor;
  }
  async function refreshResult() {
    clearTimeout(refreshTimer);
    const id=jobId,base='/api/jobs/'+id;
    if (!id) return;
    try {
      const job=await api(base);
      if (jobId!==id) return;
      const result=get('result'), actions=el('div',undefined,'fi-actions');
      const running=['running','saving','stopping','paused','pausing'].includes(job.state);
      const label=running?(job.state==='saving'?job.stage:job.stage+' · '+job.done+' / '+job.total):
        job.state==='error'?job.stage:job.name+' · '+(job.mapping_finalized?job.count+'행':job.stage)+(job.failed?' · 실패 '+job.failed+'건':'');
      actions.append(action('실행 모니터',()=>openJob(id,'monitor')));
      if ((!running || job.folder_editable) && job.success) {
        actions.append(action('사진 제외',()=>openPhotoTool(id,'photos')),
                       action('색상 매핑 · AM',()=>openMapping(id)));
        if (job.mapping_finalized) actions.append(link('엑셀 + 이미지 ZIP',base+'/images-zip'));
      }
      result.replaceChildren(el('span',label),actions);
      show('result',true);
      if (running) refreshTimer=setTimeout(refreshResult,1000);
    } catch(e) {
      if (jobId!==id) return;
      alertUser(e.message);
      refreshTimer=setTimeout(refreshResult,4000);
    }
  }
  window.refreshFolderResult=()=>{if (!busy && jobId) refreshResult()};
  function upload(payload) {
    return new Promise((resolve,reject)=>{
      const xhr=new XMLHttpRequest();
      xhr.open('POST','/api/folder-import');
      xhr.setRequestHeader('X-Portal-Token',window.PORTAL_TOKEN);
      xhr.responseType='json';
      xhr.upload.onprogress=e=>{
        if (e.lengthComputable) get('start').textContent='내 PC에서 읽는 중 · '+Math.floor(e.loaded/e.total*100)+'%';
      };
      xhr.onerror=()=>reject(Error('사진을 읽지 못했습니다. 폴더와 프로그램 연결을 확인하세요.'));
      xhr.onload=()=>xhr.status===200 && xhr.response?.id ? resolve(xhr.response.id) :
        reject(Error(xhr.response?.error||'사진을 불러오지 못했습니다.'));
      xhr.send(payload);
    });
  }
  get('start').onclick=async()=>{
    const selected=rows.filter(r=>r.keep);
    if (busy || !selected.length || selected.some(invalid)) return;
    if (rows.length!==selected.length && !confirm((rows.length-selected.length)+'장을 제외하고 '+selected.length+'장으로 생성할까요?')) return;
    const manifest={name:get('directory').textContent+' · 로컬 이미지',split:get('split').checked,
      rows:selected.map(r=>({code:r.code,color:r.color,name:r.file.name,size:r.file.size}))};
    const payload=new Blob([JSON.stringify(manifest)+'\n',...selected.map(r=>r.file)],{type:'application/octet-stream'});
    busy=true;get('work').inert=true;get('choose').disabled=true;
    alertUser('');stats();
    try {
      jobId=await upload(payload);
      await refreshResult();
      if (S.page==='folder') get('result').scrollIntoView({block:'center'});
    } catch(e) {alertUser(e.message)}
    finally {
      get('work').inert=false;get('choose').disabled=false;
      get('start').textContent='엑셀과 이미지 만들기';busy=false;stats();
    }
  };
  refreshPresets();
})();
