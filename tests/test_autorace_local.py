import calendar
import unittest
from unittest.mock import patch
from datetime import date, datetime, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import autorace_local
import update
import verified_sources


def grid(year, month, venue='山陽', event='山陽ミッドナイト', place='本場開催'):
    days=calendar.monthrange(year, month)[1]
    numbers=''.join('<th>'+str(i)+'</th>' for i in range(1, days+1))
    # Meeting on the 19th through the 21st, as in November 2026.
    rows=('<tr><th>'+place+'</th><td colspan="18"></td>'
          '<td colspan="3">'+event+'<img alt="普通"/><img alt="MN"/></td>'
          '<td colspan="'+str(days-21)+'"></td></tr>')
    return ('<html><head><title>'+venue+'オート 開催日程</title></head><body>'
            '<h2>'+str(year)+'年'+str(month)+'月</h2><table>'
            '<tr><th>日程</th>'+numbers+'</tr>'+rows+'</table></body></html>')


class OfficialHostCalendarTests(unittest.TestCase):
    def test_incomplete_or_duplicate_date_header_is_rejected(self):
        html=grid(2026,11)
        for bad in (html.replace('<th>14</th>',''),
                    html.replace('<th>14</th>','<th>13</th>')):
            self.assertEqual(autorace_local.month_grid_meetings(
                bad,date(2026,11,20),'山陽',update),[])

    def test_missing_month_table_cannot_borrow_next_month(self):
        html=grid(2026,12).replace('<h2>2026年12月</h2>',
                    '<h2>2026年10月</h2><h2>2026年12月</h2>')
        self.assertEqual(autorace_local.month_grid_meetings(
            html,date(2026,10,20),'山陽',update),[])

    def test_sanyo_month_tabs_and_cross_month_day_number(self):
        def table(month,event):
            days=calendar.monthrange(2026,month)[1]
            numbers=''.join(f'<th>{i}</th>' for i in range(1,days+1))
            return '<table><tr><th>日程</th>'+numbers+'</tr><tr><th>本場開催</th>'+event+'</tr></table>'
        html='<title>山陽オート公式</title><h1>開催日程</h1><ul><li>2026年11月</li><li>2026年12月</li></ul>'+table(11,'<td colspan="27"></td><td colspan="3">山陽本場開催<img alt="普通"><img alt="デイ"></td>')+table(12,'<td>山陽本場開催<img alt="普通"><img alt="デイ"></td><td colspan="30"></td>')
        self.assertEqual(autorace_local.month_grid_meetings(html,date(2026,11,30),'山陽',update),
            [{'name':'山陽','grade':'普通','day':'3日目','timeType':'デイ'}])

    def test_cross_month_final_day_and_initial_day(self):
        def table(year,month,events):
            days=calendar.monthrange(year,month)[1]
            numbers=''.join(f'<th>{i}</th>' for i in range(1,days+1))
            return f'<h2>{year}年{month}月</h2><table><tr><th>日程</th>{numbers}</tr><tr><th>本場開催</th>{events}</tr></table>'
        event='山陽本場開催<img alt="普通"><img alt="デイ">'
        night='山陽ミッドナイト<img alt="普通"><img alt="MN">'
        html='<title>山陽オート公式 開催日程</title>'+table(2026,11,'<td colspan="27"></td><td colspan="3">'+event+'</td>')+table(2026,12,'<td>'+event+'</td><td colspan="30"></td>')
        for d,day in [(date(2026,11,28),'初日'),(date(2026,11,30),'3日目'),(date(2026,12,1),'最終日')]:
            with self.subTest(d=d):
                self.assertEqual(autorace_local.month_grid_meetings(html,d,'山陽',update),
                     [{'name':'山陽','grade':'普通','day':day,'timeType':'デイ'}])
        # A different night event cannot inherit the daytime meeting's start.
        other=html.replace('<td>'+event+'</td>','<td colspan="3">'+night+'</td>').replace('colspan="30"','colspan="28"')
        self.assertEqual(autorace_local.month_grid_meetings(other,date(2026,12,1),'山陽',update)[0]['day'],'初日')
        self.assertEqual(autorace_local.month_grid_meetings(other,date(2026,11,30),'山陽',update)[0]['day'],'最終日')
        # Same mechanism across the year boundary, not a hardcoded date.
        year='<title>山陽オート公式 開催日程</title>'+table(2026,12,'<td colspan="29"></td><td colspan="2">'+night+'</td>')+table(2027,1,'<td colspan="2">'+night+'</td><td colspan="29"></td>')
        self.assertEqual(autorace_local.month_grid_meetings(year,date(2027,1,1),'山陽',update)[0]['day'],'3日目')
        self.assertEqual(autorace_local.month_grid_meetings(year,date(2027,1,2),'山陽',update)[0]['day'],'最終日')

    def test_single_month_first_day_without_previous_is_not_guessed(self):
        numbers=''.join(f'<th>{i}</th>' for i in range(1,32))
        html=('<title>山陽オート公式 開催日程</title><h2>2026年12月</h2>'
              '<table><tr><th>日程</th>'+numbers+'</tr><tr><th>本場開催</th>'
              '<td>山陽本場開催<img alt="普通"><img alt="デイ"></td>'
              '<td colspan="30"></td></tr></table>')
        self.assertIsNone(autorace_local.month_grid_meetings(
            html,date(2026,12,1),'山陽',update)[0]['day'])

    def test_sanyo_midnight_is_two_days_into_verified_meeting(self):
        rows=autorace_local.month_grid_meetings(
            grid(2026,11),date(2026,11,20),'山陽',update)
        self.assertEqual(rows,[{'name':'山陽','grade':'普通',
                               'day':'2日目','timeType':'ミッドナイト'}])

    def test_do_not_use_another_year_or_month(self):
        for d in (date(2025,11,20),date(2026,12,20)):
            with self.subTest(date=d):
                self.assertEqual(autorace_local.month_grid_meetings(
                    grid(2026,11),d,'山陽',update),[])

    def test_ignore_off_site_betting(self):
        self.assertEqual(autorace_local.month_grid_meetings(
            grid(2026,11,place='場外発売'),date(2026,11,20),
            '山陽',update),[])

    def test_hamamatsu_grade_and_day(self):
        html=grid(2026,11,'浜松','GⅡウィナーズカップ デイ')
        self.assertEqual(autorace_local.month_grid_meetings(
            html,date(2026,11,20),'浜松',update),
            [{'name':'浜松','grade':'G2','day':'2日目','timeType':'デイ'}])

    def test_homepage_date_matched_not_today_label(self):
        today=datetime.now(update.TZ).date()
        html=('<html><head><title>山陽オート公式サイト</title></head>'
              '<body>本日のレース '+str(today.month)+'月'+str(today.day)+'日 '
              '本場開催 普通開催 山陽ミッドナイト 場外開催 飯塚</body></html>')
        actual=autorace_local.homepage_meetings(html,today,'山陽',update)
        self.assertEqual(actual,[{'name':'山陽','grade':'普通',
                                  'day':None,'timeType':'ミッドナイト'}])
        self.assertEqual(autorace_local.homepage_meetings(
            html,today-timedelta(days=10),'山陽',update),[])

    def test_winticket_and_other_sources_down_still_keep_official_venue(self):
        """One host-verified date remains visible even when WINTICKET is 403."""
        target = date(2026, 11, 20)
        def fetch(_session, url, params=None):
            if url == autorace_local.SANYO_CALENDAR:
                return grid(2026, 11)
            raise RuntimeError('403 unavailable: ' + url)
        with patch.object(update, 'fetch', side_effect=fetch):
            result = verified_sources.auto(object(), target, None, update)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['items'][0]['name'], '山陽')
        self.assertEqual(result['items'][0]['day'], '2日目')
        self.assertEqual(result['items'][0]['timeType'], 'ミッドナイト')
        self.assertEqual(result['items'][0]['confirmedBy'],
                         ['山陽オート公式日程'])
        self.assertEqual(len(result['items']), 1)

    def test_hamamatsu_homepage_uses_honba_and_jogai_labels(self):
        today = datetime.now(update.TZ).date()
        html = ('<title>浜松オート オフィシャルサイト</title>今日のレース ' +
                str(today.month) + '月' + str(today.day) + '日 本場 GⅡウィナーズカップ'
                ' 場外 伊勢崎 明日のレース 12月1日 本場 レースはありません 場外 飯塚')
        actual = autorace_local.homepage_meetings(html, today, '浜松', update)
        self.assertEqual(actual[0]['name'], '浜松')
        self.assertEqual(actual[0]['grade'], 'G2')

    def test_homepage_no_local_race_is_not_evidence(self):
        today=datetime.now(update.TZ).date()
        html=('<title>浜松オート公式</title>今日のレース '
              +str(today.month)+'月'+str(today.day)+
              '日 本場開催 開催レースはありません 場外開催 山陽')
        self.assertEqual(autorace_local.homepage_meetings(
            html,today,'浜松',update),[])


if __name__=='__main__':
    unittest.main()
