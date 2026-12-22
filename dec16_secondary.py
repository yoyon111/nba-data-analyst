import json,glob,pathlib,re,html,unicodedata,csv
from synergy_windows import last_n_defense_comparison_rows,SNAPSHOT_DIR
def read(f):return json.load(open(f,encoding='utf8'))
def get(k):return read('cache/dec16/'+k+'.json')
def norm(n):
 n=re.sub('[^a-z]','',unicodedata.normalize('NFD',n.lower()))
 return re.sub('(jr|iii|ii|sr)$','',n)
def team(t):return dict(WSH='WAS',GS='GSW',SA='SAS',UTAH='UTA',NY='NYK',NO='NOP').get(t,t)
box={};op={}
for f in glob.glob('cache/dec16_*.json'):
 ts=read(f)['boxscore']['players']
 for i,t in enumerate(ts):
  ab=team(t['team']['abbreviation']);op[ab]=team(ts[1-i]['team']['abbreviation'])
  for x in t['statistics'][0]['athletes']:
   if x['stats']:
    n=x['athlete']['displayName'];box[ab,norm(n)]=(n,int(x['stats'][1]),x['starter'])
lines={}
for tr in re.findall('<tr.*?</tr>',open('cache/dec16props.html',encoding='utf8').read(),re.S)[1:]:
 n,t,l=[html.unescape(re.sub('<[^>]+>','',v)).strip() for v in re.findall('<td.*?>(.*?)</td>',tr,re.S)[:3]]
 lines[team(t),norm(n)]=(n,float(l))
print(len(box),len(lines),'unmatched',[lines[k][0] for k in lines.keys()-box.keys()])
logs={r['TEAM_ABBREVIATION']:r['TEAM_ID'] for r in get('logs')}
saved={};profiles={}
for f in glob.glob('runs/matchup_tables/*.json'):
 d=read(f)
 if not str(d.get('saved_at')).startswith('2026-12-16'):continue
 s=d['state'];r=next(iter(s['rankings'].values()));t=r['synergy']['defense']
 if t in saved and saved[t]['synergy']['game_count']>=r['synergy']['game_count']:continue
 saved[t]=r
 for p in s['profiles']:profiles[norm(p['name'])]=p
class Past:
 def glob(self,k):return [f for f in SNAPSHOT_DIR.glob(k) if f.name<'2026-27_20261217']
js=open('chat_ui/app.js',encoding='utf8').read()
metrics=dict(re.findall(r"(\w+): '(\w+)'",js[js.index('const actionMetric'):js.index('const ppgAlternatives')]))
def zones(rows):
 z={x['GROUP_VALUE']:x for x in rows}
 return {k:tuple(sum(z[g][stat] for g in groups) for stat in ['FGA','FGM']) for k,groups in zip(list(metrics)[-5:],[['Restricted Area'],['In The Paint (Non-RA)'],['Mid-Range'],['Left Corner 3','Right Corner 3'],['Above the Break 3']])}
alternatives=dict(re.findall(r"(\w+): '(\w+)'",js[js.index('const ppgAlternatives'):js.index('const metricButtonNames')]))
secondary={k:alternatives[k] if m=='ppg' else 'ppg' for k,m in metrics.items() if k!='fta_allowed'}
def ranks(t,metrics,alt=False):
 r=saved.get(t,{})
 vals={}
 if 'synergy' not in r:
  for x in last_n_defense_comparison_rows('2026-27',logs[t],10,Past()):
   if x['TEAM_ID']==logs[t] or str(x['TEAM_ID'])==str(logs[t]):
    k=x['PLAY_TYPE'].lower()
    if k in metrics:vals[k]=x[dict(ppg='PTS',possession_share='FREQ').get(metrics[k],metrics[k].upper())]
 if 'shooting' not in r:
  pu=get('Pullups'+t)[0];cs=get('Catch and Shoot'+t)[0];dr=get('dr'+t)
  assert pu['GP']==cs['GP']==sum(x['GP'] for x in dr)==10
  vals.update(pull_up_two=pu['FG2A']/10,pull_up_three=pu['FG3M']*3/10,catch_shoot_three=cs['FG3A']/10,drives=sum(x['DRIVE_PTS'] for x in dr)/10)
  if alt:vals.update(pull_up_two=pu['FG2M']*2/10,pull_up_three=pu['FG3M']/pu['FG3A'],catch_shoot_three=cs['FG3M']*3/10,drives=sum(x['DRIVE_PTS'] for x in dr)/sum(x['DRIVES'] for x in dr))
 if 'zones' not in r:
  for k,(a,m) in zones(get('zone'+t)[0]['zones']).items():
   vals[k]=round(m/a,3) if metrics[k]=='fg_pct' else a/10 if metrics[k]=='fga_per_game' else m*(3 if '3' in k else 2)/10
 out={}
 for k,met in metrics.items():
  view='zones' if 'volume' in k else 'shooting' if k in ['pull_up_two','pull_up_three','catch_shoot_three','drives','fta_allowed'] else 'synergy'
  def table(o):return [(x['value'],x['team']) for x in o[view]['rankings_by_metric'][met][k]]
  if view in r:arr=table(r)
  else:
   a,b=table(saved['ORL']),table(saved['MEM'])
   base={u:v for v,u in a if u!='ORL'}
   base['ORL']=dict((u,v) for v,u in b)['ORL']
   if k in vals:base[t]=vals[k]
   else:assert k=='fta_allowed',k
   arr=sorted((v,u) for u,v in base.items())
  assert len(arr)==30
  out[k]=[u for v,u in arr].index(t)+1
 return out
defenses={t:ranks(t,metrics) for t in op}
second={t:ranks(t,secondary,True) for t in op}
def bucket(i):return 'Top' if i<=10 else 'Bottom' if i>20 else ''
conflicts=0;duplicates=0

stats={k:{norm(x['PLAYER_NAME']):x for x in get(k)} for k in ['base','zones','Pullups','Catch and Shoot','drive']}
syn={}
for k,rr in read('cache/playerstyles_synergy_snapshot.json')['offense'].items():
 for x in rr:syn.setdefault((x['TEAM'],norm(x['PLAYER'])),{})[k.lower()]=x['POSS_PCT']
prior={}
for f in sorted(glob.glob('runs/matchup_tables/*.json')):
 a=read(f);date=str(a.get('saved_at'))
 if '2026-12-16'>date>='2026-10-01':
  for x in a.get('state',{}).get('profiles',[]):
   key=norm(x['name'])
   if x.get('usage') and date>prior.get(key,('',))[0]:prior[key]=(date,x['usage'])
results=[]
for (t,n),(name,line) in lines.items():
 if (t,n) not in box:continue
 _,pts,start=box[t,n]
 p=profiles.get(n)
 if p:
  shares={('offrebound' if k=='Putback' else k.lower()):v for k,v in p['usage'].items()}
  shares.update(p['shot_zone_usage'],**p['shooting_usage'],drives=p['drive_fga_share'],fta_allowed=p['free_throw_point_share'])
 else:
  shares=syn.get((t,n),{}).copy()
  if n in prior:shares={('offrebound' if k=='Putback' else k.lower()):v for k,v in prior[n][1].items()}
  if not shares:print('no syn',t,name)
  base=stats['base'][n]
  zz=zones(stats['zones'][n]['zones'])
  total=sum(a for a,m in zz.values())
  shares.update({k:a/total for k,(a,m) in zz.items()})
  pu=stats['Pullups'].get(n,{})
  shares.update(pull_up_three=pu.get('FG3A_FREQUENCY'),pull_up_two=pu.get('FG2A_FREQUENCY'),catch_shoot_three=stats['Catch and Shoot'].get(n,{}).get('FG3A_FREQUENCY'),drives=stats['drive'].get(n,{}).get('DRIVE_FGA',0)/base['FGA'],fta_allowed=base['FTM']/base['PTS'])
 source='2026-12-16' if p else prior[n][0][:10] if n in prior else '2026-12-17'
 if not set(shares).intersection(list(metrics)[:7]+['postup','cut','offrebound']):source='Missing'
 assert not shares.keys()-metrics.keys()
 r=defenses[op[t]]
 row=dict(player=name,team=t,opponent=op[t],starter=start,line=line,points=pts,result='Over' if pts>line else 'Under' if pts<line else 'Push',play_type_snapshot=source,profile='Saved' if p else 'Rebuilt')
 b=second[op[t]]
 groups={'Bottom':{},'Top':{}}
 for k,v in shares.items():
  if not v:continue
  first=bucket(r[k]);next_side=bucket(b.get(k,15))
  if first and next_side:
   if first==next_side:duplicates+=1
   else:conflicts+=1
  side=first or next_side
  if side:groups[side][k]=v*100
 assert not groups['Top'].keys() & groups['Bottom'].keys()
 for side,group in groups.items():
  row[side]=round(sum(group.values()),4)
  row[side+' details']=' | '.join(f'{k} {v:.2f}% ({metrics[k]} #{r[k]}' + (f', {secondary[k]} #{b[k]}' if k in b else '') + ')' for k,v in group.items())
 results.append(row)
for side in ['Bottom','Top']:
 ranked=sorted(results,key=lambda x:(-x[side],x['player']))
 for i,x in enumerate(ranked,1):x[side+' rank']=i
 print(side,len(results),sum(x['result']==('Over' if side=='Bottom' else 'Under') for x in ranked[:15]))
 for x in ranked[:16]:print(x['player'],x['opponent'],round(x[side],1),x['line'],x['points'],x['profile'][0])
with open('runs/dec16_secondary.csv','w',newline='',encoding='utf-8-sig') as f:
 w=csv.DictWriter(f,fieldnames=results[0].keys());w.writeheader();w.writerows(sorted(results,key=lambda x:x['Bottom rank']))



print(duplicates,conflicts,len({x['player'] for x in results if min(x['Bottom rank'],x['Top rank'])<=15}))
