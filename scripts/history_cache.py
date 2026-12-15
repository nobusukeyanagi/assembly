#!/usr/bin/env python3
"""Retain independently verified daily racing snapshots without cross-date guesses.

The archive is a private build input, not part of the published Pages assets.
Newer known fields win; old verified evidence only fills missing same-meeting
fields. Changes in track, grade or event day are never backfilled.
"""
from __future__ import annotations
import argparse
import copy
import json
import re
import meeting_order
from datetime import date
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def matching_meeting(current, prior):
    if current.get('name')!=prior.get('name') or not current.get('grade'):
        return False
    if current['grade']!=prior.get('grade'):return False
    a,b=current.get('day'),prior.get('day')
    if not a or not b:return False
    if a==b or {a,b}=={'初日','1日目'}:return True
    return ('最終日' in (a,b) and
            any(re.fullmatch(r'[2-9]\d*日目',str(v)) for v in (a,b)))



def retain_mori_evidence(prior,current):
    """Same-date evidence survives a transient outage, not fresh contradictions."""
    if not isinstance(prior,dict) or prior.get('date')!=current.get('date'):return
    old=prior.get('sections',{}).get('mori',{})
    sections=current.get('sections',{})
    new=sections.get('mori',{})
    if not isinstance(old,dict) or not isinstance(new,dict):return
    if new.get('item') or new.get('absenceVerified') is True:return
    if new.get('status') not in ('error','partial','cached'):return
    if old.get('status') not in ('ok','cached','partial'):return
    day=current.get('date')
    # Compare all named sessions, not just physical tracks.
    def meetings(data):
        auto=data.get('sections',{}).get('auto',{})
        return sorted((x.get('name') or '',x.get('day') or '',x.get('grade') or '')
                      for x in auto.get('items',[]) if isinstance(x,dict))
    before,after=meetings(prior),meetings(current)
    if not before or before!=after:return
    audit=old.get('verification',{})
    item=old.get('item') or {}
    if old.get('absenceVerified') is True and not item and audit.get('date')==day:
        if audit.get('scheduleComplete') is not True and audit.get('source')!='operator-confirmed':return
    elif item.get('type')=='today' and item.get('date')==day and item.get('races'):
        pass
    else:return
    saved=copy.deepcopy(old)
    saved['status']='cached'
    saved['note']='対象日・開催が一致する確認済み情報を保持（再照合継続）'
    saved['latestVerification']=copy.deepcopy(new.get('verification',{}))
    sections['mori']=saved


def merge(prior, current):
    """Return the best current snapshot with only provable older values retained."""
    latest=copy.deepcopy(current)
    if not isinstance(prior,dict) or not isinstance(current,dict):
        return latest
    if prior.get('date')!=current.get('date'):
        return latest
    previous_sections=prior.get('sections',{})
    sections=latest.get('sections',{})
    for sport in ('keirin','auto','soda'):
        before=previous_sections.get(sport,{})
        after=sections.get(sport,{})
        if not isinstance(after,dict) or not isinstance(before,dict):continue
        if after.get('status')=='error' and before.get('status') in ('ok','cached','partial'):
            sections[sport]=copy.deepcopy(before)
            sections[sport]['status']='cached'
            sections[sport]['recoveredFromArchive']=True
            continue
        if after.get('status') not in ('ok','cached','partial') or before.get('status') not in ('ok','cached','partial'):
            continue
        old={r.get('name'):r for r in before.get('items',[])
             if isinstance(r,dict) and r.get('name')}
        # If a normally comprehensive provider is unavailable, a secondary
        # source may return only part of the day's venues. Retain other venues
        # verified *earlier that exact same date*, without adding yesterday's
        # or inferred future race meetings. Never override a comprehensive
        # fresh listing, which may know of cancellations.
        comprehensive={'keirin':'KEIRIN.JP',
                       'auto':'WINTICKET指定月',
                       'soda':'BOAT RACE公式'}[sport]
        checked=after.setdefault('verification',{})
        providers=checked.get('providers',{})
        current_items=after.get('items',[])
        # Only auto has a known partial-coverage risk when WINTICKET fails.
        # Keirin and BOAT RACE have independent comprehensive calendars, so
        # don't resurrect absent venues on those sports from old snapshots.
        if (sport=='auto' and isinstance(providers,dict)
            and comprehensive not in providers and isinstance(current_items,list)):
            present={r.get('name') for r in current_items if isinstance(r,dict)}
            keep=[]
            for name,original in old.items():
                if name in present:continue
                # A newly verified local Kawaguchi calendar that identifies
                # a single session must not resurrect a stale second session
                # from that same calendar's older, less strict parser.
                local=checked.get('organizerConfirmed',{}).get('川口オート公式日程',[])
                if (name in ('川口','川口２') and local and name not in local
                    and set(original.get('confirmedBy',[]))=={'川口オート公式日程'}):
                    continue
                evidence=original.get('fieldSources')
                if not isinstance(evidence,dict):continue
                if not (evidence.get('grade') and evidence.get('day')
                        and isinstance(original.get('grade'),str)
                        and re.fullmatch(r'(?:GP|SG|PG1|特G1|G[123]|F[12]|普通|一般)',
                                         original['grade'])
                        and isinstance(original.get('day'),str)
                        and re.fullmatch(r'初日|最終日|[1-9]\d*日目',original['day'])):
                    continue
                row=copy.deepcopy(original)
                row['restoredFromEarlierFetch']=True
                current_items.append(row)
                keep.append(name)
            if keep:
                current_items[:]=meeting_order.sort_meetings(current_items,sport)
                checked['retainedVerifiedVenues']=keep
                after['status']='partial'
                checked.setdefault('fieldCoverage',{}).update({
                    'grade':sum(bool(r.get('grade')) for r in current_items),
                    'day':sum(bool(r.get('day')) for r in current_items),
                    'timeType':sum(r.get('timeType') in meeting_order.TIME_RANK
                                    and r.get('timeType') is not None
                                    for r in current_items),
                    'girlsDetected':sum(r.get('girls') is True for r in current_items)})
        restored=[]
        for row in after.get('items',[]):
            if not isinstance(row,dict):continue
            prev=old.get(row.get('name'))
            if not prev:continue
            # A new dated entrant card may establish venue presence only.
            # Restore missing attributes from verified same-date evidence
            # when there is exactly one meeting identity and no conflict.
            # Kawaguchi can have two sessions; never guess its identity.
            if (sport=='auto' and row.get('name') not in ('川口','川口２')
                and 'チャリロト日別' in row.get('confirmedBy',[])
                and sum(r.get('name')==row['name'] for r in before.get('items',[]))==1
                and sum(r.get('name')==row['name'] for r in after.get('items',[]))==1):
                prior_sources=prev.get('fieldSources',{})
                if (isinstance(prior_sources,dict)
                    and prior_sources.get('grade') and prior_sources.get('day')
                    and re.fullmatch(r'(?:SG|特G1|G[123]|普通)',str(prev.get('grade')))
                    and re.fullmatch(r'初日|最終日|[1-9]\d*日目',str(prev.get('day')))
                    and row.get('grade') in (None,'確認中',prev['grade'])
                    and (row.get('day') in (None,'確認中') or
                         matching_meeting(dict(row,grade=prev['grade']),prev))):
                    for field in ('grade','day'):
                        if row.get(field) in (None,'確認中'):
                            row[field]=prev[field]
                            row.setdefault('fieldSources',{})[field]=prior_sources[field]
                            restored.append({'venue':row['name'],'field':field})
                            after['status']='partial'
            if not matching_meeting(row,prev):continue
            sources=prev.get('fieldSources')
            if not isinstance(sources,dict):continue
            current_sources=row.setdefault('fieldSources',{})
            if (row.get('timeType') in (None,'確認中') and
                prev.get('timeType') in ('モーニング','デイ','ナイター','ミッドナイト') and
                sources.get('timeType')):
                row['timeType']=prev['timeType']
                current_sources['timeType']=sources['timeType']
                restored.append({'venue':row['name'],'field':'timeType'})
            positives=prev.get('girlsConfirmedBy')
            if (row.get('girls') is not True and prev.get('girls') is True and
                isinstance(positives,list) and positives):
                row['girls']=True
                row['girlsConfirmedBy']=copy.deepcopy(positives)
                current_sources['girls']=sources.get('girls',positives[0])
                restored.append({'venue':row['name'],'field':'girls'})
        if restored:
            checked=after.setdefault('verification',{})
            coverage=checked.setdefault('fieldCoverage',{})
            if any(r['field'] in ('grade','day') for r in restored):
                for field in ('grade','day'):
                    coverage[field]=sum(bool(row.get(field)) and row[field]!='確認中'
                                        for row in after.get('items',[]))
            coverage['timeType']=sum(row.get('timeType') in
                ('モーニング','デイ','ナイター','ミッドナイト')
                for row in after.get('items',[]))
            coverage['girlsDetected']=sum(row.get('girls') is True
                for row in after.get('items',[]))
            checked['restoredFromArchive']=restored
        # The same-date archive may restore a time category or add an
        # independently confirmed venue.  Re-apply the board's shared order.
        if isinstance(after.get('items'),list):
            after['items']=meeting_order.sort_meetings(after['items'],sport)
    old_mori=previous_sections.get('mori',{}).get('item') if isinstance(
        previous_sections.get('mori'),dict) else None
    new_section=sections.get('mori',{})
    new_mori=new_section.get('item') if isinstance(new_section,dict) else None
    if isinstance(old_mori,dict) and isinstance(new_mori,dict):
        if (old_mori.get('date')==new_mori.get('date')==current.get('date') and
            old_mori.get('name')==new_mori.get('name') and
            old_mori.get('type')==new_mori.get('type')=='today'):
            current_races=set(new_mori.get('races',[]))
            original_races=set(old_mori.get('races',[]))
            for race,clock in old_mori.get('startTimes',{}).items():
                if (race.isdigit() and int(race) in current_races & original_races and
                    re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',str(clock))):
                    new_mori.setdefault('startTimes',{}).setdefault(race,clock)
    retain_mori_evidence(prior,latest)
    return latest


def save(snapshot, directory=ROOT/'data'/'history'):
    if not isinstance(snapshot,dict):raise ValueError('スナップショットが辞書形式ではありません')
    iso=snapshot.get('date')
    if not isinstance(iso,str) or date.fromisoformat(iso).isoformat()!=iso:
        raise ValueError('スナップショットの日付が不正です')
    if not isinstance(snapshot.get('sections'),dict):
        raise ValueError('スナップショットに開催情報がありません')
    path=Path(directory)/f'{iso}.json'
    prior=None
    if path.exists():
        prior=json.loads(path.read_text(encoding='utf-8'))
    retained=merge(prior,snapshot)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(retained,ensure_ascii=False,indent=2)+'\n',
                    encoding='utf-8')
    return path


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',default=str(ROOT/'data'/'today.json'))
    parser.add_argument('--directory',default=str(ROOT/'data'/'history'))
    args=parser.parse_args()
    data=json.loads(Path(args.input).read_text(encoding='utf-8'))
    print(f'同日データを保存: {save(data,Path(args.directory))}')


if __name__=='__main__':main()
