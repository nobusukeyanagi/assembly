import sys
import unittest
from datetime import datetime,date,timedelta
from pathlib import Path
from copy import deepcopy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import recovery

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,1,9,0,tzinfo=recovery.TZ)
        self.target=self.now.date()
        self.data={'date':self.target.isoformat(),'sections':{
            'keirin':{'status':'ok','items':[{'name':'立川','grade':'F2','day':'初日','timeType':'デイ','girls':False,'confirmedBy':['KEIRIN.JP']}]},
            'auto':{'status':'ok','items':[{'name':'山陽','grade':'普通','day':'最終日','timeType':'デイ','fieldSources':{'grade':'公式','day':'公式','timeType':'公式'}}]},
            'soda':{'status':'ok','items':[{'name':'芦屋','grade':'一般','day':'初日','timeType':None,'confirmedBy':['BOAT RACE公式']}]},
            'mori':{'status':'ok','absenceVerified':True,'items':[]}},
            'finals':{'status':'ok','items':[]}}
    def test_tomorrow_incomplete_reserve_retries_only_in_evening(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            now=self.now.replace(hour=18)
            self.assertTrue(recovery.forecast_due(root,now))
            self.assertFalse(recovery.forecast_due(root,self.now))
            future=deepcopy(self.data)
            future['date']='2026-12-02'
            future['createdAt']=now.isoformat()
                future.pop('finals')
            path=root/'data'/'forecast'/'2026-12-02.json'
            recovery.write(path,future)
            self.assertFalse(recovery.forecast_due(root,now+timedelta(minutes=40)))
            future['sections'].pop('mori',None)
            recovery.write(path,future)
            self.assertTrue(recovery.forecast_due(root,now+timedelta(minutes=30)))
            future['sections']['mori']={'status':'ok','absenceVerified':True,'items':[]}
            future['sections']['auto']['items'][0]['day']=None
            recovery.write(path,future)
            self.assertFalse(recovery.forecast_due(root,now+timedelta(minutes=20)))
            self.assertTrue(recovery.forecast_due(root,now+timedelta(minutes=30)))

    def test_healthy_no_retry(self):
        self.assertEqual(recovery.plan(self.data,{},self.now),({},False))
        # Empty but explicitly verified non-host day is not an outage.
        self.data['sections']['auto']['items']=[]
        self.assertEqual(recovery.defects(self.data,self.target),{})
    def test_missing_field_even_when_status_ok(self):
        self.data['sections']['auto']['items'][0]['day']=None
        gaps,due=recovery.plan(self.data,{},self.now)
        self.assertEqual(gaps,{'auto':['山陽 日目']})
        self.assertTrue(due)
        state={'date':self.target.isoformat(),'gaps':gaps,'firstAt':self.now.isoformat(),'lastAt':self.now.isoformat()}
        self.assertFalse(recovery.plan(self.data,state,self.now+timedelta(minutes=9))[1])
        self.assertTrue(recovery.plan(self.data,state,self.now+timedelta(minutes=10))[1])
        state['firstAt']=(self.now-timedelta(hours=2)).isoformat()
        self.assertFalse(recovery.plan(self.data,state,self.now+timedelta(minutes=29))[1])
        self.assertTrue(recovery.plan(self.data,state,self.now+timedelta(minutes=30))[1])
    def test_provider_count_detects_lost_venue(self):
        self.data['sections']['auto']['verification']={'providers':{'公式':2}}
        self.assertIn('情報源の開催場数と表示数が不一致',recovery.defects(self.data,self.target)['auto'])

    def test_do_not_revive_another_final_race_for_same_venue(self):
        self.data['sections']['keirin']['items'][0].update(grade='G1',day='最終日')
        card={'sport':'keirin','venue':'立川','race':11,'startTime':'15:00',
              'riders':[{'number':i,'name':str(i)} for i in range(1,8)]}
        self.data['finals']['items']=[card]
        fresh=deepcopy(self.data)
        fresh['finals']['items'][0]['race']=12
        out=recovery.keep_confirmed(self.data,fresh,self.target)
        self.assertEqual([x['race'] for x in out['finals']['items']],[12])

    def test_rollover_and_final_missing(self):
        self.assertEqual(set(recovery.defects(self.data,date(2026,12,2))),set(recovery.ALL))
        self.data['sections']['keirin']['items'][0].update(grade='G1',day='最終日')
        self.assertIn('finals',recovery.defects(self.data,self.target))
    def test_legacy_next_assignment_is_never_accepted(self):
        self.data['sections']['mori']={'status':'ok','item':{'date':'2026-12-02','type':'next','name':'川口'}}
        self.assertIn('当日出走未確認',recovery.defects(self.data,self.target)['mori'])
    def test_verified_absence_not_overwritten_by_cached_positive(self):
        old=deepcopy(self.data)
        old['sections']['mori']={'status':'ok','item':{'type':'today','date':self.target.isoformat(),'name':'川口','races':[2]}}
        out=recovery.keep_confirmed(old,self.data,self.target)
        self.assertTrue(out['sections']['mori']['absenceVerified'])
    def test_mori_today_missing_times_and_card(self):
        self.data['sections']['mori']={'status':'ok','item':{'type':'today','date':self.target.isoformat(),'name':'川口','grade':'普通','timeType':'ナイター','races':[2]}}
        gaps=recovery.defects(self.data,self.target)
        self.assertIn('発走時刻',gaps['mori'])
        self.assertIn('森選手 2R 出走表',gaps['finals'])
    def test_keep_same_day_verified_fields_and_no_cross_date(self):
        new=deepcopy(self.data)
        new['sections']['auto']['items'][0]['day']=None
        got=recovery.keep_confirmed(self.data,new,self.target)
        self.assertEqual(got['sections']['auto']['items'][0]['day'],'最終日')
        self.assertIsNone(recovery.keep_confirmed(dict(self.data,date='2026-11-30'),new,self.target)['sections']['auto']['items'][0]['day'])

if __name__=='__main__':unittest.main()
