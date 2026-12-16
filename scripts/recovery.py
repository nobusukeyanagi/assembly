#!/usr/bin/env python3
"""Date-scoped display recovery. The gate uses only local JSON and stdlib."""
from __future__ import annotations
import argparse
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
TZ=ZoneInfo('Asia/Tokyo')
SPORTS=('keirin','auto','soda')
GRADES={'keirin':{'GP','G1','G2','G3'},'auto':{'SG','特G1','G1','G2'},
        'soda':{'SG','PG1','G1','G2','G3'}}
SLOTS={'モーニング','デイ','ナイター','ミッドナイト'}
ALL=(*SPORTS,'mori','finals')
CLOCK=re.compile(r'^(?:[01]\d|2[0-3]):[0-5]\d$')
DAY=re.compile(r'^(?:初日|最終日|[1-9]\d*日目)$')
GRADE=re.compile(r'^(?:GP|SG|PG1|特G1|G[123]|F[12]|普通|一般)$')


def read(path):
    try:
        data=json.loads(Path(path).read_text(encoding='utf-8'))
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError,TypeError):return {}


def write(path,data):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    tmp.replace(path)


def race_numbers(item):
    numbers=item.get('races') or [item.get('race')]
    return {x for x in numbers if type(x) is int and 1<=x<=12}


def expected_finals(sections):
    return {(sport,r.get('name')) for sport in SPORTS
            for r in sections.get(sport,{}).get('items',[])
            if r.get('grade') in GRADES[sport] and r.get('day')=='最終日'}


def defects(snapshot,target):
    """A source outage alone is not a defect if independent evidence is complete."""
    iso=target.isoformat()
    if snapshot.get('date')!=iso:
        return {k:['対象日データ未更新'] for k in ALL}
    sections=snapshot.get('sections',{})
    gaps={}
    def add(key,reason):gaps.setdefault(key,[]).append(reason)
    for sport in SPORTS:
        section=sections.get(sport,{})
        if section.get('status') not in ('ok','cached','partial'):
            add(sport,'開催情報未確認')
        elif section.get('status') in ('cached','partial'):
            add(sport,'保存情報または部分取得')
        rows=section.get('items',[])
        providers=section.get('verification',{}).get('providers',{})
        if any(type(n) is int and n>len(rows) for n in providers.values()):
            add(sport,'情報源の開催場数と表示数が不一致')
        for row in rows:
            name=row.get('name') or '場名未確認'
            if not row.get('name'):add(sport,name)
            if not GRADE.fullmatch(str(row.get('grade'))):add(sport,name+' グレード')
            if not DAY.fullmatch(str(row.get('day'))):add(sport,name+' 日目')
            sources=set(row.get('confirmedBy',[]))
            # BOAT RACE official calendar uses absent slot for daytime;
            # unlike Keirin, it need not display a daytime icon.
            if row.get('timeType') not in SLOTS and (
                sport!='soda' or 'BOAT RACE公式' not in sources):
                add(sport,name+' 開催区分')
            if sport=='keirin' and not row.get('girls') and not (
                sources & {'KEIRIN.JP','KEIRIN HEX','CTC開催日程'}):
                add(sport,name+' ガールズ開催有無未確認')
    m=sections.get('mori',{})
    item=m.get('item') or {}
    if m.get('status')=='ok' and m.get('absenceVerified') is True and not item:
        pass
    elif m.get('status')=='cached' and m.get('absenceVerified') is True and not item:
        add('mori','保存済み不出走情報の再照合')
    elif item.get('type')!='today' or item.get('date')!=iso:
        add('mori','当日出走未確認')
        item={}
    else:
        if m.get('status')!='ok':add('mori','当日出走照合未完了')
        if not item.get('grade'):add('mori','グレード')
        if item.get('timeType') not in SLOTS:add('mori','開催区分')
        numbers=race_numbers(item)
        if not numbers:add('mori','出走R')
        if any(not CLOCK.fullmatch(str(item.get('startTimes',{}).get(str(n)))) for n in numbers):
            add('mori','発走時刻')
    f=snapshot.get('finals',{})
    cards=f.get('items',[])
    for sport,venue in sorted(expected_finals(sections)):
        if not any(x.get('sport')==sport and x.get('venue')==venue
                   and x.get('feature')!='mori' for x in cards):
            add('finals',sport+' '+str(venue)+' 決勝未確認')
    if item.get('type')=='today' and item.get('date')==iso:
        for n in sorted(race_numbers(item)):
            if not any(x.get('sport')=='auto' and x.get('venue')==item.get('name') and x.get('race')==n for x in cards):
                add('finals','森選手 '+str(n)+'R 出走表')
    for card in cards:
        label=str(card.get('venue'))+' '+str(card.get('race'))+'R'
        if not CLOCK.fullmatch(str(card.get('startTime'))):add('finals',label+' 発走時刻')
        riders=card.get('riders',[])
        minimum=6 if card.get('sport')=='soda' else 5
        if len(riders)<minimum or any(not x.get('name') for x in riders):
            add('finals',label+' 出走選手')
    if not f or f.get('status')=='error':add('finals','出走表取得状態未確認')
    return gaps


def forecast_due(root,now):
    """Check tomorrow before midnight even if the current board is complete.
    Recheck unpublished next-day racecards until their target-date evidence is complete.
    """
    if now.hour<17:return False
    target=now.date()+timedelta(days=1)
    reserve=read(root/'data'/'forecast'/(target.isoformat()+'.json'))
    if reserve.get('date')!=target.isoformat():return True
    gaps=defects(reserve,target)
    gaps={k:v for k,v in gaps.items() if k in (*SPORTS,'mori')}
    if not gaps:return False
    try:
        last=datetime.fromisoformat(reserve['createdAt'])
        return now-last>=timedelta(minutes=30)
    except (KeyError,TypeError,ValueError):return True


def plan(snapshot,state,now):
    gaps=defects(snapshot,now.date())
    if not gaps:return gaps,False
    iso=now.date().isoformat()
    if state.get('date')!=iso or state.get('gaps')!=gaps:
        return gaps,True
    try:
        first=datetime.fromisoformat(state['firstAt'])
        last=datetime.fromisoformat(state['lastAt'])
        delay=10 if now-first<timedelta(hours=1) else 30
        return gaps,now-last>=timedelta(minutes=delay)
    except (KeyError,ValueError,TypeError):return gaps,True


def keep_confirmed(old,new,target):
    """Retry is not allowed to replace an already verified same-day row
    with an empty response. Explicit newer conflicting facts still win."""
    import history_cache
    merged=history_cache.merge(old,new)
    if old.get('date')!=target.isoformat():return merged
    for sport in SPORTS:
        before=old.get('sections',{}).get(sport,{})
        after=merged.get('sections',{}).get(sport,{})
        prior={r.get('name'):r for r in before.get('items',[])}
        for row in after.get('items',[]):
            prev=prior.get(row.get('name'),{})
            # Require compatible known identity and no two-session ambiguity.
            if sport=='auto' and row.get('name') in ('川口','川口２'):continue
            if (row.get('grade') and prev.get('grade') and row['grade']!=prev['grade']):continue
            if (row.get('day') and prev.get('day') and not history_cache.matching_meeting(
                dict(row,grade=row.get('grade') or prev.get('grade')),prev)):continue
            for field,valid in (('grade',lambda x:bool(GRADE.fullmatch(str(x)))),
                                ('day',lambda x:bool(DAY.fullmatch(str(x)))),
                                ('timeType',lambda x:x in SLOTS)):
                evidence=prev.get('fieldSources',{}).get(field)
                if not valid(row.get(field)) and valid(prev.get(field)) and evidence:
                    row[field]=prev[field]
                    row.setdefault('fieldSources',{})[field]=evidence
                    after['status']='partial'
                    after.setdefault('verification',{}).setdefault('retryRetainedFields',[]).append({'venue':row['name'],'field':field})
        coverage=after.get('verification',{}).get('fieldCoverage')
        if isinstance(coverage,dict):
            coverage.update(grade=sum(bool(GRADE.fullmatch(str(x.get('grade')))) for x in after.get('items',[])),
                            day=sum(bool(DAY.fullmatch(str(x.get('day')))) for x in after.get('items',[])),
                            timeType=sum(x.get('timeType') in SLOTS for x in after.get('items',[])))
    before=old.get('sections',{}).get('mori',{})
    after=merged.get('sections',{}).get('mori',{})
    prior=before.get('item') or {}
    current=after.get('item') or {}
    if prior.get('date')==target.isoformat() and prior.get('type')=='today' and race_numbers(prior):
        if after.get('absenceVerified') is not True and (after.get('status')=='error' or not current or current.get('type')!='today'):
            merged['sections']['mori']={'status':'cached','items':[],'item':deepcopy(prior),'note':'再取得失敗・当日確認済み出走を保持'}
    # A retry for one section must not erase another already verified card.
    f=merged.get('finals',{})
    current_cards=f.get('items',[])
    keys={(r.get('sport'),r.get('venue'),r.get('race')):r for r in current_cards}
    expected=expected_finals(merged.get('sections',{}))
    m=merged.get('sections',{}).get('mori',{}).get('item') or {}
    for saved in old.get('finals',{}).get('items',[]):
        key=(saved.get('sport'),saved.get('venue'),saved.get('race'))
        relevant=((saved.get('sport'),saved.get('venue')) in expected and saved.get('feature')!='mori') or (
            saved.get('sport')=='auto' and m.get('type')=='today' and saved.get('venue')==m.get('name') and saved.get('race') in race_numbers(m))
        if not relevant:continue
        if (saved.get('feature')!='mori' and any(
            x.get('sport')==saved.get('sport') and x.get('venue')==saved.get('venue')
            and x.get('feature')!='mori' and x.get('race')!=saved.get('race')
            for x in current_cards)):continue
        if key not in keys and saved.get('riders'):
            current_cards.append(dict(saved,retainedFromSameDate=True))
            f['status']='partial'
        elif key in keys and not keys[key].get('startTime') and CLOCK.fullmatch(str(saved.get('startTime'))):
            keys[key]['startTime']=saved['startTime']
            keys[key]['retainedStartFromSameDate']=True
    if current_cards:
        priority=lambda x:0 if x.get('sport')=='keirin' else 2 if x.get('feature')=='mori' else 1 if x.get('sport')=='auto' else 3
        current_cards.sort(key=lambda x:(priority(x),x.get('startTime') or '99:99',x.get('venue',''),x.get('race',0)))
    if isinstance(f.get('verification'),dict):
        f['verification'].update(confirmedRaces=len(current_cards),
            moriRaces=sum(x.get('feature')=='mori' for x in current_cards),
            sodaRaces=sum(x.get('sport')=='soda' for x in current_cards))
    return merged


def run(root,now):
    import update
    snapshot=root/'data'/'today.json'
    state_path=root/'data'/'recovery-state.json'
    old=read(snapshot); state=read(state_path)
    gaps,due=plan(old,state,now)
    if not due:return False
    target=now.date()
    previous=update.load_same_date_evidence(target,snapshot,root)
    only=set(gaps) if old.get('date')==target.isoformat() else None
    update.FETCH_HEALTH.clear()
    result=update.collect(target,update.session(),previous,only=only)
    if isinstance(previous,dict):result=keep_confirmed(previous,result,target)
    override=root/'overrides'/(target.isoformat()+'.json')
    if override.exists():
        patch=read(override)
        result['sections'].update(patch.get('sections',{}))
        if 'finals' in patch:result['finals']=patch['finals']
        result['overridden']=True
    result['fetchHealth']=dict(update.FETCH_HEALTH)
    remaining=defects(result,target)
    result['recovery']={'attempted':gaps,'remaining':remaining}
    write(snapshot,result)
    first=state.get('firstAt') if state.get('date')==target.isoformat() and state.get('gaps')==gaps else now.isoformat()
    write(state_path,{'date':target.isoformat(),'gaps':remaining,'firstAt':first or now.isoformat(),
                      'lastAt':now.isoformat()})
    print('再取得:',json.dumps(gaps,ensure_ascii=False),'残存:',json.dumps(remaining,ensure_ascii=False))
    return True


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=('gate','run'))
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--normal',action='store_true')
    args=parser.parse_args()
    now=datetime.now(TZ)
    if args.action=='gate':
        due=True if args.normal else plan(read(args.root/'data'/'today.json'),read(args.root/'data'/'recovery-state.json'),now)[1]
        tomorrow=forecast_due(args.root,now) or (args.normal and not (args.root/'data'/'forecast'/((now.date()+timedelta(days=1)).isoformat()+'.json')).is_file())
        print('run='+('true' if due or tomorrow else 'false'))
        print('retry='+('false' if args.normal else 'true'))
        print('forecast='+('true' if tomorrow else 'false'))
    else:run(args.root,now)


if __name__=='__main__':main()
