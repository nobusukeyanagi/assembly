"""Independent schedule evidence, used only to fill verified existing venues."""
import re
from datetime import date
from unicodedata import normalize
from bs4 import BeautifulSoup

SCHEDULE='https://autoracelab.com/schedule/'

def schedule_meetings(html,selected,u):
    soup=BeautifulSoup(html,'html.parser')
    title=normalize('NFKC',soup.title.get_text(' ',strip=True)) if soup.title else ''
    m=re.search(r'(20\d{2})年(\d{1,2})月',title)
    if 'オートレース' not in title or not m:return []
    anchor=date(int(m.group(1)),int(m.group(2)),1)
    if abs((selected-anchor).days)>65:return []
    result=[]
    for link in soup.find_all('a',href=True):
        venue=normalize('NFKC',link.get_text(' ',strip=True))
        if venue not in u.AUTO_NAMES:continue
        # A meeting card contains one venue, event title, explicit grade/slot
        # and date range. Never join separate adjacent cards.
        for parent in list(link.parents)[:5]:
            text=normalize('NFKC',parent.get_text(' ',strip=True))
            if len(text)>380:break
            venues=[a.get_text(' ',strip=True) for a in parent.find_all('a') if a.get_text(' ',strip=True) in u.AUTO_NAMES]
            if len(venues)!=1:break
            matches=list(re.finditer(r'(\d{1,2})/(\d{1,2})\s*\([^)]*\)\s*[～〜~-]\s*(\d{1,2})/(\d{1,2})\s*\([^)]*\)\s*[・]\s*(\d+)日間',text))
            if len(matches)!=1:continue
            dm=matches[0]
            sm,sd,em,ed,length=map(int,dm.groups())
            bounds=u.period(anchor,sm,sd,em,ed)
            if not bounds:break
            first,last=bounds
            if not first<=selected<=last or (last-first).days+1!=length or length>10:break
            label=text[:dm.start()]
            grade=re.search(r'(?<![A-Za-z])(?:SG|特G(?:III|II|I|[123])|G(?:III|II|I|[123]))(?![A-Za-z])',label)
            gr=u.autorace_grade(grade.group()) if grade else '普通' if '普通レース' in label else None
            slot=u.race_time_type(label)
            if not gr:break
            row={'name':venue,'grade':gr,'day':u.day_label(selected,first,last),'timeType':slot}
            if row not in result:result.append(row)
            break
    return [row for row in result if sum(x['name']==row['name'] for x in result)==1]
