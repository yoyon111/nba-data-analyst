import nba_chat_app_clean as a,playerstyles as p,json,pathlib,concurrent.futures as cf
from nba_api.stats.endpoints.teamgamelogs import TeamGameLogs
from nba_api.stats.static.teams import get_teams
c=a.NBAStatsLiteClient()
s='2026-27'
end='12/15/2026'
folder=pathlib.Path('cache/dec16')
folder.mkdir(exist_ok=True)
def run(item):
 key,fn=item
 f=folder/(key+'.json')
 if f.exists():return json.loads(f.read_text())
 try:
  x=fn()
  assert x,key
  f.write_text(json.dumps(x))
  print(key,len(x),flush=True)
  return x
 except Exception as e:print(key,str(e)[:180],flush=True)
orig=c._get_nba_endpoint
c._get_nba_endpoint=lambda ep,params,**kw:orig(ep,dict(params,DateTo=end),**kw)
fetch=p.fetch_stats_payload
p.fetch_stats_payload=lambda ep,params,**kw:fetch(ep,dict(params,DateTo=end),**kw)
tasks={'logs':lambda:c._get_nba_endpoint('leaguegamelog',dict(Season=s,SeasonType='Regular Season',PlayerOrTeam='T',LeagueID='00',Counter=0,Sorter='DATE',Direction='DESC',DateFrom='')),
'base':lambda:c._load_league_player_stats(s,'Base',per_mode='Totals'),'zones':lambda:p.fetch_player_shot_location_rows(s),
'drive':lambda:a._drive_tracking_rows(c,s),
'syn':lambda:c._get_nba_endpoint('synergyplaytypes',dict(LeagueID='00',PerMode='PerGame',PlayerOrTeam='P',SeasonType='Regular Season',SeasonYear=s,PlayType='Isolation',TypeGrouping='offensive'))}
for k in a.SHOT_MECHANISMS:
 tasks[k]=lambda k=k:a._tracking_rows(c,s,k,offense=True)
with cf.ThreadPoolExecutor(5) as pool:
 list(pool.map(run,tasks.items()))
 logs=run(('logs',tasks['logs']))
 if logs:
  def team(t):
   i=t['id']
   dates=sorted(x['GAME_DATE'][:10] for x in logs if x['TEAM_ID']==i and x['GAME_DATE'][:10]<='2026-12-15')
   if len(dates)<10:return
   start=a.datetime.strptime(dates[-10],'%Y-%m-%d').strftime('%m/%d/%Y')
   for k in ['zone',*a.SHOT_MECHANISMS,'dr']:
    run((k+t['abbreviation'],lambda:p.fetch_team_defense_shot_location_rows(s,team_id=i,date_from=start,date_to=end,per_mode='Totals',retries=2) if k=='zone' else a._drive_tracking_rows(c,s,player_or_team='Team',OpponentTeamID=i,DateFrom=start) if k=='dr' else a._tracking_rows(c,s,k,TeamID=i,DateFrom=start)))
  list(pool.map(team,[t for t in get_teams() if t['abbreviation'] not in 'CLE ORL MIA MEM DET CHA POR DEN ATL PHI'.split()]))


