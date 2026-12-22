import glob,json,re,html,unicodedata,csv,statistics as st,collections,datetime as dt
def norm(n):
 return re.sub('(iii|ii|jr|sr)$','',re.sub('[^a-z]','',unicodedata.normalize('NFD',n.split('(')[0].lower())))
def read(f):return json.load(open(f,encoding='utf8'))
logs=sorted(read('cache/player_logs_to_dec16.json'),key=lambda x:x['GAME_DATE'])
abbr={r['TEAM_NAME']:r['TEAM_ABBREVIATION'] for r in logs};abbr['Los Angeles Clippers']='LAC'
prices={};lines={};tip={}
for i in range(-12,17):
 day=str(dt.date(2026,12,10)+dt.timedelta(days=i-10))
 for e in (read('cache/board'+day.replace('-','')+'.json')['events'] if i>=10 else []):
  for t in e['competitions'][0]['competitors']:
   team=t['team']['abbreviation']
   team=dict(WSH='WAS',GS='GSW',SA='SAS',UTAH='UTA',NY='NYK',NO='NOP').get(team,team)
   tip[day,team]=(dt.datetime.fromisoformat(e['date'])-dt.timedelta(hours=5)).strftime('%Y-%m-%d %H:%M:%S')
 path='cache/dec16props.html' if i==16 else 'cache/props'+day+'.html'
 if not glob.glob(path):continue
 for tr in re.findall('<tr.*?</tr>',open(path,encoding='utf8').read(),re.S)[1:]:
  n,t,l=[html.unescape(re.sub('<[^>]+>','',v)).strip() for v in re.findall('<td.*?>(.*?)</td>',tr,re.S)[:3]]
  lines[day,t,norm(n)]=float(l)
  td=re.findall('<td.*?>(.*?)</td>',tr,re.S)
  for book,cell in zip(['DK','FD'],td[4:6]):
   for side,line,price in re.findall(r'>([ou])([\d.]*)\s+([+-]\d+)<',html.unescape(cell)):
    prices[day,t,norm(n),book,side]=float(line or l),int(price)
js=open('chat_ui/app.js',encoding='utf8').read()
metrics=dict(re.findall(r"(\w+): '(\w+)'",js[js.index('const actionMetric'):js.index('const ppgAlternatives')]))
alt=dict(re.findall(r"(\w+): '(\w+)'",js[js.index('const ppgAlternatives'):js.index('const metricButtonNames')]))
def calc(p,v):
 shares={**p['shot_zone_usage'],**p['shooting_usage'],'fta_allowed':p['free_throw_point_share'],'drives':p['drive_fga_share']}
 shares.update({k.lower().replace('putback','offrebound'):w for k,w in p['usage'].items()})
 score=dict.fromkeys('net primary consensus no_conflict high_usage extreme play shot zone over under votes'.split(),0)
 for k,w in shares.items():
  if not w:continue
  view=v['zones' if 'volume' in k else 'shooting' if k in ['pull_up_two','pull_up_three','catch_shoot_three','drives','fta_allowed'] else 'synergy']
  def side(metric,num=10):
   if not metric:return 0
   arr=view['rankings_by_metric'][metric][k]
   assert len(arr)==30
   j=[r['team'] for r in arr].index(view['defense'])
   return int(j>=30-num)-int(j<num)
  m=metrics[k];b=alt.get(k) if m=='ppg' else None if k=='fta_allowed' else 'ppg'
  a,c=side(m),side(b);s=a or c
  cat='zone' if 'volume' in k else 'shot' if view is v['shooting'] else 'play'
  for label,value in dict(net=s,primary=a,consensus=a if a==c else 0,no_conflict=0 if a*c<0 else s,high_usage=s if w>=.15 else 0,extreme=side(m,5) or side(b,5),over=max(0,s),under=min(0,s),**{cat:s}).items():score[label]+=100*w*value
 score['votes']=sum((score[k]>0)-(score[k]<0) for k in ['play','shot','zone'])
 score['under']=-score['under']
 return score
saved={}
for f in glob.glob('runs/matchup_tables/*.json'):
 d=read(f);date=d['saved_at'];day=date[:10];t=abbr.get(d['offensive_team']);opp=abbr.get(d['defensive_team'])
 if date>=tip.get((day,t),''):continue
 state=d['state'];v=state['rankings'].get(d['synergy_presence'],{})
 if not all(k in v for k in ['synergy','shooting','zones']):continue
 for p in state['profiles'] or []:
  if not all(p.get(k) for k in ['usage','shooting_usage','shot_zone_usage']):continue
  key=(day,t,norm(p['name']),opp)
  size=v['synergy']['game_count']
  if key in saved and saved[key][0]>=size:continue
  try:saved[key]=(size,calc(p,v))
  except (KeyError,ValueError) as e:print('skipped',day,t,e);break
data=[];hist=collections.defaultdict(list)
for r in logs:
 day,t,n,opp=r['GAME_DATE'],r['TEAM_ABBREVIATION'],norm(r['PLAYER_NAME']),r['MATCHUP'].split()[-1]
 h=hist[r['PLAYER_ID']];line=lines.get((day,t,n))
 if line and len(h)>=5 and r['PTS']!=line:
  avg=lambda k,i=0:st.mean(g[k] for g in h[-i:])
  row=dict(day=day,name=r['PLAYER_NAME'],team=t,opp=opp,game=r['GAME_ID'],line=line,points=r['PTS'],y=1 if r['PTS']>line else -1,season=avg('PTS')-line,recent=avg('PTS',5)-line,median=st.median(g['PTS'] for g in h)-line,pace=avg('PTS')/avg('MIN')*avg('MIN',5)-line,minutes=avg('MIN',5)-avg('MIN'))
  row['volume']=avg('PTS')*(avg('FGA',5)+.44*avg('FTA',5))/(avg('FGA')+.44*avg('FTA'))-line if avg('FGA') else 0
  row['min5']=avg('MIN',5)
  row['form']=row['recent']-row['season']
  if (day,t,n,opp) in saved:
   size,score=saved[day,t,n,opp];row.update(window=size,**score)
  data.append(row)
 h.append(r)
earlier=[x for x in data if x['day']<'2026-12-10']
data=[x for x in data if x['day']>='2026-12-10']
pool=[r for r in data if 'net' in r]
def sign(a):return (a>0)-(a<0)
def fmt(arr):
 n=len(arr);hits=sum(x>0 for x in arr)
 return f'{hits}/{n} {hits/n:.1%}' if n else '-'
def report(rows,fn):
 def calc(sub):return fmt([sign(fn(x))*x['y'] for x in sub if fn(x)])
 return ' | '.join(calc(part) for part in [[x for x in rows if x['day']<'2026-12-14'],[x for x in rows if x['day']>='2026-12-14'],rows])

additional=[]
index={norm(x['player']):x for x in csv.DictReader(open('runs/dec16_secondary.csv',encoding='utf-8-sig'))}
for x in data:
 if 'net' in x or x['day']!='2026-12-16':continue
 z=index.get(norm(x['name']))
 if not z or z['play_type_snapshot']>'2026-12-16' or z['profile']!='Rebuilt':continue
 assert x['line']==float(z['line']) and x['points']==int(z['points'])
 x=x.copy()
 x.update(over=float(z['Bottom']),under=float(z['Top']),net=float(z['Bottom'])-float(z['Top']),window=10,shot=0,play=0,zone=0)
 for c,sg in [('Bottom details',1),('Top details',-1)]:
  for k,val in re.findall(r'(\w+) ([0-9.]+)%',z[c]):
   cat='zone' if 'volume' in k else 'shot' if k in ['pull_up_two','pull_up_three','catch_shoot_three','drives','fta_allowed'] else 'play'
   x[cat]+=sg*float(val)
 x['votes']=sum(sign(x[k]) for k in ['play','shot','zone'])
 additional.append(x)
print('extra',len(additional),len(set(x['game'] for x in additional)),len(set(x['game'] for x in pool)&set(x['game'] for x in additional)))
def rules():
 yield 'all',lambda x:True
 for k in ['season','pace','recent','minutes','median']:
  for s in [1,-1]:
   yield k+str(s),lambda x,k=k,s=s: x['net']*x[k]*s>0
 for k in [50,100,150]:
  yield 'gap'+str(k),lambda x,k=k:abs(x['net'])>=k
 for a,b in [(0,10),(10,20),(20,100)]:
  yield 'line'+str(a),lambda x,a=a,b=b:a<=x['line']<b
 yield 'weak opposition',lambda x:min(x['over'],x['under'])<=50
 yield 'dominant',lambda x:max(x['over'],x['under'])>=2*min(x['over'],x['under'])
 yield '10 games',lambda x:x['window']==10
 yield '3 agree',lambda x:abs(x['votes'])==3
 yield '2 agree',lambda x:abs(x['votes'])==1
 yield 'season against + 50',lambda x: x['net']*x['season']<0 and abs(x['net'])>=50
 yield 'season against + 100',lambda x:x['net']*x['season']<0 and abs(x['net'])>=100
 yield 'season against + 3',lambda x:x['net']*x['season']<0 and abs(x['votes'])==3
 yield 'minutes + recent',lambda x:x['net']*x['minutes']>0 and x['net']*x['recent']>0
 yield 'season against + recent',lambda x:x['net']*x['season']<0 and x['net']*x['recent']>0
 yield 'season against + minutes',lambda x:x['net']*x['season']<0 and x['net']*x['minutes']>0
 yield 'season against + dominant',lambda x:x['net']*x['season']<0 and max(x['over'],x['under'])>=2*min(x['over'],x['under'])

import random
for x in pool:x['origin']='Saved'
for x in additional:x['origin']='Reconstructed'
combined=pool+additional
def ci(rows,fn):
 games=collections.defaultdict(list)
 for x in rows:games[x['game']].append(int(fn(x)*x['y']>0))
 grouped=[(sum(g),len(g)) for g in games.values()]
 rng=random.Random(27)
 rates=[]
 for i in range(4000):
  h,n=map(sum,zip(*rng.choices(grouped,k=len(grouped))))
  rates.append(h/n)
 rates.sort()
 return len(games),round(100*rates[100],1),round(100*rates[-101],1)
def high(x):return x['line']>=20 and x['season']<0
def low(x):return x['line']<10
def price_check(rows,book,fn,exact=True):
 net=[]
 for x in rows:
  pick=fn(x)
  quote=prices.get((x['day'],x['team'],norm(x['name']),book,'u' if pick<0 else 'o'))
  if not quote:continue
  line,p=quote
  if exact and line!=x['line']:continue
  if line==x['points']:continue
  net.append((100/-p if p<0 else p/100) if (x['points']-line)*pick>0 else -1)
 return fmt(net),round(sum(net),2)
def summary(rows,fn):
 return fmt([fn(x)*x['y'] for x in rows]),ci(rows,fn),*[price_check(rows,book,fn) for book in ['DK','FD']]
for name,rows,fn in [('high',[x for x in earlier+data if high(x)],lambda x:-1),('20+',[x for x in earlier+data if x['line']>=20],lambda x:-1),('low',[x for x in combined if low(x)],lambda x:x['net']),('saved',pool,lambda x:x['net']),('extra',additional,lambda x:x['net']),('both',combined,lambda x:x['net'])]:
 print(name,summary(rows,fn))
 print('unique days',len(set(x['day'] for x in rows)))
for group in [earlier,data]:
 print('time',summary([x for x in group if high(x)],lambda x:-1))
for i in [0,1,2,3]:
 print('margin',i,*[fmt([-x['y'] for x in group if high(x) and x['season'] < -i]) for group in [earlier,data]])
for b in ['DK','FD']:
 for group in [earlier,data]:
  sel=[]
  for x in group:
   quote=prices.get((x['day'],x['team'],norm(x['name']),b,'u'))
   if quote and quote[0]>=20 and quote[0]>x['season']+x['line']:sel.append(x)
  print(b,price_check(sel,b,lambda x:-1,False))

def plus(x):return high(x) and x['season'] < -1
for b in ['DK','FD']:
 for g in [earlier,data]:
  selected=[]
  for x in g:
   quote=prices.get((x['day'],x['team'],norm(x['name']),b,'u'))
   if quote and quote[0]>=20 and quote[0]>x['season']+x['line']+1:selected.append(x)
  print('plus',b,price_check(selected,b,lambda x:-1,False))
a=[x for x in earlier+data if plus(x)]
print('plus',summary(a,lambda x:-1),len(set(x['name'] for x in a)),len(set(x['day'] for x in a)))
print('by day',[(d,fmt([-x['y'] for x in a if x['day']==d])) for d in sorted(set(x['day'] for x in a))])
for v in [high,plus]:
 print('score',*[fmt([-x['y'] for x in combined if v(x) and sign(x['net'])==s]) for s in [-1,1]])
for v in [low,high,plus]:
 print('recent weak',fmt([-x['y'] for x in earlier+data if v(x) and x['recent']<0]))
print('top one per game',fmt([x['net']*x['y'] for x in combined if x==max((y for y in combined if y['game']==x['game']),key=lambda y:abs(y['net']))]))
print('biggest 15 each',[(s,fmt([x['y']*s for x in sorted(combined,key=lambda y:-s*y['net'])[:15]])) for s in [-1,1]])
print('all unique',len(set(x['game'] for x in earlier+data)))

def export(label,rows):
 with open('runs/'+label+'.csv','w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
audit=[]
for x in earlier+data:
 row=dict(date=x['day'],player=x['name'],team=x['team'],opponent=x['opp'],line=x['line'],prior_ppg=round(x['line']+x['season'],5),last_5_ppg=round(x['recent']+x['line'],3),points=x['points'],under=x['y']==-1,high_line_above_avg=high(x),high_line_more_than_one_above_avg=plus(x))
 for book in ['DK','FD']:
  q=prices.get((x['day'],x['team'],norm(x['name']),book,'u'))
  row[book+'_under_line']=q[0] if q else ''
  row[book+'_price']=q[1] if q else ''
 audit.append(row)
assert len(set((x['date'],x['team'],x['player']) for x in audit))==len(audit)
export('points_line_audit',audit)
export('matchup_signal_audit',[dict(date=x['day'],player=x['name'],team=x['team'],opponent=x['opp'],source=x['origin'],line=x['line'],points=x['points'],over_pct=round(x['over'],4),under_pct=round(x['under'],4),difference=round(x['net'],4),direction='Over' if x['net']>0 else 'Under',hit=x['net']*x['y']>0,plays=round(x['play'],2),shots_drives_ft=round(x['shot'],2),zones=round(x['zone'],2)) for x in combined])
tests=[]
for name,f in rules():
 def count(group):
  return fmt([x['y']*x['net'] for x in group if f(x)])
 tests.append(dict(matchup_filter=name,saved=count(pool),reconstructed=count(additional),combined=count(combined)))
for k in ['primary','consensus','no_conflict','high_usage','extreme','play','shot','zone','votes']:
 tests.append(dict(matchup_filter=k,saved=fmt([x['y']*x[k] for x in pool if x[k]]),reconstructed='',combined=''))
export('matchup_filter_tests',tests)
print('line splits')
for label,fn in [('20+',lambda x:x['line']>=20),('above',high),('plus',plus)]:
 print(label,[(g,len([x for x in earlier+data if fn(x) and x['day']==g])) for g in ['2026-12-16']])
print('16 only',fmt([x['net']*x['y'] for x in combined if x['day'].endswith('16')]))
print('check',[(x['name'],x['line'],x['points'],round(x['line']+x['season'],2)) for x in earlier+data if plus(x) and x['day'].endswith('16')])

def describe(k):
 for prefix,title in [('season','season PPG vs line'),('pace','season pts/min times last 5 MPG vs line'),('recent','last 5 PPG vs line'),('minutes','last 5 MPG vs season MPG'),('median','season median vs line')]:
  if k in (prefix+'1',prefix+'-1'):return title+(' agrees with matchup' if k==prefix+'1' else ' opposes matchup')
 return {'all':'All matchup directions','line0':'Line below 10','line10':'Line 10 to below 20','line20':'Line 20 or more','weak opposition':'Weaker side at most 50 percentage points','dominant':'Stronger side at least double weaker side','3 agree':'All 3 category groups agree','2 agree':'Absolute group vote equals one','season against + 3':'Season PPG opposes matchup and all 3 groups agree','primary':'Primary only','consensus':'Primary and secondary both qualify in same direction','no_conflict':'Skip conflicting categories','high_usage':'Only shares of at least 15%','extreme':'Top or bottom 5 only','play':'Play types only','shot':'Shooting mechanisms including drives and FT only','zone':'Shot zones only','votes':'One vote per group','10 games':'10-game play-type window'}.get(k,k.replace('gap','Absolute difference at least ').replace('season against','Season PPG opposes matchup').replace(' + 100',' + gap at least 100').replace(' + 50',' + gap at least 50'))
for test in tests:test['matchup_filter']=describe(test['matchup_filter'])
export('matchup_filter_tests',tests)
