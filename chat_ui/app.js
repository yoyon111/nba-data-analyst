const form = document.getElementById('analysis-form')
const resetInputsButton = document.getElementById('resetInputsButton')
const resultsPanel = document.getElementById('resultsPanel')
const clearFinishedButton = document.getElementById('clearFinishedButton')
const lanesGrid = document.getElementById('lanesGrid')
const statusText = document.getElementById('statusText')
const statusSubtext = document.getElementById('statusSubtext')
const analyzerView = document.getElementById('analyzerView')
const archiveView = document.getElementById('archiveView')
const openArchiveButton = document.getElementById('openArchiveButton')
const openBlacklistButton = document.getElementById('openBlacklistButton')
const blacklistDialog = document.getElementById('blacklistDialog')
const closeBlacklistButton = document.getElementById('closeBlacklistButton')
const blacklistForm = document.getElementById('blacklistForm')
const blacklistNameInput = document.getElementById('blacklistNameInput')
const blacklistPlayers = document.getElementById('blacklistPlayers')
const blacklistMessage = document.getElementById('blacklistMessage')
const backToAnalyzerButton = document.getElementById('backToAnalyzerButton')
const refreshArchiveButton = document.getElementById('refreshArchiveButton')
const archiveFrame = document.getElementById('archiveFrame')
const offensiveTeamInput = document.getElementById('offensiveTeam')
const offensivePlayersInput = document.getElementById('offensivePlayers')
const defensiveTeamInput = document.getElementById('defensiveTeam')

const synergyScopeInput = document.getElementById('synergyScope')
const synergyGamesInput = document.getElementById('synergyGames')
const synergyGamesField = document.getElementById('synergyGamesField')
const synergyPlayerInput = document.getElementById('synergyPlayer')
const synergyPresenceInput = document.getElementById('synergyPresence')
const synergyPlayerFields = document.getElementById('synergyPlayerFields')

function syncSynergyPresenceControls() {
  const playerFilter = synergyScopeInput.value === 'player'
  synergyGamesField.hidden = synergyScopeInput.value !== 'recent'
  synergyGamesInput.disabled = synergyGamesField.hidden
  synergyPlayerFields.hidden = !playerFilter
  synergyPlayerInput.disabled = !playerFilter
  synergyPresenceInput.disabled = !playerFilter
}

function synergySelectionPayload() {
  const playerFilter = synergyScopeInput.value === 'player'
  return {
    synergy_scope: synergyScopeInput.value === 'recent' ? `last${synergyGamesInput.value}` : 'season',
    synergy_player: playerFilter ? synergyPlayerInput.value.trim() : '',
    synergy_presence: playerFilter ? synergyPresenceInput.value : 'all',
  }
}

synergyScopeInput.addEventListener('change', syncSynergyPresenceControls)
syncSynergyPresenceControls()
const defensiveLineupInput = document.getElementById('defensiveLineup')
const defensiveBenchInput = document.getElementById('defensiveBench')
const coachContextInput = document.getElementById('coachContext')
const swapTeamsButton = document.getElementById('swapTeamsButton')
const claudeBalanceForm = document.getElementById('claudeBalanceForm')
const claudeBalanceInput = document.getElementById('claudeBalanceInput')
const claudeBalanceAmount = document.getElementById('claudeBalanceAmount')
const claudeBalanceDetail = document.getElementById('claudeBalanceDetail')
const claudeBalanceMessage = document.getElementById('claudeBalanceMessage')
const claudeBalanceWidget = document.getElementById('claudeBalanceWidget')
const otherBalances = document.getElementById('otherBalances')
const synergySnapshotStatus = document.getElementById('synergySnapshotStatus')
const playerstylesSnapshotStatus = document.getElementById('playerstylesSnapshotStatus')

function formatSnapshotTime(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) throw new Error('Invalid snapshot time')
  return new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/New_York', month: 'short', day: 'numeric', year: 'numeric',
    hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
  }).format(date)
}

async function refreshSynergySnapshotStatus() {
  if (!synergySnapshotStatus) return
  try {
    const response = await fetch('/chat-ui/synergy_snapshot_status.json', { cache: 'no-store' })
    if (!response.ok) throw new Error('Snapshot status unavailable')
    const data = await response.json()
    if (!data.available || !data.captured_at_utc) {
      synergySnapshotStatus.textContent = 'Synergy snapshot: none saved yet'
      return
    }
    const formatted = formatSnapshotTime(data.captured_at_utc)
    synergySnapshotStatus.textContent = `Synergy snapshot last saved: ${formatted} (${data.season})`
  } catch (_) {
    synergySnapshotStatus.textContent = 'Synergy snapshot status unavailable'
  }
}

async function refreshPlayerstylesSnapshotStatus() {
  if (!playerstylesSnapshotStatus) return
  try {
    const response = await fetch('/chat-ui/playerstyles_snapshot_status.json', { cache: 'no-store' })
    if (!response.ok) throw new Error('Snapshot status unavailable')
    const data = await response.json()
    if (!data.available || !data.completed_at_utc) {
      playerstylesSnapshotStatus.textContent = 'Playerstyles snapshots: none saved yet'
      return
    }
    const formatted = formatSnapshotTime(data.completed_at_utc)
    playerstylesSnapshotStatus.textContent = `Playerstyles snapshots last saved: ${formatted} (${data.season})`
  } catch (_) {
    playerstylesSnapshotStatus.textContent = 'Playerstyles snapshot status unavailable'
  }
}

refreshSynergySnapshotStatus()
setInterval(refreshSynergySnapshotStatus, 60_000)
refreshPlayerstylesSnapshotStatus()
setInterval(refreshPlayerstylesSnapshotStatus, 60_000)
const trackedProviders = [
  { id: 'openai', label: 'OpenAI' },
  { id: 'brave', label: 'Brave' },
  { id: 'exa', label: 'Exa' },
]

otherBalances.innerHTML = trackedProviders.map(({ id, label }) => `
  <details class="balance-widget" data-balance-provider="${id}">
    <summary title="Edit ${label} balance estimate">
      <span class="balance-label">${label}</span>
      <strong data-balance-amount>—</strong>
      <span class="balance-edit-icon" aria-hidden="true">✎</span>
    </summary>
    <div class="balance-popover">
      <form class="balance-form">
        <label for="balanceInput-${id}">Current ${label} balance ($)</label>
        <div class="balance-controls">
          <input id="balanceInput-${id}" type="number" min="0" max="1000000" step="0.01" inputmode="decimal" placeholder="Enter amount" required />
          <button type="submit" class="secondary-button">Save</button>
        </div>
        <p data-balance-detail>Enter your current credit amount to start the estimate.</p>
        <p data-balance-message role="status" aria-live="polite"></p>
      </form>
    </div>
  </details>
`).join('')

async function refreshServiceBalances() {
  try {
    const response = await fetch('/service-balances', { cache: 'no-store' })
    if (!response.ok) throw new Error('Balance status unavailable')
    const data = await response.json()
    for (const { id } of trackedProviders) {
      const widget = otherBalances.querySelector(`[data-balance-provider="${id}"]`)
      const amount = widget.querySelector('[data-balance-amount]')
      const detail = widget.querySelector('[data-balance-detail]')
      const input = widget.querySelector('input')
      const state = data[id]
      if (state.estimated_remaining_usd === null) {
        amount.textContent = '—'
        detail.textContent = 'Enter your current credit amount to start the estimate.'
        continue
      }
      const usd = (value) => Number(value).toLocaleString('en-US', { style: 'currency', currency: 'USD' })
      amount.textContent = usd(state.estimated_remaining_usd)
      detail.textContent = `${usd(state.spent_since_start_usd)} estimated spend across ${state.calls} call${state.calls === 1 ? '' : 's'} since the last balance update.${state.unpriced_calls ? ` ${state.unpriced_calls} call${state.unpriced_calls === 1 ? '' : 's'} could not be priced.` : ''}${id === 'exa' ? ' Free-tier estimate resets to $10 on the 1st of each month; update it manually if you have bonus or purchased credits.' : id === 'brave' ? ' Free Search credit estimate resets to $5 on the 1st of each month; check Brave for the exact renewal date and update this estimate if you have purchased credits.' : ''}`
      if (document.activeElement !== input) input.value = Math.max(0, Number(state.estimated_remaining_usd)).toFixed(2)
    }
  } catch (_) {
    for (const widget of otherBalances.querySelectorAll('.balance-widget')) {
      widget.querySelector('[data-balance-detail]').textContent = 'Balance status unavailable. Try refreshing the page.'
    }
  }
}

otherBalances.addEventListener('submit', async (event) => {
  const form = event.target.closest('form')
  if (!form) return
  event.preventDefault()
  const widget = form.closest('[data-balance-provider]')
  const provider = widget.dataset.balanceProvider
  const message = form.querySelector('[data-balance-message]')
  message.textContent = 'Saving…'
  try {
    const response = await fetch(`/service-balances/${provider}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ balance_usd: form.querySelector('input').value }),
    })
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || 'Could not save balance.')
    message.textContent = 'Balance updated.'
    await refreshServiceBalances()
    widget.open = false
  } catch (error) {
    message.textContent = error.message
  }
})

refreshServiceBalances()
setInterval(refreshServiceBalances, 10000)

async function refreshClaudeBalance() {
  try {
    const response = await fetch('/claude-balance', { cache: 'no-store' })
    if (!response.ok) throw new Error('Balance unavailable')
    const data = await response.json()
    if (data.estimated_remaining_usd === null) {
      claudeBalanceAmount.textContent = 'Set a starting balance'
      claudeBalanceDetail.textContent = 'Tracks Claude calls made by this app after you set your current balance.'
      return
    }
    const usd = (value) => Number(value).toLocaleString('en-US', { style: 'currency', currency: 'USD' })
    claudeBalanceAmount.textContent = usd(data.estimated_remaining_usd)
    claudeBalanceDetail.textContent = `${usd(data.spent_since_start_usd)} estimated spend across ${data.calls} Claude call${data.calls === 1 ? '' : 's'} since you set ${usd(data.starting_balance_usd)}. Calls outside this app and added credits are not included.`
    if (document.activeElement !== claudeBalanceInput) {
      claudeBalanceInput.value = Math.max(0, Number(data.estimated_remaining_usd)).toFixed(2)
    }
  } catch (_) {
    claudeBalanceDetail.textContent = 'Balance status unavailable. Try refreshing the page.'
  }
}

claudeBalanceForm.addEventListener('submit', async (event) => {
  event.preventDefault()
  claudeBalanceMessage.textContent = 'Saving…'
  try {
    const response = await fetch('/claude-balance', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ balance_usd: claudeBalanceInput.value }),
    })
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || 'Could not save balance.')
    claudeBalanceMessage.textContent = 'Balance updated.'
    await refreshClaudeBalance()
    claudeBalanceWidget.open = false
  } catch (error) {
    claudeBalanceMessage.textContent = error.message
  }
})

document.addEventListener('click', (event) => {
  if (!claudeBalanceWidget.contains(event.target)) claudeBalanceWidget.open = false
  for (const widget of otherBalances.querySelectorAll('.balance-widget')) {
    if (!widget.contains(event.target)) widget.open = false
  }
})

refreshClaudeBalance()
setInterval(refreshClaudeBalance, 10000)

const TEAM_COACHES = {
  'Atlanta Hawks': 'Quin Snyder',
  'Boston Celtics': 'Joe Mazzulla',
  'Brooklyn Nets': 'Jordi Fernandez',
  'Charlotte Hornets': 'Charles Lee',
  'Chicago Bulls': 'Tiago Splitter',
  'Cleveland Cavaliers': 'Kenny Atkinson',
  'Dallas Mavericks': 'Dusty May',
  'Denver Nuggets': 'David Adelman',
  'Detroit Pistons': 'J.B. Bickerstaff',
  'Golden State Warriors': 'Steve Kerr',
  'Houston Rockets': 'Ime Udoka',
  'Indiana Pacers': 'Rick Carlisle',
  'Los Angeles Clippers': 'Tyronn Lue',
  'Los Angeles Lakers': 'JJ Redick',
  'Memphis Grizzlies': 'Tuomas Iisalo',
  'Miami Heat': 'Erik Spoelstra',
  'Milwaukee Bucks': 'Taylor Jenkins',
  'Minnesota Timberwolves': 'Chris Finch',
  'New Orleans Pelicans': 'Jamahl Mosley',
  'New York Knicks': 'Mike Brown',
  'Oklahoma City Thunder': 'Mark Daigneault',
  'Orlando Magic': 'Sean Sweeney',
  'Philadelphia 76ers': 'Nick Nurse',
  'Phoenix Suns': 'Jordan Ott',
  'Portland Trail Blazers': 'Micah Nori',
  'Sacramento Kings': 'Mike Woodson (interim, replacing Doug Christie)',
  'San Antonio Spurs': 'Mitch Johnson',
  'Toronto Raptors': 'Darko Rajaković',
  'Utah Jazz': 'Will Hardy',
  'Washington Wizards': 'Adam Caporn (interim, replacing Brian Keefe)',
}

let lanes = []
let nextLaneId = 1

function clearAnalyses(finished) {
  if (!finished.length) return
  if (finished.includes(scoringLane)) {
    scoringDefense.replaceChildren()
    document.getElementById(`lane-defense-games-${scoringLane.id}`)?.remove()
    scoringLane = null
  }
  for (const lane of finished) {
    document.getElementById(`lane-${lane.id}`)?.remove()
  }
  lanes = lanes.filter((lane) => !finished.includes(lane))
  if (!scoringLane) activateScoringLane(lanes.at(-1) || null)
  resultsPanel.hidden = !lanes.length
  updateAnalysisControls()
}

function updateAnalysisControls() {
  clearFinishedButton.disabled = !lanes.some((lane) => lane.finished)
  for (const card of lanesGrid.children) {
    card.querySelector('[data-move="up"]').disabled = !card.previousElementSibling
    card.querySelector('[data-move="down"]').disabled = !card.nextElementSibling
  }
}

function moveScorecard(button) {
  const card = button.closest('[data-lane-id]')
  const up = button.dataset.move === 'up'
  const neighbor = up ? card.previousElementSibling : card.nextElementSibling
  if (!neighbor) return
  // Keep lanes in submission order for loading status and active table selection.
  if (up) card.after(neighbor)
  else card.before(neighbor)
  updateAnalysisControls()
  const focusTarget = button.disabled ? card.querySelector('[data-move]:enabled') : button
  focusTarget.focus({ preventScroll: true })
  card.querySelector('.lane-actions').scrollIntoView({ block: 'nearest' })
}

function parseLines(value) {
  return value
    .split('\n')
    .map((item) => item.trim())
    .filter(Boolean)
}

const offensePrompt = document.getElementById('manualStep1Prompt')
const defensePrompt = document.getElementById('defensePrompt')

function offensivePlayers() {
  const seen = new Set()
  return parseLines(offensivePlayersInput.value).filter(player => {
    const key = player.split('(')[0].replace(/^[-•*]\s*/, '').trim().toLowerCase()
    if (!key || seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function refreshPrompts() {
  const season = document.getElementById('season').value.trim()
  const offense = offensiveTeamInput.value.trim()
  const defense = defensiveTeamInput.value.trim()
  const players = offensivePlayers()
  const playerContext = players.map(player => {
    const match = player.match(/^(.+?)\s*\((.+)\)\s*$/)
    return match ? `STARTER: ${match[1].trim()} | CONTEXT: ${match[2].trim()}` : `STARTER: ${player}`
  })
  const roleNotes = playerContext.some(line => line.includes(' | CONTEXT:'))
    ? 'Account for the stated lineup and role changes. ' : ''
  const context = [
    season && `Current NBA season: ${season}`,
    offense && `Current team for every listed player: ${offense}`,
  ].filter(Boolean)
  offensePrompt.value = [
    context.join('\n'), ['Player context:', ...playerContext].join('\n'),
    `Explore in depth the methodology behind how these players score:\n${players.join(', ')}`,
    "Use your basketball knowledge of each player's offensive archetype, tendencies, and shot-creation style. " +
      roleNotes + "Treat the stated current team and listed players as authoritative, even if a player's past team differs. I have my own data and numbers to look at, so stick to descriptive and scout-like information if possible. Don't waste time drawing visuals or illustrations.",
  ].filter(Boolean).join('\n\n')

  const defenseContext = [
    ['NBA season', season], ['Defensive team', defense], ['Head coach', coachContextInput.value.trim()],
    ['Starting five', parseLines(defensiveLineupInput.value).join(', ')],
    ['Bench', parseLines(defensiveBenchInput.value).join(', ')],
    ['Unavailable', parseLines(document.getElementById('injuries').value).join(', ')],
  ].filter(([, value]) => value).map(([label, value]) => `${label}: ${value}`)
  defensePrompt.value = [
    defenseContext.join('\n'),
    `Write a scouting report on how ${defense ? `the ${defense} defend` : 'this team defends'} with the players listed above, incorporating available current-season observations alongside your own basketball knowledge and tactical inference. Treat the lineup and availability as given. I have my own data and numbers to look at, so keep the report descriptive and scout-like.`,
  ].filter(Boolean).join('\n\n')
}

for (const [buttonId, preview] of [['copyStep1Prompt', offensePrompt], ['copyDefensePrompt', defensePrompt]]) {
  document.getElementById(buttonId).addEventListener('click', async () => {
    refreshPrompts()
    try {
      await navigator.clipboard.writeText(preview.value)
      setGlobalStatus('Prompt copied', 'Paste it into ChatGPT.')
    } catch {
      preview.select()
      setGlobalStatus('Copy prompt', 'Copy the selected text manually.')
    }
  })
}
form.addEventListener('input', refreshPrompts)
refreshPrompts()

function syncCoachFromTeam() {
  if (!defensiveTeamInput || !coachContextInput) {
    return
  }
  const team = defensiveTeamInput.value.trim()
  const coach = TEAM_COACHES[team]
  if (coach) {
    coachContextInput.value = coach
    refreshPrompts()
  }
}

function swapTeamContext() {
  if (!offensiveTeamInput || !defensiveTeamInput || !offensivePlayersInput || !defensiveLineupInput) {
    return
  }
  const previousOffenseTeam = offensiveTeamInput.value
  const previousOffensePlayers = offensivePlayersInput.value
  offensiveTeamInput.value = defensiveTeamInput.value
  offensivePlayersInput.value = defensiveLineupInput.value
  defensiveTeamInput.value = previousOffenseTeam
  defensiveLineupInput.value = previousOffensePlayers
  defensiveBenchInput.value = ''
  document.getElementById('injuries').value = ''
  resetPlayerFilters()
  syncCoachFromTeam()
  refreshPrompts()
}

function resetPlayerFilters() {
  if (synergyScopeInput.value === 'player') synergyScopeInput.value = 'recent'
  synergyPlayerInput.value = ''
  synergyPresenceInput.value = 'without'
  syncSynergyPresenceControls()
}

function resetMatchupInputs() {
  const matchupFields = [
    offensiveTeamInput,
    offensivePlayersInput,
    defensiveTeamInput,
    document.getElementById('season'),
    defensiveLineupInput,
    defensiveBenchInput,
    coachContextInput,
    document.getElementById('injuries'),
  ]
  for (const field of matchupFields) {
    field.value = field.defaultValue
  }
  resetPlayerFilters()
  refreshPrompts()
  setGlobalStatus('Inputs reset', 'Matchup fields cleared; recent-game filters retained.')
}

function setGlobalStatus(title, detail) {
  statusText.textContent = title
  statusSubtext.textContent = detail
}

function showAnalyzerView() {
  analyzerView.hidden = false
  archiveView.hidden = true
}

function showArchiveView() {
  analyzerView.hidden = true
  archiveView.hidden = false
  if (archiveFrame) {
    archiveFrame.src = `/archive?ts=${Date.now()}`
  }
}

function renderOverBlacklist(players) {
  blacklistPlayers.replaceChildren()
  for (const name of players) {
    const item = document.createElement('li')
    const label = document.createElement('span')
    label.textContent = name
    const removeButton = document.createElement('button')
    removeButton.type = 'button'
    removeButton.className = 'secondary-button'
    removeButton.textContent = 'Remove'
    removeButton.setAttribute('aria-label', `Remove ${name} from overs blacklist`)
    removeButton.addEventListener('click', async () => {
      removeButton.disabled = true
      try {
        const response = await fetch(`/over-blacklist/${encodeURIComponent(name)}`, { method: 'DELETE' })
        const data = await response.json()
        if (!response.ok) throw new Error(data.detail || 'Could not remove player.')
        renderOverBlacklist(data.players)
        blacklistMessage.textContent = `${name} removed.`
      } catch (error) {
        blacklistMessage.textContent = error.message
        removeButton.disabled = false
      }
    })
    item.append(label, removeButton)
    blacklistPlayers.append(item)
  }
}

async function openOverBlacklist() {
  blacklistDialog.showModal()
  blacklistMessage.textContent = 'Loading…'
  try {
    const response = await fetch('/over-blacklist', { cache: 'no-store' })
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || 'Could not load blacklist.')
    renderOverBlacklist(data.players)
    blacklistMessage.textContent = ''
  } catch (error) {
    blacklistMessage.textContent = error.message
  }
  blacklistNameInput.focus()
}

function fillMatchupInputs(payload) {
  const text = (value) => typeof value === 'string' ? value : ''
  const lines = (value) => Array.isArray(value) ? value.filter((item) => typeof item === 'string').join('\n') : ''
  offensiveTeamInput.value = text(payload.offensive_team)
  const bench = payload.offensive_bench || []
  offensivePlayersInput.value = lines(payload.offensive_players.filter(player => !bench.includes(player)))
  defensiveTeamInput.value = text(payload.defensive_team)
  defensiveLineupInput.value = lines(payload.defensive_lineup)
  synergyScopeInput.value = /^last\d+$/.test(text(payload.synergy_scope))
    ? 'recent'
    : text(payload.synergy_presence) && text(payload.synergy_presence) !== 'all' ? 'player'
      : payload.synergy_scope === 'season' ? 'season' : 'recent'
  synergyGamesInput.value = text(payload.synergy_scope).match(/^last(\d+)$/)?.[1] || '10'
  synergyPlayerInput.value = text(payload.synergy_player)
  synergyPresenceInput.value = ['with', 'without'].includes(text(payload.synergy_presence))
    ? text(payload.synergy_presence) : 'without'
  syncSynergyPresenceControls()
  defensiveBenchInput.value = lines(payload.defensive_bench)
  coachContextInput.value = text(payload.coach_context)
  document.getElementById('injuries').value = lines(payload.injuries)
  document.getElementById('season').value = text(payload.season)
  refreshPrompts()
  showAnalyzerView()
}

async function loadArchiveIntoInputs(payload) {
  if (!payload || typeof payload !== 'object' || !Array.isArray(payload.offensive_players)) return
  fillMatchupInputs(payload)
  if (payload.matchup_archive_id) {
    setGlobalStatus('Opening saved tables', payload.defensive_team)
    try {
      const response = await fetch(`/archive/matchup-tables/${encodeURIComponent(payload.matchup_archive_id)}`)
      if (!response.ok) throw new Error('Could not open saved matchup tables.')
      const { group_id, state, kind, saved_at, ...matchup } = await response.json()
      await openMatchupTables(matchup, { archiveId: group_id, state, savedAt: saved_at })
    } catch (error) {
      setGlobalStatus('Archive unavailable', error.message)
    }
    return
  }
  setGlobalStatus('Archive loaded', 'Review the saved matchup inputs before starting a new run.')
  form.scrollIntoView({ behavior: 'smooth', block: 'start' })
  offensivePlayersInput.focus({ preventScroll: true })
}

window.addEventListener('message', (event) => {
  if (event.origin !== window.location.origin || event.source !== archiveFrame?.contentWindow) return
  if (event.data?.type === 'nba-archive-prefill') loadArchiveIntoInputs(event.data.payload)
})

function oppositePresenceLabel(payload) {
  if (!payload.synergy_player) return ''
  if (payload.synergy_presence === 'without') return `With ${payload.synergy_player}`
  if (payload.synergy_presence === 'with') return `Without ${payload.synergy_player}`
  return ''
}

function laneMarkup(lane) {
  const opposite = oppositePresenceLabel(lane.lastPayload)
  return `
    <article class="lane-card" id="lane-${lane.id}" data-lane-id="${lane.id}">
      <div class="lane-head">
        <div>
          <h3>${escapeHtml(lane.matchupLabel)}</h3>
        </div>
        <div class="lane-actions">
          <small data-archive-status role="status"></small>
          <div class="card-order" role="group" aria-label="Move scorecard">
            <button class="secondary-button" type="button" data-move="up" aria-label="Move scorecard up" title="Move scorecard up" disabled>↑</button>
            <button class="secondary-button" type="button" data-move="down" aria-label="Move scorecard down" title="Move scorecard down" disabled>↓</button>
          </div>
          <button class="secondary-button" type="button" data-fill-inputs>Fill player fields</button>
          <button class="secondary-button" type="button" data-clear-lane disabled>Clear table</button>
        </div>
      </div>
      <div id="lane-totals-${lane.id}" aria-live="polite" style="overflow-x:auto"></div>
      <div id="lane-scoring-types-${lane.id}"></div>
      <button class="secondary-button show-lane-defense" type="button">Show defensive rankings</button>
      <div id="lane-defense-slot-${lane.id}">
        <details class="lane-expanded defense-rankings" data-defense-lane="${lane.id}" open>
          <summary>Defensive rankings · ${escapeHtml(teamFilterTitle(lane.lastPayload.defensive_team, lane.lastPayload))}</summary>
          <div class="defense-view-picker" role="group" aria-label="Defensive ranking view">
            <button class="secondary-button" type="button" data-defense-view="synergy" aria-pressed="${!lane.defenseView || lane.defenseView === 'synergy'}">Offensive actions / situations</button>
            <button class="secondary-button" type="button" data-defense-view="shooting" aria-pressed="${lane.defenseView === 'shooting'}">Scoring mechanisms</button>
            <button class="secondary-button" type="button" data-defense-view="zones" aria-pressed="${lane.defenseView === 'zones'}">Shot zones</button>
            ${opposite ? `<button class="secondary-button" type="button" data-switch-presence>${escapeHtml(opposite)}</button>` : ''}
          </div>
          <div class="ranking-progress" role="status" id="lane-progress-${lane.id}"></div>
          <div id="lane-defense-rankings-${lane.id}"></div>
          <div class="defense-filters" id="lane-defense-filters-${lane.id}" hidden></div>
        </details>
        <div class="defense-game-results" id="lane-defense-games-${lane.id}" aria-live="polite"></div>
      </div>
    </article>
  `
}

function escapeHtml(value) {
  return String(value || '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
}

const playerZoneNames = {
  rim_shot_volume: 'Rim',
  in_the_paint_shot_volume: 'Paint (outside rim)',
  midrange_shot_volume: 'Midrange',
  corner_3_shot_volume: 'Corner 3',
  above_break_3_shot_volume: 'Above-the-break 3',
}

const shootingNames = {
  pull_up_three: 'Pull-up three',
  pull_up_two: 'Pull-up two',
  catch_shoot_three: 'Catch-and-shoot three',
}

function scoringProfileMarkup(lane) {
  const payload = lane.lastPayload
  if (!payload) return ''
  const rows = payload.offensive_players.map(input => {
    const name = input.replace(/\s*\(.+\)\s*$/, '').trim()
    const profile = lane.scoringProfiles?.find(item => item.name === name)
    const labels = Object.entries(profile?.usage || {})
      .filter(([label]) => !['Cut', 'Putback', 'Postup'].includes(label))
      .sort(([a, left], [b, right]) => right - left || a.localeCompare(b))
      .map(([label, share]) => `${label} (${(share * 100).toFixed(1)}%)`)
    const zones = Object.entries(profile?.shot_zone_usage || {})
      .sort(([, left], [, right]) => right - left)
      .map(([zone, share]) => `${playerZoneNames[zone]} (${(share * 100).toFixed(1)}%)`)
    const zoneStatus = profile ? 'No shot-zone data' : lane.profileError || 'Loading shot zones…'
    const status = profile ? 'No play types reported' : lane.profileError || 'Loading scoring types…'
    return `<tr><th scope="row">${escapeHtml(name)}</th>
      <td>${labels.length ? escapeHtml(labels.join(' · ')) : status}</td>
      <td>${escapeHtml(zones.length ? zones.join(' · ') : zoneStatus)}</td></tr>`
  })
  const shootingRows = payload.offensive_players.map(input => {
    const name = input.replace(/\s*\(.+\)\s*$/, '').trim()
    const profile = lane.scoringProfiles?.find(item => item.name === name)
    const shares = [
      ...Object.keys(shootingNames).map(key => profile?.shooting_usage?.[key]),
      profile?.drive_fga_share,
      ...['Cut', 'Putback', 'Postup'].map(label => profile?.usage?.[label]),
      profile?.free_throw_point_share,
    ]
    const cells = shares.map(share =>
      `<td>${Number.isFinite(share) && share >= 0.10 ? (100 * share).toFixed(1) + '%' : '—'}</td>`)
    return `<tr><th scope="row">${escapeHtml(name)}</th>${cells.join('')}</tr>`
  })
  return `<table class="analysis-scoring-types"><caption>Offensive actions / situations</caption>
    <thead><tr><th scope="col">Player</th><th scope="col">Synergy usage (% of possessions)</th><th scope="col">Shot-zone volume (% of attempts)</th></tr></thead>
    <tbody>${rows.join('')}</tbody></table>
    <table class="analysis-scoring-types"><caption>Scoring mechanisms · Player season usage</caption>
    <thead><tr><th scope="col">Player</th>${Object.values(shootingNames).map(label => `<th scope="col">${label}<br><small>% of FGA</small></th>`).join('')}<th scope="col">Drives<br><small>% of FGA</small></th><th scope="col">Cut<br><small>% of possessions</small></th><th scope="col">Putback<br><small>% of possessions</small></th><th scope="col">Post-up<br><small>% of possessions</small></th><th scope="col">Free throws<br><small>% of season points</small></th></tr></thead>
    <tbody>${shootingRows.join('')}</tbody></table>`
}

async function loadLaneScoringProfiles(lane, payload) {
  const { offensive_players, offensive_team, season } = payload
  try {
    const response = await fetch('/analysis/scoring-profiles', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ offensive_players, offensive_team, season }),
    })
    if (!response.ok) throw new Error('Scoring profiles unavailable')
    lane.scoringProfiles = await response.json()
  } catch {
    lane.profileError = 'Scoring data unavailable'
  }
  document.getElementById(`lane-scoring-types-${lane.id}`).innerHTML = scoringProfileMarkup(lane)
  renderPlayerTotals(lane)
}

const defensePlayNames = {
  ...playerZoneNames,
  ...shootingNames,
  drives: 'Drives',
  def_rating: 'Overall defensive rating (full season)',
  fta_allowed: 'Free throws allowed (full season)',
  prballhandler: 'Pick-and-roll ball handler', prrollman: 'Pick-and-roll roll man',
  isolation: 'Isolation', transition: 'Transition', postup: 'Post-up', spotup: 'Spot-up',
  cut: 'Cut', offscreen: 'Off screen', offrebound: 'Putbacks', handoff: 'Handoff',
}

async function fetchAnalysisTable(path, payload) {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  const data = await response.json()
  if (!response.ok) {
    const error = new Error(typeof data.detail === 'string' ? data.detail : 'Data unavailable')
    error.status = response.status
    throw error
  }
  return data
}

function defenseRankMarkup(rank, teamCount) {
  const percentile = teamCount > 1 ? 100 * (teamCount - rank) / (teamCount - 1) : 100
  const color = percentile >= 75 ? 'red' : percentile <= 25 ? 'green' : 'yellow'
  return `<span class="defense-rank defense-rank--${color}">${Number(rank)}</span>`
}

const actionMetric = {
  prballhandler: 'efg_pct', prrollman: 'fga_per_game', isolation: 'ppg',
  spotup: 'ppg', handoff: 'efg_pct', offscreen: 'fg_pct', transition: 'fga_per_game',
}
const mechanismMetric = {
  pull_up_three: 'ppg', pull_up_two: 'fga_per_game', catch_shoot_three: 'fga_per_game', drives: 'ppg',
  cut: 'fga_per_game', offrebound: 'possession_share', postup: 'ppp', fta_allowed: 'fta_rate',
}
const zoneMetric = {
  rim_shot_volume: 'ppg', in_the_paint_shot_volume: 'fg_pct', midrange_shot_volume: 'ppg',
  corner_3_shot_volume: 'fga_per_game', above_break_3_shot_volume: 'ppg',
}
const ppgAlternatives = {
  isolation: 'possession_share', spotup: 'possession_share', pull_up_three: 'fg_pct', drives: 'points_per_drive',
  rim_shot_volume: 'fg_pct', midrange_shot_volume: 'fga_per_game', above_break_3_shot_volume: 'fga_per_game',
}
const metricButtonNames = {
  ppg: 'PPG', ppp: 'PPP', fg_pct: 'FG%', efg_pct: 'eFG%', fga_per_game: 'FGA/game',
  possession_share: 'Frequency', points_per_drive: 'Pts/drive',
}
const synergyMechanisms = ['cut', 'offrebound', 'postup']

function defenseOptions(views, view, play) {
  if (play === 'def_rating') return { priority: 'def_rating', rankings: views?.overall?.rankings_by_metric }
  const priority = view === 'zones' ? zoneMetric[play]
    : view === 'shooting' ? mechanismMetric[play] : actionMetric[play]
  const source = view === 'shooting' && synergyMechanisms.includes(play) ? 'synergy' : view
  const secondary = play === 'fta_allowed' ? null : priority !== 'ppg' ? 'ppg' : ppgAlternatives[play]
  const excluded = play === 'drives' && !usableDrives(views?.shooting)
  return { priority, secondary, rankings: excluded ? undefined : views?.[source]?.rankings_by_metric }
}

function playerTotals(profile, views) {
  const shares = { ...profile.shot_zone_usage, ...profile.shooting_usage,
    drives: profile.drive_fga_share, fta_allowed: profile.free_throw_point_share }
  for (const [label, value] of Object.entries(profile.usage || {})) {
    shares[label === 'Putback' ? 'offrebound' : label.toLowerCase()] = value
  }
  let over = 0, under = 0, counted = 0
  const missing = []
  for (const [view, metrics] of Object.entries({ synergy: actionMetric, shooting: mechanismMetric, zones: zoneMetric })) {
    for (const play of Object.keys(metrics)) {
      const share = shares[play]
      if (!(share > 0)) continue
      const { priority, secondary, rankings } = defenseOptions(views, view, play)
      const classify = metric => {
        const teams = rankings?.[metric]?.[play]
        const index = teams?.findIndex(row => row.team === views[view].defense)
        if (teams?.length !== 30 || index < 0) return null
        return index < 10 ? -1 : index >= 20 ? 1 : 0
      }
      // Primary wins conflicts. Only consult the alternate if the primary is neutral.
      let side = classify(priority)
      if (side === 0 && secondary) side = classify(secondary)
      if (side === null) {
        missing.push(defensePlayNames[play])
        continue
      }
      counted++
      if (side === 1) over += share * 100
      if (side === -1) under += share * 100
    }
  }
  if (!Object.keys(profile.usage || {}).length) missing.push('play types')
  if (!Object.keys(profile.shot_zone_usage || {}).length) missing.push('shot zones')
  if (!Object.keys(profile.shooting_usage || {}).length) missing.push('shooting')
  if (!Number.isFinite(shares.drives)) missing.push('drives')
  if (!Number.isFinite(shares.fta_allowed)) missing.push('free throws')
  return { over, under, difference: over - under, counted, missing }
}

function usableDrives(shooting) {
  const count = shooting?.drive_allowed?.game_count
  const expected = shooting?.drive_allowed?.requested_game_count ?? shooting?.game_count
  return Number.isInteger(count) && Number.isInteger(expected) && expected > 0 &&
    count <= expected && count * 10 >= expected * 9
}

function driveCoverageNote(shooting) {
  const drive = shooting?.drive_allowed
  const requested = drive?.requested_game_count ?? shooting?.game_count
  if (shooting?.drive_warning) return escapeHtml(shooting.drive_warning)
  if (!drive) return 'Partial totals exclude drives until tracking loads.'
  if (!usableDrives(shooting)) {
    return requested ? `Drives excluded. Tracked ${Number(drive.game_count)} of ${Number(requested)} games. Minimum coverage is 90%.`
      : 'Drives excluded because coverage could not be verified.'
  }
  const notes = []
  if (requested > drive.game_count) {
    notes.push(`Drive tracking covers ${Number(drive.game_count)} of ${Number(requested)} games. Drive rankings use only tracked games.`)
  }
  if (drive.oldest_saved_comparison_at) {
    const saved = new Date(drive.oldest_saved_comparison_at)
    const stamp = saved.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
    notes.push(`${Number(drive.reused_comparisons)} of 29 league drive comparisons use saved season stats. Oldest saved comparison ${escapeHtml(stamp)}.`)
  }
  return notes.join(' ')
}

function renderPlayerTotals(lane) {
  const target = document.getElementById(`lane-totals-${lane.id}`)
  if (!target) return
  const payload = lane.lastPayload
  const views = lane.rankingsByPresence?.[payload.synergy_presence]
  if (!lane.scoringProfiles || !views || !['synergy', 'shooting', 'zones'].every(key => views[key])) {
    target.textContent = lane.profileError || (lane.totalsReady
      ? 'Totals are incomplete. Check the defensive table status for missing data.'
      : 'Calculating player totals…')
    return
  }
  const rows = payload.offensive_players.map(input => {
    const name = input.replace(/\s*\(.+\)\s*$/, '').trim()
    const profile = lane.scoringProfiles.find(item => item.name === name)
    return { input, name, ...playerTotals(profile || {}, views) }
  }).sort((a, b) => Number(!!b.counted) - Number(!!a.counted) || b.difference - a.difference)
  const body = rows.map(({ input, name, over, under, difference, counted, missing }) => {
    const role = payload.offensive_bench?.includes(input) ? 'Bench' : 'Starter'
    const note = missing.length ? `<br><small>Missing ${escapeHtml(missing.join(', '))}</small>` : ''
    const label = `<th scope="row">${escapeHtml(name)}${note}</th><td>${role}</td>`
    const signed = (difference >= 0.05 ? '+' : '') + (Math.abs(difference) < 0.05 ? '0.0' : difference.toFixed(1))
    return `<tr>${label}${counted ? `<td>${over.toFixed(1)}%</td><td>${under.toFixed(1)}%</td><td><strong>${signed}</strong></td>` : '<td colspan="3">Unavailable</td>'}</tr>`
  }).join('')
  target.innerHTML = `<table class="analysis-scoring-types">
    <caption>Matchup totals · Over minus Under in percentage points</caption>
    <thead><tr><th>Player</th><th>Role</th><th>Over</th><th>Under</th><th>Difference</th></tr></thead>
    <tbody>${body}</tbody></table>
    <small>Over uses bottom 10, Under uses top 10. Each category counts once. Primary rankings break conflicts. Overlapping usage can exceed 100%.</small>
    <div class="lane-detail">${driveCoverageNote(views.shooting)}</div>`
}

function defenseRow(lane, view, play) {
  const { priority, secondary, rankings } = defenseOptions(lane.defenseViews, view, play)
  const key = secondary && lane.rowMetrics?.[view]?.[play] === secondary ? secondary : priority
  const next = key === priority ? secondary : priority
  return { key, teams: rankings?.[key]?.[play], next, canSwitch: Boolean(rankings?.[next]?.[play]) }
}

const defenseMetrics = {
  def_rating: { label: 'Points allowed per 100 possessions', format: value => Number(value).toFixed(1) },
  points_per_drive: { label: 'Points allowed per drive', format: value => Number(value).toFixed(3) },
  possession_share: { label: 'Opponent possession frequency', format: value => (100 * value).toFixed(1) + '%' },
  fta_rate: { label: 'Opponent free-throw frequency (FTA/FGA)', format: value => (100 * value).toFixed(1) + '%' },
  efg_pct: { label: 'Opponent eFG%', format: value => (value * 100).toFixed(1) + '%' },
  fta_per_100: { label: 'FTA allowed per 100 possessions', format: value => Number(value).toFixed(1) },
  fta: { label: 'FTA allowed per game', format: value => Number(value).toFixed(1) },
  fg_pct: { label: 'Opponent FG%', format: value => `${(value * 100).toFixed(1)}%` },
  ppg: { label: 'Points allowed per game', format: value => Number(value).toFixed(1) },
  ppp: { label: 'Points allowed per possession (PPP)', format: value => Number(value).toFixed(3) },
  fgm_per_game: { label: 'Field goals made against per game', format: value => Number(value).toFixed(1) },
  fga_per_game: { label: 'Field-goal attempts allowed per game', format: value => Number(value).toFixed(1) },
}

function defenseMetricLabel(view, key) {
  return view === 'zones' && key === 'ppg' ? 'Field-goal points allowed per game' : defenseMetrics[key].label
}

const rankingPaths = {
  synergy: '/analysis/defensive-rankings', zones: '/analysis/shot-zone-rankings',
  shooting: '/analysis/shooting-rankings?include_drives=false', drives: '/analysis/drive-rankings',
  overall: '/analysis/defensive-rating',
}
const rankingNames = {
  synergy: 'Actions', zones: 'Shot zones', shooting: 'Scoring mechanisms', drives: 'Drives',
  overall: 'Overall defensive rating',
}

function hasRanking(views, view) {
  if (view !== 'drives') return Boolean(views[view]?.rankings_by_metric)
  const shooting = views.shooting
  return Boolean(usableDrives(views.drives) || (usableDrives(shooting) && shooting.rankings_by_metric?.ppg?.drives?.length === 30 &&
    shooting.rankings_by_metric?.points_per_drive?.drives?.length === 30))
}

function storeRanking(views, view, result) {
  views[view] = result
  if (views.drives && views.shooting) {
    for (const [metric, categories] of Object.entries(views.drives.rankings_by_metric)) {
      Object.assign(views.shooting.rankings_by_metric[metric] ??= {}, categories)
    }
    views.shooting.drive_allowed = views.drives.drive_allowed
    delete views.shooting.drive_warning
    delete views.drives
  }
}

function showRankingProgress(lane) {
  const host = document.getElementById(`lane-progress-${lane.id}`)
  if (!host) return
  const loading = [], retry = []
  for (const [view, label] of Object.entries(rankingNames)) {
    if (hasRanking(lane.defenseViews, view)) continue
    if (view === 'drives' && lane.legacyServer) {
      retry.push('<span>Relaunch the app for independent drive loading.</span>')
      continue
    }
    const key = lane.lastPayload.synergy_presence + '/' + view
    if (lane.pendingViews.has(key)) loading.push(label)
    else {
      const error = lane.viewErrors.get(key)
      if (view === 'drives' && error) retry.push(`<span>${escapeHtml(error)}</span>`)
      retry.push(`<button type="button" class="secondary-button" data-retry="${view}" title="${escapeHtml(error || 'Load current data')}">${error ? 'Retry' : 'Load current'} ${label}</button>`)
    }
  }
  host.innerHTML = (loading.length ? `Loading ${loading.join(', ')}…` : '') + retry.join('')
}

function loadRankingView(lane, payload, view) {
  const { defensive_team, season, synergy_scope, synergy_player, synergy_presence } = payload
  const views = lane.rankingsByPresence[synergy_presence]
  if (hasRanking(views, view)) return Promise.resolve(views[view])
  const key = synergy_presence + '/' + view
  if (!lane.pendingViews.has(key)) {
    lane.viewErrors.delete(key)
    const task = fetchAnalysisTable(rankingPaths[view], {
      defensive_team, season, synergy_scope, synergy_player, synergy_presence,
    }).then(result => {
      if (view !== 'overall' && synergy_presence !== 'all' && result.player_presence_scope !== 'defensive_team') {
        throw new Error('Relaunch the app to use defensive-team appearances for the player filter.')
      }
      storeRanking(views, view, result)
      lane.rankingsChanged = true
      return result
    }).catch(error => {
      if (view === 'drives' && error.status === 404) lane.legacyServer = true
      lane.viewErrors.set(key, error.message)
      throw error
    }).finally(() => {
      lane.pendingViews.delete(key)
      if (lane.defenseViews !== views) return
      showRankingProgress(lane)
      renderPlayerTotals(lane)
      const table = document.querySelector(`#lane-defense-rankings-${lane.id} .defense-ranking-table`)
      if (table && lane.defenseRankings === views[lane.defenseView] &&
          (view === 'overall' || lane.defenseView === 'shooting')) {
        renderDefenseRankings(lane)
      }
    })
    lane.pendingViews.set(key, task)
  }
  return lane.pendingViews.get(key)
}

async function loadLaneDefenseRankings(lane, payload, view = lane.defenseView || 'synergy', retry = null) {
  lane.defenseView = view
  const panel = document.getElementById(`lane-defense-rankings-${lane.id}`)
  lane.rankingsByPresence ??= {}
  const views = lane.defenseViews = lane.rankingsByPresence[payload.synergy_presence] ??= {}
  const tasks = {}
  for (const source of Object.keys(rankingPaths)) {
    if (source === 'drives' && lane.legacyServer) continue
    const key = payload.synergy_presence + '/' + source
    if (hasRanking(views, source) || lane.pendingViews.has(key) || source === retry ||
        (!lane.historical && !lane.viewErrors.has(key))) {
      tasks[source] = loadRankingView(lane, payload, source)
    }
  }
  const otherViews = Promise.allSettled(Object.values(tasks))
  lane.totalsReady = false
  showRankingProgress(lane)
  renderPlayerTotals(lane)
  if (!views[view]) panel.textContent = tasks[view] ? 'Loading defensive rankings…' : 'Table unavailable. Use the button above to load it.'
  try {
    const rankings = await tasks[view]
    if (!rankings) return
    if (!panel.isConnected || payload !== lane.lastPayload || view !== lane.defenseView) return
    const teamTitle = teamFilterTitle(rankings.defense_name, payload, rankings.game_count)
    panel.closest('details').querySelector('summary').textContent = `Defensive rankings · ${teamTitle}`
    document.querySelector(`#lane-${lane.id} .lane-head h3`).textContent =
      `${payload.offensive_team || payload.offensive_players.join(', ')} vs ${teamTitle}`
    lane.defenseRankings = rankings
    panel.innerHTML = `<div class="defense-controls">
      <label class="defense-metric-picker">Opponent groups
        <select data-defense-bucket>
          <option value="ten">Top / Bottom 10</option>
          <option value="quartile">Top / Bottom 25%</option>
        </select>
      </label>
      </div><div class="defense-ranking-table"></div>`
    panel.querySelector('.defense-ranking-table').addEventListener('click', event => {
      const button = event.target.closest('[data-switch-metric]')
      if (!button) return
      const play = button.dataset.switchMetric
      const { next, canSwitch } = defenseRow(lane, view, play)
      if (!canSwitch) return
      lane.rowMetrics[view] ??= {}
      lane.rowMetrics[view][play] = next
      renderDefenseRankings(lane)
      panel.querySelector(`[data-switch-metric="${play}"]`)?.focus()
      renderDefenseGames(lane)
      persistMatchup(lane)
    })
    const bucketPicker = panel.querySelector('[data-defense-bucket]')
    bucketPicker.value = lane.defenseBucket || 'ten'
    bucketPicker.addEventListener('change', () => {
      lane.defenseBucket = bucketPicker.value
      renderDefenseRankings(lane)
      syncDefenseFilters(lane)
      renderDefenseGames(lane)
      persistMatchup(lane)
    })
    renderDefenseRankings(lane)
    if (lane.defenseFilters?.size) renderDefenseGames(lane)
  } catch (error) {
    if (payload === lane.lastPayload && view === lane.defenseView) panel.textContent = error.message
  } finally {
    await otherViews
    if (panel.isConnected && payload === lane.lastPayload && view === lane.defenseView) {
      lane.totalsReady = true
      renderPlayerTotals(lane)
      if (lane.finished && lanes.at(-1) === lane && Object.keys(rankingPaths).every(key => hasRanking(views, key))) {
        setGlobalStatus('Matchup tables', lane.matchupLabel)
      }
      if (panel.querySelector('.defense-ranking-table')) {
        renderDefenseRankings(lane)
        if (lane.defenseFilters?.size) renderDefenseGames(lane)
      }
    }
  }
}

function renderDefenseRankings(lane) {
  const { defense, defense_name, filtered } = lane.defenseRankings
  const view = lane.defenseView
  const plays = view === 'synergy' ? Object.keys(actionMetric)
    : view === 'shooting' ? Object.keys(mechanismMetric) : Object.keys(zoneMetric)
  const rankRow = play => {
    const { key, teams, next, canSwitch } = defenseRow(lane, view, play)
    const metric = defenseMetrics[key]
    const label = defenseMetricLabel(view, key) + ' · '
    const switchButton = next ? ` <button type="button" class="secondary-button metric-switch" data-switch-metric="${play}"
      aria-label="Switch ${escapeHtml(defensePlayNames[play])} to ${defenseMetricLabel(view, next)}"${canSwitch ? '' : ' disabled'}>Use ${metricButtonNames[next]}</button>` : ''
    if (!teams) return `<tr><th scope="row">${escapeHtml(defensePlayNames[play])}</th><td>—</td><td>${label}Unavailable${switchButton}</td><td></td></tr>`
    const rank = teams.find(team => team.team === defense)
    if (!rank || !Object.hasOwn(defensePlayNames, play)) return ''
    return `<tr><th scope="row">${escapeHtml(defensePlayNames[play])}</th>
      <td>${defenseRankMarkup(rank.rank, teams.length)}</td><td>${label}${metric.format(rank.value)}${switchButton}</td>
      <td><button type="button" class="secondary-button" data-defense-play="${play}" data-defense-group="top" aria-pressed="${lane.defenseFilters?.get(play)?.group === 'top'}">${defenseGroupName(lane, 'top')}</button>
      <button type="button" class="secondary-button" data-defense-play="${play}" data-defense-group="bottom" aria-pressed="${lane.defenseFilters?.get(play)?.group === 'bottom'}">${defenseGroupName(lane, 'bottom')}</button></td></tr>`
  }
  const rows = ['def_rating', ...plays].map(rankRow)
  const drive = lane.defenseView === 'shooting' && usableDrives(lane.defenseRankings) && lane.defenseRankings.drive_allowed
  const driveSummary = drive
    ? `<p class="lane-detail">Drives allowed per game (${Number(drive.game_count)} games): ${Number(drive.drives_per_game).toFixed(1)} drives, ${Number(drive.points_per_game).toFixed(1)} points, ${Number(drive.fta_per_game).toFixed(1)} FTA.</p>`
    : ''
  document.querySelector(`#lane-defense-rankings-${lane.id} .defense-ranking-table`).innerHTML =
    `<p class="lane-detail">Rank 1 has the lowest value for the selected metric.${lane.defenseView === 'shooting' ? ' Free throws use full-season opponent FTA divided by opponent FGA.' : ''}
      ${filtered ? 'The selected defense uses the analysis game filter. Other teams use season stats.' : 'Rankings use regular-season stats.'}</p>
      <div class="defense-table-scroll"><table class="analysis-scoring-types">
      <caption>${escapeHtml(teamFilterTitle(defense_name, lane.lastPayload, lane.defenseRankings.game_count))} ${{ zones: 'shot-zone', shooting: 'scoring mechanism', synergy: 'offensive action' }[lane.defenseView]} defensive rankings</caption>
      <thead><tr><th scope="col">Category</th><th scope="col">Rank</th><th scope="col">Defensive metric</th><th scope="col">Opponent games</th></tr></thead>
      <tbody>${rows.join('')}</tbody></table></div>${driveSummary}
      ${view === 'shooting' ? `<div class="lane-detail">${driveCoverageNote(lane.defenseRankings)}</div>` : ''}`
}

function defenseGameChart({ player, games, average, error }, maximum, teamCount) {
  const heading = `<h5>${escapeHtml(player)}</h5>`
  if (!games.length) {
    return `<section class="defense-player-chart">${heading}<p class="lane-detail">${escapeHtml(error || 'No games against this group.')}</p></section>`
  }
  const hasAverage = Number.isFinite(average)
  const groupAverage = games.reduce((sum, game) => sum + game.points, 0) / games.length
  const bars = games.map(({ date, points, team, minutes }) => `
    <li>
      <div class="defense-bar-track">
        <div class="defense-bar" style="--bar-height: ${100 * points / maximum}%">
          <strong>${points}<span class="defense-chart-unit"> points</span></strong>
        </div>
      </div>
      <div class="defense-bar-label">
        <span>${escapeHtml(team.team)}${minutes != null ? ` <span title="Minutes played">(${escapeHtml(String(minutes))})</span>` : ''} ${teamCount ? defenseRankMarkup(team.rank, teamCount) : ''}</span>
        <small>${escapeHtml(date)}</small>
      </div>
    </li>`).join('')
  return `<section class="defense-player-chart">${heading}
    <p class="lane-detail">Group average <strong>${groupAverage.toFixed(1)} PPG</strong> · ${games.length} ${games.length === 1 ? 'game' : 'games'}</p>
    ${hasAverage
      ? `<p class="defense-average-key">Season average as a starter <strong>${average.toFixed(1)} PPG</strong></p>`
      : '<p class="lane-detail">Starter scoring average unavailable.</p>'}
    <div class="defense-chart-scroll">
      <div class="defense-chart" style="--average-offset: ${hasAverage ? 1 - average / maximum : 0}; --game-count: ${games.length}">
        <div class="defense-chart-axis" aria-hidden="true"><span>${maximum}</span><span>0</span></div>
        <div class="defense-chart-plot">
          ${hasAverage ? '<div class="defense-average-line" aria-hidden="true"></div>' : ''}
          <ul aria-label="Games in date order">${bars}</ul>
        </div>
      </div>
    </div>
  </section>`
}

function defenseGroupName(lane, group) {
  return `${group === 'top' ? 'Top' : 'Bottom'} ${lane.defenseBucket === 'quartile' ? '25%' : '10'}`
}

function defenseGroupLabel(lane, play, group) {
  if (play === 'def_rating') return `${defenseGroupName(lane, group)} by defensive rating`
  return `${defenseGroupName(lane, group)} against ${defensePlayNames[play]}`
}

function syncDefenseFilters(lane) {
  const rankings = document.getElementById(`lane-defense-rankings-${lane.id}`)
  for (const control of rankings.querySelectorAll('[data-defense-group]')) {
    const filter = lane.defenseFilters?.get(control.dataset.defensePlay)
    control.setAttribute('aria-pressed', String(filter?.group === control.dataset.defenseGroup))
  }
  const filters = document.getElementById(`lane-defense-filters-${lane.id}`)
  filters.hidden = !lane.defenseFilters?.size
  filters.innerHTML = filters.hidden ? '' : [
    ...Array.from(lane.defenseFilters, ([play, {group}]) =>
      `<button type="button" class="secondary-button" data-remove-defense-filter="${play}" aria-label="Remove ${escapeHtml(defenseGroupLabel(lane, play, group))}">${escapeHtml(defenseGroupLabel(lane, play, group))} ×</button>`),
    '<button type="button" class="secondary-button" data-remove-defense-filter="all">Clear filters</button>',
  ].join('')
}

async function renderDefenseGames(lane) {
  const results = document.getElementById(`lane-defense-games-${lane.id}`)
  const request = Symbol()
  lane.defenseGameRequest = request
  const filters = [...(lane.defenseFilters || [])]
  if (!filters.length) {
    results.textContent = ''
    return
  }
  const groups = filters.map(([play, { view, group }]) => {
    const { teams: rankings } = defenseRow(lane, view, play)
    if (!rankings) return null
    const size = lane.defenseBucket === 'quartile' ? Math.ceil(rankings.length / 4) : 10
    return group === 'top' ? rankings.slice(0, size) : rankings.slice(-size)
  })
  const metricLabels = [...new Set(filters.map(([play, { view }]) =>
    defenseMetricLabel(view, defenseRow(lane, view, play).key)))]
  const metricLabel = metricLabels.join(' + ')
  const title = filters.length === 1
    ? `${defenseGroupLabel(lane, filters[0][0], filters[0][1].group)} · ${metricLabel}`
    : `Games matching all ${filters.length} filters · ${metricLabel}`
  if (groups.some(group => !group)) {
    results.textContent = 'One or more selected categories have no rankings for this metric.'
    return
  }
  const [first, ...rest] = groups
  const otherTeams = rest.map(group => new Set(group.map(team => team.team)))
  const teams = new Map(first.filter(team => otherTeams.every(group => group.has(team.team)))
    .map(team => [team.team, team]))
  if (!teams.size) {
    results.innerHTML = `<h4>${escapeHtml(title)}</h4><p class="lane-detail">No teams meet all selected filters.</p>`
    return
  }
  if (!results.childElementCount) results.textContent = `Loading player game results · ${title}…`
  try {
    const { offensive_players, season } = lane.lastPayload
    lane.defenseGameLogs ??= fetchAnalysisTable('/analysis/offensive-game-results', { offensive_players, season })
    const logs = await lane.defenseGameLogs
    if (!results.isConnected || request !== lane.defenseGameRequest) return
    const charts = logs.map(log => {
      const seasonGames = log.games || []
      const average = log.starter_ppg
      const games = seasonGames.filter(game => teams.has(game.opponent))
        .map(game => ({ ...game, points: Number(game.points), team: teams.get(game.opponent) }))
        .sort((a, b) => a.date.localeCompare(b.date))
      return { ...log, games, average }
    })
    const peak = Math.max(0, ...logs.flatMap(log => [log.starter_ppg ?? 0, ...(log.games || []).map(game => Number(game.points))]))
    const maximum = Math.max(10, Math.ceil((peak + 3) / 10) * 10)
    const scrollPane = results.closest('.scoring-defense-results')
    const scrollTop = scrollPane?.scrollTop
    const facedTeams = [...new Set(charts.flatMap(chart => chart.games.map(game => game.team.name)))].sort()
    const teamSummary = facedTeams.length ? `Teams faced: ${facedTeams.join(', ')}.` : 'No matching games in the available player logs.'
    results.innerHTML = `<h4>${escapeHtml(title)}</h4>
      <p class="lane-detail">${escapeHtml(teamSummary)}</p>
      <p class="lane-detail">Each bar shows total points in one game. The dashed line shows the player’s points per game in regular-season starts.</p>
      ${charts.map(chart => defenseGameChart(chart, maximum, filters.length === 1 ? 30 : 0)).join('')}`
    if (scrollPane) scrollPane.scrollTop = scrollTop
    if (charts.some(chart => chart.error)) lane.defenseGameLogs = null
    if (lane.savedGameLogs !== logs) {
      lane.savedGameLogs = logs
      persistMatchup(lane)
    }
  } catch (error) {
    lane.defenseGameLogs = null
    if (request === lane.defenseGameRequest) results.textContent = `${error.message}. Click the button to retry.`
  }
}

if (defensiveTeamInput) {
  defensiveTeamInput.addEventListener('change', syncCoachFromTeam)
  defensiveTeamInput.addEventListener('blur', syncCoachFromTeam)
  defensiveTeamInput.addEventListener('input', () => {
    const team = defensiveTeamInput.value.trim()
    if (TEAM_COACHES[team]) {
      syncCoachFromTeam()
    }
  })
}

if (swapTeamsButton) {
  swapTeamsButton.addEventListener('click', swapTeamContext)
}

if (resetInputsButton) {
  resetInputsButton.addEventListener('click', resetMatchupInputs)
}

clearFinishedButton.addEventListener('click', () => clearAnalyses(lanes.filter(lane => lane.finished)))

if (openArchiveButton) {
  openArchiveButton.addEventListener('click', () => {
    showArchiveView()
  })
}

openBlacklistButton.addEventListener('click', openOverBlacklist)
closeBlacklistButton.addEventListener('click', () => blacklistDialog.close())
blacklistForm.addEventListener('submit', async (event) => {
  event.preventDefault()
  const name = blacklistNameInput.value.trim()
  if (!name) return
  const addButton = blacklistForm.querySelector('button[type="submit"]')
  addButton.disabled = true
  try {
    const response = await fetch('/over-blacklist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || 'Could not add player.')
    renderOverBlacklist(data.players)
    blacklistNameInput.value = ''
    blacklistMessage.textContent = data.added ? `${name} added.` : `${name} is already on the blacklist.`
    blacklistNameInput.focus()
  } catch (error) {
    blacklistMessage.textContent = error.message
  } finally {
    addButton.disabled = false
  }
})

if (backToAnalyzerButton) {
  backToAnalyzerButton.addEventListener('click', () => {
    showAnalyzerView()
  })
}

if (refreshArchiveButton) {
  refreshArchiveButton.addEventListener('click', () => {
    if (archiveFrame) {
      archiveFrame.src = `/archive?ts=${Date.now()}`
    }
  })
}

form.addEventListener('submit', async (event) => {
  event.preventDefault()
  const payload = {
    offensive_players: offensivePlayers(),
    offensive_team: document.getElementById('offensiveTeam').value.trim(),
    defensive_team: document.getElementById('defensiveTeam').value.trim(),
    defensive_lineup: parseLines(defensiveLineupInput.value),
    defensive_bench: parseLines(defensiveBenchInput.value),
    injuries: parseLines(document.getElementById('injuries').value),
    coach_context: coachContextInput.value.trim(),
    ...synergySelectionPayload(),
    season: document.getElementById('season').value.trim(),
  }

  if (!payload.offensive_players.length || !payload.defensive_team) {
    setGlobalStatus('Missing input', 'Add at least one offensive player and a defensive team.')
    return
  }
  if (payload.offensive_players.length > 23) {
    setGlobalStatus('Too many players', 'Enter up to 23 offensive players including the bench.')
    return
  }
  if (payload.synergy_presence !== 'all' && !payload.synergy_player) {
    setGlobalStatus('Missing input', 'Add the player whose games should filter defensive metrics.')
    synergyPlayerInput.focus()
    return
  }

  await openMatchupTables(payload)
})

function persistMatchup(lane) {
  if (!lane.finished || (!lane.scoringProfiles && !lane.defenseRankings)) return
  const status = document.querySelector(`#lane-${lane.id} [data-archive-status]`)
  if (status) status.textContent = 'Saving…'
  const payload = structuredClone({
    ...lane.lastPayload,
    archive_id: lane.archiveId,
    state: {
      profiles: lane.scoringProfiles ?? null,
      rankings: lane.rankingsByPresence || {},
      games: lane.savedGameLogs ?? null,
      view: lane.defenseView,
      rowMetrics: lane.rowMetrics,
      bucket: lane.defenseBucket || 'ten',
      filters: [...(lane.defenseFilters || [])],
    },
  })
  lane.archiveSave = (lane.archiveSave || Promise.resolve()).then(async () => {
    await fetchAnalysisTable('/archive/matchup-tables', { ...payload, create: !lane.archiveSaved })
    lane.archiveSaved = true
    if (status) status.textContent = 'Saved to archive'
  }).catch(error => {
    if (status) status.textContent = error.message
  })
}

async function openMatchupTables(payload, saved = null) {
  const laneId = nextLaneId++
  const matchupLabel = `${payload.offensive_team || payload.offensive_players.join(', ')} vs ${teamFilterTitle(payload.defensive_team, payload)}`
  const state = saved?.state || {}
  const archivedFilters = (state.filters || []).filter(([play]) => play !== 'catch_shoot_two')
    .map(([play, filter]) => [play, play === 'postup' ? { ...filter, view: 'shooting' } : filter])
  for (const [presence, views] of Object.entries(state.rankings || {})) {
    if (presence !== 'all') {
      for (const [view, rankings] of Object.entries(views)) {
        if (view !== 'overall' && rankings?.player_presence_scope !== 'defensive_team') delete views[view]
      }
    }
    for (const categories of Object.values(views.shooting?.rankings_by_metric || {})) {
      delete categories.catch_shoot_two
    }
  }
  const lane = {
    id: laneId, matchupLabel, lastPayload: payload, finished: false,
    archiveId: saved?.archiveId || crypto.randomUUID(), archiveSaved: Boolean(saved),
    pendingViews: new Map(), viewErrors: new Map(),
    historical: Boolean(saved?.savedAt && saved.savedAt.slice(0, 10) !== new Date().toLocaleDateString('sv-SE')),
    scoringProfiles: state.profiles, rankingsByPresence: state.rankings,
    defenseView: state.view, defenseBucket: state.bucket,
    rowMetrics: Object.fromEntries(Object.entries(state.rowMetrics || {})
      .filter(([view]) => !state.unlockedTables || state.unlockedTables[view])),
    defenseFilters: new Map(archivedFilters), savedGameLogs: state.games,
    defenseGameLogs: state.games?.every(log => log.games?.every(game => game.minutes != null))
      ? Promise.resolve(state.games) : null,
  }
  lanes.push(lane)
  resultsPanel.hidden = false
  lanesGrid.insertAdjacentHTML('beforeend', laneMarkup(lane))
  updateAnalysisControls()
  document.getElementById(`lane-progress-${lane.id}`).addEventListener('click', event => {
    const retry = event.target.closest('[data-retry]')?.dataset.retry
    if (retry) loadLaneDefenseRankings(lane, lane.lastPayload, lane.defenseView, retry).then(() => persistMatchup(lane))
  })
  document.querySelector(`#lane-${lane.id} [data-fill-inputs]`).addEventListener('click', () => {
    fillMatchupInputs(lane.lastPayload)
    setGlobalStatus('Player fields filled', 'Review the matchup before running it again.')
    offensivePlayersInput.focus({ preventScroll: true })
    form.scrollIntoView({ block: 'start' })
  })
  addDefensiveAnchorNote(document.querySelector(`#lane-${lane.id} .lane-head h3`).parentElement, payload)
  const switchPresence = document.querySelector(`#lane-${lane.id} [data-switch-presence]`)
  switchPresence?.addEventListener('click', () => {
    const current = lane.lastPayload
    const next = { ...current, synergy_presence: current.synergy_presence === 'with' ? 'without' : 'with' }
    lane.lastPayload = next
    switchPresence.textContent = oppositePresenceLabel(next)
    const teamTitle = teamFilterTitle(next.defensive_team, next)
    switchPresence.closest('details').querySelector('summary').textContent = `Defensive rankings · ${teamTitle}`
    document.querySelector(`#lane-${lane.id} .lane-head h3`).textContent =
      `${next.offensive_team || next.offensive_players.join(', ')} vs ${teamTitle}`
    document.getElementById(`lane-scoring-types-${lane.id}`).innerHTML = scoringProfileMarkup(lane)
    lane.defenseFilters?.clear()
    syncDefenseFilters(lane)
    renderDefenseGames(lane)
    if (wideWorkspace.matches) clearScoringFilters()
    loadLaneDefenseRankings(lane, next).then(() => persistMatchup(lane))
  })
  document.getElementById(`lane-scoring-types-${lane.id}`).innerHTML = scoringProfileMarkup(lane)
  activateScoringLane(lane)
  setGlobalStatus('Loading tables', matchupLabel)
  await Promise.all([
    lane.scoringProfiles?.every(profile => Object.hasOwn(profile, 'drive_fga_share')) ? Promise.resolve() : loadLaneScoringProfiles(lane, payload),
    loadLaneDefenseRankings(lane, payload),
  ])
  lane.finished = true
  document.querySelector(`#lane-${lane.id} [data-clear-lane]`).disabled = false
  updateAnalysisControls()
  if (lane.defenseFilters.size) {
    syncDefenseFilters(lane)
    if (wideWorkspace.matches && scoringLane === lane) {
      scoringDefenseResults.hidden = false
    }
    renderDefenseGames(lane)
  }
  const missing = Object.keys(rankingPaths).filter(key => !hasRanking(lane.defenseViews, key))
  if (lanes.at(-1) === lane) setGlobalStatus(missing.length ? 'Partial tables' : saved ? 'Archived matchup tables' : 'Matchup tables',
    missing.length ? 'Missing ' + missing.map(key => rankingNames[key]).join(', ') : matchupLabel)
  if (saved && !lane.archiveSave) document.querySelector(`#lane-${lane.id} [data-archive-status]`).textContent = 'Saved to archive'
  if (!saved || lane.rankingsChanged) persistMatchup(lane)
}

const wideWorkspace = window.matchMedia('(min-width: 1100px)')
const scoringDefense = document.querySelector('.scoring-defense')
const scoringDefenseResults = document.querySelector('.scoring-defense-results')
let scoringLane = null

function syncScoringPane() {
  const showCharts = wideWorkspace.matches && Boolean(scoringLane?.defenseFilters?.size)
  scoringDefenseResults.hidden = !showCharts
}

function clearScoringFilters() {
  if (scoringLane?.defenseFilters?.size) {
    scoringLane.defenseFilters.clear()
    syncDefenseFilters(scoringLane)
    renderDefenseGames(scoringLane)
    persistMatchup(scoringLane)
  }
  syncScoringPane()
}

function placeDefenseTables() {
  for (const lane of lanes) {
    const slot = document.getElementById(`lane-defense-slot-${lane.id}`)
    const rankings = document.getElementById(`lane-defense-rankings-${lane.id}`).closest('details')
    const results = document.getElementById(`lane-defense-games-${lane.id}`)
    const active = wideWorkspace.matches && lane === scoringLane
    const rankingHost = active ? scoringDefense : slot
    const resultHost = active ? scoringDefenseResults : slot
    if (rankings.parentElement !== rankingHost) rankingHost.append(rankings)
    if (results.parentElement !== resultHost) resultHost.append(results)
  }
}

function activateScoringLane(lane) {
  scoringLane = lane
  placeDefenseTables()
  syncScoringPane()
}

function handleDefenseFilterClick(button) {
  const id = Number(button.closest('[data-defense-lane]').dataset.defenseLane)
  const lane = lanes.find(item => item.id === id)
  if (!lane) return
  if (wideWorkspace.matches) activateScoringLane(lane)
  lane.defenseFilters ??= new Map()
  const { defensePlay: play, defenseGroup: group, removeDefenseFilter: remove } = button.dataset
  if (remove === 'all') lane.defenseFilters.clear()
  else if (remove) lane.defenseFilters.delete(remove)
  else if (lane.defenseFilters.get(play)?.group === group) lane.defenseFilters.delete(play)
  else lane.defenseFilters.set(play, { view: lane.defenseView, group })

  syncScoringPane()
  syncDefenseFilters(lane)
  renderDefenseGames(lane)
  persistMatchup(lane)
}

function handleDefenseViewClick(button) {
  const id = Number(button.closest('[data-defense-lane]').dataset.defenseLane)
  const lane = lanes.find(item => item.id === id)
  if (!lane) return
  const view = button.dataset.defenseView
  if (view === lane.defenseView && lane.defenseViews?.[view] && (view !== 'shooting' || hasRanking(lane.defenseViews, 'drives'))) return
  if (wideWorkspace.matches) activateScoringLane(lane)
  for (const control of button.parentElement.querySelectorAll('[data-defense-view]')) {
    control.setAttribute('aria-pressed', String(control === button))
  }
  const retry = view === 'shooting' && lane.defenseViews?.shooting ? 'drives' : view
  loadLaneDefenseRankings(lane, lane.lastPayload, view, retry).then(() => persistMatchup(lane))
}

wideWorkspace.addEventListener('change', () => {
  placeDefenseTables()
  syncScoringPane()
})
placeDefenseTables()
document.getElementById('clear-defense-filters').addEventListener('click', clearScoringFilters)
scoringDefense.addEventListener('click', event => {
  const viewButton = event.target.closest('button[data-defense-view]')
  if (viewButton) return handleDefenseViewClick(viewButton)
  const button = event.target.closest('button[data-defense-group], button[data-remove-defense-filter]')
  if (button) handleDefenseFilterClick(button)
})

lanesGrid.addEventListener('click', event => {
  const moveButton = event.target.closest('button[data-move]')
  if (moveButton) return moveScorecard(moveButton)
  const clearButton = event.target.closest('[data-clear-lane]')
  if (clearButton) {
    const id = Number(clearButton.closest('[data-lane-id]').dataset.laneId)
    return clearAnalyses(lanes.filter(lane => lane.id === id && lane.finished))
  }
  const viewButton = event.target.closest('button[data-defense-view]')
  if (viewButton) return handleDefenseViewClick(viewButton)
  const defenseButton = event.target.closest('button[data-defense-group], button[data-remove-defense-filter]')
  if (defenseButton) return handleDefenseFilterClick(defenseButton)

  const openDefense = event.target.closest('.show-lane-defense')
  if (!openDefense || !wideWorkspace.matches) return
  const lane = lanes.find(item => item.id === Number(event.target.closest('[data-lane-id]')?.dataset.laneId))
  if (!lane) return
  event.preventDefault()
  activateScoringLane(lane)
  scoringDefense.querySelector('details').open = true
})

try {
  const savedArchivePrefill = sessionStorage.getItem('nba-archive-prefill')
  if (savedArchivePrefill) {
    sessionStorage.removeItem('nba-archive-prefill')
    loadArchiveIntoInputs(JSON.parse(savedArchivePrefill))
  }
} catch (_) {
  // The archive also works when browser storage is unavailable.
}

