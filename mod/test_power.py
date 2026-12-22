"""Offline check of power.py against a crude steam balance."""
import pathlib,tempfile,power,guard,nuc
class L:
    def __init__(s): s.rows=[]
    def write(s,k,quiet=False,**d): s.rows.append((k,d))
class C:
    def __init__(s,sim): s.sim=sim
    def ask(s): return not s.sim.noscan
    def answer(s): return s.sim.cond
class S:
    def __init__(s): s.v,s.b,s.f,s.p,s.vol,s.dem,s.tm,s.open,s.alarm,s.sp=4.,34.,31.,63.,36000.,20.,316.,False,"",[]; s.wv,s.wb,s.wf=4.,34.,31.; s.cond=95.9; s.noscan=False; s.cap=90; s.dec=True; s.heat=0; s.rods=93.; s.moves=[]; s.fade=0; s.cut=0; s.hot=25.; s.sim=1; s.per=.12; s.ts=0
    def read(s,n=None): return dict(GAME_SIM_SPEED=s.sim,MSCV_2_OPENING_ACTUAL=s.v,STEAM_TURBINE_2_BYPASS_ACTUAL=s.b,COOLANT_SEC_CIRCULATION_PUMP_2_ORDERED_SPEED=s.wf,COOLANT_SEC_CIRCULATION_PUMP_2_SPEED=s.f,COOLANT_SEC_2_PRESSURE=s.p,COOLANT_SEC_2_LIQUID_VOLUME=s.vol,STEAM_GEN_2_INLET=s.f*.6,STEAM_GEN_2_OUTLET=(s.v+s.b)*.5,GENERATOR_2_KW=0 if s.open else (s.v if s.dec else int(s.v))*5900*s.p/61.7 if s.cap==0 else s.v*5940,POWER_DEMAND_MW=s.dem,RES_ABSORPTION_CAPACITY_MW=s.cap,TIME_STAMP=s.ts,RESISTOR_BANK_01_SWITCH=True,RESISTOR_BANKS_MAIN_SWITCH=True,GENERATOR_2_BREAKER=s.open,CORE_TEMP=s.tm,CORE_PRESSURE=164.,CONDENSER_PRESSURE=.1,CORE_INTEGRITY=100.,ALARMS_ACTIVE=s.alarm,RESISTOR_BANKS_JSON='{"resistors":{"a":{"Temperature":%f}}}'%s.hot,STEAM_TURBINE_2_RPM=3060,RODS_POS_ACTUAL=s.rods,RODS_POS_ORDERED='')
    def post(s,n,v):
        assert n in nuc.COMMANDS and "CORE" not in n.replace("SEC_CIRC",""),n
        v=float(v)
        if 'RODS' in n: assert abs(v-s.rods)<=1.01 and 91<=v<=100,v; s.rods=float(int(v)) if s.cut==1 else float(int(v+.999)) if s.cut==2 else v; s.moves.append(v); return
        if n.startswith("MSCV"): s.wv=v
        elif "BYPASS" in n: s.wb=v
        else: s.wf=v
    def step(s):
        s.ts+=.1
        g=lambda a,b,r:a+max(-r,min(r,b-a)); s.v=g(s.v,s.wv,5) if s.dec else float(int(s.wv)); s.b=g(s.b,s.wb,1.2); s.f=g(s.f,s.wf,.5)
        if s.heat:
            s.fade+=1; q=s.heat*(1+s.per*(93-s.rods))*(1-s.fade*s.rate); s.tm+=((s.p*.34+257+q*2.2-s.tm)/40); made=(s.tm-257-s.p*.34)/2.2
        else: made=19
        s.p+=(made-(s.v+s.b)*.5)*.02; s.vol+=(s.f*.6-(s.v+s.b)*.5)*2
def run(n,ev=None,plan=True):
    with tempfile.TemporaryDirectory() as d:
        d=pathlib.Path(d); (d/guard.ALIVE).write_text("0"); s,l=S(),L(); p=power.Power(s,l,d); p.wall=lambda:0; p.plan=plan; p.r=getattr(p,'r',None) or {}; p.condition=C(s); top=0; w=[]; vol=[]
        for i in range(n):
            s.step(); ev and ev(i,s); p.tick(1); w.append(s.v*5.94-s.dem); vol.append(s.vol); top=max(top,s.p)
        return s,l,p,max(w),(min(vol),max(vol)),top
s,l,p,w,vol,top=run(3000,plan=False); k=[a for a,_ in l.rows]; assert "AT_CEILING" in k and "STOP_POINT" not in k and w<=82.1,(k,w); print("ceiling ok: valve",s.v,"MW",round(s.v*5.94),"surplus",round(w),"water",vol,"steam max",round(top,1))
s,l,p,w,vol,top=run(1200,lambda i,s:setattr(s,"tm",min(346,316+max(0,i-300))),plan=False); assert "STOP_POINT" in [a for a,_ in l.rows] and s.v<=6; print("stop point ok: valve",s.v)
s,l,p,w,vol,top=run(1200,lambda i,s:setattr(s,"alarm","SOMETHING" if i>300 else ""),plan=False); assert "STOP_POINT" in [a for a,_ in l.rows]; print("alarm ok: valve",s.v)
s,l,p,w,vol,top=run(800,lambda i,s:setattr(s,"open",i>500),plan=False); assert s.v==0 and s.b>30; print("breaker opening ok: valve",s.v,"bypass",s.b)
s,l,p,w,vol,top=run(3000,lambda i,s:setattr(s,"dem",20 if i<2000 else 0),plan=False); assert s.v*5.94<=90,s.v; print("demand drop ok: valve",s.v)
def wear(i,s): s.cond=95.9-max(0,i-300)/60*0.8
s,l,p,w,vol,top=run(1200,wear,plan=False); e=[d.get("why") for a,d in l.rows if a=="STOP_POINT"]; assert e and "condition" in e[0],e; print("wear ok:",e[0],"valve",s.v)
def dead(i,s): s.noscan=True
s,l,p,w,vol,top=run(900,dead,plan=False); assert s.v==4; print("no condition reading: no steps, valve",s.v)
s,l,p,w,vol,top=run(600,plan=False); t=[d["from_valve"] for a,d in l.rows if a=="power_step"]; assert len(t)<=10; print("steps in 600 s:",len(t))
def nb(dec,dem):
    top=[0]
    def f(i,s):
        if i==0: s.cap=0; s.dec=dec; s.v=s.wv=3.; s.b=s.wb=35.
        s.dem=dem(i); mw=s.read()["GENERATOR_2_KW"]/1000; f.o.append((i,mw,s.dem,s.p))
    f.o=[]; return f
f=nb(False,lambda i:20 if i<500 else 13 if i<900 else 20); s,l,p,w,vol,top=run(1400,f)
def at(i): return round(f.o[i][1],1)
assert 17<at(499)<18.5 and 11<at(890)<12.5 and 17<at(1399)<18.5,(at(499),at(890),at(1399)); assert sum(m>d for i,m,d,q in f.o)<=3 and top<66 and "STOP_POINT" not in [a for a,_ in l.rows]; print("no bank, demand 20, 13, 20: makes",at(499),at(890),at(1399),"over demand for",sum(m>d for i,m,d,q in f.o),"s")
f=nb(False,lambda i:30); s,l,p,w,vol,top=run(600,f); assert s.v==4,s.v; print("bank capacity 0, demand 30: valve",s.v,at(599))
def reload(i,s):
    if i==300: s.ts=-500; s.tm=20.
s,l,p,w,vol,top=run(600,reload); e=[d for a,d in l.rows if a=="STATE_JUMPED_frozen"]; assert len(e)==1; print("reload: frozen,",e[0])
def cool(per,rate):
    def f(i,s):
        if i==0: s.cap=0; s.dec=False; s.v=s.wv=3.; s.b=s.wb=18.; s.heat=10.5; s.tm=301.; s.p=61.5; s.per=per; s.rate=rate
        f.o.append((i,s.tm,s.p,s.b,s.rods))
    f.o=[]; return f
for per,cut in ((.12,0),(.6,0),(1.,0),(.6,1),(.6,2)):
    f=cool(per,3e-5)
    g=lambda i,s,f=f:(setattr(s,"cut",cut),f(i,s)); s,l,p,w,vol,top=run(7000,g); T=[x[1] for x in f.o[200:]]
    print("rods worth",per,"cut",cut,": moves",s.moves[:12],"core",round(min(T),1),"-",round(max(T),1),"steam",round(min(x[2] for x in f.o),1),"-",round(top,1),"bypass now",s.b,[a for a,_ in l.rows if a in("STOP_POINT","RODS_AT_LIMIT")][:1])
    assert max(T)<335 and top<72 and min(x[2] for x in f.o)>52
f=cool(.6,3e-5); g=lambda i,s,f=f:(setattr(s,"sim",4),f(i,s)); s,l,p,w,vol,top=run(2000,g); assert not s.moves,s.moves; print("above 1x: rods stay put")
f=cool(3.,3e-5); s,l,p,w,vol,top=run(2500,f); assert s.moves[:2]==[92.8,93.0] and len(s.moves)==2,s.moves; print("too strong a step: put back",s.moves,"core max",round(max(x[1] for x in f.o),1))
def bank(ev):
    f=nb(False,lambda i:30)
    def g(i,s):
        f(i,s)
        if i==0: s.b=s.wb=35.
        if 100<=i: s.cap=90
        ev(i,s); mw=int(s.v)*5.9*s.p/61.7; g.o.append((i,mw,s.dem,int(s.v)))
    g.o=[]; return g
g=bank(lambda i,s:None); s,l,p,w,vol,top=run(1000,g); assert s.v==7 and max(m-d for i,m,d,v in g.o)<=25,s.v; t=[d["valve"] for a,d in l.rows if a=="TRIM_VALVE"]; print("bank back: climbs",t,"to",round(g.o[-1][1],1),"MW")
g=bank(lambda i,s:setattr(s,"dem",30 if i<700 else 12)); s,l,p,w,vol,top=run(1000,g); assert g.o[-1][1]-12<=25; print("demand falls to 12:",round(g.o[-1][1],1),"MW")
def fail(i,s):
    if i>=700: s.cap=68
g=bank(fail); s,l,p,w,vol,top=run(1000,g); assert all(m<30 for i,m,d,v in g.o if i>706) and s.v==4; print("capacity drops: valve",g.o[702][3],"in one move, stays",s.v)
def hot(i,s):
    if i>=700: s.hot=51.
g=bank(hot); s,l,p,w,vol,top=run(1000,g); assert all(m<30 for i,m,d,v in g.o if i>706) and s.v==4; print("bank at 51 C: valve",s.v)
def off(i,s):
    if i>=700: s.cap=0
g=bank(off); s,l,p,w,vol,top=run(1000,g); assert s.v==4; print("capacity gone: valve",s.v)
def stale(i,s): s.alarm="TRANSFORMER ROOM - NO RESISTOR BANK"
g=bank(stale); s,l,p,w,vol,top=run(600,g); assert s.v==4,s.v; print("capacity back but alarm still on: valve",s.v)
