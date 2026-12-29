"""Checks on made-up messages. Run: python tests/test_wordle.py"""
import sys, datetime as dt, json, tempfile, pathlib, io, urllib.error
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import wordle as w
U=dt.timezone.utc; E=dt.timezone(dt.timedelta(hours=-5)); P=dt.timezone(dt.timedelta(hours=-8))
seq=0
def msg(text,when,uid="1",bot=False,**k):
    global seq; seq+=1
    return {"id":str(w.snowflake(when)+seq),"content":text,"author":{"id":uid,"username":"u"+uid,"global_name":"Name "+uid,"bot":bot},**k}
d=dt.datetime(2025,3,10,15,tzinfo=U); n=w.puzzle_for(d.date())
assert w.day_of(1000)==dt.date(2024,3,15)
for t,g in [(f"Wordle {n:,} 3/6*",3),(f"Wordle {n} X/6",7),(f"Wordle {n:,} 🎉 4/6\n\n🟩",4),(f"Wordle {n:,}".replace(",",".")+" 2/6",2),(f"Wordle {n:,}".replace(",","\u00a0")+" 2/6",2)]:
    assert w.parse(msg(t,d))==("share",[[n,"1",g]]),t
assert w.parse(msg("Wordle 500 2/6",d))==("late",[])
assert w.parse(msg("wordle was hard, 3/6",d))==(None,[])
S="**Your group is on a 5 day streak!** 🔥 Here are yesterday's results:\n👑 3/6: <@1> <@!2>\n4/6: @Name 3 @Big Al\nX/6: <@4>"
for z in(E,P,U):
    k,r=w.parse(msg(S,dt.datetime(2025,3,11,5,1,tzinfo=U),"9",True),z)
    print(z,r); assert k=="summary" and r==[[n,"1",3],[n,"2",3],[n,"@Name 3",4],[n,"@Big Al",4],[n,"4",7]]
k,r=w.parse(msg("",dt.datetime(2025,3,11,5,1,tzinfo=U),"9",True,components=[{"type":17,"components":[{"type":10,"content":S}]}]),E); assert len(r)==5
# end to end with fake Discord
store={"g":[],"w":[]}
for i in range(250): store["g"].append(msg("hi",d-dt.timedelta(days=9)+dt.timedelta(minutes=i)))
store["g"]+=[msg(f"Wordle {n:,} 2/6",d,"3"),msg(f"Wordle {n:,} 3/6",d,"1")]
store["w"]=[msg(S,dt.datetime(2025,3,11,5,1,tzinfo=U),"9",True,mentions=[{"id":"4","username":"u4"}])]
class F:
    def get(s,p):
        if "/messages" in p:
            c=p.split("/")[2]; a=int(p.split("after=")[1]); m=sorted([x for x in store[c] if int(x["id"])>a],key=lambda x:int(x["id"]))[:100]; return m[::-1]
        u=p.split("/")[-1]
        if u=="4" and "members" in p: raise urllib.error.HTTPError(p,404,"",{},io.BytesIO())
        if p.startswith("/users/"): return {"id":u,"username":"u"+u}
        return {"user":{"id":u,"username":"u"+u,"global_name":"Name "+u},"nick":None}
w.DATA_FILE=pathlib.Path(tempfile.mkdtemp())/"data.json"
data={"read_up_to":{},"messages":{},"people":{},"skipped":{}}
c={**w.DEFAULT_CONFIG,"server_id":"s","channel_ids":["g","w"],"same_person":{"big al":"Al"}}
w.scan(F(),c,{},data); g,cl,ids=w.tally(data,c); print(json.dumps(g)); assert len(g)==1 and not cl
assert g[0]["winners"]==["Name 1","Name 2"] and g[0]["scores"]=={"Name 1":3,"Name 2":3,"Name 3":4,"Al":4,"u4":7}   # the app's 4, not the typed 2
b=len(data["messages"]); store["w"].append(msg(f"Wordle {n+1} 4/6",d+dt.timedelta(days=1),"1"))
w.scan(F(),c,{},data); assert len(data["messages"])==b+1 and len(w.tally(data,c)[0])==2
assert data["people"]["4"]["picture"]=="embed/avatars/0.png" and ids["Name 1"]=="1"
# which day a result counts for
N=w.puzzle_for(dt.date(2026,10,12))          # a Monday
def at(day,hour,minute=0): return dt.datetime(2026,10,day,hour,minute,tzinfo=E)
def day(posts,zone=E):
    """Tally posts written as (kind, when, scores[, streak or puzzle day])."""
    m={}
    for i,(kind,when,scores,extra) in enumerate(posts):
        key=str(w.snowflake(when)+i); puzzle=N+extra-12 if kind=="share" else 0
        m[key]={"kind":kind,"channel":"c","streak":extra if kind=="summary" else None,"results":[[puzzle,p if kind=="share" else "@"+p,g] for p,g in scores.items()]}
    return {x["date"][-2:]:(x["scores"],x["sure"]) for x in w.tally({"people":{},"messages":m},w.DEFAULT_CONFIG,zone)[0]}
# the number in someone's own post decides, whatever the clock says, and the first post counts
assert day([("share",at(13,0,20),{"a":3},12),("share",at(12,21),{"b":2},13),("share",at(13,9),{"a":5},12)])=={"12":({"a":3},True),"13":({"b":2},True)}
t=dt.datetime(2026,10,13,2,tzinfo=U)         # still the 12th in New York, already the 13th in Sydney
for day_shift in (0,1): assert w.parse(msg(f"Wordle {N+day_shift:,} 4/6",t))==("share",[[N+day_shift,"1",4]])
# until noon the next day; after that only the app's summary counts
assert day([("share",at(13,11,59),{"a":3},12),("share",at(13,12,1),{"b":2},12)])=={"12":({"a":3},True)}
assert day([("share",at(13,13),{"a":3},12),("summary",at(13,14),{"a":3},None)])["12"][0]=={"a":3}
# a normal night, and one summary posted hours late
assert day([("summary",at(13,0,5),{"a":3},4),("summary",at(14,0,5),{"a":4},5)])=={"12":({"a":3},True),"13":({"a":4},True)}
assert day([("summary",at(13,0,5),{"a":3},4),("summary",at(14,20,0),{"a":4},5),("summary",at(15,0,5),{"a":2},6)])=={"12":({"a":3},True),"13":({"a":4},True),"14":({"a":2},True)}
# without a streak, the neighbors still rule out counting two summaries for one day
assert day([("summary",at(14,20,0),{"a":4},None),("summary",at(15,0,5),{"a":2},None)])["13"]==({"a":4},True)
# posted the evening before, because the day ended earlier further east
assert day([("summary",at(12,19,5),{"a":3},4),("summary",at(13,19,5),{"a":4},5),("share",at(12,10),{"a":3},12)])=={"12":({"a":3},True),"13":({"a":4},True)}
# nobody played on the 13th: the streak starts again, and the empty day stays empty
assert day([("summary",at(13,0,5),{"a":3},4),("summary",at(15,0,5),{"a":4},1)])=={"12":({"a":3},True),"14":({"a":4},True)}
# own posts settle a late summary, and beat it where they differ
assert day([("share",at(13,9),{"a":7},13),("share",at(14,9),{"a":5},14),("summary",at(14,18),{"a":7,"b":2},None)])=={"13":({"a":7,"b":2},True),"14":({"a":5},True)}
# nothing to go on: a guess, and marked as one
assert day([("summary",at(14,19),{"a":4},None)])["13"][1] is False
# summer time ending doesn't move a day
if sys.platform!="win32":
    import zoneinfo; assert list(day([("summary",dt.datetime(2026,11,2,5,5,tzinfo=U),{"a":4},None)],zoneinfo.ZoneInfo("America/New_York")))==["01"]
# results saved by an older version are read again
w.DATA_FILE.write_text('{"messages": {"1": {}}, "read_up_to": {"g": "5"}}'); assert w.saved_data()["messages"]=={}
w.save(w.DATA_FILE,{**w.saved_data(),"read_up_to":{"g":"5"}}); assert w.saved_data()["read_up_to"]=={"g":"5"} and w.saved_data(True)["read_up_to"]=={}
# points, months, ties
G=lambda date,**s:{"date":date,"puzzle":1,"scores":s,"winners":[]}
assert w.sunday("2026-12-27")==w.sunday("2026-12-21")==dt.date(2026,12,27) and w.sunday("2026-12-28")==dt.date(2027,1,3)
gs=[G("2026-11-30",a=1,b=7),G("2026-12-06",a=6,b=3,c=3),G("2026-12-07",b=2,a=2,c=5),G("2026-12-21",b=3),G("2026-12-28",c=1)]
one,two,three,four=w.weeks(gs,today=dt.date(2026,12,29))
assert [x["month"] for x in (one,two,three,four)]==["2026-12"]*3+["2027-01"] and three["final"] and not four["final"]
A=lambda x:{r["player"]:(r["points"],r["rank"],r["award"]) for r in x["standings"]}
assert A(one)=={"a":(7,1,25),"b":(4,2,18),"c":(4,2,18)} and A(two)=={"a":(5,1,25),"b":(5,1,25),"c":(2,3,15)}
c12=w.championship(gs,"2026-12",today=dt.date(2026,12,29))
assert [(r["player"],r["points"],r["weeks_won"],r["rank"]) for r in c12["standings"]]==[("b",68,2,1),("a",50,2,2),("c",33,0,3)] and c12["final"] and c12["winners"]==["b"]
assert not w.championship(gs,"2026-12",today=dt.date(2026,12,27))["final"]
assert [m["month"] for m in w.month_winners(gs,today=dt.date(2027,1,10))]==["2026-12"]    # January is still going
assert [(r["player"],r["weeks_won"],r["months_won"]) for r in w.all_time(gs,today=dt.date(2027,1,10))]==[("b",2,1),("a",2,0),("c",1,0)]
tie=[G("2026-12-06",a=3,b=4),G("2026-12-13",b=3,a=4)]
assert w.championship(tie,"2026-12",today=dt.date(2027,1,1))["winners"]==["a","b"]                       # shared
split=w.championship([G("2026-12-06",a=1,b=2),G("2026-12-13",b=2),],"2026-12",[4,2],dt.date(2027,1,1))
assert split["winners"]==["b"]
even=w.championship([G("2026-12-06",a=1,b=2),G("2026-12-13",c=1,b=2)],"2026-12",[4,2],dt.date(2027,1,1))
assert even["winners"]==["a","c"] and [r["rank"] for r in even["standings"]]==[1,1,3]                  # b has 4 too, but won no week
assert w.championship([G("2026-12-06",a=7)],"2026-12",today=dt.date(2027,1,1))["winners"]==[]
# January 2027 runs from December 28 to January 31, and each day adds to it
daily=[G((dt.date(2026,12,21)+dt.timedelta(days=i)).isoformat(),a=3) for i in range(49)]
assert [(m,g[0]["date"],g[-1]["date"],len(g)) for m,g in w.by_month(daily).items()]==[("2026-12","2026-12-21","2026-12-27",7),("2027-01","2026-12-28","2027-01-31",35),("2027-02","2027-02-01","2027-02-07",7)]
assert [w.championship(daily[:n],"2027-01")["standings"][0]["wordle_points"] for n in (8,9,10)]==[4,8,12]
# only one program at a time
with w.OneAtATime():
    try:
        with w.OneAtATime(): raise AssertionError("two at once")
    except w.Busy: pass
with w.OneAtATime(): pass
# A later start date skips saved progress from earlier years; an earlier one doesn't go back.
class Asked(F):
    def get(s,p):
        if "/messages" in p: asked.append(int(p.split("after=")[1])); return []
        return super().get(p)
for saved,start,expect in [("5","2025-01-01","2025-01-01"),(None,"2025-01-01","2025-01-01"),(str(w.snowflake(d)),"2025-01-01",None)]:
    asked=[]; data["read_up_to"]={"g":saved} if saved else {}
    w.scan(Asked(),{**c,"channel_ids":["g"],"start_date":start},{},data)
    assert asked==[w.snowflake(dt.datetime.fromisoformat(expect+"T00:00+00:00")) if expect else int(saved)]
# a new profile picture or name is noticed without any new score
class Changed(F):
    picture="old"
    def get(s,p):
        if "/messages" in p: return []
        u=p.split("/")[-1]; return {"user":{"id":u,"username":"u"+u,"avatar":s.picture},"nick":None}
f=Changed(); one={**w.saved_data(True),"messages":{"1":{"kind":"share","results":[[1,"7",3]],"channel":"g"}}}; g1={**c,"channel_ids":["g"]}
w.scan(f,g1,{},one,show=False); assert w.scan(f,g1,{},one,show=False)==0
f.picture="new"; assert w.scan(f,g1,{},one,show=False,recheck=False)==0 and w.scan(f,g1,{},one,show=False)==1
assert one["people"]["7"]["picture"]=="avatars/7/new.png"
print("ok")
