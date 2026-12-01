"""Independent host-venue schedules for Hamamatsu and Sanyo.

Only a year/month-qualified official calendar and its 本場開催 row can
confirm a date beyond the present day. A dated today/tomorrow announcement
may confirm the immediate date, but never a historical/future occurrence.
An empty calendar result is NOT proof that no racing takes place.
"""
import calendar
from datetime import date, datetime, timedelta
import re
from unicodedata import normalize

from bs4 import BeautifulSoup

HAMAMATSU_CALENDAR = 'https://www.hamamatsuauto.jp/calendar/'
HAMAMATSU_HOME = 'https://www.hamamatsuauto.jp/'
SANYO_CALENDAR = 'https://sanyoauto.jp/calendar/'
SANYO_HOME = 'https://sanyoauto.jp/'


def clean(text):
    return normalize('NFKC', str(text or '')).replace('\u3000', ' ').strip()


def grade_from_event(label, u):
    text = clean(label).replace(' ', '')
    found = re.search(r'特G(?:III|II|I|[123])|SG|G(?:III|II|I|[123])', text, re.I)
    if found:
        return u.autorace_grade(found.group(0))
    if '普通' in text:
        return '普通'
    return None


def slot_from_event(label, u):
    text = clean(label)
    slot = u.race_time_type(text)
    if slot:
        return slot
    if re.search(r'(?<![A-Za-z])(?:OMN|MN)(?![A-Za-z])', text, re.I):
        return 'ミッドナイト'
    return 'デイ' if 'デイ' in text or 'アーリー' in text else None


def _event_row(table):
    for tr in table.find_all('tr'):
        cells = tr.find_all(['th', 'td'], recursive=False)
        if not cells:
            continue
        if clean(cells[0].get_text(' ', strip=True)).replace(' ', '') == '本場開催':
            return cells[1:]
    return []


def _date_header_valid(table, selected):
    """Reject unrelated tables and any month lacking a full day-number header."""
    for tr in table.find_all('tr'):
        cells = tr.find_all(['th', 'td'], recursive=False)
        numbers = []
        for cell in cells:
            value = clean(cell.get_text(' ', strip=True))
            if value.isdecimal():
                numbers.append(int(value))
        if numbers == list(range(1, calendar.monthrange(selected.year, selected.month)[1]+1)):
            return True
    return False


def _month_tables(soup, selected, venue):
    """Locate only the independently year/month-qualified host calendar."""
    target = re.compile(rf'(?<!\d){selected.year}\s*年\s*{selected.month}\s*月(?!\d)')
    tables = []
    for heading in soup.find_all(['h2', 'h3', 'h4', 'caption']):
        if not target.search(clean(heading.get_text(' ', strip=True))):
            continue
        table = heading.find_parent('table') if heading.name == 'caption' else heading.find_next('table')
        if table is None or not _event_row(table) or not _date_header_valid(table, selected):
            continue
        if heading.name != 'caption':
            # A missing table must not make this heading point at the next
            # month (especially when both months contain 31 days).
            intervening=heading.find_next(['h2','h3','h4','caption','table'])
            if intervening is not table:
                continue
        if table not in tables:tables.append(table)
    if not tables and venue == '山陽':
        # Official Sanyo uses a month-tab strip followed by one table per month.
        # Require a one-to-one, ordered match, including every date column.
        month_rx=re.compile(r'(20\d{2})\s*年\s*(\d{1,2})\s*月')
        labels=[]
        for element in soup.find_all(['li','button','a']):
            label=month_rx.fullmatch(clean(element.get_text(' ',strip=True)))
            if label:
                pair=tuple(map(int,label.groups()))
                if pair not in labels:labels.append(pair)
        grids=[t for t in soup.find_all('table') if _event_row(t)]
        if len(labels)==len(grids) and labels==sorted(labels) and (selected.year,selected.month) in labels:
            candidate=grids[labels.index((selected.year,selected.month))]
            if _date_header_valid(candidate,selected):tables=[candidate]
    return tables


def _grid_cells(table, selected, u):
    """Map the actual colspan cells to dates, preserving event identity."""
    col=1
    events=[]
    for cell in _event_row(table):
        try:
            span=int(cell.get('colspan',1))
            if span<1:raise ValueError()
        except (ValueError,TypeError):
            raise ValueError('公式カレンダーの開催日列が不正')
        first,last=col,col+span-1
        col+=span
        label=clean(cell.get_text(' ',strip=True))
        for img in cell.find_all('img'):
            label+=' '+clean(img.get('alt'))
        grade=grade_from_event(label,u)
        slot=slot_from_event(label,u)
        event=None
        if label and not any(x in label for x in ('場外発売','発売所')) and (grade or slot):
            # Match the entire normalized event label and its explicit
            # attributes, never only a generic grade or a time category.
            event=(''.join(label.split()),grade,slot)
        events.append((first,last,event))
    if col-1!=calendar.monthrange(selected.year,selected.month)[1]:
        raise ValueError('公式カレンダーの本場開催の日数が不一致')
    return events


def _adjacent_cells(soup, month, venue, u):
    tables=_month_tables(soup,month,venue)
    if len(tables)!=1:return None
    return _grid_cells(tables[0],month,u)


def month_grid_meetings(html, selected, venue, u):
    """Read official host calendars across month and year boundaries.

    A matching event at adjacent month edges is a continuous meeting.
    If an adjacent month is unavailable, leave the affected boundary
    unknown rather than inventing an initial or final day.
    """
    soup=BeautifulSoup(html,'html.parser')
    title=clean(soup.title.get_text(' ',strip=True)) if soup.title else ''
    if venue not in title or '開催日程' not in clean(soup.get_text(' ',strip=True)):
        raise ValueError(venue+'公式開催カレンダーの見出しがありません')
    month=selected.replace(day=1)
    days=calendar.monthrange(selected.year,selected.month)[1]
    matched=[]
    for table in _month_tables(soup,selected,venue):
        for first,last,event in _grid_cells(table,selected,u):
            if not event or not first<=selected.day<=last:continue
            start=selected.replace(day=first)
            end=selected.replace(day=last)
            # A month-edge cell may be just a fragment of a multi-day
            # meeting. Check the neighboring month before assigning days.
            if first==1:
                previous=month-timedelta(days=1)
                cells=_adjacent_cells(soup,previous,venue,u)
                if cells is None:
                    start=None
                elif cells[-1][2]==event:
                    pfirst,_,_=cells[-1]
                    start=previous.replace(day=pfirst) if pfirst>1 else None
            if last==days:
                following=end+timedelta(days=1)
                cells=_adjacent_cells(soup,following,venue,u)
                if cells is None:
                    end=None
                elif cells[0][2]==event:
                    _,nlast,_=cells[0]
                    end=following.replace(day=nlast) if nlast<calendar.monthrange(following.year,following.month)[1] else None
            day=None
            if end==selected and ((start is not None and start<selected) or first<selected.day):
                day='最終日'
            elif start is not None:
                day=u.day_label(selected,start,end) if end is not None else (
                    '初日' if selected==start else str((selected-start).days+1)+'日目')
            matched.append({'name':venue,'grade':event[1],'day':day,'timeType':event[2]})
    if len(matched)>1:
        distinct={(x['grade'],x['day'],x['timeType']) for x in matched}
        if len(distinct)>1:
            raise ValueError(venue+'公式カレンダーに対象日の開催が重複')
    return matched[:1]


def homepage_meetings(html, selected, venue, u):
    """Conservative date-checked current-day backup, even if the page is stale.

    The page may still say 'tomorrow' after midnight: use its printed month/day,
    never the label as the date. Never apply a current homepage to past dates.
    """
    if abs((selected - datetime.now(u.TZ).date()).days) > 1:
        return []
    soup = BeautifulSoup(html, 'html.parser')
    title = clean(soup.title.get_text(' ', strip=True)) if soup.title else ''
    if venue not in title:
        raise ValueError(venue + '公式トップページの見出しがありません')
    text = clean(soup.get_text(' ', strip=True))
    head = re.compile(r'(?:本日|今日|明日)のレース\s*(\d{1,2})月\s*(\d{1,2})日')
    for m in head.finditer(text):
        if (int(m.group(1)), int(m.group(2))) != (selected.month, selected.day):
            continue
        until_next = head.search(text, m.end())
        section = text[m.end():until_next.start() if until_next else m.end()+800]
        local = re.search(r'(?:本場開催|本場)\s*(.*?)(?:場外開催|場外|開催日程|出走表)', section)
        if not local:
            continue
        label = clean(local.group(1))[:220]
        if not label or '開催レースはありません' in label or 'レースはありません' in label:
            return []
        # A locally announced meeting is valid evidence of its venue/date.
        # Its grade and time category remain unknown if not explicitly given.
        return [{'name': venue, 'grade': grade_from_event(label, u),
                 'day': None, 'timeType': slot_from_event(label, u)}]
    return []
