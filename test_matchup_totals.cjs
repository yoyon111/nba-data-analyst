const fs=require('node:fs'),assert=require('node:assert/strict'), vm=require('node:vm')
const js=fs.readFileSync('chat_ui/app.js','utf8')
const section=(start,end)=>js.slice(js.indexOf(start),js.indexOf(end,js.indexOf(start)))
const fields={}, ctx={document:{getElementById:id=>fields[id]??={value:''}},syncSynergyPresenceControls(){},showAnalyzerView(){},syncCoachFromTeam(){},playerComparisonLink:n=>n,escapeHtml:n=>n}
for(const key of ['offensiveTeam','offensivePlayers','defensiveTeam','defensiveLineup','defensiveBench','coachContext','synergyScope','synergyPresence','synergyPlayer','synergyGames'])ctx[key+'Input']={value:''}
vm.runInNewContext(section('function parseLines','for (const [buttonId')+section('function swapTeamContext','function resetMatchupInputs')+section('function fillMatchupInputs','async function loadArchiveIntoInputs')+section('const playerZoneNames','function scoringProfileMarkup')+section('const defensePlayNames','async function fetchAnalysisTable')+section('const actionMetric','const defenseMetrics'),ctx)
ctx.offensivePlayersInput.value='First\nSecond (new role)\n- First'
ctx.defensiveLineupInput.value='Third'
ctx.defensiveBenchInput.value='Fourth'
ctx.refreshPrompts()
assert.match(fields.manualStep1Prompt.value,/STARTER: Second \| CONTEXT: new role/)
assert.doesNotMatch(fields.manualStep1Prompt.value,/Third|Fourth/)
const players=ctx.offensivePlayers()
assert.equal(players.length,2)
ctx.swapTeamContext()
assert.equal(ctx.offensivePlayersInput.value,'Third')
assert.equal(ctx.defensiveBenchInput.value,'')
ctx.fillMatchupInputs({offensive_players:[...players,'Archived bench player'],offensive_bench:['Archived bench player'],defensive_bench:['Fourth']})
assert.equal(ctx.offensivePlayersInput.value,'First\nSecond (new role)')
assert.equal(ctx.defensiveBenchInput.value,'Fourth')
const ranking=i=>Array.from({length:30},(_,n)=>({team:n===i?'TEST':String(n)}))
const views={synergy:{defense:'TEST',rankings_by_metric:{efg_pct:{prballhandler:ranking(29)},ppg:{prballhandler:ranking(25)}}}}
const overall=ranking(0)
views.overall={rankings_by_metric:{def_rating:{def_rating:overall}}}
for (const view of ['synergy','shooting','zones']) {
 const row=ctx.defenseRow({defenseViews:views},view,'def_rating')
 assert.equal(row.teams,overall)
 assert.equal(row.canSwitch,false)
}
const player={usage:{PRBallHandler:.3}}
for (const [main,alt,expected] of [[29,25,30],[20,0,30],[10,20,30],[19,9,-30],[9,29,-30],[19,10,0]]) {
 views.synergy.rankings_by_metric.efg_pct.prballhandler=ranking(main)
 views.synergy.rankings_by_metric.ppg.prballhandler=ranking(alt)
 assert.equal(ctx.playerTotals(player,views).difference,expected)
}
for (const [tracked,requested,expected] of [[9,10,40],[8,10,0],[17,18,40],[3,5,0],[10,10,40]]) {
 const shooting={defense:'TEST',game_count:requested,drive_allowed:{game_count:tracked},
   rankings_by_metric:{ppg:{drives:ranking(29)},points_per_drive:{drives:ranking(29)}}}
 assert.equal(ctx.playerTotals({drive_fga_share:.4},{shooting}).difference,expected)
 assert.equal(ctx.driveCoverageNote(shooting).includes('excluded'),!expected)
}
console.log('Roster, scoring, conflict and drive coverage checks passed')
