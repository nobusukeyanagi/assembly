"""Independent publication checks: no imports from candidate collector code."""
import json,sys
from datetime import datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parents[2]
TZ=ZoneInfo("Asia/Tokyo")
SPORTS=("keirin","auto","soda")
PUBLIC="https://nobusukeyanagi.github.io/assembly/data/today.json"

def read(path):
    try:return json.loads(path.read_text(encoding="utf-8"))
    except (OSError,ValueError):return {}

def valid(snapshot,day):
    if snapshot.get("date")!=day:return False
    sections=snapshot.get("sections",{})
    return all(isinstance(sections.get(k),dict) and isinstance(sections[k].get("items"),list)
               for k in SPORTS) and any(sections[k].get("status") in ("ok","partial","cached") for k in SPORTS)

def usable(snapshot,reserve,day):
    return valid(snapshot,day) or valid(reserve,day)

def reasons(now,local,public,reserve):
    day=now.date().isoformat()
    tomorrow=(now.date()+timedelta(days=1)).isoformat()
    result=[]
    if not valid(local,day):result.append("当日データ欠落")
    else:
        try:
            age=now-datetime.fromisoformat(local["updatedAt"])
            if age>timedelta(hours=10):result.append("更新から10時間超過")
        except (ValueError,TypeError,KeyError):result.append("更新日時不正")
    if not valid(public,day):result.append("公開当日データ未確認")
    elif public.get("updatedAt","")<local.get("updatedAt",""):result.append("公開データがリポジトリより古い")
    if now.hour>=18 and not valid(reserve,tomorrow):result.append("翌日事前取得なし")
    return result

def main():
    now=datetime.now(TZ)
    day=now.date().isoformat()
    local=read(ROOT/"data"/"today.json")
    reserve=read(ROOT/"data"/"forecast"/(day+".json"))
    if sys.argv[1]=="validate":
        if not valid(local,day):
            if not valid(reserve,day):raise SystemExit("当日の有効な開催情報がないため公開を中止")
            # Primary wins in the browser when the date matches. If primary
            # is unusable, materialize the same-date reserve as a cached snapshot.
            local=dict(reserve,updatedAt=reserve.get("createdAt") or now.isoformat())
            local["sections"]={k:dict(v,status="cached") if k in SPORTS and v.get("status")=="ok" else v
                               for k,v in local["sections"].items()}
            local.setdefault("finals",{"status":"partial","items":[]})
            local["recoveredFromForecast"]=True
            (ROOT/"data"/"today.json").write_text(json.dumps(local,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            print("::warning::同日事前確認データを公開用に復元")
        print("対象日確認:",day)
        return
    tomorrow=read(ROOT/"data"/"forecast"/((now.date()+timedelta(days=1)).isoformat()+".json"))
    try:
        with urlopen(Request(PUBLIC+"?v="+str(int(now.timestamp())),headers={"User-Agent":"AssemblyHealth/1.0"}),timeout=15) as f:
            public=json.load(f)
    except Exception as exc:
        print("公開確認失敗:",exc,file=sys.stderr)
        public={}
    issues=reasons(now,local,public,tomorrow)
    print("reasons="+(" / ".join(issues) or "none"))
    print("recover="+("true" if issues else "false"))

if __name__=="__main__":main()
