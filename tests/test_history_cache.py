import json
import sys
import tempfile
import unittest
from pathlib import Path
from copy import deepcopy

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from history_cache import matching_meeting,merge,save


class HistoricalRetentionTests(unittest.TestCase):
    def setUp(self):
        self.date='2026-11-13'
        self.row={'name':'松戸','grade':'F2','day':'初日','timeType':'モーニング',
                  'girls':True,
                  'fieldSources':{'grade':'KEIRIN.JP','day':'KEIRIN.JP',
                                  'timeType':'KEIRIN.JP','girls':'KEIRIN.JP'},
                  'girlsConfirmedBy':['KEIRIN.JP']}
        self.old={'date':self.date,'sections':{
            'keirin':{'status':'ok','items':[deepcopy(self.row)]},
            'auto':{'status':'ok','items':[]},
            'soda':{'status':'ok','items':[]},
            'mori':{'status':'ok','items':[],
                'item':{'date':self.date,'name':'川口','type':'today',
                        'race':2,'races':[2,8],
                        'startTimes':{'2':'12:15','8':'17:10'}}}}}
        self.current={'date':self.date,'sections':{
            'keirin':{'status':'ok','items':[{
                'name':'松戸','grade':'F2','day':'初日',
                'timeType':None,'girls':False,'fieldSources':{},
            }],'verification':{'fieldCoverage':{'timeType':0,'girlsDetected':0}}},
            'auto':{'status':'error','items':[]},
            'soda':{'status':'ok','items':[]},
            'mori':{'status':'ok','items':[],
                'item':{'date':self.date,'name':'川口','type':'today',
                        'race':2,'races':[2,8],
                        'startTimes':{'8':'17:10'}}}}}

    def test_recover_known_fields_and_mori_race_times(self):
        old=deepcopy(self.old)
        current=deepcopy(self.current)
        out=merge(old,current)
        row=out['sections']['keirin']['items'][0]
        self.assertEqual(row['timeType'],'モーニング')
        self.assertTrue(row['girls'])
        self.assertEqual(row['fieldSources']['timeType'],'KEIRIN.JP')
        self.assertEqual(row['girlsConfirmedBy'],['KEIRIN.JP'])
        self.assertEqual(out['sections']['keirin']['verification']['fieldCoverage'],
                         {'timeType':1,'girlsDetected':1})
        self.assertEqual(out['sections']['auto']['status'],'cached')
        self.assertEqual(out['sections']['mori']['item']['startTimes'],
                         {'2':'12:15','8':'17:10'})
        self.assertEqual(old,self.old)
        self.assertEqual(current,self.current)

    def test_never_copy_across_dates_or_changed_meetings(self):
        self.assertEqual(merge(dict(self.old,date='2026-11-12'),self.current),
                         self.current)
        for key,value in (('grade','F1'),('day','2日目'),('name','川崎')):
            altered=deepcopy(self.current)
            altered['sections']['keirin']['items'][0][key]=value
            out=merge(self.old,altered)
            self.assertIsNone(out['sections']['keirin']['items'][0]['timeType'])
            self.assertFalse(out['sections']['keirin']['items'][0]['girls'])

    def test_never_accept_unproven_positive_girls(self):
        old=deepcopy(self.old)
        old['sections']['keirin']['items'][0].pop('girlsConfirmedBy')
        old['sections']['keirin']['items'][0]['fieldSources'].pop('timeType')
        out=merge(old,self.current)
        row=out['sections']['keirin']['items'][0]
        self.assertIsNone(row['timeType'])
        self.assertFalse(row['girls'])

    def test_prefer_newer_confirmed_values(self):
        current=deepcopy(self.current)
        current['sections']['keirin']['items'][0].update(
            timeType='ナイター',girls=True,
            fieldSources={'timeType':'KEIRIN.JP','girls':'KEIRIN.JP'},
            girlsConfirmedBy=['KEIRIN.JP'])
        out=merge(self.old,current)
        self.assertEqual(out['sections']['keirin']['items'][0]['timeType'],'ナイター')
        self.assertEqual(out['sections']['keirin']['items'][0]['girlsConfirmedBy'],
                         ['KEIRIN.JP'])

    def test_archive_repeated_update_preserves_confirmed_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=save(self.old,tmp)
            self.assertEqual(path,Path(tmp)/(self.date+'.json'))
            self.assertEqual(json.loads(path.read_text())['date'],self.date)
            save(self.current,tmp)
            found=json.loads(path.read_text())
            self.assertEqual(found['sections']['keirin']['items'][0]['timeType'],
                             'モーニング')
            self.assertTrue(found['sections']['keirin']['items'][0]['girls'])

    def test_partial_provider_outage_keeps_earlier_verified_same_day_venues(self):
        old={'date':self.date,'sections':{'auto':{
            'status':'ok','items':[
                {'name':'伊勢崎','grade':'普通','day':'初日','timeType':'ナイター',
                 'fieldSources':{'grade':'伊勢崎オート公式日程',
                                 'day':'伊勢崎オート公式日程',
                                 'timeType':'伊勢崎オート公式日程'}},
                {'name':'飯塚','grade':'普通','day':'初日','timeType':None,
                 'fieldSources':{'grade':'飯塚オート公式出走表',
                                 'day':'飯塚オート公式出走表'}}]}}}
        current={'date':self.date,'sections':{'auto':{
            'status':'ok','items':[{
                'name':'伊勢崎','grade':'普通','day':'初日',
                'timeType':'ナイター','fieldSources':{
                    'grade':'伊勢崎オート公式日程','day':'伊勢崎オート公式日程'}}],
            'verification':{'providers':{'伊勢崎オート公式日程':1},
                            'errors':[('WINTICKET指定月','403')],
                            'fieldCoverage':{'grade':1,'day':1,'timeType':1}}}}}
        result=merge(old,current)
        auto=result['sections']['auto']
        self.assertEqual(auto['status'],'partial')
        self.assertEqual({r['name'] for r in auto['items']},{'伊勢崎','飯塚'})
        self.assertEqual(auto['verification']['retainedVerifiedVenues'],['飯塚'])
        self.assertEqual(auto['verification']['fieldCoverage']['grade'],2)
        self.assertEqual(auto['verification']['fieldCoverage']['day'],2)
        self.assertTrue(next(r for r in auto['items'] if r['name']=='飯塚')
                        ['restoredFromEarlierFetch'])
        # A second capture of this partial result must not erase the earlier
        # independent source evidence.
        saved=merge(old,result)
        self.assertEqual(len(saved['sections']['auto']['items']),2)
        broken={'date':self.date,'sections':{'auto':{'status':'error','items':[]}}}
        rescued=merge(result,broken)
        self.assertEqual(rescued['sections']['auto']['status'],'cached')
        self.assertEqual(len(rescued['sections']['auto']['items']),2)

    def test_fresh_comprehensive_schedule_supersedes_old_venue_and_no_date_guess(self):
        old={'date':self.date,'sections':{'auto':{'status':'ok','items':[
            {'name':'飯塚','grade':'普通','day':'初日',
             'fieldSources':{'grade':'WINTICKET指定月','day':'WINTICKET指定月'}}]}}}
        current={'date':self.date,'sections':{'auto':{
            'status':'ok','items':[],
            'verification':{'providers':{'WINTICKET指定月':0},
                            'fieldCoverage':{'grade':0,'day':0,'timeType':0}}}}}
        self.assertEqual(merge(old,current)['sections']['auto']['items'],[])
        self.assertEqual(merge(dict(old,date='2026-11-12'),current)
                         ['sections']['auto']['items'],[])
        # Unattributed or incomplete records cannot be resurrected.
        unreliable={'date':self.date,'sections':{'auto':{'status':'ok','items':[
            {'name':'飯塚','grade':'普通','day':'初日'}]}}}
        current['sections']['auto']['verification']['providers']={}
        self.assertEqual(merge(unreliable,current)['sections']['auto']['items'],[])

    def test_presence_only_fallback_recovers_same_day_fields_without_guessing(self):
        row={'name':'山陽','grade':'普通','day':'3日目','timeType':'デイ',
             'fieldSources':{'grade':'山陽オート公式日程','day':'山陽オート公式日程',
                             'timeType':'山陽オート公式日程'}}
        prior={'date':self.date,'sections':{'auto':{'status':'ok','items':[row]}}}
        current={'date':self.date,'sections':{'auto':{'status':'partial','items':[
            {'name':'山陽','grade':None,'day':None,'timeType':None,
             'confirmedBy':['チャリロト日別'],'fieldSources':{}}]}}}
        out=merge(prior,current)['sections']['auto']
        self.assertEqual(out['status'],'partial')
        self.assertEqual(out['items'][0]['grade'],'普通')
        self.assertEqual(out['items'][0]['day'],'3日目')
        self.assertEqual(out['items'][0]['timeType'],'デイ')
        self.assertEqual(out['verification']['fieldCoverage']['day'],1)
        self.assertEqual(len(out['verification']['restoredFromArchive']),3)
        changed=deepcopy(current)
        changed['sections']['auto']['items'][0]['grade']='G2'
        self.assertIsNone(merge(prior,changed)['sections']['auto']['items'][0]['day'])
        other=deepcopy(prior)
        other['date']='2026-11-12'
        self.assertIsNone(merge(other,current)['sections']['auto']['items'][0]['day'])
        prior['sections']['auto']['items'][0]['name']='川口'
        current['sections']['auto']['items'][0]['name']='川口'
        self.assertIsNone(merge(prior,current)['sections']['auto']['items'][0]['day'])

    def test_invalid_archive_date_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                save(dict(self.current,date='2026-02-30'),tmp)
        self.assertFalse(matching_meeting(self.row,dict(self.row,grade='G3')))


    def test_do_not_revive_disproved_second_kawaguchi_session(self):
        old={'name':'川口２','grade':'普通','day':'2日目',
             'timeType':'ナイター','confirmedBy':['川口オート公式日程'],
             'fieldSources':{'grade':'川口オート公式日程','day':'川口オート公式日程'}}
        single=dict(old,name='川口')
        previous={'date':self.date,'sections':{'auto':{'status':'ok','items':[old]}}}
        current={'date':self.date,'sections':{'auto':{'status':'ok','items':[single],
                   'verification':{'providers':{'川口オート公式日程':1},
                   'organizerConfirmed':{'川口オート公式日程':['川口']}}}}}
        self.assertEqual([x['name'] for x in merge(previous,current)
                          ['sections']['auto']['items']],['川口'])


if __name__=='__main__':
    unittest.main()
