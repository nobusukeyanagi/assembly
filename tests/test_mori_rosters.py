import sys,unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import mori_rosters as r
import update

TODAY=date(2026,12,4)
START=date(2026,12,10)

def roster(name='森　且行',venue='飯塚',period='2026年12月10日～12月12日',status=''):
    return ('<title>出場選手情報 | 飯塚オート</title><h2>出場選手情報</h2>'
            '<section><h3>'+venue+'オート '+period+'</h3><table>'
            '<tr><th>選手名</th><th>期別</th><th>状態</th></tr>'
            +''.join('<tr><td>'+x+'</td><td>25</td><td></td></tr>'
                     for x in ['青山周平','鈴木圭一郎','佐藤励','黒川京介','有吉辰也'])
            +'<tr><td>'+name+'</td><td>25</td><td>'+status+'</td></tr></table></section>')

class RosterTests(unittest.TestCase):
    def test_exact_active_entry(self):
        got=r.parse_official(roster(),TODAY,'飯塚',START)
        self.assertEqual((got['date'],got['meetingEnd'],got['name']),('2026-12-10','2026-12-12','飯塚'))
        self.assertIsNone(r.parse_official(roster(status='欠場'),TODAY,'飯塚',START))
        self.assertIsNone(r.parse_official(roster(name='森谷隼人')+'<footer>森且行</footer>',TODAY,'飯塚',START))
    def test_wrong_date_venue_shell(self):
        for html in (roster(venue='川口'),roster(period='2026年12月11日～12月13日'),'<h2>出場選手情報</h2>森且行'):
            with self.assertRaises(ValueError):r.parse_official(html,TODAY,'飯塚',START)
    def test_calendar_colspan_and_all_venues(self):
        headers='<tr><th></th>'+''.join(f'<th>{n}</th>' for n in range(1,32))+'</tr>'
        rows=''.join('<tr><th>'+v+'</th><td colspan="9"></td><td colspan="3">普通 N</td><td colspan="19"></td></tr>' for v in r.HOSTS)
        html='<h1>オートレース 開催日程・スケジュール（2026年12月）</h1><table>'+headers+rows+'</table>'
        out=r.chariloto_starts(html,TODAY,update)
        self.assertEqual(set(out),{(START,v) for v in r.HOSTS})
        self.assertEqual(out[(START,'飯塚')]['timeType'],'ナイター')
        self.assertEqual(r.chariloto_starts(html.replace('19','18'),TODAY,update),{})
    def test_collection_with_winticket_blocked_and_official_match(self):
        meta={(START,'飯塚'):{'calendarSources':['飯塚公式'],'grade':'普通','timeType':'デイ'},
              (START,'川口'):{'calendarSources':['川口公式'],'grade':'普通','timeType':'ナイター'}}
        def fetch(s,url,params=None):
            if url==r.official_url('飯塚',START):return roster()
            if url==r.official_url('川口',START):return roster(venue='川口',name='森谷隼人')
            raise RuntimeError('403')
        with patch.object(r,'discover',return_value=meta),patch.object(update,'fetch',side_effect=fetch):
            rows,audit=r.collect(object(),TODAY,update)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['name'],'飯塚')
        self.assertEqual(audit['rostersVerified'],2)
        self.assertEqual(audit['moriMatches'],1)
    def test_candidate_is_not_assignment_when_all_sources_fail(self):
        with patch.object(r,'discover',return_value={(START,'飯塚'):{'calendarSources':['公式']}}),patch.object(update,'fetch',side_effect=RuntimeError('403')):
            rows,audit=r.collect(object(),TODAY,update)
        self.assertEqual(rows,[])
        self.assertEqual(audit['unresolvedMeetings'],1)
