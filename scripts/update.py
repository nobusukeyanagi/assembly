#!/usr/bin/env python3
"""JST daily meeting collector. Public official schedules; failures are visible."""
from __future__ import annotations
import argparse, json, logging, re, sys
import meeting_order
import verified_sources
import mori_racecards
import autorace_sessions
import finals
import history_cache
from unicodedata import normalize
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT=Path(__file__).resolve().parents[1]
TZ=ZoneInfo('Asia/Tokyo')
KEIRIN='https://keirin.jp/sp/raceschedule'
KEIRIN_ARCHIVE='https://keirin.kdreams.jp/kaisai/{year}/{month:02d}/{day:02d}/'
KEIRIN_RACES='https://keirinhex.jp/races/{day}/'
AUTO='https://www.winticket.jp/autorace/schedules/'
BOAT='https://www.boatrace.jp/owpc/pc/race/index'
MORI='https://www.winticket.jp/autorace/autoracer/2529/'
MORI_HISTORY='https://handicapper.jp/riders/118'
MORI_RACE_START='https://autorace.tokyo-sports.co.jp/list/race/{day}{venue}{race}'
MORI_OFFICIAL_START='https://autorace.jp/race_info/{section}/{venue}/{date}_{race}'
MORI_CHARILOTO_START='https://www.chariloto.com/auto/athletes/{day}/{venue}'
MORI_DATED_RACE=mori_racecards.PREDICTIONS
MORI_KAWAGUCHI_NIGHT=mori_racecards.KAWAGUCHI_NIGHT
ASSEN='https://sp.atrc.jp/racer/racerasseninfo/player_id/2529'
ODDSPARK='https://sp.oddspark.com/autorace/SpPlayerDetail.do?playerCd=2529'
AUTO_OFFICIAL='https://autorace.jp/race_info/Program/'
KAWAGUCHI_SCHEDULE='https://www.kawaguchiauto.jp/race-calender/'
NIGHT_BOAT={'桐生','蒲郡','若松'}
SOURCES={'keirin':KEIRIN,'keirin_archive':KEIRIN_ARCHIVE,'keirin_races':KEIRIN_RACES,'auto':AUTO,'auto_official':'https://autorace.jp/','auto_hamamatsu_official':'https://www.hamamatsuauto.jp/calendar/','auto_sanyo_official':'https://sanyoauto.jp/calendar/','soda':'https://so-da.jp/aud/top','soda_schedule':BOAT,'mori':MORI,'mori_history':MORI_HISTORY,'mori_start_time':MORI_RACE_START,'mori_official_start_time':MORI_OFFICIAL_START,'mori_chariloto_start_time':MORI_CHARILOTO_START,'mori_date_entrants':MORI_DATED_RACE,'mori_kawaguchi_start_times':MORI_KAWAGUCHI_NIGHT,'mori_official':ASSEN,'mori_racecard':ODDSPARK,'auto_racecard':AUTO_OFFICIAL,'mori_venue_schedule':KAWAGUCHI_SCHEDULE}
KEIRIN_NAMES=meeting_order.KEIRIN_VENUES
AUTO_NAMES={'川口':'kawaguchi','伊勢崎':'isesaki','浜松':'hamamatsu','飯塚':'iizuka','山陽':'sanyo'}
SODA_NAMES=meeting_order.SODA_VENUES
DATE_RANGE=re.compile(r'(\d{1,2})\s*/\s*(\d{1,2})\s*[^\d/]{0,8}[～~〜\-－]\s*(\d{1,2})\s*/\s*(\d{1,2})')
BOAT_RANGE=re.compile(r'(\d{1,2})\s*/\s*(\d{1,2})\s*[-～~]\s*(\d{1,2})\s*/\s*(\d{1,2})')
GRADES=re.compile(r'^(?:GP|SG|PG[ⅠI1]|特G[ⅠI1]|G[123ⅠⅡⅢI]{1,3}|F[12]|一般|普通)$',re.I)
logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
log=logging.getLogger('assembly')

def session():
    s=requests.Session()
    s.mount('https://',HTTPAdapter(max_retries=Retry(total=2,backoff_factor=1,status_forcelist=[429,500,502,503,504],allowed_methods=['GET'])))
    s.headers.update({'User-Agent':'AssemblyMorningBoard/1.0 (public schedule dashboard)','Accept-Language':'ja-JP,ja;q=0.9'})
    return s

# Network health is not a claim that a parser accepted the returned HTML.
FETCH_HEALTH={}
def fetch(s,url,params=None):
    from urllib.parse import urlsplit
    key=urlsplit(url).netloc
    counts=FETCH_HEALTH.setdefault(key,{'ok':0,'error':0,'reasons':{}})
    try:
        r=s.get(url,params=params,timeout=(10,24))
        r.raise_for_status()
        if r.encoding is None or r.encoding.lower() in ('iso-8859-1','ascii'):r.encoding=r.apparent_encoding
        text=r.text
        if len(text)<1000 or any(x in text[:4500].lower() for x in ("verify that you're not a robot","captcha","access denied")):
            raise ValueError('自動アクセス制限または空の応答')
        counts['ok']+=1
        return text
    except Exception as exc:
        counts['error']+=1
        response=getattr(exc,'response',None)
        reason=str(response.status_code) if response is not None else type(exc).__name__
        counts['reasons'][reason]=counts['reasons'].get(reason,0)+1
        raise

def grade(x):
    x=x.upper().replace(' ','').replace('　','').replace('Ⅰ','I').replace('Ⅱ','II').replace('Ⅲ','III')
    return {'GI':'G1','GII':'G2','GIII':'G3','FI':'F1','FII':'F2','PGI':'PG1','特GI':'特G1'}.get(x,x)

def autorace_grade(value):
    """Use the autorace grade name, without changing SODA's 一般 label."""
    normalized=grade(value)
    return '普通' if normalized in ('一般','普通') else normalized


def period(today,a,b,c,d):
    all_dates=[]
    for y in range(today.year-1,today.year+2):
        try:
            st=date(y,a,b)
            en=date(y+int((c,d)<(a,b)),c,d)
            all_dates.append((min(abs((today-st).days),abs((today-en).days)),st,en))
        except ValueError:continue
    if not all_dates:return None
    _,st,en=min(all_dates,key=lambda x:x[0])
    return st,en

def day_label(today,st,en):
    if today==st:return '初日'
    if today==en:return '最終日'
    return str((today-st).days+1)+'日目'

def soup_with_alt(html):
    soup=BeautifulSoup(html,'html.parser')
    for x in soup(['script','style','noscript']):x.decompose()
    for img in soup.select('img[alt]'):
        val=img.get('alt','').strip()
        if val:img.replace_with(' '+val+' ')
    return soup

def sort_by_time(items,venue_order=None,category=None):
    """Sort verified meeting cards; preserve legacy stable order for raw parser tests.

    Once a sport and its venue sequence are known, use session -> grade ->
    venue precedence. Original time-only ordering is used for parsers whose
    sport is not yet determined.
    """
    if category:
        return meeting_order.sort_meetings(items,category,venue_order)
    return sorted(items,key=lambda item:meeting_order.TIME_RANK.get(
        item.get('timeType'),4))

def parse_keirin(html,today):
    """Read verified KEIRIN.JP schedule grade, time category, and day."""
    soup=soup_with_alt(html)
    tokens=[re.sub(r'\s+',' ',t).strip() for t in soup.stripped_strings]
    # Schedule image alt codes: 1=day, 8=morning, 3=night, 5=midnight.
    time_codes={'1':'デイ','8':'モーニング','3':'ナイター','5':'ミッドナイト'}
    items=[];name=None;gr=None;time_type=None;girls=False
    for token in tokens:
        if token in KEIRIN_NAMES:
            name=token;gr=None;time_type=None;girls=False
            continue
        if token.startswith('開催がありません'):
            gr=None;time_type=None;girls=False
            continue
        g=re.search(r'\b(?:GP|SG|G[123]|F[12]|GI{1,3})\b',token,re.I)
        if g and len(token)<28:
            gr=grade(g.group());time_type=None;girls=False
            continue
        if gr and time_type is None and token in time_codes:
            time_type=time_codes[token]
        if gr and token=='02':girls=True
        m=DATE_RANGE.search(token)
        if not m or not name:continue
        bounds=period(today,*map(int,m.groups()))
        if not bounds or not bounds[0]<=today<=bounds[1]:continue
        if not gr:raise ValueError(name+' のグレードを読み取れません')
        items.append({'name':name,'grade':gr,'timeType':time_type or '確認中',
                      'girls':girls,'day':day_label(today,*bounds)})
        gr=None;time_type=None;girls=False
    if sum(bool(DATE_RANGE.search(t)) for t in tokens)<12:raise ValueError('競輪開催日程のDOMを解析できません')
    if not items:raise ValueError('競輪開催場を特定できません')
    return sort_by_time(items,KEIRIN_NAMES,'keirin')


def parse_keirin_archive(html, target):
    """Read a complete meeting list from a dated K Dreams event archive."""
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    heading_text=f'{target.year}年{target.month}月{target.day}日 開催一覧'
    heading=next((h for h in soup.find_all(['h1','h2','h3'])
                  if normalize('NFKC',h.get_text(' ',strip=True)).removeprefix('本日').strip()==heading_text),None)
    if heading is None:raise ValueError('指定日の開催一覧がありません: '+heading_text)
    names='|'.join(map(re.escape,sorted(KEIRIN_NAMES,key=len,reverse=True)))
    pattern=re.compile(r'^('+names+r')(GP|GIII|GII|GI|G[123]|FII|FI|F[12])$',re.I)
    venues={}
    for element in heading.next_elements:
        if getattr(element,'name',None) in ('h2','h3','h4'):break
        if not isinstance(element,str):continue
        txt=normalize('NFKC',str(element)).replace(' ','').replace('\u3000','').strip()
        match=pattern.fullmatch(txt)
        if match:venues[match.group(1)]=grade(match.group(2))
    if not venues:raise ValueError('日別開催場一覧を解析できません')
    day_pattern=re.compile(r'(初日|最終日|[0-9]+日目)$')
    days={}
    for h in soup.find_all(['h3','h4']):
        label=normalize('NFKC',h.get_text(' ',strip=True)).strip()
        for name in venues:
            if label.startswith(name+'競輪'):
                dm=day_pattern.search(label)
                if dm:days[name]=dm.group(1)
    missing=set(venues)-set(days)
    if missing:raise ValueError('日数が不明の開催場: '+','.join(sorted(missing)))
    return [{'name':name,'grade':gr,'timeType':'確認中','girls':False,'day':days[name]}
            for name,gr in venues.items()]


def parse_keirin_race_times(html, target):
    """Independent date-specific time-slot groups and girl-race presence."""
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    h1=soup.find('h1')
    matchdate=f'{target.year}年{target.month}月{target.day}日'
    if h1 is None or matchdate not in normalize('NFKC',h1.get_text(' ',strip=True)):
        raise ValueError('レース一覧の日付が不一致')
    names='|'.join(map(re.escape,sorted(KEIRIN_NAMES,key=len,reverse=True)))
    pattern=re.compile(r'^(GP|G[123]|F[12])\s*('+names+r')競輪\s*(\d+)日目')
    groups={'モーニング','デイ','ナイター','ミッドナイト'}
    group=None;venues={}
    for h in soup.find_all(['h2','h3']):
        label=normalize('NFKC',h.get_text(' ',strip=True)).strip()
        if h.name=='h2':
            group=label if label in groups else None
            continue
        if not group:continue
        match=pattern.match(label)
        if not match:continue
        g,name,day=match.groups()
        girls=False
        for el in h.next_elements:
            if getattr(el,'name',None) in ('h2','h3'):break
            if isinstance(el,str) and re.search(r'L級\s*ガールズ',normalize('NFKC',str(el))):
                girls=True
        if name in venues:raise ValueError('同日開催場の重複: '+name)
        venues[name]={'name':name,'grade':grade(g),'timeType':group,
                      'girls':girls,'dayNumber':int(day)}
    if not venues:raise ValueError('日付指定の時間帯を取得できません')
    return venues


def collect_past_keirin(s,target):
    """Complete past-day listing; never silently rely on an incomplete live schedule."""
    url=KEIRIN_ARCHIVE.format(year=target.year,month=target.month,day=target.day)
    archive_error=None
    try:records=parse_keirin_archive(fetch(s,url),target)
    except Exception as exc:
        archive_error=exc;records=[]
        log.warning('過去日の競輪開催一覧: %s',exc)
    try:times=parse_keirin_race_times(
        fetch(s,KEIRIN_RACES.format(day=target.strftime('%Y%m%d'))),target)
    except Exception as exc:
        times={}
        log.warning('過去日の競輪時間帯: %s',exc)
    if not records:
        if not times:raise ValueError('過去日の開催場を網羅できません: '+str(archive_error))
        records=[{'name':n,'grade':v['grade'],'timeType':v['timeType'],
                  'girls':v['girls'],'day':str(v['dayNumber'])+'日目'} for n,v in times.items()]
    else:
        for row in records:
            t=times.get(row['name'])
            if not t or t['grade']!=row['grade']:continue
            if row['day']=='初日' and t['dayNumber']!=1:continue
            if row['day'] not in ('初日','最終日',str(t['dayNumber'])+'日目'):continue
            row['timeType']=t['timeType']
            row['girls']=t['girls']
    if times and set(times)!={x['name'] for x in records}:
        log.warning('日付別の開催場数が不一致: archive=%s race=%s',len(records),len(times))
    ordered=sorted(records,key=lambda item:KEIRIN_NAMES.index(item['name']) if item['name'] in KEIRIN_NAMES else len(KEIRIN_NAMES))
    return sort_by_time(ordered,KEIRIN_NAMES,'keirin')


def parse_auto(html,name,today):
    soup=BeautifulSoup(html,'html.parser')
    for x in soup(['script','style','noscript']):x.decompose()
    text=soup.get_text(' ',strip=True)
    pm=re.search(r'開催期間\s*[：:]\s*(20\d{2})年(\d{1,2})月(\d{1,2})日',text)
    dm=re.search(r'開催\s*第\s*(\d{1,2})\s*日目',text)
    if not pm or not dm:return None
    st=date(*map(int,pm.groups()));n=int(dm.group(1))
    if (today-st).days!=n-1 or not 1<=n<=8:return None
    heading=text[max(0,pm.start()-210):pm.start()]
    gm=re.search(r'(特\s*G[ⅠI1]|SG|G\s*(?:Ⅰ|Ⅱ|Ⅲ|III|II|I|[123])|普通)',heading,re.I)
    if not gm:raise ValueError(name+' のグレードが確認できません')
    return {'name':name,'grade':autorace_grade(gm.group(1)),'day':'初日' if n==1 else str(n)+'日目'}


def race_time_type(title):
    """Use only explicit meeting descriptions to classify a race time slot."""
    t=normalize('NFKC',title).replace(' ','').replace('　','').lower()
    if 'ミッドナイト' in t:return 'ミッドナイト'
    if any(x in t for x in ('ナイトレース','ナイター','アフター5')):return 'ナイター'
    if 'デイ' in t:return 'デイ'
    return None

def check_auto_official(html,name,today):
    """Independently match the official racecard by venue, start date and day number."""
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    text=normalize('NFKC',soup.get_text(' ',strip=True))
    # A track name in global navigation is not evidence that a racecard
    # belongs to that venue. Match the page title (or an explicit heading).
    page_title=normalize('NFKC',soup.title.get_text(' ',strip=True)) if soup.title else ''
    if page_title:
        if not re.search(re.escape(name)+r'\s*オート',page_title):
            return None
    else:
        headings=[normalize('NFKC',h.get_text(' ',strip=True))
                  for h in soup.find_all(['h1','h2','h3'])[:10]]
        if not any(name in h[:65] and
                   not any(other in h[:65] for other in AUTO_NAMES if other!=name)
                   for h in headings):
            return None
    m=re.search(r'開催期間[：:]\s*(20\d{2})年(\d{1,2})月(\d{1,2})日',text)
    if not m:return None
    st=date(*map(int,m.groups()))
    d=re.search(r'開催\s*第\s*(\d{1,2})\s*日目',text[m.end():m.end()+130])
    if not d or (today-st).days!=int(d.group(1))-1:return None
    return {'name':name,'timeType':race_time_type(text[:m.start()])}

def parse_auto_calendar(html,today):
    """Read all five track blocks and dates, not a misleading racecard default."""
    def require_unique_meeting(items):
        # A confirmed day/night pair at 川口 is a legitimate two-meeting
        # schedule, not a duplicate record for the same event.
        items=autorace_sessions.split_kawaguchi(items)
        seen=set()
        for item in items:
            if item['name'] in seen:
                raise ValueError('同じ日付のオート開催が重複: '+item['name'])
            seen.add(item['name'])
        return items
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    text=normalize('NFKC',soup.get_text(' ',strip=True))
    h=re.search(r'(\d{4})年(\d{1,2})月\s*開催日程',text)
    if not h or (int(h.group(1)),int(h.group(2)))!=(today.year,today.month):
        raise ValueError('開催日程の対象年月が不一致')
    text=text[h.end():].split('全国のオートレース場一覧')[0]
    # Isolate each published meeting link first. A flattened track block may
    # accidentally mix the following meeting's G2 name into a regular meet.
    anchored=[];anchor_venues=set();anchor_count=0
    date_pattern=re.compile(r'(\d{1,2})月(\d{1,2})日\s*[〜～~\-]+\s*(\d{1,2})月(\d{1,2})日')
    for link in soup.find_all('a'):
        label=normalize('NFKC',link.get_text(' ',strip=True))
        period_match=date_pattern.search(label)
        if not period_match:continue
        heading=link.find_previous(['h2','h3','h4'])
        heading_text=normalize('NFKC',heading.get_text(' ',strip=True)) if heading else ''
        venue_match=re.match(r'(川口|伊勢崎|浜松|飯塚|山陽)\s*オートレース',heading_text)
        if not venue_match:continue
        name=venue_match.group(1)
        anchor_venues.add(name);anchor_count+=1
        bounds=period(today,*map(int,period_match.groups()))
        if not bounds or not bounds[0]<=today<=bounds[1]:continue
        title=label[period_match.end():]
        gm=re.search(r'(特G(?:III|II|I|[123])|SG|G(?:III|II|I|[123]))',title[:120],re.I)
        item={'name':name,'grade':autorace_grade(gm.group(1)) if gm else '普通',
              'timeType':race_time_type(title),'day':day_label(today,*bounds)}
        if name=='川口':
            item['meetingStart']=bounds[0].isoformat()
            item['meetingEnd']=bounds[1].isoformat()
        anchored.append(item)
    if len(anchor_venues)==5 and anchor_count>=8:
        return require_unique_meeting(anchored)
    parts=list(re.finditer(r'(川口|伊勢崎|浜松|飯塚|山陽)\s*オートレース',text))
    items=[];verified=set();count=0
    for n,heading in enumerate(parts):
        name=heading.group(1)
        end=parts[n+1].start() if n+1<len(parts) else len(text)
        block=text[heading.end():end]
        periods=list(re.finditer(r'(\d{1,2})月(\d{1,2})日\s*[〜～~\-]+\s*(\d{1,2})月(\d{1,2})日',block))
        if not periods:continue
        verified.add(name);count+=len(periods)
        for i,p in enumerate(periods):
            dates=period(today,*map(int,p.groups()))
            if not dates or not dates[0]<=today<=dates[1]:continue
            name_event=block[p.end():periods[i+1].start() if i+1<len(periods) else len(block)]
            gm=re.search(r'(特G(?:III|II|I|[123])|SG|G(?:III|II|I|[123]))',name_event[:120],re.I)
            item={'name':name,'grade':autorace_grade(gm.group(1)) if gm else '普通',
                  'timeType':race_time_type(name_event),'day':day_label(today,*dates)}
            if name=='川口':
                item['meetingStart']=dates[0].isoformat()
                item['meetingEnd']=dates[1].isoformat()
            items.append(item)
    if len(verified)!=5 or count<8:raise ValueError('全5場の開催日程を確認できません')
    return require_unique_meeting(items)

def parse_kawaguchi_official_meeting(html,scheduled):
    """Match the venue's published event start date, not just the track name."""
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    lines=[normalize('NFKC',x.strip()) for x in soup.get_text('\n').splitlines() if x.strip()]
    event_dates=re.compile(r'^(\d{1,2})/(\d{1,2})\s*\([^)]{1,12}\)\s*[〜～~\-]\s*(\d{1,2})/(\d{1,2})\s*\([^)]{1,12}\)')
    for n,line in enumerate(lines):
        match=event_dates.match(line)
        if not match or n==0:continue
        bounds=period(scheduled,*map(int,match.groups()))
        if not bounds or bounds[0]!=scheduled:continue
        title=lines[n-1]
        if '場外' in title:continue
        gr=re.search(r'(SG|特G(?:III|II|I|[123])|G(?:III|II|I|[123]))',title,re.I)
        return {'grade':autorace_grade(gr.group(1)) if gr else '普通',
                'timeType':race_time_type(title)}
    return None

def mori_meeting_metadata(schedule_html,scheduled,name,official_html=None):
    """Add grades/slots only for the meeting matching Mori's venue and start date."""
    if schedule_html is None:return {}
    try:
        meetings=[x for x in parse_auto_calendar(schedule_html,scheduled)
                  if x['name']==name or (name=='川口' and x['name']=='川口２')]
    except ValueError:return {}
    # With two separate Kawaguchi sessions, a rider's venue alone does not
    # tell us whether they race in the daytime or nighttime meeting.
    if len(meetings)!=1:return {}
    meeting=meetings[0]
    details={key:meeting[key] for key in ('grade','timeType') if meeting.get(key)}
    # Match an independent official venue schedule when available; conflicting
    # information must not be shown until the sources agree.
    if name=='川口' and official_html:
        official=parse_kawaguchi_official_meeting(official_html,scheduled)
        if official:
            for key in ('grade','timeType'):
                if official.get(key) and details.get(key) and official[key]!=details[key]:
                    details.pop(key,None)
    return details

def parse_mori_calendar(html,today):
    """WINTICKET race meeting assignments; days/race numbers are not guaranteed."""
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    text=normalize('NFKC',soup.get_text(' ',strip=True))
    if '森且行' not in text:raise ValueError('選手プロフィールを検証できません')
    start=text.find('出場予定')
    if start<0:raise ValueError('出場予定欄がありません')
    end=text.find('直近5走',start)
    block=text[start:end if end>start else start+2500]
    entries=[]
    for m in re.finditer(r'(川口|伊勢崎|浜松|飯塚|山陽)\s*オートレース\s*(\d{1,2})\s*/\s*(\d{1,2})\s*[〜～~\-]+\s*(\d{1,2})\s*/\s*(\d{1,2})',block):
        bounds=period(today,*map(int,m.group(2,3,4,5)))
        if not bounds or bounds[1]<today:continue
        current=bounds[0]<=today<=bounds[1]
        entries.append({'date':today.isoformat() if current else bounds[0].isoformat(),
                        'name':m.group(1),'type':'today' if current else 'next',
                        'unconfirmed':True})
    return sorted(entries,key=lambda x:x['date'])

def parse_boat(html,today):
    soup=BeautifulSoup(html,'html.parser')
    result={}
    for row in soup.select('tr'):
        imgs=[im.get('alt','').replace('ボートレース','').strip() for im in row.find_all('img')]
        text=row.get_text(' ',strip=True)
        for name in SODA_NAMES:
            if name in result or (name not in imgs and not re.search(r'(?<![一-龥])'+re.escape(name)+r'(?![一-龥])',text)):continue
            dm=re.search(r'(初日|最終日|[0-9０-９]日目)',text)
            pm=BOAT_RANGE.search(text)
            if not dm or not pm:continue
            bounds=period(today,*map(int,pm.groups()))
            if not bounds or not bounds[0]<=today<=bounds[1]:continue
            grades=[grade(a) for a in imgs if GRADES.fullmatch(a)]
            icons={normalize('NFKC',a) for a in imgs}
            is_night='ナイター' in icons or (name in NIGHT_BOAT and 'モーニング' not in icons)
            morning='モーニング' in icons and not is_night
            ladies=verified_sources.is_boat_women_event(text+' '+' '.join(icons))
            result[name]={'name':name,'grade':grades[0] if grades else '一般',
                          'day':normalize('NFKC',dm.group(1)),
                          'timeType':'ナイター' if is_night else 'モーニング' if morning else None,
                          'girls':ladies}
    if not result and len(soup.select('tr'))<12:raise ValueError('BOAT RACE公式開催表の構造を解析できません')
    return [result[name] for name in SODA_NAMES if name in result]

def parse_mori(html,today):
    soup=BeautifulSoup(html,'html.parser')
    text=soup.get_text(' ',strip=True)
    start=text.find('出場予定')
    if start<0:return []
    ends=[text.find(tag,start) for tag in ('総合成績','成績 全国ランキング','出走履歴')]
    end=min((x for x in ends if x>start),default=start+2500)
    block=text[start:end]
    entries=[]
    for m in re.finditer(r'(20\d{2})\s*[/-]\s*(\d{1,2})\s*[/-]\s*(\d{1,2})\s+.{0,38}?(川口|伊勢崎|浜松|飯塚|山陽)\s*(\d{1,2})\s*R',block,re.I):
        try:dt=date(*map(int,m.group(1,2,3)))
        except ValueError:continue
        if dt>=today:entries.append({'date':dt.isoformat(),'name':m.group(4),'race':int(m.group(5))})
    return sorted(entries,key=lambda e:(e['date'],e['race']))

def parse_assen(html,today):
    """Parse official racer assignments, including events crossing month boundaries."""
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    text=normalize('NFKC',soup.get_text(' ',strip=True))
    if '森且行' not in re.sub(r'\s+','',text):raise ValueError('公式選手情報を検証できません')
    start=text.find('出場情報')
    if start<0:raise ValueError('公式出場情報欄がありません')
    pattern=(r'(\d{1,2})\s*月\s*(\d{1,2})\s*日(?:\s*\([^)]{0,6}\))?\s*[～〜~\-]\s*'
             r'(?:(\d{1,2})\s*月\s*)?(\d{1,2})\s*日(?:\s*\([^)]{0,6}\))?\s*'
             r'(川口|伊勢崎|浜松|飯塚|山陽)\s*/')
    entries=[]
    for m in re.finditer(pattern,text[start:]):
        start_m,start_d=int(m.group(1)),int(m.group(2))
        end_m,end_d=int(m.group(3) or m.group(1)),int(m.group(4))
        bounds=period(today,start_m,start_d,end_m,end_d)
        if not bounds or bounds[1]<today:continue
        current=bounds[0]<=today<=bounds[1]
        entries.append({'date':today.isoformat() if current else bounds[0].isoformat(),
                        'name':m.group(5),'type':'today' if current else 'next','unconfirmed':True})
    return sorted(entries,key=lambda x:x['date'])


def parse_mori_history(html):
    """Extract verified dated race appearances, not the current planned schedule.

    Handicapper.jp lists completed race results on the named rider page.
    Only read the recent race-history table; other page text is ignored.
    """
    soup=BeautifulSoup(html,'html.parser')
    h1=soup.find('h1')
    if h1 is None or re.sub(r'\s+','',normalize('NFKC',h1.get_text(' ',strip=True)))!='森且行':
        raise ValueError('森且行選手の出走履歴ページを検証できません')
    h2=next((h for h in soup.find_all(['h2','h3'])
             if '直近の出走' in h.get_text(' ',strip=True)),None)
    if h2 is None:raise ValueError('出走履歴の項目がありません')
    table=h2.find_next('table')
    if table is None:raise ValueError('出走履歴表が見つかりません')
    names='|'.join(map(re.escape,AUTO_NAMES))
    pattern=re.compile(r'(?<!\d)(20\d{2}-\d{2}-\d{2})\s*('+names+r')\s*(1[0-2]|[1-9])\s*R\b',re.I)
    items=[]
    for row in table.select('tr'):
        # Restrict to the race column rather than unrelated athlete statistics.
        cell=row.find(['td','th'])
        if cell is None:continue
        match=pattern.search(normalize('NFKC',cell.get_text(' ',strip=True)))
        if match is None:continue
        iso,name,race_no=match.groups()
        try:date.fromisoformat(iso)
        except ValueError:continue
        items.append({'date':iso,'name':name,'race':int(race_no)})
    if not items:raise ValueError('出走履歴表から日付・場名・レースを読み取れません')
    # The same race can appear twice due to source markup; deduplicate.
    return sorted((dict(date=d,name=n,race=r) for d,n,r in
                  set((item['date'],item['name'],item['race']) for item in items)),
                  key=lambda x:(x['date'],x['name'],x['race']))


def collect_past_mori(s,selected,auto_html=None):
    """Resolve a historical display date from actual race records.

    Never use future assignments scraped today as if they were known on a
    historical date. A future race in completed history is retrospective,
    and can only be used when no race occurred on the selected day.
    """
    try:
        records=parse_mori_history(fetch(s,MORI_HISTORY))
    except Exception as e:
        log.warning('森選手の過去日出走履歴: %s',e)
        return bad('指定日の出走履歴を確認できません')
    # A limited recent-history table cannot certify older dates.
    if selected.isoformat()<records[0]['date']:
        return bad('指定日が取得可能な出走履歴の範囲外です')
    matches=[item for item in records if item['date']>=selected.isoformat()]
    if not matches:
        return bad('指定日以降の出走情報を確認できません')
    earliest=matches[0]['date']
    day_items=[item for item in matches if item['date']==earliest]
    venue=day_items[0]['name']
    if any(item['name']!=venue for item in day_items):
        log.warning('同日に森選手の異なる開催場が記録されています: %s',day_items)
        return bad('出走履歴の開催場が一致しません')
    numbers=sorted({item['race'] for item in day_items})
    item={'date':earliest,'name':venue,'type':'today' if earliest==selected.isoformat() else 'next',
          'race':numbers[0],'races':numbers,'source':'historical-results'}
    if auto_html:
        try:
            item.update(mori_meeting_metadata(auto_html,date.fromisoformat(earliest),venue))
        except Exception as exc:log.info('森選手の過去日開催グレードを照合できません: %s',exc)
    return ok(item=item)


def mori_previous_item(previous,today):
    """Retain a verified assignment only while its displayed date is still in the future."""
    if not isinstance(previous,dict):return None
    section=previous.get('sections',{}).get('mori',{})
    item=section.get('item') if isinstance(section,dict) else None
    if not isinstance(item,dict) or item.get('name') not in AUTO_NAMES:return None
    try:dt=date.fromisoformat(item.get('date',''))
    except (TypeError,ValueError):return None
    if dt<today:return None
    if item.get('type')=='today' and dt!=today:return None
    return item


def mori_future_assignments(section,target,observed_on=None):
    """Keep all independently acquired future assignments, not just the visible one."""
    if not isinstance(section,dict):return []
    raw=section.get('futureAssignments',[])
    raw=list(raw) if isinstance(raw,list) else []
    if isinstance(section.get('item'),dict):raw.append(section['item'])
    found={}
    for item in raw:
        if not isinstance(item,dict) or item.get('type')!='next' or item.get('name') not in AUTO_NAMES:continue
        try:dt=date.fromisoformat(item['date'])
        except (KeyError,TypeError,ValueError):continue
        if not 0<(dt-target).days<=45:continue
        clean={k:v for k,v in item.items() if k not in ('race','races','startTimes')}
        try:
            verified=date.fromisoformat(clean.get('verifiedOn',clean.get('retainedFromDate',(observed_on or target).isoformat())))
        except (TypeError,ValueError):continue
        if not 0<=(target-verified).days<=14:continue
        clean['verifiedOn']=verified.isoformat()
        found.setdefault((item['date'],item['name']),clean)
    return sorted(found.values(),key=lambda x:(x['date'],x['name']))


def mori_recent_assignments(target, root=None, lookback_days=14):
    """Reuse a recently verified future assignment across midnight outages.

    Daily snapshots are keyed by their own calendar date, so a normal
    same-day history lookup cannot retain yesterday's next appearance.
    Read only previously published, successful Mori sections; never
    fabricate a race number, turn an upcoming assignment into a confirmed
    same-day start, or bring forward a meeting that has already begun.
    """
    root=Path(root) if root is not None else ROOT
    for age in range(1,lookback_days+1):
        snapshot_date=target-timedelta(days=age)
        path=root/'data'/'history'/(snapshot_date.isoformat()+'.json')
        try:
            saved=json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(saved,dict) or saved.get('date')!=snapshot_date.isoformat():
                continue
            section=saved.get('sections',{}).get('mori',{})
            if not isinstance(section,dict) or section.get('status') not in ('ok','cached','partial'):
                continue
            future=mori_future_assignments(section,target,snapshot_date)
            if not future:continue
            retained=[]
            for item in future:
                verified=date.fromisoformat(item.get('verifiedOn',item.get('retainedFromDate',snapshot_date.isoformat())))
                if not 0<=(target-verified).days<=14:continue
                if (date.fromisoformat(item['date'])-verified).days>45:continue
                retained.append(dict(item,verifiedOn=verified.isoformat(),retainedFromDate=verified.isoformat()))
            if retained:return retained
        except (OSError,TypeError,ValueError,AttributeError):
            continue
    return []


def mori_recent_assignment(target, root=None, lookback_days=14):
    items=mori_recent_assignments(target,root,lookback_days)
    return items[0] if items else None


AUTO_SITE_CODES={'川口':'02','伊勢崎':'03','浜松':'04','飯塚':'05','山陽':'06'}



def parse_mori_race_start(html,selected,venue,race):
    """Extract the *scheduled start*, not the betting cutoff, from one dated racecard.

    Tokyo Sports URL/title encodes calendar date + venue + race. Refuse an
    unrelated race and do not infer start times by regular race intervals.
    """
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    titles=[]
    if soup.title:titles.append(soup.title.get_text(' ',strip=True))
    for tag in soup.select('meta[property="og:title"],meta[name="twitter:title"]'):
        if tag.get('content'):titles.append(tag['content'])
    title_pattern=re.compile(r'(20\d{2})年(\d{1,2})月(\d{1,2})日\s*'
                             r'(川口|伊勢崎|浜松|飯塚|山陽)\s*オート\s*(\d{1,2})R',re.I)
    found=False
    for title in titles:
        matched=title_pattern.search(normalize('NFKC',title))
        if not matched:continue
        y,m,d=map(int,matched.group(1,2,3))
        if (y,m,d)==(selected.year,selected.month,selected.day) and (
             matched.group(4),int(matched.group(5)))==(venue,race):
            found=True
            break
    if not found:raise ValueError('レース出走表の日付・場・Rが一致しません')
    text=normalize('NFKC',soup.get_text(' ',strip=True))
    # A racecard can also contain times for other races in its navigation.
    # Only take the explicit "発走：" label for this race.
    matches=re.findall(r'(?<![票投])発走\s*[：:]\s*(\d{1,2}):([0-5]\d)',text)
    if len(matches)!=1:raise ValueError('対象Rの発走時刻を一意に確認できません')
    h,minute=map(int,matches[0])
    if not 0<=h<=23:raise ValueError('発走時刻が有効範囲外です')
    return f'{h:02d}:{minute:02d}'


def parse_mori_official_start(html,selected,venue,race):
    """Verify an actual start time on the AUTORACE.JP dated racecard.

    The official site's 発走予定 must be distinguished from 投票締切.
    Date, track, race number and the rider's presence must all match.
    """
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','noscript']):tag.decompose()
    title=normalize('NFKC',soup.title.get_text(' ',strip=True)) if soup.title else ''
    date_label=selected.strftime('%Y/%m/%d')
    if date_label not in title or venue+'オート' not in title:
        raise ValueError('オート公式出走表の日付・開催場が不一致')
    text=normalize('NFKC',soup.get_text(' ',strip=True))
    # The page title certifies the date. The target race number must appear
    # immediately before its own 発走予定 block, never in past-performance rows.
    start_at=text.find('発走予定')
    if start_at<0:
        raise ValueError('対象日の発走予定表示がありません')
    header=text[max(0,start_at-450):start_at]
    if not re.search(rf'(?<!\d){race}R\b',header):
        raise ValueError('オート公式出走表のレース番号が不一致')
    if '森且行' not in re.sub(r'\s+','',text):
        raise ValueError('対象レースに森且行選手が見つかりません')
    # Do not use closing times, race navigation times, or past performances.
    times=re.findall(r'発走予定\s*[：:]?\s*([01]?\d|2[0-3]):([0-5]\d)',text)
    if len(times)!=1:
        raise ValueError('公式発走予定時刻を一意に確認できません')
    return f'{int(times[0][0]):02d}:{times[0][1]}'


CHARILOTO_AUTO_CODES={'川口':'002','伊勢崎':'003','浜松':'004','飯塚':'005','山陽':'006'}


def parse_mori_chariloto_starts(html,selected,venue,races):
    """Cross-check dated venue and race rows before accepting listed 発走予定 times.

    Race rows are parsed separately: never use a cutoff, navigation entry,
    or another day's/venue's start time.
    """
    soup=BeautifulSoup(html,'html.parser')
    h1=soup.find('h1')
    h2=next((h for h in soup.find_all('h2')
             if selected.strftime('%Y年') in normalize('NFKC',h.get_text(' ',strip=True))),None)
    if not h1 or '出走表一覧' not in h1.get_text(' ',strip=True) or not h2:
        raise ValueError('チャリロトの開催日別出走表を確認できません')
    heading=re.sub(r'\s+','',normalize('NFKC',h2.get_text(' ',strip=True)))
    if (venue not in heading or
        f'{selected.year}年{selected.month}月{selected.day}日' not in heading):
        raise ValueError('チャリロトの指定日・場が不一致')
    table=next((t for t in soup.find_all('table')
                if '発走予定' in t.get_text(' ',strip=True) and
                   'レース' in t.get_text(' ',strip=True)),None)
    if table is None:
        raise ValueError('発走予定時刻の一覧表がありません')
    found={}
    target=set(races)
    for row in table.find_all('tr'):
        cells=row.find_all(['th','td'],recursive=False)
        if len(cells)<2:continue
        marker=re.match(r'^\s*(1[0-2]|[1-9])\s*R\b',
                        normalize('NFKC',cells[0].get_text(' ',strip=True)),re.I)
        if not marker:continue
        number=int(marker.group(1))
        if number not in target or number in found:continue
        value=normalize('NFKC',cells[1].get_text(' ',strip=True))
        if not re.fullmatch(r'(?:[01]?\d|2[0-3]):[0-5]\d',value):continue
        found[number]=value.zfill(5)
    if not found:
        raise ValueError('指定Rの発走予定時刻が取得できません')
    return found


def mori_start_times(s,item,previous=None,selected=None):
    """Enrich Mori's verified race numbers with separately verified start times."""
    if not isinstance(item,dict) or item.get('type')!='today':return item
    races=item.get('races') if isinstance(item.get('races'),list) else [item.get('race')]
    races=sorted({n for n in races if type(n) is int and 1<=n<=12})
    if not races or item.get('name') not in AUTO_NAMES:return item
    try:day=date.fromisoformat(item['date'])
    except (TypeError,ValueError,KeyError):return item
    # The selected date must match the verified rider appearance date.
    if selected is not None and day!=selected:return item
    venue=AUTO_SITE_CODES[item['name']]
    found={}
    # A dated race-list table supplies each scheduled start independently;
    # unlike the official JS-rendered racecard, it is readable by our collector.
    source=MORI_CHARILOTO_START.format(day=day.isoformat(),
                                      venue=CHARILOTO_AUTO_CODES[item['name']])
    try:
        found.update({str(n):v for n,v in parse_mori_chariloto_starts(
            fetch(s,source),day,item['name'],races).items()})
    except Exception as exc:
        log.info('チャリロト日別発走時刻 %s: %s',item['name'],exc)
    # Kawaguchi night racing publishes a date-qualified 1R–8R schedule.
    # This is independent of rider profiles and betting/closing time links.
    if item['name']=='川口' and any(str(n) not in found for n in races):
        try:
            official_times=mori_racecards.kawaguchi_night_starts(
                fetch(s,MORI_KAWAGUCHI_NIGHT),day,races)
            for num,clock in official_times.items():
                found.setdefault(str(num),clock)
        except Exception as exc:
            log.info('川口ナイト公式発走時刻: %s',exc)
    for number in races:
        if str(number) in found:continue
        uri=MORI_RACE_START.format(day=day.strftime('%Y%m%d'),venue=venue,race=number)
        try:
            found[str(number)]=parse_mori_race_start(fetch(s,uri),day,item['name'],number)
            continue
        except Exception as exc:
            log.info('東スポ出走表が取得できません %s %sR: %s',item['name'],number,exc)
        # Preserve the race date/venue/no. The official Program and Result
        # pages remain available even when an archived third-party URL is gone.
        for section in ('Program','RaceResult'):
            official=MORI_OFFICIAL_START.format(
                section=section,venue=AUTO_NAMES[item['name']],
                date=day.isoformat(),race=number)
            try:
                found[str(number)]=parse_mori_official_start(
                    fetch(s,official),day,item['name'],number)
                break
            except Exception as exc:
                log.info('公式%s出走表 %s %sR: %s',section,item['name'],number,exc)
        if str(number) not in found:
            log.warning('森選手の発走時刻を確認できません %s %sR',item['name'],number)
    # Safe cache: only a matching selected date, rider, venue and race number.
    if isinstance(previous,dict) and previous.get('date')==day.isoformat():
        saved=previous.get('sections',{}).get('mori',{}).get('item',{})
        if isinstance(saved,dict) and saved.get('date')==item.get('date') and saved.get('name')==item.get('name'):
            past_races=saved.get('races') if isinstance(saved.get('races'),list) else [saved.get('race')]
            valid_races={n for n in past_races if type(n) is int and 1<=n<=12}
            saved_times=saved.get('startTimes')
            if isinstance(saved_times,dict):
                for number in races:
                    value=saved_times.get(str(number))
                    if (str(number) not in found and number in valid_races and
                        isinstance(value,str) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value)):
                        found[str(number)]=value
    if found:
        item['startTimes']={str(n):found[str(n)] for n in races if str(n) in found}
    return item


def mori_race_numbers(records):
    """Return each independently identified race, de-duplicated and sorted."""
    values=set()
    for source,item in records:
        if item.get('type')!='today':continue
        races=item.get('races')
        candidates=races if isinstance(races,list) else [item.get('race')]
        for value in candidates:
            if isinstance(value,int) and not isinstance(value,bool) and 1<=value<=12:
                values.add(value)
    return sorted(values)


def ok(items=None,item=None,note=None):
    d={'status':'ok','items':items or []}
    if item:d['item']=item
    if note:d['note']=note
    return d

def bad(error):
    return {'status':'error','items':[],'message':str(error)[:150]}

def collect(today,s,previous=None,only=None):
    out={'date':today.isoformat(),'updatedAt':datetime.now(TZ).isoformat(timespec='minutes'),'sources':SOURCES,'sections':{}}
    sections=out['sections']
    # Each sport is verified against independent, date-specific providers.
    # Missing providers do not erase a date-confirmed meeting from another site.
    active=sys.modules[__name__]
    if only is not None and isinstance(previous,dict) and previous.get('date')==today.isoformat():
        from copy import deepcopy
        sections.update(deepcopy(previous.get('sections',{})))
    for category,collector in (('keirin',verified_sources.keirin),('auto',verified_sources.auto),('soda',verified_sources.soda)):
        if only is None or category in only or category not in sections:
            try:
                sections[category]=collector(s,today,previous,active)
            except Exception as exc:
                log.exception('%s 取得処理失敗',category)
                sections[category]=verified_sources.cached_section(previous,today,category) or bad(exc)
    if only is not None and 'mori' not in only and 'mori' in sections:
        out['finals']=finals.collect(s,today,sections,active,previous)
        return out
    if today<datetime.now(TZ).date():
        sections['mori']=collect_past_mori(s,today)
        # Historical rider results can inherit same-day grade/slot only from a
        # confirmed venue meeting, never from the *current* future calendar.
        item=sections['mori'].get('item')
        if item and item.get('type')=='today':
            matches=[x for x in sections['auto'].get('items',[])
                     if x['name']==item['name'] or
                        (item['name']=='川口' and x['name']=='川口２')]
            if len(matches)==1:
                for field in ('grade','timeType'):
                    if matches[0].get(field):item[field]=matches[0][field]
        if item and item.get('type')=='today':
            mori_start_times(s,item,previous,today)
        if sections['mori']['status']=='error' and isinstance(previous,dict) and previous.get('date')==today.isoformat():
            old=previous.get('sections',{}).get('mori')
            if isinstance(old,dict) and old.get('status') in ('ok','cached') and old.get('item',{}).get('source')=='historical-results':
                sections['mori']=dict(old,status='cached',note='同日・前回確認済みの出走履歴を表示')
        out['finals']=finals.collect(s,today,sections,active,previous)
        return out
    candidates={}
    for url,parser,source in (
            (ASSEN,parse_assen,'official'),
            (MORI,parse_mori_calendar,'winticket'),
            (ODDSPARK,parse_mori,'oddspark'),
            (mori_racecards.ODDSPARK_DESKTOP,mori_racecards.oddspark_desktop_assignments,'oddspark-desktop')):
        try:
            for item in parser(fetch(s,url),today):
                candidate=dict(item)
                dt=date.fromisoformat(candidate['date'])
                if dt<today or candidate.get('name') not in AUTO_NAMES:continue
                candidate.setdefault('type','today' if dt==today else 'next')
                candidate.setdefault('sourceUrl',url)
                candidate['verifiedOn']=today.isoformat()
                candidates.setdefault((candidate['date'],candidate['name']),[]).append((source,candidate))
        except Exception as e:log.warning('森選手 %s 日程取得失敗: %s',source,e)
    import os
    if os.environ.get('MORI_BROWSER_SEARCH')=='1':
        try:
            for candidate in mori_racecards.browser_official_assignments(today):
                candidate['verifiedOn']=today.isoformat()
                candidates.setdefault((candidate['date'],candidate['name']),[]).append(
                    ('official-national-search',candidate))
        except Exception as exc:log.warning('森選手 公式全国あっせん検索: %s',exc)
        if not any(iso>today.isoformat() for iso,venue in candidates):
            try:
                for candidate in mori_racecards.browser_profile_assignments(today):
                    candidate['verifiedOn']=today.isoformat()
                    candidates.setdefault((candidate['date'],candidate['name']),[]).append(
                        ('official-profile-browser',candidate))
            except Exception as exc:log.warning('森選手 公式プロフィール: %s',exc)
    # A host's explicitly dated entrant list is independent of the three
    # blocked profile endpoints; never infer entry from a venue calendar.
    try:
        for candidate in mori_racecards.kawaguchi_night_assignment(
                fetch(s,MORI_KAWAGUCHI_NIGHT),today):
            candidate['verifiedOn']=today.isoformat()
            candidates.setdefault((candidate['date'],candidate['name']),[]).append(
                ('kawaguchi-featured',candidate))
    except Exception as e:log.info('森選手 川口公式注目選手: %s',e)
    # Dated rider entries are independent of the three profile endpoints:
    # all three often return HTTP 403 from GitHub-hosted runners.  Read only
    # confirmed meetings (and independently confirm today's name and race).
    if sections['auto'].get('status') in ('ok','cached','partial','error'):
        seen_venues=set()
        # Even when schedule parsing fails, query every venue's dated card.
        meetings=sections['auto'].get('items',[])
        if sections['auto'].get('status')!='ok':
            meetings=[*meetings,*[{'name':name} for name in AUTO_NAMES]]
        for meeting in meetings:
            venue=meeting.get('name')
            if venue=='川口２':venue='川口'
            if venue not in AUTO_NAMES or venue in seen_venues:continue
            seen_venues.add(venue)
            url=MORI_DATED_RACE.format(
                venue=mori_racecards.CODES[venue],day=today.isoformat())
            try:
                races=mori_racecards.predictions(fetch(s,url),today,venue)
                if races:
                    candidate={'date':today.isoformat(),'name':venue,
                               'type':'today','races':races,
                               'race':races[0],'source':'dated-entrant-list'}
                    candidates.setdefault((candidate['date'],venue),[]).append(
                        ('dated-racecard',candidate))
            except Exception as exc:
                log.warning('森選手 %s 当日出走表取得失敗: %s',venue,exc)
    # Confirm independently listed event entrants for known future meetings.
    # Also discover all five venues' near-term starts from an available monthly
    # schedule when profile pages have no future entries.
    roster_targets={}
    for (iso,venue),records in list(candidates.items()):
        if iso>today.isoformat():roster_targets[(iso,venue)]=None
    if not roster_targets:
        try:
            import calendar
            for monthday in (today,(today.replace(day=1)+timedelta(days=32)).replace(day=1)):
                html=fetch(s,verified_sources.AUTO_MONTH.format(year=monthday.year,month=monthday.month))
                for n in range(1,calendar.monthrange(monthday.year,monthday.month)[1]+1):
                    target=monthday.replace(day=n)
                    if not 0<(target-today).days<=21:continue
                    for row in parse_auto_calendar(html,target):
                        if row.get('name') in AUTO_NAMES and row.get('day')=='初日':
                            roster_targets[(target.isoformat(),row['name'])]=row
        except Exception as exc:log.info('森選手 開催日程一覧: %s',exc)
    for (iso,venue),row in sorted(roster_targets.items())[:12]:
        target=date.fromisoformat(iso)
        uri=mori_racecards.WINTICKET_ROSTER.format(slug=mori_racecards.SLUGS[venue],
            day=target.strftime('%Y%m%d'),code=mori_racecards.CODES[venue][-2:])
        try:
            candidate=mori_racecards.winticket_roster_assignment(fetch(s,uri),today,venue,target)
            if candidate:
                candidate['verifiedOn']=today.isoformat()
                if row:candidate.update({k:row[k] for k in ('grade','timeType') if row.get(k)})
                candidates.setdefault((iso,venue),[]).append(('winticket-roster',candidate))
        except Exception as exc:
            log.info('森選手 開催別出場者一覧 %s %s: %s',iso,venue,exc)
            if '403' in str(exc) or 'アクセス制限' in str(exc):break
    future=[]
    if candidates:
        scored=[]
        for key,records in candidates.items():
            sources={name for name,_ in records}
            item=next((x for _,x in records if x.get('type')=='today' and isinstance(x.get('race'),int)),None)
            if item is None:item=next((x for name,x in records if name=='official'),records[0][1])
            item=dict(item)
            # Match only same-date, same-venue evidence for grade and slot.
            for _,evidence in records:
                for field in ('grade','timeType','meetingEnd','sourceUrl'):
                    if evidence.get(field):item.setdefault(field,evidence[field])
            item['confirmedBy']=sorted(sources)
            if item.get('type')=='next' and item['date']>today.isoformat():
                future.append(dict(item))
            races=mori_race_numbers(records)
            if races:
                item['races']=races
                item['race']=races[0]  # preserve the existing single-race data field
            scored.append((item['date'],0 if len(sources)>=2 else 1,0 if 'official' in sources else 1,item))
        item=min(scored,key=lambda x:x[:3])[3]
        # Resolve the exact future/current event in the published calendar.
        # Do not invent a grade/time from the rider's biography or past races.
        scheduled=date.fromisoformat(item['date'])
        try:
            monthly_html=auto_html if 'auto_html' in locals() else fetch(s,AUTO)
            venue_html=None
            if item['name']=='川口':
                try:venue_html=fetch(s,KAWAGUCHI_SCHEDULE)
                except Exception as e:log.info('森選手の川口公式開催日程を照合できません: %s',e)
            item.update(mori_meeting_metadata(monthly_html,scheduled,item['name'],venue_html))
        except Exception as e:log.warning('森選手の次回開催属性を確認できません: %s',e)
        # The verified race-calendar row contains the correct meeting
        # grade/slot, even when WINTICKET's month endpoint is unavailable.
        if item['type']=='today':
            matching=[r for r in sections['auto'].get('items',[])
                      if r.get('name')==item['name']]
            if len(matching)==1:
                for field in ('grade','timeType'):
                    if matching[0].get(field):
                        item.setdefault(field,matching[0][field])
        if item['type']=='today' and not item.get('races') and not isinstance(item.get('race'),int):
            sections['mori']={'status':'partial','items':[],'item':item,'message':'出走R確認中'}
        else:sections['mori']=ok(item=item)
        mori_start_times(s,item,previous,today)
    else:
        retained=mori_future_assignments(
            previous.get('sections',{}).get('mori',{}) if isinstance(previous,dict) else {},today)
        cached=retained[0] if retained else mori_previous_item(previous,today)
        if not cached:
            retained=mori_recent_assignments(today)
            cached=retained[0] if retained else None
        if cached:
            sections['mori']=dict(ok(item=cached),status='cached',futureAssignments=retained,
                                  note='取得元が失敗したため、直近の確認済み次回予定を継続')
            log.warning('森選手: 確認済みの次回予定を継続 %s %s (元データ日付 %s)',
                        cached['date'],cached['name'],
                        cached.get('retainedFromDate',today.isoformat()))
        else:
            sections['mori']=bad('公式・WINTICKET・オッズパークの日程を確認できません')
    # Fresh future assignments survive even while today's actual race is shown.
    # Do not revive stale assignments if a newer confirmed future is present.
    if future:
        # Partial source success is not proof that other future meetings were
        # cancelled. Keep separately verified later dates within the TTL.
        prior=mori_future_assignments(
            previous.get('sections',{}).get('mori',{}) if isinstance(previous,dict) else {},today)
        if not prior:prior=mori_recent_assignments(today)
        sections['mori']['futureAssignments']=mori_future_assignments(
            {'futureAssignments':future+prior},today)
    elif sections['mori'].get('status') in ('ok','cached','partial'):
        stored=mori_future_assignments(
            previous.get('sections',{}).get('mori',{}) if isinstance(previous,dict) else {},today)
        if not stored:
            stored=mori_recent_assignments(today)
        if stored:sections['mori']['futureAssignments']=stored
    out['finals']=finals.collect(s,today,sections,active,previous)
    return out

def load_same_date_evidence(target,snapshot,root=ROOT):
    """Merge tomorrow's reserve, archived records and the last saved day.

    Old data are accepted only when the target *date is identical*. The
    newly fetched schedule still wins on confirmed values and can suppress
    a previously listed venue when a comprehensive source is available.
    """
    paths=(Path(root)/'data'/'forecast'/(target.isoformat()+'.json'),
           Path(root)/'data'/'history'/(target.isoformat()+'.json'),
           Path(snapshot))
    accumulated=None
    for path in paths:
        try:
            if not path.is_file():continue
            candidate=json.loads(path.read_text(encoding='utf-8'))
            if (not isinstance(candidate,dict) or
                candidate.get('date')!=target.isoformat() or
                not isinstance(candidate.get('sections'),dict)):
                continue
            accumulated=(history_cache.merge(accumulated,candidate)
                         if accumulated is not None else candidate)
        except (OSError,ValueError,TypeError):
            continue
    return accumulated


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--date')
    parser.add_argument('--output',default=str(ROOT/'data'/'today.json'))
    args=parser.parse_args()
    today=date.fromisoformat(args.date) if args.date else datetime.now(TZ).date()
    snapshot=Path(args.output)
    previous=load_same_date_evidence(today,snapshot)
    out=collect(today,session(),previous)
    # Same-date previously verified records survive an incomplete refresh,
    # whether they came from the day's earlier run or the history folder.
    if isinstance(previous,dict) and previous.get('date')==today.isoformat():
        out=history_cache.merge(previous,out)
    override=ROOT/'overrides'/(today.isoformat()+'.json')
    if override.exists():
        patch=json.loads(override.read_text(encoding='utf-8'))
        for key,value in patch.get('sections',{}).items():
            if key in out['sections']:out['sections'][key]=value
        if 'finals' in patch:
            out['finals']=patch['finals']
        out['overridden']=True
    out['fetchHealth']={k:dict(v) for k,v in sorted(FETCH_HEALTH.items())}
    dst=Path(args.output);dst.parent.mkdir(parents=True,exist_ok=True)
    dst.write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    log.info('保存: %s / %s',dst,{k:(v['status'],len(v.get('items',[]))) for k,v in out['sections'].items()})

if __name__=='__main__':main()
