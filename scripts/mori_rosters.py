"""Discover upcoming meetings independently of blocked player profiles.

Only an event-specific roster with a matching date/host and an active Mori
entry can create an assignment. Calendar rows are search targets, never
evidence that a particular rider will attend.
"""
from __future__ import annotations
import asyncio
import calendar
from concurrent.futures import ThreadPoolExecutor
from datetime import date,timedelta
import logging
import re
from urllib.parse import urljoin,urlsplit
from unicodedata import normalize
from bs4 import BeautifulSoup
import autorace_official
import autorace_local
import autorace_extra
import mori_racecards

log=logging.getLogger('assembly.mori_rosters')
CHARILOTO='https://www.chariloto.com/auto/calendars/'
PRINT='https://autorace.jp/race_info/Player/Print/{slug}/{day}'
HOSTS=mori_racecards.SLUGS
HORIZON=31
MAX_EVENTS=40

def compact(value):
    return re.sub(r'\s+','',normalize('NFKC',str(value or '')))

def official_url(venue,day):
    return PRINT.format(slug=HOSTS[venue],day=day.isoformat())

def months(selected):
    result=[]
    for offset in range(HORIZON+1):
        day=selected+timedelta(days=offset)
        first=day.replace(day=1)
        if first not in result:result.append(first)
    return result

def chariloto_starts(html,selected,u):
    """Parse only the exact dated auto grid; colspan means actual duration.
    First-of-month cells can be continuations, so never infer a first day
    unless a dated roster itself confirms it.
    """
    soup=BeautifulSoup(html,'html.parser')
    heading=next((h for h in soup.find_all(['h1','h2']) if re.search(
        r'オートレース開催日程・スケジュール[（(](20\d{2})年(\d{1,2})月[）)]',
        compact(h.get_text(' ',strip=True)))),None)
    if heading is None:raise ValueError('チャリロト月別日程の対象年月なし')
    m=re.search(r'(20\d{2})年(\d{1,2})月',compact(heading.get_text(' ',strip=True)))
    y,mo=map(int,m.groups())
    days=calendar.monthrange(y,mo)[1]
    out={}
    for table in soup.find_all('table'):
        rows=table.find_all('tr')
        if not rows:continue
        headers=[compact(c.get_text(' ',strip=True)) for c in rows[0].find_all(['td','th'],recursive=False)]
        if headers[1:]!=[str(n) for n in range(1,days+1)]:continue
        seen=set(); tentative=[]
        for tr in rows[1:]:
            cells=tr.find_all(['td','th'],recursive=False)
            if not cells:continue
            venue=compact(cells[0].get_text(' ',strip=True))
            if venue=='川口2':venue='川口'
            elif venue not in HOSTS:continue
            seen.add(venue);cursor=1; row=[]
            for cell in cells[1:]:
                try:span=int(cell.get('colspan','1'))
                except ValueError:span=0
                if span<1 or cursor+span-1>days:break
                label=compact(cell.get_text(' ',strip=True)+' '+ ' '.join(x.get('alt','') for x in cell.find_all('img')))
                gm=re.search(r'(特G(?:III|II|I|[123])|SG|G(?:III|II|I|[123])|普通)',label,re.I)
                if gm:
                    first=date(y,mo,cursor)
                    if 0<(first-selected).days<=HORIZON:
                        suffix=label[gm.end():]
                        slot=('ミッドナイト' if 'MD' in suffix.upper() else
                              'モーニング' if 'MO' in suffix.upper() else
                              'ナイター' if 'N' in suffix.upper() else u.race_time_type(label))
                        if slot is None:slot='デイ'
                        row.append((first,venue,{'grade':u.autorace_grade(gm.group(1)),
                            'timeType':slot,'calendarSource':'チャリロト月別日程'}))
                cursor+=span
            if cursor==days+1:tentative.extend(row)
        if seen!=set(HOSTS):continue
        for first,venue,meta in tentative:out[(first,venue)]=meta
    if not out and not any(0<(date(y,mo,n)-selected).days<=HORIZON for n in range(1,days+1)):
        return {}
    return out

def discover(s,selected,u,known=()):
    """Fetch each calendar once; enumerate initial days over the same horizon."""
    targets={}
    def add(first,venue,row,source):
        if venue=='川口２':venue='川口'
        if venue not in HOSTS or not 0<(first-selected).days<=HORIZON:return
        key=(first,venue)
        existing=targets.setdefault(key,{'calendarSources':[]})
        if source not in existing['calendarSources']:existing['calendarSources'].append(source)
        for field in ('grade','timeType','meetingEnd'):
            if row.get(field) and not existing.get(field):existing[field]=row[field]
    for first,venue,row in known:add(first,venue,row or {},'選手別情報')
    calendars=[
        ('JKA年間グレード',autorace_official.JKA_GRADE_CALENDAR,autorace_official.grade_meetings),
        ('川口公式',autorace_official.KAWAGUCHI_CALENDAR,autorace_official.kawaguchi_meetings),
        ('伊勢崎公式',autorace_official.ISESAKI_CALENDAR,autorace_official.isesaki_meetings),
        ('飯塚公式出走表',autorace_official.IIZUKA_RACECARDS,autorace_official.iizuka_racecards),
        ('浜松公式',autorace_local.HAMAMATSU_CALENDAR,lambda h,d,u:autorace_local.month_grid_meetings(h,d,'浜松',u)),
        ('山陽公式',autorace_local.SANYO_CALENDAR,lambda h,d,u:autorace_local.month_grid_meetings(h,d,'山陽',u))]
    for month in months(selected):
        calendars.append(('オートレースラボ',f'https://autoracelab.com/schedule/{month.year}/{month.month:02d}/',autorace_extra.schedule_meetings))
    calendars.append(('オートレースラボ',autorace_extra.SCHEDULE,autorace_extra.schedule_meetings))
    for source,url,parser in calendars:
        try:html=u.fetch(s,url)
        except Exception as exc:
            log.info('開催別探索 %s %s',source,exc);continue
        for offset in range(1,HORIZON+1):
            day=selected+timedelta(days=offset)
            try:
                for row in parser(html,day,u):
                    if row.get('day') in ('初日','1日目'):add(day,row.get('name'),row,source)
            except Exception as exc:
                log.debug('開催別探索 %s %s %s',source,day,exc)
    try:
        html=u.fetch(s,CHARILOTO)
        for (first,venue),meta in chariloto_starts(html,selected,u).items():
            add(first,venue,meta,'チャリロト月別日程')
    except Exception as exc:log.info('開催別探索 チャリロト %s',exc)
    # The host publishes article links before the first-day PDF is available.
    try:
        html=u.fetch(s,autorace_official.IIZUKA_NEWS)
        articles=set()
        for offset in range(1,HORIZON+1):
            articles.update(autorace_official.iizuka_news_links(html,selected+timedelta(days=offset),u))
        for url in sorted(articles):
            article=u.fetch(s,url)
            for offset in range(1,HORIZON+1):
                day=selected+timedelta(days=offset)
                for row in autorace_official.iizuka_news_meeting(article,day,u):
                    if row.get('day')=='初日':add(day,'飯塚',row,'飯塚公式開催案内')
    except Exception as exc:log.info('開催別探索 飯塚公式案内 %s',exc)
    # WINTICKET remains optional; one 403 ends this provider only.
    for month in months(selected):
        try:html=u.fetch(s,f'https://www.winticket.jp/autorace/schedules/{month.year}{month.month:02d}')
        except Exception as exc:
            log.info('開催別探索 WINTICKET %s',exc)
            if '403' in str(exc):break
            continue
        for n in range(1,calendar.monthrange(month.year,month.month)[1]+1):
            day=month.replace(day=n)
            if not 0<(day-selected).days<=HORIZON:continue
            try:
                for row in u.parse_auto_calendar(html,day):
                    if row.get('day')=='初日':add(day,row.get('name'),row,'WINTICKET月別')
            except Exception:continue
    return targets

def parse_official(html,selected,venue,start):
    """Require an actual roster, exact dated event header and active rider row.
    A blank dynamic page or generic menu is not a negative result.
    """
    soup=BeautifulSoup(html,'html.parser')
    for node in soup(['script','style','noscript']):node.decompose()
    if not any('出場選手' in compact(h.get_text(' ',strip=True)) for h in soup.find_all(['h1','h2','h3','title'])):
        raise ValueError('出場選手情報見出しなし')
    period=re.compile(r'(20\d{2})[年/-](\d{1,2})[月/-](\d{1,2})日?(?:\([^)]*\))?[～〜~－-](?:(20\d{2})[年/-])?(?:(\d{1,2})[月/-])?(\d{1,2})日?(?:\([^)]*\))?')
    scope=None;end=None
    # A roster table must be within a dated venue-qualified container. Avoid
    # generic navigation (all five venue names) and unrelated news.
    for table in soup.find_all('table'):
        heads=compact(' '.join(x.get_text(' ',strip=True) for x in table.find_all('th')))
        if not ('選手' in heads and ('期' in heads or 'ランク' in heads or '級' in heads or '登録' in heads)):continue
        for parent in [table,*list(table.parents)[:6]]:
            # inspect headings / text outside roster cells; roster riders
            # include their home tracks and must not establish host identity.
            label=compact(' '.join(x.get_text(' ',strip=True) for x in parent.find_all(['h1','h2','h3','h4','caption','p','div'],recursive=False) if not x.find('table') and len(x.get_text(' ',strip=True))<600))
            if parent is table:label=compact(table.caption.get_text(' ',strip=True)) if table.caption else ''
            if venue not in label:continue
            if len({x for x in HOSTS if x in label})!=1:continue
            for dm in period.finditer(label):
                y,mo,d,ey,em,ed=dm.groups()
                try:
                    first=date(int(y),int(mo),int(d));month=int(em or mo)
                    last=date(int(ey or (int(y)+(month<int(mo)))),month,int(ed))
                except ValueError:continue
                if first==start and selected<first<=last and (last-first).days<=10:
                    scope=parent;end=last;break
            if scope is not None:break
        if scope is not None:break
    if scope is None:raise ValueError('公式出場選手一覧の開催期間・開催場未照合')
    tables=scope.find_all('table') if scope.name!='table' else [scope]
    count=0;positive=False;withdrawn=False
    for table in tables:
        heads=compact(' '.join(x.get_text(' ',strip=True) for x in table.find_all('th')))
        if not ('選手' in heads and ('期' in heads or 'ランク' in heads or '級' in heads or '登録' in heads)):continue
        for tr in table.find_all('tr'):
            cells=[compact(c.get_text(' ',strip=True)) for c in tr.find_all('td',recursive=False)]
            if not cells:continue
            if any(re.fullmatch(r'[一-龯々ぁ-んァ-ヶー]{2,}(?:選手)?',x) for x in cells):count+=1
            if any(re.fullmatch(r'森且行(?:選手)?',x) for x in cells):
                if re.search(r'欠場|取消|取り消し|あっせん解除|不参加',compact(tr.get_text(' ',strip=True))):withdrawn=True
                else:positive=True
    if count<5:raise ValueError('公式出場選手一覧の実データ不足')
    if withdrawn or not positive:return None
    return {'date':start.isoformat(),'meetingEnd':end.isoformat(),'name':venue,
            'type':'next','source':'official-event-roster','sourceUrl':official_url(venue,start)}

async def browser_rosters(targets,selected):
    """Render ordinary public official pages; stop on access denial."""
    from playwright.async_api import async_playwright
    output={}; sem=asyncio.Semaphore(3)
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(channel='chrome',headless=True)
        try:
            async def one(key):
                first,venue=key
                async with sem:
                    page=await browser.new_page(locale='ja-JP',timezone_id='Asia/Tokyo')
                    try:
                        response=await page.goto(official_url(venue,first),wait_until='domcontentloaded',timeout=10000)
                        if not response or response.status>=400:return
                        await page.wait_for_function("""() => [...document.querySelectorAll('table')].some(t => t.querySelectorAll('tr').length >= 6 && t.innerText.includes('選手'))""",timeout=6000)
                        output[key]=parse_official(await page.content(),selected,venue,first)
                    except Exception as exc:log.info('公式開催別ブラウザ %s %s: %s',first,venue,str(exc)[:160])
                    finally:await page.close()
            try:await asyncio.wait_for(asyncio.gather(*(one(k) for k in targets)),timeout=100)
            except asyncio.TimeoutError:log.warning('公式開催別ブラウザ探索上限')
        finally:await browser.close()
    return output

def collect(s,selected,u,known=(),browser=False):
    targets=discover(s,selected,u,known)
    keys=sorted(targets)[:MAX_EVENTS]
    log.info('森選手 開催別探索: %s件 / %s場 / %s日先',len(keys),len({k[1] for k in keys}),HORIZON)
    unresolved=[];confirmed={};negatives=set()
    def static(key):
        first,venue=key
        try:return key,True,parse_official(u.fetch(s,official_url(venue,first)),selected,venue,first)
        except Exception as exc:
            log.info('公式開催別 %s %s: %s',first,venue,str(exc)[:160])
            # Do not try rendering a response explicitly denied by the site.
            return key,False,'403' not in str(exc) and '405' not in str(exc) and '429' not in str(exc)
    with ThreadPoolExecutor(max_workers=3) as pool:
        for key,ok,value in pool.map(static,keys):
            if ok:
                if value:confirmed[key]=value
                else:negatives.add(key)
            elif value:unresolved.append(key)
    if browser and unresolved:
        try:
            for key,value in asyncio.run(browser_rosters(unresolved,selected)).items():
                if value:confirmed[key]=value
                else:negatives.add(key)
        except Exception as exc:log.warning('公式開催別ブラウザ失敗: %s',exc)
    # WINTICKET is useful only while it accepts requests. Do not repeatedly
    # call the same blocked host for dozens of meetings.
    for first,venue in keys:
        key=(first,venue)
        if key in confirmed or key in negatives:continue
        uri=mori_racecards.WINTICKET_ROSTER.format(slug=HOSTS[venue],day=first.strftime('%Y%m%d'),code=mori_racecards.CODES[venue][-2:])
        try:
            value=mori_racecards.winticket_roster_assignment(u.fetch(s,uri),selected,venue,first)
            if value:confirmed[key]=value
        except Exception as exc:
            if any(code in str(exc) for code in ('403','405','429','アクセス制限')):break
            log.info('WINTICKET開催別 %s %s: %s',first,venue,str(exc)[:160])
    results=[]
    for key,item in sorted(confirmed.items()):
        for field in ('grade','timeType'):
            if targets[key].get(field):item.setdefault(field,targets[key][field])
        item['calendarSources']=targets[key]['calendarSources']
        results.append(item)
    audit={'horizonDays':HORIZON,'candidateMeetings':len(keys),'venues':sorted({k[1] for k in keys}),
           'rostersVerified':len(confirmed)+len(negatives),'moriMatches':len(confirmed),
           'unresolvedMeetings':len(keys)-len(confirmed)-len(negatives),'truncated':len(targets)>MAX_EVENTS}
    log.info('森選手 開催別探索結果: %s',audit)
    return results,audit
