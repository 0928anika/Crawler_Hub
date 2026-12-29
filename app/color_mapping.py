"""Per-user manual color assignment; raw URL rows remain immutable."""
import hashlib
import html
import json
from copy import deepcopy
from schema import field_for, preview, output_headers, sanitized_html
from detail_store import excel_detail, registration_layout, verified_original_image_url
from storage import atomic_json
from color_palette import normalize_palette
import local_images
import folder_import
import am_requests
import photo_exclusion
import automatic_photo_review


DETAIL_OPTION_ID='__detail__'

def manual_detail(job):return job.brand.get('mapping_detail_mode')=='manual_ordered'

def reserved_detail(color):return color.get('id')==DETAIL_OPTION_ID or str(color.get('color_name') or color.get('label') or '').replace(' ','')=='상세페이지'

def key(value):
    return hashlib.sha256(str(value).encode('utf-8')).hexdigest()[:24]



def fashionplus_review(job):
    return job.brand.get('id')=='fashionplus_item' and any(field in job.selected for field in ('main_image','additional_images'))


def is_manual(job):
    return (job.brand.get('mapping_mode')=='manual' and any(f in job.selected for f in ('main_image','additional_images'))) or automatic_photo_review.enabled(job) or fashionplus_review(job)


def needs_color_mapping(job,view):
    if not view or automatic_photo_review.enabled(job):return False
    return any(not g.get('automatic_only') for g in view['groups']) or bool(view.get('deleted_groups'))


def uses_mapping_results(job):
    # Until the first saved exclusion automatic jobs keep their normal sheets,
    # logging, and export path. Loading a gallery alone must not change them.
    return is_manual(job) and (not automatic_photo_review.enabled(job) or bool(read_state(job).get('photo_review_confirmed')))


def is_hybrid(job):
    return is_manual(job) and (bool(job.brand.get('hybrid_mapping')) or automatic_photo_review.enabled(job) or fashionplus_review(job))


def automatic_items(job):
    if not is_hybrid(job):return []
    if fashionplus_review(job):return []
    items=successful_items(job)
    if job.brand.get('id')=='fila_official':
        return [item for item in items if not automatic_photo_review.image_urls(item) and not automatic_photo_review.detail_urls(item)]
    if automatic_photo_review.enabled(job):return [item for item in items if not automatic_photo_review.review_urls(job,item)]
    pending={str(item['code']).strip().upper() for item in items if item.get('unmapped')}
    return [item for item in items if not item.get('unmapped') and str(item['code']).strip().upper() not in pending]


def successful_items(job):
    completed={str(q['id']) for q in job.queue if q['status']=='SUCCESS'}
    return kept_items(job,[item for item in job.items if str(item.get('task_id')) in completed])


def source_groups(job):
    groups={}
    for item in successful_items(job):
        raw=item.get('unmapped')
        if not raw:continue
        code=str(item['code']).strip().upper()
        gid=key(code);group=groups.setdefault(gid,dict(id=gid,code=code,name=item['name'],colors=[],images=[]))
        if job.brand.get('id')=='local_image_folder':group['folder_import']=True
        for color in raw['colors']:
            if manual_detail(job) and reserved_detail(color):continue
            match=next((c for c in group['colors'] if same_color(c,color)),None)
            if match:
                if not match['color_code'] and color['color_code']:match['color_code']=color['color_code']
                if not match['color_name'] and color['color_name']:match['color_name']=color['color_name']
                match['label']=color_label(match)
                if 'size' in color:
                    match['size']=','.join(dict.fromkeys(s for text in (match.get('size',''),color['size']) for s in text.split(',') if s))
            else:group['colors'].append(dict(color))
        iid=key(raw['image_url'])
        if not any(image['id']==iid for image in group['images']):
            image=dict(id=iid,url=raw['image_url'],item_id=item['id'])
            if raw.get('preassigned_color_id') and not raw.get('asset_path'):
                suggested=next((c for c in raw['colors'] if c['id']==raw['preassigned_color_id']),None)
                match=next((c for c in group['colors'] if suggested and same_color(c,suggested)),None)
                image.update(preassigned_color_id=match['id'] if match else None,mapping_evidence=raw.get('mapping_evidence',''))
            if raw.get('review_required'):group['review_required']=True
            if raw.get('asset_path'):
                suggested=next((c for c in raw['colors'] if c['id']==raw.get('preassigned_color_id')),None)
                match=next((c for c in group['colors'] if suggested and same_color(c,suggested)),None)
                image.update(url=local_images.preview_url(job,raw['asset_path']),asset_path=raw['asset_path'],preassigned_color_id=match['id'] if match else None,mapping_evidence=raw.get('mapping_evidence',''))
                if group.get('folder_import'):image['source_index']=raw.get('source_index')
                if raw.get('detail_asset_path'):image['detail_asset_path']=raw['detail_asset_path']
            group['images'].append(image)
        elif raw.get('preassigned_color_id') and raw.get('review_required'):
            image=next(i for i in group['images'] if i['id']==iid)
            suggested=next((c for c in raw['colors'] if c['id']==raw['preassigned_color_id']),None)
            match=next((c for c in group['colors'] if suggested and same_color(c,suggested)),None)
            ids=image.setdefault('preassigned_color_ids',[image['preassigned_color_id']] if image.get('preassigned_color_id') else [])
            if match and match['id'] not in ids:ids.append(match['id'])
            group['review_required']=True
    if automatic_photo_review.enabled(job):
        for group in automatic_photo_review.groups(successful_items(job),job=job):groups[group['id']]=group
    if is_hybrid(job) and not automatic_photo_review.enabled(job):
        # Include existing official mappings only for product codes that need review.
        for item in successful_items(job):
            if item.get('unmapped'):continue
            group=groups.get(key(str(item['code']).strip().upper()))
            if group is None and fashionplus_review(job):
                code=str(item['code']).strip().upper()
                group=groups.setdefault(key(code),dict(id=key(code),code=code,name=item['name'],colors=[],images=[]))
            if group is None:continue
            raw=item.get('raw',{})
            def value(label):return next((str(v or '') for h,v in raw.items() if h.replace(' ','')==label),'')
            color=normalize_palette([dict(color_name=value('색상명') or item.get('color',''),color_code=value('색상코드'))])[0]
            match=next((c for c in group['colors'] if same_color(c,color)),None)
            if match is None:group['colors'].append(color);match=color
            for header,url_string in raw.items():
                full_photos=fashionplus_review(job) and header.replace(' ','')=='전체상품사진'
                if (field_for(header) not in ('main_image','additional_images') and not full_photos) or not url_string:continue
                for url in str(url_string).splitlines() if full_photos else str(url_string).split(','):
                    url=url.strip()
                    if not url:continue
                    iid=key(url);photo=next((i for i in group['images'] if i['id']==iid),None)
                    if photo is None:
                        photo=dict(id=iid,url=url,item_id=item['id']);group['images'].append(photo)
                    photo.setdefault('preassigned_color_ids',[])
                    if match['id'] not in photo['preassigned_color_ids']:photo['preassigned_color_ids'].append(match['id'])
                    photo.update(preassigned_color_id=match['id'],mapping_evidence='공식 색상 자동 연결 결과')
            group['review_required']=True
        if job.brand.get('mapping_image_order')=='source':
            order={str(item['id']):index for index,item in enumerate(successful_items(job))}
            for group in groups.values():group['images'].sort(key=lambda i:order.get(str(i['item_id']),len(order)))
        else:
            for group in groups.values():group['images'].sort(key=lambda i:not bool(i.get('preassigned_color_id')))
    return list(groups.values())


def color_label(color):
    name= color.get('color_name','');code=color.get('color_code','')
    return name+' ('+code+')' if name and code else name or code


def same_color(a,b):
    ac=str(a.get('color_code','')).casefold();bc=str(b.get('color_code','')).casefold()
    an=str(a.get('color_name','')).casefold();bn=str(b.get('color_name','')).casefold()
    return (bool(ac and bc) and ac==bc) or (bool(an and bn) and an==bn and (not ac or not bc or ac==bc))


def read_state(job):
    path=job.dir/'color_mapping.json'
    if not path.exists():return dict(revision=0,groups={},finalized=False)
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (ValueError,OSError):raise ValueError('색상 매핑 저장 파일을 읽을 수 없습니다. 파일을 확인하세요.')


def kept_items(job,items):
    deleted=read_state(job).get('deleted_groups',{})
    return [item for item in items if key(str(item.get('code','')).strip().upper()) not in deleted]


def view_stamp(job):
    # Real jobs increment revision on row edits. File replacement captures
    # mapping saves, option edits, resets, deletions and external reloads.
    if not hasattr(job,'revision'):return None
    automatic_photo_review.refresh_view_cache(job)
    path=job.dir/'color_mapping.json'
    try:
        stat=path.stat();mapping=(stat.st_mtime_ns,stat.st_ctime_ns,stat.st_size)
    except FileNotFoundError:mapping=None
    return (job.revision,len(job.items),tuple((q['id'],q['status']) for q in job.queue),
            tuple(job.selected),mapping)


def snapshot(job, *, groups=None, state=None):
    if groups is not None or state is not None:return _snapshot(job,groups=groups,state=state)
    stamp=view_stamp(job);cached=getattr(job,'_mapping_view_cache',None)
    if stamp is not None and cached is not None and cached[0]==stamp:return deepcopy(cached[1])
    result=_snapshot(job)
    if stamp is not None:job._mapping_view_cache=(stamp,deepcopy(result))
    return result


def filter_excluded_photos(group, excluded):
    """Hide only options that lost their last assigned photo, keeping the source reversible."""
    removed=[i for i in group['images'] if photo_exclusion.photo_key(group,i) in excluded]
    if not removed:return []
    group['excluded_urls']=[i['url'] for i in removed]
    removed_ids={i['id'] for i in removed}
    group['images']=[i for i in group['images'] if i['id'] not in removed_ids]
    kept={cid for i in group['images'] for cid in i['assigned_colors']}
    lost={cid for i in removed for cid in i['assigned_colors']}-kept
    # Preserve initial assignments if another option is edited before restoration.
    group['excluded_assignments']={i['id']:i['assigned_colors'] for i in removed if i['assigned_colors']}
    group['excluded_confirmed']=[cid for cid in group['confirmed'] if cid in lost]
    omitted=[c for c in group['colors'] if c['id'] in lost]
    group['colors']=[c for c in group['colors'] if c['id'] not in lost]
    group['original_colors']=[c for c in group['original_colors'] if c['id'] not in lost]
    group['confirmed']=[cid for cid in group['confirmed'] if cid not in lost]
    return omitted


def _snapshot(job, *, groups=None, state=None):
    if not is_manual(job):raise ValueError('색상 자동 매핑 작업에는 수동 매핑이 필요하지 않습니다.')
    groups=source_groups(job) if groups is None else groups
    state=read_state(job) if state is None else state
    fingerprint=key(json.dumps(groups,ensure_ascii=False,sort_keys=True))
    reviewing=bool(state.get('photo_review_confirmed'))
    excluded=set(state.get('photo_excluded',())) if reviewing else set()
    # Hybrid crawlers may emit whole, already-linked SKUs alongside manual candidates.
    # Include those in trash only, without invalidating the manual catalog signature.
    if (reviewing or state.get('photo_catalog')) and is_hybrid(job) and not automatic_photo_review.enabled(job):
        for automatic in automatic_photo_review.groups(automatic_items(job)):
            automatic['automatic_only']=True
            groups.append(automatic)
    total=done=0
    omitted_codes=[];omitted_colors={};active=[]
    for group in groups:
        saved=state.get('groups',{}).get(group['id'],{})
        legacy_signature=key(json.dumps({'colors':[c['id'] for c in group['colors']],'images':[i['id'] for i in group['images']]},sort_keys=True))
        group['signature']=key(json.dumps([i['id'] for i in group['images']]))
        group['original_colors']=[dict(c) for c in group['colors']]
        group['am_options']=deepcopy((state.get('am_requests') or {}).get('products',{}).get(am_requests.code_key(group['code']),[]))
        if manual_detail(job):group['am_options']=[c for c in group['am_options'] if not reserved_detail(c)]
        group['am_mode']=state.get('am_requests') is not None
        group['option_sources']=deepcopy(saved.get('option_sources',{}))
        # 매핑 화면에서 직접 추가한 사진(URL·파일). 서명에는 넣지 않아 기존 저장 선택이 유지됨.
        for added in saved.get('added_images',[]):
            if any(i['id']==added['id'] for i in group['images']):continue
            image=dict(added,added=True,item_id=group['images'][0]['item_id'] if group['images'] else added.get('item_id'))
            if added.get('asset_path'):image['url']=local_images.preview_url(job,added['asset_path'])
            group['images'].append(image)
        for color in saved.get('added_colors',[]):
            if not any(c['id']==color['id'] for c in group['colors']):group['colors'].append(dict(color,manual=True))
        group['colors']=[c for c in group['colors'] if c['id'] not in saved.get('hidden_colors',[]) and not (manual_detail(job) and reserved_detail(c))]
        # The signature and persisted assignments always refer to the unfiltered
        # gallery. Exclusion is a reversible view, independent of click order.
        group['photo_only']=bool(automatic_photo_review.enabled(job) or group.get('automatic_only') or (
            not manual_detail(job) and not saved and group['images'] and
            all(i.get('preassigned_color_id') or i.get('preassigned_color_ids') for i in group['images']) and
            all(any(c['id'] in i.get('preassigned_color_ids',[i.get('preassigned_color_id')]) for i in group['images']) for c in group['colors'])))
        valid_colors={c['id'] for c in group['colors']};valid_images={i['id'] for i in group['images']}
        assignments={iid:[cid for cid in (value if isinstance(value,list) else [value]) if cid in valid_colors] for iid,value in saved.get('assignments',{}).items() if iid in valid_images}
        signature_matches=saved.get('image_signature')==group['signature'] or saved.get('signature')==legacy_signature
        confirmed=[cid for cid in saved.get('confirmed',[]) if cid in valid_colors] if signature_matches else []
        initial=group['id'] not in state.get('groups',{})
        if initial or (group.get('review_required') and not saved.get('all_photos')):
            for image in group['images']:
                ids=[cid for cid in image.get('preassigned_color_ids',[image.get('preassigned_color_id')]) if cid in valid_colors]
                if ids and image['id'] not in assignments:assignments[image['id']]=ids
            if initial:confirmed=[] if group.get('review_required') else sorted({cid for ids in assignments.values() for cid in ids})
        for image in group['images']:
            image['assigned_colors']=assignments.get(image['id'],[])
            image['assigned_to']=next(iter(image['assigned_colors']),None)
        confirmed=[cid for cid in confirmed if any(cid in ids for ids in assignments.values())]
        # A fully deselected option can be omitted in the legacy photo-only
        # workflow. Never confirm an option that was waiting for a user choice.
        if reviewing and (group['photo_only'] or (signature_matches and valid_colors.issubset(saved.get('confirmed',[])))):
            confirmed=sorted(valid_colors)
        group['confirmed']=confirmed
        if excluded:
            omitted=filter_excluded_photos(group,excluded)
            if group.get('excluded_urls') and (not group['images'] or (omitted and not group['colors'])):
                omitted_codes.append(group['code'])
                continue
            if omitted:omitted_colors[group['code']]=omitted
            valid_colors={c['id'] for c in group['colors']}
            valid_images={i['id'] for i in group['images']}
            confirmed=group['confirmed']
        active.append(group)
        # Brands marked mapping_image_order=source keep the official cover first (gallery order).
        group['orders']={} if job.brand.get('mapping_image_order')=='source' else {cid:[iid for iid in ids if iid in valid_images and cid in assignments.get(iid,[])]
                         for cid,ids in saved.get('orders',{}).items() if cid in valid_colors}
        if saved.get('hidden_colors'):
            hidden=set(saved['hidden_colors'])
            group['hidden_options']=[]
            for color in group['original_colors']+saved.get('added_colors',[]):
                cid=color['id']
                if cid not in hidden:continue
                ids=[i['id'] for i in group['images'] if cid in saved.get('assignments',{}).get(i['id'],[])]
                order=[] if job.brand.get('mapping_image_order')=='source' else saved.get('orders',{}).get(cid,[])
                group['hidden_options'].append(dict(color=color,image_ids=list(dict.fromkeys([i for i in order if i in ids]+ids)),
                    confirmed=bool(ids and signature_matches and cid in saved.get('confirmed',[]))))
        group['complete']=len(confirmed)==len(valid_colors)
        if manual_detail(job) and not reviewing and ('detail_page' in job.selected or saved.get('detail_confirmed')):
            selected=list(dict.fromkeys(i for i in saved.get('detail_selected',[]) if i in valid_images))
            ready=bool(signature_matches and saved.get('detail_confirmed') and selected)
            group['detail']=dict(id=DETAIL_OPTION_ID,label='상세페이지',selected=selected,confirmed=ready,locked=True)
            group['complete']=group['complete'] and ready
            total+=1;done+=int(ready)
        total+=len(valid_colors);done+=len(confirmed)
    groups=active
    finalized=bool(state.get('finalized') and state.get('fingerprint')==fingerprint and (groups or omitted_codes or state.get('deleted_groups')) and all(g['complete'] for g in groups))
    passive_automatic=bool(automatic_photo_review.enabled(job) and not state.get('groups') and not state.get('photo_review_confirmed'))
    if is_hybrid(job) and not groups and automatic_items(job):finalized=True
    if passive_automatic or (automatic_photo_review.enabled(job) and reviewing and state.get('finalized')):finalized=True
    excluded=[dict(code=q['code'],status=q['status'],error=q.get('error','')) for q in job.queue if q['status']!='SUCCESS']
    return dict(passive_automatic=passive_automatic,photo_review_confirmed=bool(state.get('photo_review_confirmed')),revision=state.get('revision',0),image_order='source' if job.brand.get('mapping_image_order')=='source' else 'click',groups=groups,total_colors=total,saved_colors=done,excluded_tasks=excluded,image_mode=job.brand.get('image_mode','url'),
                omitted_codes=omitted_codes,omitted_colors=omitted_colors,
                deleted_groups=list(state.get('deleted_groups',{}).values()),finalized=finalized,fingerprint=fingerprint,am_import=state.get('am_requests'),unassigned=sum(not i['assigned_to'] and i['id'] not in (g.get('detail') or {}).get('selected',[]) for g in groups for i in g['images']))


def initial_saved(group):
    assignments={i['id']:list(i['assigned_colors']) for i in group['images'] if i.get('assigned_colors')}
    assignments.update(group.get('excluded_assignments',{}))
    confirmed=list(group['confirmed'])+group.get('excluded_confirmed',[])
    return dict(assignments=assignments,confirmed=confirmed,image_signature=group['signature'],all_photos=True)


def save_color(job,data):
    return save_colors(job,dict(data,entries=[data]),compact=False)


def apply_option_edits(job, state, groups, edits):
    """Apply each changed palette once, resolving temporary IDs before assigning photos."""
    aliases={}
    seen=set()
    for edit in edits:
        gid=edit.get('group_id')
        if not isinstance(gid,str) or gid not in groups or gid in seen:
            raise ValueError('변경한 옵션의 품번을 확인하세요.')
        seen.add(gid)
        group=groups[gid]
        if edit.get('delete_product'):
            state.setdefault('deleted_groups',{})[gid]={k:group[k] for k in ('id','code','name')}
            del groups[gid]
            continue
        colors=edit.get('colors')
        if not isinstance(colors,list):raise ValueError('변경한 옵션 목록을 확인하세요.')
        saved=state.setdefault('groups',{}).setdefault(gid,initial_saved(group))
        if edit.get('reset'):
            if group.get('am_mode'):
                configure_options(saved,group,[dict(source='am',id=c['id']) for c in group['am_options']])
            else:
                saved.update(hidden_colors=[],added_colors=[],option_sources={})
        known={c['id']:c for c in group['original_colors']+saved.get('added_colors',[])}
        selected={}
        for row in colors:
            if not isinstance(row,dict) or not isinstance(row.get('id'),str):raise ValueError('색상 옵션을 확인하세요.')
            cid=row['id']
            if cid.startswith('new-'):
                name,code=row.get('color_name',''),row.get('color_code','')
                if not isinstance(name,str) or not isinstance(code,str) or max(len(name),len(code))>80:
                    raise ValueError('색상명·코드는 각각 80자 이하로 입력하세요.')
                color=normalize_palette([dict(color_name=name,color_code=code)])[0]
                if (gid,cid) in aliases or any(same_color(c,color) for c in selected.values()):
                    raise ValueError('같은 색상 옵션이 이미 있습니다.')
                previous=next((c for c in known.values() if same_color(c,color)),None)
                if previous:color=previous
                else:
                    saved.setdefault('added_colors',[]).append(color)
                    known[color['id']]=color
                aliases[gid,cid]=color['id']
            else:
                color=known.get(cid)
            if not color or color['id'] in selected or (manual_detail(job) and reserved_detail(color)):
                raise ValueError('중복되거나 잘못된 색상 옵션입니다.')
            selected[color['id']]=color
        # Keep photo-excluded options recoverable when photos are restored later.
        visible={c['id'] for c in group['colors']}
        if edit.get('reset'):visible.update(c['id'] for c in (group['am_options'] if group.get('am_mode') else group['original_colors']))
        saved['hidden_colors']=sorted((set(saved.get('hidden_colors',[])) | visible)-set(selected))
        group['colors']=list(selected.values())
    return aliases


def save_colors(job,data, *, compact=True):
    """Validate all option edits and selections before committing a single revision."""
    if job.state in ('running','pausing','paused','stopping','saving'):raise ValueError('수집을 완료하거나 중지한 뒤 매핑하세요.')
    entries=data.get('entries',[])
    edits=data.get('option_edits',[])
    if not isinstance(entries,list) or not isinstance(edits,list) or not (entries or edits) or any(not isinstance(row,dict) for row in entries+edits):
        raise ValueError('저장할 옵션 목록이 필요합니다.')
    with job.data_lock:
        view=snapshot(job);state=read_state(job)
        if data.get('expected_revision')!=view['revision'] or state.get('revision',0)!=view['revision']:raise ValueError('다른 창에서 매핑이 변경되었습니다. 매핑 화면을 다시 열어주세요.')
        by_id={g['id']:g for g in view['groups']}
        aliases=apply_option_edits(job,state,by_id,edits)
        seen=set()
        for data in entries:
            gid,cid=data.get('group_id'),data.get('color_id')
            if not isinstance(gid,str) or not isinstance(cid,str):raise ValueError('품번과 색상 옵션을 확인하세요.')
            group=by_id.get(gid)
            if not group:raise ValueError('품번을 찾을 수 없습니다.')
            color=aliases.get((gid,cid),cid)
            if (gid,color) in seen:raise ValueError('같은 옵션을 중복 저장할 수 없습니다.')
            seen.add((gid,color))
            if color==DETAIL_OPTION_ID:
                if not manual_detail(job) or view.get('photo_review_confirmed'):raise ValueError('상세페이지 수동 매핑 작업이 아닙니다.')
                selected=data.get('image_ids');valid={i['id'] for i in group['images']}
                if not isinstance(selected,list) or not selected or any(i not in valid for i in selected):raise ValueError('상세페이지에 넣을 현재 품번의 사진을 최소 1장 선택하세요.')
                saved=state.setdefault('groups',{}).setdefault(group['id'],initial_saved(group))
                saved.update(detail_selected=list(dict.fromkeys(selected)),detail_confirmed=True,image_signature=group['signature'])
                continue
            reference=next((c for c in group['original_colors'] if c['id']==color),None) if group.get('am_mode') else None
            if color not in {c['id'] for c in group['colors']} and not reference:raise ValueError('잘못된 색상입니다.')
            selected=data.get('image_ids')
            valid_images={image['id'] for image in group['images']}
            if not isinstance(selected,list) or any(i not in valid_images for i in selected):raise ValueError('현재 품번의 사진만 선택할 수 있습니다.')
            if not selected:raise ValueError('사진을 최소 1장 선택한 뒤 저장하세요. 사용하지 않는 색상은 옵션을 삭제하세요.')
            saved=state.setdefault('groups',{}).setdefault(group['id'],initial_saved(group))
            if group.get('review_required') and not saved.get('all_photos'):
                saved.update(initial_saved(group))
            if reference:
                saved['hidden_colors']=[cid for cid in saved.get('hidden_colors',[]) if cid!=color]
            saved['all_photos']=True
            assignments=saved['assignments'];confirmed=set(saved['confirmed'])
            # Each color owns its selection independently; legacy scalar values migrate here.
            assignments={iid:[cid for cid in (value if isinstance(value,list) else [value]) if cid!=color] for iid,value in assignments.items()}
            for iid in selected:assignments.setdefault(iid,[]).append(color)
            saved['assignments']={iid:ids for iid,ids in assignments.items() if ids}
            # Click order decides the final rows: 1st = main image, then additional images.
            saved.setdefault('orders',{})[color]=list(dict.fromkeys(selected))
            confirmed.add(color);saved['confirmed']=sorted(confirmed);saved['image_signature']=group['signature']
        state.update(revision=view['revision']+1,finalized=False,fingerprint=view['fingerprint'])
        atomic_json(job.dir/'color_mapping.json',state)
        # Structural edits may hide a whole product or restore previous options.
        if edits:return snapshot(job)
        # Reuse the cached raw palette/photo catalog, not all raw result HTML rows.
        groups=[]
        for group in view['groups']:
            base={k:group[k] for k in ('id','code','name')}
            base['colors']=group['original_colors']
            base['images']=[{k:v for k,v in image.items() if k not in ('assigned_to','assigned_colors')} for image in group['images'] if not image.get('added')]
            if 'review_required' in group:base['review_required']=group['review_required']
            groups.append(base)
        result=snapshot(job,state=state) if state.get('photo_review_confirmed') else snapshot(job,groups=groups,state=state)
        stamp=view_stamp(job)
        if stamp is not None:job._mapping_view_cache=(stamp,deepcopy(result))
        if not compact:return result
        changed={row['group_id'] for row in entries}
        return {k:result[k] for k in ('revision','saved_colors','total_colors','finalized','unassigned','fingerprint')} | dict(groups=[g for g in result['groups'] if g['id'] in changed])


def edit_options(job,data):
    if job.state in ('running','pausing','paused','stopping','saving'):raise ValueError('수집을 마친 뒤 옵션을 수정하세요.')
    with job.data_lock:
        view=snapshot(job);state=read_state(job)
        if data.get('expected_revision')!=view['revision']:raise ValueError('다른 창에서 매핑이 변경되었습니다. 다시 열어주세요.')
        group=next((g for g in view['groups'] if g['id']==data.get('group_id')),None)
        if not group:raise ValueError('품번을 찾을 수 없습니다.')
        saved=state.setdefault('groups',{}).setdefault(group['id'],initial_saved(group))
        action=data.get('action');active=None;transfers={}
        if manual_detail(job) and data.get('color_id')==DETAIL_OPTION_ID:raise ValueError('상세페이지 옵션은 삭제하거나 변경할 수 없습니다.')
        if action=='delete-product':
            state.setdefault('deleted_groups',{})[group['id']]=dict(id=group['id'],code=group['code'],name=group['name'])
        elif action=='add':
            name=data.get('color_name','');code=data.get('color_code','')
            if not isinstance(name,str) or not isinstance(code,str) or max(len(name),len(code))>80:raise ValueError('색상명·코드는 각각 80자 이하로 입력하세요.')
            color=normalize_palette([dict(color_name=name,color_code=code)])[0]
            if manual_detail(job) and reserved_detail(color):raise ValueError('상세페이지 옵션은 항상 맨 앞에 고정되어 있습니다.')
            if any(same_color(c,color) for c in group['colors']):raise ValueError('같은 색상 옵션이 이미 있습니다.')
            previous=next((c for c in group['original_colors']+saved.get('added_colors',[]) if same_color(c,color)),None)
            if previous:
                saved['hidden_colors']=[cid for cid in saved.get('hidden_colors',[]) if cid!=previous['id']];active=previous['id']
            else:saved.setdefault('added_colors',[]).append(color);active=color['id']
        elif action=='delete':
            if data.get('color_id') not in {c['id'] for c in group['colors']}:raise ValueError('삭제할 색상이 없습니다.')
            saved['hidden_colors']=list(set(saved.get('hidden_colors',[])+[data['color_id']]))
        elif action=='delete-unsaved':
            pending=[c['id'] for c in group['colors'] if c['id'] not in group['confirmed']]
            if not pending:raise ValueError('삭제할 미저장 옵션이 없습니다.')
            saved['hidden_colors']=sorted(set(saved.get('hidden_colors',[])+pending))
        elif action=='configure':
            transfers=configure_options(saved,group,data.get('entries'))
        elif action=='reset':
            if group.get('am_mode'):configure_options(saved,group,[dict(source='am',id=c['id']) for c in group['am_options']])
            else:saved['hidden_colors']=[];saved['added_colors']=[];saved['option_sources']={}
        else:raise ValueError('지원하지 않는 옵션 작업입니다.')
        state.update(revision=view['revision']+1,finalized=False,fingerprint=view['fingerprint'])
        atomic_json(job.dir/'color_mapping.json',state)
    job.checkpoint()
    result=snapshot(job);result['active_color']=active
    if action=='configure':result['option_transfers']=transfers
    return result


def selected_detail(job,group):
    selected=(group.get('detail') or {}).get('selected',[])
    images={i['id']:i for i in group['images']}
    return registration_layout(''.join('<img src="'+html.escape(verified_original_image_url(images[i]['url']) if job.brand.get('id')=='fashionplus_integrated' else images[i]['url'],quote=True)+'" alt="상품 상세">' for i in selected if i in images))


MAX_ADDED_IMAGE=20*1024*1024


def fetch_image(url):
    """이미지 저장 브랜드: 직접 추가한 URL을 내려받아 로컬 후보로 저장."""
    from urllib.request import Request,urlopen
    from urllib.error import URLError
    try:
        with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36','Accept':'image/*,*/*;q=0.8'}),timeout=20) as response:
            data=response.read(MAX_ADDED_IMAGE+1)
    except (URLError,OSError,ValueError) as exc:raise ValueError('사진 URL을 열 수 없습니다: '+str(getattr(exc,'reason',exc)))
    if len(data)>MAX_ADDED_IMAGE:raise ValueError('사진 용량이 20MB를 넘습니다.')
    return data


def prepare_added_image(job,data):
    """URL 또는 업로드 파일 → 매핑 사진 1장(dict). 네트워크·디스크 작업이라 잠금 밖에서 실행."""
    import base64,binascii
    from urllib.parse import urlsplit
    url=str(data.get('url') or '').strip();upload=data.get('file')
    if bool(url)==bool(upload):raise ValueError('사진 URL 또는 이미지 파일 중 하나를 넣어주세요.')
    local=local_images.enabled(job)
    if url:
        parts=urlsplit(url)
        if job.brand.get('mapping_detail_mode')=='reviewed_gallery' and not local_images.wing_image_url_allowed(url):
            raise ValueError('이미지 URL이 200자를 초과하여 추가할 수 없습니다.')
        if parts.scheme not in ('http','https') or not parts.hostname or parts.username or parts.password or len(url)>2000:raise ValueError('http(s)로 시작하는 공개 이미지 URL을 넣어주세요.')
        if not local:
            from crawler_rules import check_public_image
            checked=check_public_image(url,timeout=15,retries=1)
            if checked['status']!='accessible':raise ValueError('이미지 URL 확인 실패: '+', '.join(checked['reasons'] or ['열 수 없음']))
            return dict(id=key(url),url=url,source='url',width=checked['width'],height=checked['height'])
        raw=fetch_image(url);label=url
    else:
        if not local:raise ValueError('이 브랜드는 결과 엑셀에 이미지 URL을 넣는 방식이라 파일은 추가할 수 없습니다. 공개 이미지 URL을 넣어주세요.')
        if not isinstance(upload,dict) or not isinstance(upload.get('data'),str):raise ValueError('이미지 파일을 다시 선택해주세요.')
        encoded=upload['data'].split(',',1)[-1]
        if len(encoded)>MAX_ADDED_IMAGE*4//3+8:raise ValueError('사진 용량이 20MB를 넘습니다.')
        try:raw=base64.b64decode(encoded,validate=True)
        except (ValueError,binascii.Error):raise ValueError('이미지 파일을 읽을 수 없습니다.')
        label=str(upload.get('name') or '업로드 파일')[:120]
    try:target=local_images.save_candidate(job.dir/'images'/'manual',raw,0,metadata='manual:'+label)
    except ValueError:raise
    except Exception as exc:raise ValueError('이미지 파일이 아니거나 열 수 없습니다: '+label) from exc
    relative='images/manual/'+target.relative_to((job.dir/'images'/'manual').resolve()).as_posix()
    return dict(id=key('local:'+relative),url='local:'+relative,asset_path=relative,source='url' if url else 'file',label=label)


def edit_images(job,data):
    """품번별 사진 직접 추가(URL·파일) / 직접 추가한 사진 삭제."""
    if job.state in ('running','pausing','paused','stopping','saving'):raise ValueError('수집을 마친 뒤 사진을 추가하세요.')
    action=data.get('action')
    if action not in ('add','delete'):raise ValueError('지원하지 않는 사진 작업입니다.')
    entry=prepare_added_image(job,data) if action=='add' else None
    with job.data_lock:
        view=snapshot(job);state=read_state(job)
        if data.get('expected_revision')!=view['revision']:raise ValueError('다른 창에서 매핑이 변경되었습니다. 다시 열어주세요.')
        group=next((g for g in view['groups'] if g['id']==data.get('group_id')),None)
        if not group:raise ValueError('품번을 찾을 수 없습니다.')
        saved=state.setdefault('groups',{}).setdefault(group['id'],initial_saved(group))
        added=saved.setdefault('added_images',[])
        if action=='add':
            if any(i['id']==entry['id'] for i in group['images']):raise ValueError('이미 이 품번에 있는 사진입니다.')
            entry['item_id']=group['images'][0]['item_id'] if group['images'] else None
            if entry['item_id'] is None:raise ValueError('이 품번의 수집 결과가 없어 사진을 붙일 수 없습니다.')
            added.append(entry)
        else:
            iid=data.get('image_id')
            if not any(i['id']==iid for i in added):raise ValueError('직접 추가한 사진만 삭제할 수 있습니다.')
            saved['added_images']=[i for i in added if i['id']!=iid]
            saved['assignments']={k:v for k,v in saved.get('assignments',{}).items() if k!=iid}
            saved['orders']={cid:[i for i in ids if i!=iid] for cid,ids in saved.get('orders',{}).items()}
        state.update(revision=view['revision']+1,finalized=False,fingerprint=view['fingerprint'])
        atomic_json(job.dir/'color_mapping.json',state)
    job.checkpoint()
    result=snapshot(job)
    if entry:result['added_image']=entry['id']
    return result


def shared_detail(job,group,items=None):
    """The same collected site detail for every color, across all product links."""
    collected=[];legacy=[];seen=set();modern=False
    for item in successful_items(job) if items is None else items:
        if str(item.get('code','')).strip().upper()!=group['code']:continue
        info=item.get('unmapped') or {}
        if info.get('detail_mode')=='site_shared' or (fashionplus_review(job) and not info):
            modern=True
            markup=next((v for h,v in item['raw'].items() if field_for(h)=='detail_page' and v),'')
            if markup and key(markup) not in seen:collected.append(markup);seen.add(key(markup))
        else:
            markup=info.get('shared_detail_html','')
            if markup and key(markup) not in seen:legacy.append(markup);seen.add(key(markup))
    if modern:return ''.join(collected+legacy)
    # Old jobs did not collect the full site detail: keep all available colors'
    # gallery pictures and their original common notices/size tables.
    return ''.join('<img src="'+html.escape(i['url'],quote=True)+'">' for i in group['images'])+''.join(legacy)


def detail_preview(job,group_id):
    """Use the retained gallery for reviewed composites, and the source for other jobs."""
    from detail_information import original_markup
    view=snapshot(job)
    group=next((g for g in view['groups'] if g['id']==group_id),None)
    if group is None:raise ValueError('매핑할 품번을 찾을 수 없습니다.')
    code=group['code']
    items=[item for item in successful_items(job) if str(item.get('code','')).strip().upper()==code]
    if group.get('folder_import'):
        markup=''.join('<img alt="폴더 사진" src="'+html.escape(i['url'],quote=True)+'">' for i in group['images'])
        return dict(code=code,name=group['name'],html=markup,notice='색상 확인용 폴더 사진입니다. 결과를 저장하면 선택한 사진을 품번별로 모아 모든 색상에 같은 상세이미지를 사용합니다.',product_url='')
    link=first_product_link(job,code,items)
    markup=''
    if 'detail_page' not in job.selected:
        notice='이 작업에서는 상세페이지 수집을 선택하지 않았습니다.'
    elif view.get('photo_review_confirmed') and job.brand.get('mapping_detail_mode')=='reviewed_gallery':
        markup=sanitized_html(registration_layout(photo_exclusion.rebuild_detail(job,group,items)))
        notice='사진 제외하기에서 남긴 사진과 상품 정보로 구성한 공통 상세페이지입니다.'
    else:
        entry=local_images.detail_entry(job,code) if local_images.enabled(job) else None
        if entry:
            url=local_images.preview_url(job,entry['asset_path'])
            markup='<img src="'+html.escape(url,quote=True)+'" alt="수집된 상세이미지">'
        else:
            # One copy per distinct source, even when every gallery row repeats it.
            sources=dict.fromkeys(original_markup(item) for item in items)
            markup=''.join(sanitized_html(source) for source in sources if source)
        if markup:
            notice='수집 당시의 원본 상세페이지입니다. 최종 결과가 아닙니다.'
        else:
            notice='저장된 원본 상세페이지가 없습니다.'
            if link:notice+=' 상품 원본에서 확인해 주세요.'
    return dict(code=code,name=group['name'],html=markup,notice=notice,product_url=link)


def result_headers(job):
    if job.brand.get('id')=='local_image_folder':return list(job.brand['output_headers'])
    headers=list(job.brand.get('output_headers',[]))
    for item in job.items:
        for header in item['raw']:
            if header not in headers:headers.append(header)
    headers=output_headers(headers,job.selected)
    prefix=[h for h in job.brand.get('export_prefix_headers',[]) if h in headers]
    return prefix+[h for h in headers if h not in prefix]


def first_product_link(job,code,items=None):
    for item in successful_items(job) if items is None else items:
        if str(item.get('code','')).strip().upper()!=code:continue
        link=item.get('normalized',{}).get('product_url') or item.get('source_url')
        if not link:link=next((v for h,v in item['raw'].items() if field_for(h)=='product_url' and v),'')
        if link:return link
    return ''


def final_items(job,view,*,on_group=None,rebuilding=False):
    if view.get('passive_automatic'):
        return photo_exclusion.limit_items(job,deepcopy(successful_items(job)))
    by_id={item['id']:item for item in job.items};result=deepcopy(automatic_items(job))
    if view.get('photo_review_confirmed'):
        rebuilt={g['code'] for g in view['groups']} | set(view.get('omitted_codes',()))
        result=[i for i in result if str(i['code']).strip().upper() not in rebuilt]
    headers=result_headers(job)
    count=local_images.additional_count(job)
    local_plan=local_images.plan(view,job.selected,count) if local_images.enabled(job) else None
    # Use published files when reopening old results. A new save always builds fresh assets.
    reviewed=bool(view.get('photo_review_confirmed') and 'detail_page' in job.selected)
    state=read_state(job) if local_plan is not None and not rebuilding else {}
    file_export=state.get('file_export') if state.get('finalized') and (reviewed or job.brand.get('id')==folder_import.ID) else None
    saved_details=folder_import.exported_details(file_export) if file_export else None
    grouped={}
    for item in successful_items(job):grouped.setdefault(str(item.get('code','')).strip().upper(),[]).append(item)
    lookups={}
    primary_listing = job.brand.get('mapping_detail_mode') == 'primary_listing' and not automatic_photo_review.enabled(job)
    for index,group in enumerate(view['groups'],1):
        if on_group:on_group(index,group['code'])
        group_items=grouped.get(group['code'],[])
        first_link=first_product_link(job,group['code'],group_items)
        detail=None
        compact,overflow='',False
        if group.get('folder_import'):
            if saved_details is None:detail=folder_import.composite(job,group)
        elif reviewed:
            if local_plan is None:
                compact,overflow=excel_detail(photo_exclusion.rebuild_detail(job,group,group_items,lookups=lookups))
            elif saved_details is None:
                detail=photo_exclusion.local_detail_entry(job,group,group_items)
        elif 'detail_page' in job.selected:
            if local_plan is not None:
                detail=local_images.detail_entry(job,group['code'])
            elif job.brand.get('mapping_detail_mode')=='reviewed_gallery':
                # A user can skip exclusion. In that case only their explicit
                # selections across colors are approved for the shared detail.
                chosen=dict(group,images=[i for i in group['images'] if i.get('assigned_colors')])
                compact,overflow=excel_detail(photo_exclusion.rebuild_detail(job,chosen,group_items))
            elif not primary_listing and not automatic_photo_review.enabled(job) and job.brand.get('mapping_detail_mode')!='selected_images_with_tail':
                compact,overflow=excel_detail(selected_detail(job,group) if manual_detail(job) else shared_detail(job,group,group_items))
        if overflow:raise ValueError(group['code']+': 공통 상세 HTML이 셀 한도를 초과합니다.')
        for color in group['colors']:
            images=local_images.ordered_images(group,color['id'])
            if not images:continue  # Explicitly saved empty colors are omitted.
            base=(automatic_photo_review.source_item(group_items,color) if automatic_photo_review.enabled(job) else None) or by_id[images[0]['item_id']]
            if saved_details is not None:
                detail_key=local_images.token(group['code']) if file_export.get('detail_scope')=='product' else local_images.image_base(group,color)
                detail=saved_details[detail_key]
            if detail:
                compact=detail['filename']
            elif reviewed:
                # Already built above, independently of this color's cover and additional slots.
                pass
            elif primary_listing and 'detail_page' in job.selected:
                # Hybrid listings may already have a verified color and their own detail.
                markup=shared_detail(job,group,[base]) if base.get('unmapped') else next(
                    (v for h,v in base['raw'].items() if field_for(h)=='detail_page' and v),'')
                compact,overflow=excel_detail(markup)
                if overflow:raise ValueError(group['code']+': 판매자 상세 HTML이 셀 한도를 초과합니다.')
            elif automatic_photo_review.enabled(job) and 'detail_page' in job.selected:
                compact,overflow=excel_detail(automatic_photo_review.detail(group,color,images,group_items,job=job))
                if overflow:raise ValueError(group['code']+': 사진 제외 후 상세 HTML이 셀 한도를 초과합니다.')
            elif job.brand.get('mapping_detail_mode')=='selected_images_with_tail' and 'detail_page' in job.selected:
                selected_urls=list(dict.fromkeys(i['url'] for i in images))
                tail_items=group_items
                if job.brand.get('mapping_tail_scope')=='color':
                    tail_items=[item for item in group_items if any(same_color(c,color) for c in (item.get('unmapped') or {}).get('colors',[]))]
                    if not tail_items:tail_items=[by_id[i['item_id']] for i in images]
                markup='<div style="width:100%;max-width:780px;margin:0 auto;text-align:center">'+''.join('<img src="'+html.escape(url,quote=True)+'" alt="상품 사진" style="display:block;width:100%;height:auto;margin:0 auto">' for url in selected_urls)+shared_detail(job,group,tail_items)+'</div>'
                compact,overflow=excel_detail(markup)
                if overflow:raise ValueError(group['code']+': 선택 사진 상세 HTML이 셀 한도를 초과합니다.')

            record={}
            for header,value in base['raw'].items():
                field=field_for(header)
                if field not in ('color','main_image','additional_images','detail_page'):record[header]=value
            record.update({'품번':group['code'],'상품명':group['name'],'색상':(color['color_name']+color['color_code'] if job.brand.get('color_label_format')=='name_code' else color['color_name'] or color['color_code']),
                           '색상명':color['color_name'],'색상코드':color['color_code']})
            if primary_listing:
                record['상품명'] = base['name']
            else:
                for header in headers:
                    if field_for(header) is not None:continue
                    values=[]
                    for image in images:
                        value=by_id[image['item_id']]['raw'].get(header)
                        if value is not None and value!='' and value not in values:values.append(value)
                    record[header]=values[0] if len(values)==1 else '\n'.join(str(v) for v in values) if values else None
            if color.get('uncoded'):record.update(색상='',색상명='',색상코드='')
            entries=local_plan[(group['id'],color['id'])] if local_plan is not None else None
            urls=[e['filename'] for e in entries] if entries is not None else [i['url'] for i in images]
            include_first = 'main_image' not in job.selected and (entries is not None or job.brand.get('additional_only_from_first'))
            extras=urls[:count] if include_first else urls[1:count+1] or urls[:1]
            if entries is None and job.brand.get('export_all_additional_images'):extras=(urls[1:] if 'main_image' in job.selected else urls) or urls[:1]
            extras=extras[:9]
            if photo_exclusion.requires_five_extras(job):extras=((urls[1:] if 'main_image' in job.selected else urls) or urls[:1])[:5]
            while len(extras)<5:extras.append(extras[-1])
            values=[]
            for header in headers:
                field=field_for(header)
                value=record.get(header,record.get(next((h for h in record if field_for(h)==field),'')))
                if field=='main_image':value=urls[0]
                elif field=='product_url':value=base['source_url'] if primary_listing else first_link
                elif field=='additional_images':value=','.join(extras)
                elif field=='detail_page':value=compact
                elif field=='size' and 'size' in job.selected and 'size' in color:
                    source_color = next((c for c in base['unmapped']['colors'] if same_color(c,color)), {}) if primary_listing and base.get('unmapped') else color
                    value = source_color.get('size', value)
                values.append(value)
            item=preview(headers,values,job.selected,allow_empty_product_name=bool(getattr(job,'brand',{}).get('allow_empty_product_name',False)),prepared_detail=(compact,overflow))
            if group.get('folder_import'):item['missing']=[]  # Local photos require neither a store link nor a color.
            if entries is not None:
                folder=state.get('file_export',{}).get('folder') if state.get('finalized') else None
                role_layout=folder and state.get('file_export',{}).get('layout')=='roles-v1'
                paths={e['filename']:folder+('/대표이미지/' if role_layout else '/')+e['filename'] if folder else e['asset_path'] for e in entries}
                extra_paths={e['filename']:folder+('/추가이미지/' if role_layout else '/')+e['filename'] if folder else e['asset_path'] for e in entries}
                local_images.decorate(job,item,urls[0] if 'main_image' in job.selected else '',extras if 'additional_images' in job.selected else [],paths,extra_paths)
            if detail:
                exported=state.get('file_export',{}).get('folder') if state.get('finalized') else None
                markup=[]
                for part in detail.get('parts',[detail]):
                    relative=exported+'/상세이미지/'+part['filename'] if exported else part['asset_path']
                    local_images.decorate_detail(job,item,relative,part['filename'])
                    markup.append(item['html'])
                item['html']=''.join(markup)
                item['detail_image_file']=detail['filename']
            item.update(id=str(len(result)),index=len(result),task_id=base.get('task_id'),raw=dict(zip(headers,values)))
            result.append(item)
    if automatic_photo_review.enabled(job):return photo_exclusion.limit_items(job,automatic_photo_review.project_rows(job,result,headers))
    return photo_exclusion.limit_items(job,merge_hybrid(job,result,headers) if is_hybrid(job) else result)


def merge_hybrid(job,items,headers):
    """Keep official rows and add manually chosen shots to the same color once."""
    result=[];positions={}
    def identity(item):
        raw=item['raw']
        code=next((v for h,v in raw.items() if field_for(h)=='product_code'),'')
        color=next((v for h,v in raw.items() if h.replace(' ','')=='색상코드'),'')
        if not color:color=next((v for h,v in raw.items() if field_for(h)=='color'),'')
        return str(code).strip().upper(),str(color).strip().casefold()
    def photos(item):
        raw=item['raw'];urls=[]
        for role in ('main_image','additional_images'):
            for h,v in raw.items():
                if field_for(h)!=role or not v:continue
                for url in str(v).split(','):
                    if url and url not in urls:urls.append(url)
        return urls
    for item in items:
        signature=identity(item)
        if signature not in positions:
            positions[signature]=len(result);result.append(item);continue
        index=positions[signature];base=result[index];urls=photos(base)
        urls.extend(u for u in photos(item) if u not in urls)
        raw=dict(base['raw'])
        if urls:
            extras=urls[1:6] or urls[:1]
            while len(extras)<5:extras.append(extras[-1])
            for h in headers:
                if field_for(h)=='main_image':raw[h]=urls[0]
                elif field_for(h)=='additional_images':raw[h]=','.join(extras)
        values=[raw.get(h) for h in headers]
        merged=preview(headers,values,job.selected,allow_empty_product_name=bool(job.brand.get('allow_empty_product_name',False)))
        merged.update(task_id=base.get('task_id'),raw=raw);result[index]=merged
    for index,item in enumerate(result):item.update(id=str(index),index=index)
    return result


def finalize(job,data):
    if job.state in ('running','pausing','paused','stopping','saving'):raise ValueError('수집 중에는 매핑을 완료할 수 없습니다.')
    with job.save_lock,job.data_lock:
        view=snapshot(job)
        if data.get('expected_revision')!=view['revision']:raise ValueError('매핑이 변경되었습니다. 다시 확인하세요.')
        if not view['groups'] and not view.get('deleted_groups') and not view.get('omitted_codes'):raise ValueError('매핑할 수집 성공 품번이 없습니다. 실패·미완료 품번은 결과에서 제외됩니다.')
        if not all(g['complete'] for g in view['groups']):raise ValueError('상세페이지와 색상 선택을 모두 저장하세요. 사진을 최소 1장 선택하고 사용하지 않는 색상은 삭제하세요.' if manual_detail(job) else '수집에 성공한 품번의 색상 선택을 모두 저장하세요. 모든 색상에 사진을 최소 1장 선택하세요. 사용하지 않는 색상은 옵션을 삭제하세요.')
        def report(index,code):
            job._mapping_finish_progress=dict(stage='building',index=index,total=len(view['groups']),code=code)
        try:
            rows=final_items(job,view,on_group=report,rebuilding=True)
            job._mapping_finish_progress=dict(stage='saving')
            previous=read_state(job);state=dict(previous,finalized=True,color_finalized=True,fingerprint=view['fingerprint'],revision=view['revision']+1)
            if local_images.enabled(job):state['file_export']=local_images.prepare_export(job,view,state['revision'])
            atomic_json(job.dir/'color_mapping.json',state)
            try:
                # The workbook and review use the validated rows. Local file
                # previews need the newly committed export directory instead.
                stamp=view_stamp(job)
                if stamp is not None and not local_images.enabled(job):
                    job._mapping_result_cache=(stamp,rows)
                job.save();job.checkpoint()
            except Exception:
                job._mapping_result_cache=None
                atomic_json(job.dir/'color_mapping.json',previous);raise
        finally:
            job._mapping_finish_progress=None
    return snapshot(job)


def visible_items(job):
    stamp=view_stamp(job);cached=getattr(job,'_mapping_result_cache',None)
    if stamp is not None and cached is not None and cached[0]==stamp:return photo_exclusion.limit_items(job,deepcopy(cached[1]))
    result=photo_exclusion.limit_items(job,_visible_items(job))
    if stamp is not None:job._mapping_result_cache=(stamp,deepcopy(result))
    return result


def _visible_items(job):
    if not uses_mapping_results(job):return job.items
    view=snapshot(job)
    if view['finalized']:return final_items(job,view)
    if job.brand.get('group_manual_pending'):
        rows=grouped_pending_items(job)
        if is_hybrid(job):
            rows=pending_items(job,automatic_items(job))+rows
            rows.sort(key=lambda row:int(row['id']))
        return rows
    return pending_items(job,kept_items(job,job.items))


def pending_items(job,items):
    state=read_state(job)
    if not state.get('photo_review_confirmed'):return items
    excluded=set(state.get('photo_excluded',[]))
    if not excluded:return items
    view=snapshot(job)
    omitted=set(view['omitted_codes'])
    result=[]
    for item in items:
        code=str(item['code']).strip().upper()
        if code in omitted:continue
        info=item.get('unmapped')
        if info and key(code)+':'+key(info.get('image_url','')) in excluded:continue
        if not info and code in view['omitted_colors']:
            color=automatic_photo_review.palette(item)
            if any(automatic_photo_review.same_color(c,color) for c in view['omitted_colors'][code]):continue
        result.append(item)
    return result


def grouped_pending_items(job):
    """Optional one-row preview/export per model; keep original photo rows for mapping."""
    headers=result_headers(job);by_id={item['id']:item for item in job.items};result=[]
    view=snapshot(job)
    for group in view['groups']:
        if not group['images'] or group.get('automatic_only'):continue
        base=by_id[group['images'][0]['item_id']];raw=dict(base['raw'])
        urls=[image['url'] for image in group['images']]
        for header in headers:
            field=field_for(header)
            if field=='color':raw[header]=','.join(c['label'] for c in group['colors'])
            elif field=='main_image':raw[header]=urls[0]
            elif field=='additional_images':raw[header]=','.join(urls[1:6] if 'main_image' in job.selected else urls[:5])
            elif field=='detail_page' and view.get('photo_review_confirmed') and job.brand.get('mapping_detail_mode')=='reviewed_gallery':
                raw[header]=photo_exclusion.rebuild_detail(job,group,[base])
            elif field=='product_url':raw[header]=first_product_link(job,group['code'])
        values=[raw.get(h) for h in headers]
        item=preview(headers,values,job.selected,allow_empty_product_name=bool(job.brand.get('allow_empty_product_name',False)))
        item.update(id=base['id'],index=len(result),task_id=base.get('task_id'),raw=dict(zip(headers,values)))
        result.append(item)
    return result


def export_sheet(job):
    return photo_exclusion.limit_sheet(job,_export_sheet(job))


def _export_sheet(job):
    view=snapshot(job)
    if view['finalized']:
        rows=visible_items(job);headers=result_headers(job)
        return [headers]+[[item['raw'].get(h) for h in headers] for item in rows]
    if automatic_photo_review.enabled(job):
        # Opening trash does not change the old automatic export or add a
        # mapping-status column. Only a confirmed review rebuilds its rows.
        headers=result_headers(job)
        items=visible_items(job) if read_state(job).get('photo_review_confirmed') else kept_items(job,job.items)
        return [headers]+[[item['raw'].get(h) for h in headers] for item in items]
    if job.brand.get('group_manual_pending'):
        headers=result_headers(job)
        return [headers]+[[item['raw'].get(h) for h in headers] for item in visible_items(job)]
    if is_hybrid(job):
        headers=result_headers(job)+['매핑상태']
        return [headers]+[[item['raw'].get(h) for h in headers[:-1]]+['색상 매핑 대기' if item.get('unmapped') else '공식 색상 자동 매핑 완료'] for item in pending_items(job,successful_items(job))]
    headers=['품번','상품명','색상 후보','상품 링크','이미지파일' if local_images.enabled(job) else '이미지URL','매핑상태']
    optional=[h for h in result_headers(job) if field_for(h) in ('size','price','regular_price','category','detail_page') or field_for(h) is None]
    headers+=optional;rows=[headers]
    for item in pending_items(job,kept_items(job,job.items)):
        info=item.get('unmapped')
        if info:rows.append([item['code'],item['name'],','.join(c['label'] for c in info['colors']),item.get('normalized',{}).get('product_url') or item.get('source_url',''),info['asset_path'].rsplit('/',1)[-1] if info.get('asset_path') else info['image_url'],'색상 매핑 대기']+[item['raw'].get(h) for h in optional])
    return rows


def configure_options(saved,group,entries):
    """Build only the chosen working palette; source palettes stay immutable."""
    if not isinstance(entries,list) or len(entries)>300:raise ValueError('품번별 작업 옵션은 최대 300개입니다.')
    catalog={'crawl':{c['id']:c for c in group['original_colors']},'am':{c['id']:c for c in group.get('am_options',[])},'current':{c['id']:c for c in group['colors']}}
    chosen={};sources={};transfers={};inherit={}
    for entry in entries:
        if not isinstance(entry,dict):raise ValueError('작업 옵션 형식이 올바르지 않습니다.')
        source=entry.get('source');original=catalog.get(source,{}).get(entry.get('id'))
        if not original:raise ValueError('현재 품번의 AM/수집 옵션만 선택할 수 있습니다.')
        if group.get('detail') and reserved_detail(original):continue
        ids={original['id']};color={k:original.get(k,'') for k in ('color_name','color_code')}
        if entry.get('linked_crawl_id'):raise ValueError('옵션 연결은 지원하지 않습니다.')
        if 'size' in original:color['size']=original['size']
        if max(len(color['color_name']),len(color['color_code']))>80:raise ValueError('옵션 이름/코드는 80자 이하로 입력하세요.')
        normalized=normalize_palette([color])[0];cid=normalized['id'];chosen[cid]=normalized
        inherit.setdefault(cid,set()).update(ids|{cid})
        sources[cid]=dict(source=source,origin_id=original['id'],linked_crawl_id=None)
    raw_ids=set(catalog['crawl']);added={c['id']:c for c in saved.get('added_colors',[])}
    for cid,color in chosen.items():
        if cid not in raw_ids:added[cid]=color
    saved['added_colors']=list(added.values());saved['hidden_colors']=sorted((raw_ids|set(added))-set(chosen));saved['option_sources']=sources
    assignments={iid:list(value) if isinstance(value,list) else [value] for iid,value in saved.get('assignments',{}).items()}
    confirmed=set(saved.get('confirmed',[]));active_confirmed=set(group['confirmed'])
    for cid,old_ids in inherit.items():
        for old in old_ids:transfers.setdefault(old,[]).append(cid)
        for iid,values in assignments.items():
            if old_ids.intersection(values) and cid not in values:values.append(cid)
        if old_ids.intersection(active_confirmed):confirmed.add(cid)
    saved.update(assignments=assignments,confirmed=sorted(confirmed),image_signature=group['signature'],all_photos=True)
    return transfers


def fashionplus_am_aliases(job,groups):
    """Connect captured Fashionplus IDs to SKU groups, without title guessing."""
    if not fashionplus_review(job):return {},[]
    from urllib.parse import urlsplit
    known={am_requests.code_key(g['code']) for g in groups};targets={}
    for item in successful_items(job):
        code=am_requests.code_key(item.get('code'))
        if code not in known:continue
        numbers=[]
        for header,value in (item.get('raw') or {}).items():
            label=am_requests.header_key(header)
            if label in ('상위품목ID','패션플러스품목번호','입력품목ID','하위품목ID'):numbers.append(str(value or '').strip())
            if field_for(header)=='product_url':
                parsed=urlsplit(str(value or ''));parts=parsed.path.strip('/').split('/')
                if parsed.hostname in ('www.fashionplus.co.kr','fashionplus.co.kr') and len(parts)==3 and parts[:2]==['goods','detail']:numbers.append(parts[2])
        for number in numbers:
            if number.isascii() and number.isdigit():targets.setdefault(number,set()).add(code)
    aliases={};ambiguous=[]
    for number,codes in targets.items():
        if len(codes)!=1 or (number in known and codes!={number}):ambiguous.append(number)
        else:aliases[number]=next(iter(codes))
    return aliases,ambiguous


def preview_am(job,data):
    with job.data_lock:
        groups=source_groups(job);known=[g['code'] for g in groups];aliases,ambiguous=fashionplus_am_aliases(job,groups)
    parsed=am_requests.parse_requests(data,known,code_aliases=aliases)
    if ambiguous:
        blocked=set(ambiguous)
        parsed['products']={k:v for k,v in parsed.get('products',{}).items() if k not in blocked}
        parsed['matched_codes']=[k for k in parsed.get('matched_codes',[]) if k not in blocked]
        parsed['unmatched_codes']=list(dict.fromkeys(parsed.get('unmatched_codes',[])+ambiguous))
        parsed['option_count']=sum(len(v) for v in parsed['products'].values())
        parsed['warnings']=parsed.get('warnings',[])+['여러 품번에 연결된 상품번호는 자동 연결하지 않았습니다: '+', '.join(ambiguous[:20])]
        parsed['warning_count']=parsed.get('warning_count',0)+1
    if manual_detail(job):
        for code,options in parsed.get('products',{}).items():parsed['products'][code]=[c for c in options if not reserved_detail(c)]
        parsed['products']={code:options for code,options in parsed.get('products',{}).items() if options}
        parsed['option_count']=sum(len(v) for v in parsed.get('products',{}).values())
    return parsed


def import_am(job,data):
    if job.state in ('running','pausing','paused','stopping','saving'):raise ValueError('수집을 마친 뒤 AM 요청을 불러오세요.')
    parsed=preview_am(job,data)
    if parsed['needs_columns']:raise ValueError('품번과 색상 열을 선택하고 다시 미리보기하세요.')
    if not parsed['products']:raise ValueError('인식된 AM 요청 옵션이 없습니다. 열과 입력 내용을 확인하세요.')
    if fashionplus_review(job) and not parsed.get('matched_codes'):raise ValueError('현재 패플 수집 결과와 일치하는 SKU/상위품목ID가 없습니다. AM 요청의 품번 열을 확인하세요. 기존 옵션은 변경하지 않았습니다.')
    with job.data_lock:
        view=snapshot(job);state=read_state(job)
        if data.get('expected_revision')!=view['revision']:raise ValueError('다른 창에서 매핑이 변경되었습니다. 다시 불러오세요.')
        state['am_requests']=parsed;applied=[];kept=[]
        for group in view['groups']:
            options=parsed['products'].get(am_requests.code_key(group['code']),[])
            group['am_options']=options
            saved=state.setdefault('groups',{}).setdefault(group['id'],initial_saved(group))
            configure_options(saved,group,[dict(source='am',id=c['id']) for c in options]);applied.append(group['code'])
        state.update(revision=view['revision']+1,finalized=False,fingerprint=view['fingerprint'])
        atomic_json(job.dir/'color_mapping.json',state)
    job.checkpoint();result=snapshot(job);result['am_applied']=applied;result['am_preserved']=kept
    return result
