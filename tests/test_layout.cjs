'use strict';
const assert=require('node:assert/strict');
const {moriTileVisible,layoutRows,isEmptyVenueSection,venueStatusText,resolveSnapshot}=require('../app.js');

// The same function used by the published browser determines all row counts.
function sections(keirin,soda,keirinStatus='ok',sodaStatus='ok',auto=0,autoStatus='ok'){
  return {
    keirin:{status:keirinStatus,items:Array.from({length:keirin},(_,i)=>({name:'k'+i}))},
    auto:{status:autoStatus,items:Array.from({length:auto},(_,i)=>({name:i===1?'川口２':'a'+i}))},
    soda:{status:sodaStatus,items:Array.from({length:soda},(_,i)=>({name:'s'+i}))},
  };
}
const cases=[
  {k:12,s:8,expected:[3,1,2,6,146]},
  {k:12,s:4,expected:[3,1,1,5,177.6]},
  {k:9,s:1,expected:[3,1,1,5,177.6]},
  {k:8,s:8,expected:[2,1,2,5,177.6]},
  {k:8,s:4,expected:[2,1,1,4,225]},
  {k:4,s:0,expected:[2,1,1,4,225]},
  {k:0,s:4,expected:[2,1,1,4,225]},
];
const tileHeights={4:225,5:177.6,6:146,7:864/7};
for(const {k,s,expected} of cases){
  const out=layoutRows(sections(k,s),false);
  const h=tileHeights[out.totalRows];
  assert.deepEqual([out.keirinRows,out.autoRows,out.sodaRows,out.totalRows,h],expected,`keirin=${k} soda=${s}`);
  const band=rowCount=>rowCount*h+(rowCount-1)*12+16;
  const used=band(out.keirinRows)+band(out.autoRows)+band(out.sodaRows);
  assert.ok(Math.abs(used-960)<0.00001,`must fill exactly 960px: ${used}`);
}
assert.deepEqual(layoutRows(sections(12,4,'error','ok'),false),{keirinRows:3,autoRows:1,sodaRows:1,totalRows:5});
assert.deepEqual(layoutRows(sections(8,4,'ok','error'),false),{keirinRows:2,autoRows:1,sodaRows:2,totalRows:5});
assert.deepEqual(layoutRows(sections(8,4),true),{keirinRows:3,autoRows:1,sodaRows:2,totalRows:6});
assert.deepEqual(layoutRows(sections(8,4,'cached','cached'),false),{keirinRows:2,autoRows:1,sodaRows:1,totalRows:4});
// If more than three autorace meetings exist, all venues get a second row.
for (const [k,s,n,rows] of [[12,8,4,7],[8,4,5,5],[12,4,6,6]]){
  const out=layoutRows(sections(k,s,'ok','ok',n),false);
  assert.equal(out.autoRows,2);
  assert.equal(out.totalRows,rows);
  const h=tileHeights[rows];
  const band=x=>x*h+(x-1)*12+16;
  assert.ok(Math.abs(band(out.keirinRows)+band(out.autoRows)+band(out.sodaRows)-960)<0.001);
}
assert.equal(layoutRows(sections(8,4,'ok','ok',4,'partial'),false).autoRows,2);
// Hide Mori only after explicit, current-day absence verification.
const noMori={status:'ok',absenceVerified:true,items:[]};
assert.equal(moriTileVisible(noMori,false),false);
assert.equal(moriTileVisible({...noMori,status:'cached'},false),false);
assert.equal(moriTileVisible(noMori,true),true);
assert.equal(moriTileVisible({status:'error',items:[]},false),true);
assert.equal(moriTileVisible({status:'ok',item:{type:'today',race:6}},false),true);
assert.equal(moriTileVisible({status:'ok',items:[]},false),true);
assert.equal(layoutRows({...sections(8,4,'ok','ok',4),mori:noMori},false).autoRows,1);
assert.equal(layoutRows({...sections(8,4,'ok','ok',5),mori:noMori},false).autoRows,2);
// No-meeting state is intentionally different from an error or an outdated snapshot.
assert.equal(isEmptyVenueSection({status:'ok',items:[]},false),true);
assert.equal(isEmptyVenueSection({status:'cached',items:[]},false),true);
assert.equal(isEmptyVenueSection({status:'ok',items:[{name:'川口'}]},false),false);
assert.equal(isEmptyVenueSection({status:'error',items:[]},false),false);
assert.equal(isEmptyVenueSection({status:'partial',items:[]},false),false);
assert.equal(isEmptyVenueSection({status:'ok',items:[]},true),false);
assert.equal(isEmptyVenueSection(null,false),false);
// The same white 60px band notice is used by empty and error states.
assert.equal(venueStatusText({status:'ok',items:[]},false,'today'),'開催情報がありません');
assert.equal(venueStatusText({status:'cached',items:[]},false,'selected'),'開催情報がありません');
assert.equal(venueStatusText({status:'error',items:[]},false,'today'),'');
assert.equal(venueStatusText(null,false,'today'),'');
assert.equal(venueStatusText({status:'partial',items:[]},false,'today'),'');
assert.equal(venueStatusText({status:'ok',items:[]},true,'selected'),'');
assert.equal(venueStatusText({status:'cached',items:[]},true,'today'),'');
assert.equal(venueStatusText({status:'partial',items:[{name:'川口'}]},false),null);
assert.equal(venueStatusText({status:'ok',items:[{name:'浜松'}]},false,'today'),null);
// When a nightly scheduled workflow is late, serve a dated verified snapshot
// rather than silently hiding all venues for the new day.
const todayChoice={mode:'today',date:'2026-11-19'};
const yesterday={date:'2026-11-18',sections:sections(8,5)};
const todayData={date:'2026-11-19',sections:sections(7,4)};
const reserve={date:'2026-11-19',purpose:'verified-next-day-fallback',
               sections:sections(8,4,'ok','ok',2)};
assert.equal(resolveSnapshot(todayChoice,yesterday,reserve).mode,'forecast');
assert.equal(resolveSnapshot(todayChoice,yesterday,reserve).data.sections.auto.items.length,2);
assert.deepEqual(layoutRows(resolveSnapshot(todayChoice,yesterday,reserve).data.sections,false),
                 {keirinRows:2,autoRows:1,sodaRows:1,totalRows:4});
assert.equal(resolveSnapshot(todayChoice,todayData,reserve).mode,'today');
assert.equal(resolveSnapshot(todayChoice,todayData,reserve).data,todayData);
assert.equal(resolveSnapshot(todayChoice,yesterday,
                 {...reserve,date:'2026-11-18'}).mode,'unavailable');
assert.equal(resolveSnapshot(todayChoice,yesterday,
                 {...reserve,purpose:'unverified'}).mode,'unavailable');
assert.equal(resolveSnapshot(todayChoice,yesterday,
                 {...reserve,sections:{}}).mode,'unavailable');
assert.equal(resolveSnapshot({mode:'selected',date:'2026-11-19'},
                 yesterday,reserve).mode,'unavailable');
assert.equal(resolveSnapshot(todayChoice,null,reserve).mode,'forecast');

console.log('Layout tests passed: dynamic rows, unified band notices, errors, cache, stale data');
