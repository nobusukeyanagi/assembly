"""Same-day cache only; stale future assignments cannot affect the display."""
import sys,unittest
from datetime import date,datetime
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import update
DAY=date(2026,11,17)
AUTO={'status':'ok','items':[{'name':'川口','confirmedBy':['公式','チャリロト']}]}

class MoriDailyCacheTests(unittest.TestCase):
    def collect(self,prior):
        with patch.object(update,'fetch',side_effect=RuntimeError('403 forbidden')),patch.object(update,'datetime') as clock:
            clock.now.return_value=datetime(2026,11,17,9,10,tzinfo=update.TZ)
            return update.collect_daily_mori(object(),DAY,AUTO,prior)

    def test_same_day_verified_race_survives_outage(self):
        item={'date':DAY.isoformat(),'type':'today','name':'川口','races':[6],'race':6,'startTimes':{'6':'18:20'}}
        prior={'date':DAY.isoformat(),'sections':{'mori':{'status':'ok','item':item}}}
        got=self.collect(prior)
        self.assertEqual(got['status'],'cached')
        self.assertEqual(got['item'],item)

    def test_no_cross_date_or_future_cache(self):
        for snap,kind,day in [('2026-11-16','today','2026-11-16'),('2026-11-17','next','2026-11-22'),('2026-11-17','next','2026-11-17')]:
            prior={'date':snap,'sections':{'mori':{'status':'ok','item':{'date':day,'type':kind,'name':'川口','races':[6]}}}}
            got=self.collect(prior)
            self.assertEqual(got['status'],'error')
            self.assertNotIn('item',got)

if __name__=='__main__':unittest.main()
