"""Date-specific publicly published Mori race-card evidence.

A racer-profile calendar can return 403 in GitHub Actions even while dated
racecards work. Use an independently dated and venue-qualified entry list.
Only emit the rider's race identity, not the provider's prediction table.
"""
from datetime import date
import re
from unicodedata import normalize
from bs4 import BeautifulSoup

PREDICTIONS='https://www.chariloto.com/auto/predictions/{venue}/{day}'
KAWAGUCHI_NIGHT='https://www.kawaguchiauto.jp/nightrace/'
CODES={'川口':'002','伊勢崎':'003','浜松':'004','飯塚':'005','山陽':'006'}


def compact(value):
    return re.sub(r'\s+','',normalize('NFKC',str(value or '')))


def meeting_presence(html, selected, venue):
    """Confirm venue presence only from a dated card with actual race rows.

    Do not reuse prediction data, and do not guess the grade/day/slot.
    A heading-only page, wrong-date page or empty table is not evidence.
    """
    if venue not in CODES:
        raise ValueError('対象外のオートレース場')
    soup=BeautifulSoup(html,'html.parser')
    for node in soup(['script','style','noscript']):
        node.decompose()
    headings=[compact(h.get_text(' ',strip=True)) for h in soup.find_all('h1')]
    day=f'{selected.year}年{selected.month}月{selected.day}日'
    if (venue+'オート予想' not in headings or
        day+venue+'オートレース' not in compact(soup.get_text(' ',strip=True))[:4000]):
        raise ValueError('チャリロトの対象日付・開催場が一致しません')
    # Require a numbered race and a populated entrant row in a table
    # with the specific race/vehicle/runner headings, not navigation.
    for table in soup.find_all('table'):
        heads=compact(' '.join(h.get_text(' ',strip=True) for h in table.find_all('th')))
        if not all(label in heads for label in ('レース','車番','選手名')):
            continue
        for tr in table.find_all('tr'):
            cells=tr.find_all('td',recursive=False)
            if len(cells)<4:
                continue
            if not re.fullmatch(r'(1[0-2]|[1-9])R',compact(cells[0].get_text(' ',strip=True)),re.I):
                continue
            values=[compact(c.get_text(' ',strip=True)) for c in cells[1:]]
            if any(re.fullmatch(r'[1-8]',a) and re.fullmatch(r'[一-龯々ぁ-んァ-ヶー]{2,}',b)
                   for a,b in zip(values,values[1:])):
                return {'name':venue,'grade':None,'day':None,'timeType':None}
    raise ValueError('チャリロトの対象日に実際の出走表を確認できません')


def predictions(html, selected, venue):
    """Read only racer names attached to a numbered race in a dated card.

    A page-wide '森且行' search is unsafe: navigation, news and historical
    stats can mention the rider without his being an entrant today.
    """
    if venue not in CODES:
        raise ValueError('対象外のオートレース場')
    soup=BeautifulSoup(html,'html.parser')
    headings=[compact(h.get_text(' ',strip=True)) for h in soup.find_all('h1')]
    if venue+'オート予想' not in headings:
        raise ValueError('チャリロトの対象開催場の予想見出しがありません')
    text=compact(soup.get_text(' ',strip=True))
    day=f'{selected.year}年{selected.month}月{selected.day}日'
    if day+venue+'オートレース' not in text[:4000]:
        raise ValueError('チャリロトの対象日付・開催場が一致しません')
    races=set()
    seen_tables=0
    for table in soup.find_all('table'):
        headers=compact(' '.join(th.get_text(' ',strip=True)
                                 for th in table.find_all('th')))
        if '選手名' not in headers or 'レース' not in headers:
            continue
        seen_tables+=1
        current=None
        for tr in table.find_all('tr'):
            cells=tr.find_all(['td','th'],recursive=False)
            if not cells:
                continue
            first=compact(cells[0].get_text(' ',strip=True))
            marker=re.fullmatch(r'(1[0-2]|[1-9])R',first,re.I)
            if marker:
                current=int(marker.group(1))
            if current is None:
                continue
            # Only a runner cell, never a heading or page-wide biography.
            for i,cell in enumerate(cells[1:],start=1):
                if compact(cell.get_text(' ',strip=True))!='森且行':continue
                if not re.fullmatch(r'[1-8]',compact(cells[i-1].get_text(' ',strip=True))):continue
                if re.search(r'欠場|欠車|取消|取り消し|競走除外',compact(tr.get_text(' ',strip=True))) or cell.find(['del','s','strike']):continue
                races.add(current)
    if not seen_tables:
        raise ValueError('チャリロトの競走選手一覧表を確認できません')
    return sorted(races)


def kawaguchi_night_starts(html, selected, races):
    """Return organizer-published race times for this *specific* meeting.

    Don't interpret '発売締切' or '試走開始' as 発走予定. Require the
    explicit year and meeting interval in the same official page.
    """
    soup=BeautifulSoup(html,'html.parser')
    title=compact(soup.title.get_text(' ',strip=True)) if soup.title else ''
    text=normalize('NFKC',soup.get_text(' ',strip=True))
    if ('川口' not in title and '川口ナイトレース' not in text[:1000]) or \
            '川口ナイトレース' not in text:
        raise ValueError('川口公式ナイトレースのページではありません')
    # Official current-meeting banner: "2026 11/22 SUN ▶ 25 WED".
    period=re.search(
        r'(20\d{2})\s+(\d{1,2})/(\d{1,2})\s+[A-Za-z]{2,5}\s*'
        r'[▶～〜~-]\s*(?:(\d{1,2})/)?(\d{1,2})\s+[A-Za-z]{2,5}',
        text)
    if not period:
        raise ValueError('公式の年度付き開催期間を確認できません')
    year,month,start_day,end_month,end_day=period.groups()
    try:
        first=date(int(year),int(month),int(start_day))
        final_month=int(end_month or month)
        last_year=int(year)+(final_month<int(month))
        last=date(last_year,final_month,int(end_day))
    except ValueError as exc:
        raise ValueError('公式開催期間の日付が不正') from exc
    if not first<=selected<=last:
        raise ValueError('公式ナイトレースの対象開催期間外です')
    found={}
    for table in soup.find_all('table'):
        heads=compact(' '.join(h.get_text(' ',strip=True)
                               for h in table.find_all('th')))
        if 'レース' not in heads or '発走予定' not in heads:
            continue
        for tr in table.find_all('tr'):
            cells=tr.find_all(['th','td'],recursive=False)
            if len(cells)<4:
                continue
            race=compact(cells[0].get_text(' ',strip=True))
            match=re.fullmatch(r'(1[0-2]|[1-9])R',race,re.I)
            if not match:
                continue
            num=int(match.group(1))
            clock=compact(cells[-1].get_text(' ',strip=True))
            if not re.fullmatch(r'(?:[01]?\d|2[0-3]):[0-5]\d',clock):
                continue
            if num in found and found[num]!=clock.zfill(5):
                raise ValueError('発走予定時刻が複数存在します')
            found[num]=clock.zfill(5)
    if len(found)<6:
        raise ValueError('公式の発走予定時刻表が不足しています')
    return {n:found[n] for n in races if n in found}


PREDICTION_INDEX='https://www.chariloto.com/auto/predictions'

def national_races(html,selected):
    """Exact date and venue in each public race-list link."""
    soup=BeautifulSoup(html,'html.parser')
    if not any(compact(h.get_text(' ',strip=True))=='オート予想' for h in soup.find_all('h1')):
        raise ValueError('オート予想全国一覧なし')
    found={}
    for tr in soup.find_all('tr'):
        links=tr.find_all('a',href=True)
        for link in links:
            match=re.search(r'/auto/predictions/(00[2-6])/'+re.escape(selected.isoformat())+r'(?:[/#?]|$)',link['href'])
            if not match:continue
            venue=next(v for v,c in CODES.items() if c==match.group(1))
            if compact(link.get_text(' ',strip=True))!=venue+'オート':continue
            numbers={int(n.group(1)) for a in links if (n:=re.fullmatch(r'(1[0-2]|[1-9])R',compact(a.get_text(' ',strip=True))))}
            if len(numbers)<6 or numbers!=set(range(1,max(numbers)+1)) or venue in found:
                raise ValueError('全国一覧のレース番号不完全または開催重複')
            found[venue]=sorted(numbers)
    if not found:raise ValueError('対象日の開催一覧なし')
    return found
