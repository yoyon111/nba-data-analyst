const teamToggle = document.querySelector("#team-toggle");
const teamPicker = document.querySelector("#team-picker");
const type = document.querySelector("#type");
const secondary = document.querySelector("#secondary-type");
const statusLine = document.querySelector("#status");
const copyNames = document.querySelector("#copy-names");
const copyStatus = document.querySelector("#copy-status");
let copyPrompt = "";
const retry = document.querySelector("#retry");
const table = document.querySelector("table");
// An already-open analyzer can restore the older matchup document from browser history.
const startsDefenseLabel = document.querySelector("#starts-defense-label") || document.createElement("h2");
if (!startsDefenseLabel.isConnected) {
  startsDefenseLabel.id = "starts-defense-label";
  startsDefenseLabel.className = "table-defense-label";
  statusLine.before(startsDefenseLabel);
}
table.hidden = false;
const body = table.tBodies[0];
const sortByMode = {
  usage: { key: "date", direction: -1 },
  comparison: { key: "metric", direction: 1 },
};
table.tHead.addEventListener("click", event => {
  const button = event.target.closest("button[data-sort]");
  if (!button || !data) return;
  const comparison = Boolean(targetSelect.value);
  const sort = sortByMode[comparison ? "comparison" : "usage"];
  const key = button.dataset.sort;
  if (sort.key === key) sort.direction *= -1;
  else sort.direction = key === "name" || (key === "metric" && comparison) ? 1 : -1;
  sort.key = key;
  render();
});
const names = {
  PRBallHandler: "Pick-and-roll ball handler", PRRollman: "Pick-and-roll roll man",
  Isolation: "Isolation", Transition: "Transition", Postup: "Post-up", Spotup: "Spot-up",
  Cut: "Cut", OffScreen: "Off screen", OffRebound: "Putback", Handoff: "Handoff",
};
const minimumSharedCoverage = 0.50;
const percent = value => (value * 100).toFixed(1) + "%";
let data;
let currentRequest;
const targetSelect = document.querySelector("#target-player");
let requestedPlayer = "";
let requestedPrimary = "";
let gameFilters = new URLSearchParams();

function updateSecondaryOptions() {
  const previous = secondary.value;
  const options = data.types.filter(key => key !== type.value);
  secondary.replaceChildren(new Option("None", ""), ...options.map(key => new Option(names[key] || key, key)));
  if (options.includes(previous)) secondary.value = previous;
}

function playerKey(name) {
  return name.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/[^a-z0-9]/g, "");
}

function coverage(types) {
  return Object.values(types).reduce((total, value) => total + value, 0);
}

function hasComparableTopTypes(types, shared) {
  const ranked = Object.entries(types).filter(([, share]) => share > 0).sort((a, b) => b[1] - a[1]);
  const secondShare = ranked[1]?.[1];
  return secondShare !== undefined && ranked.every(([code, share]) => share < secondShare || shared.includes(code));
}

function comparableProfile(left, right, codes) {
  const shared = codes.filter(code => Object.hasOwn(left, code) && Object.hasOwn(right, code));
  const leftShares = shared.map(code => left[code]);
  const rightShares = shared.map(code => right[code]);
  const leftCoverage = coverage(leftShares);
  const rightCoverage = coverage(rightShares);
  if (Math.min(leftCoverage, rightCoverage) < minimumSharedCoverage - Number.EPSILON) return null;

  // Keep raw shares and pool every possession outside the shared categories.
  if (!hasComparableTopTypes(left, shared) || !hasComparableTopTypes(right, shared)) return null;
  const leftOther = Math.max(0, 1 - leftCoverage);
  const rightOther = Math.max(0, 1 - rightCoverage);
  leftShares.push(leftOther);
  rightShares.push(rightOther);
  return { shared, leftCoverage, rightCoverage, leftOther, rightOther, distance: profileDistance(leftShares, rightShares) };
}

// Apply the same usage weights to both distributions before measuring distance.
function profileDistance(leftShares, rightShares) {
  const combined = leftShares.map((share, index) => share + rightShares[index]);
  const peak = Math.max(...combined);
  const weights = combined.map(share => 0.58 + 0.42 * share / peak);
  const weightedLeft = leftShares.map((share, index) => share * weights[index]);
  const weightedRight = rightShares.map((share, index) => share * weights[index]);
  const weightedLeftTotal = coverage(weightedLeft);
  const weightedRightTotal = coverage(weightedRight);
  let divergence = 0;
  for (let index = 0; index < leftShares.length; index++) {
    const p = weightedLeft[index] / weightedLeftTotal;
    const q = weightedRight[index] / weightedRightTotal;
    const mean = (p + q) / 2;
    if (p) divergence += 0.5 * p * Math.log2(p / mean);
    if (q) divergence += 0.5 * q * Math.log2(q / mean);
  }
  return Math.sqrt(Math.max(0, divergence));
}

function profileDetails(cell, player, target, comparison) {
  const details = cell.appendChild(document.createElement("details"));
  const shared = [...comparison.shared];
  const gap = code => 100 * (player.types[code] - target.types[code]);
  shared.sort((a, b) => Math.abs(gap(b)) - Math.abs(gap(a)));
  const difference = code => (names[code] || code) + " " + (gap(code) > 0 ? "+" : "") + gap(code).toFixed(1) + " pp";
  details.appendChild(document.createElement("summary")).textContent = shared.length ? difference(shared[0]) : "Compare profiles";
  const coverageNote = details.appendChild(document.createElement("p"));
  coverageNote.textContent = "Possessions directly compared by play type: "
    + player.name + " " + percent(comparison.leftCoverage) + ", "
    + target.name + " " + percent(comparison.rightCoverage) + ".";
  const list = details.appendChild(document.createElement("ul"));
  const codes = [...data.types].sort((a, b) =>
    (player.types[b] ?? -1) - (player.types[a] ?? -1)
    || (target.types[b] ?? -1) - (target.types[a] ?? -1)
  );
  for (const code of codes) {
    const show = types => code in types ? percent(types[code]) : "unreported";
    list.appendChild(document.createElement("li")).textContent =
      (names[code] || code) + " · " + show(player.types) + " vs " + show(target.types);
  }
  list.appendChild(document.createElement("li")).textContent =
    "Other or unreported · " + percent(comparison.leftOther) + " vs " + percent(comparison.rightOther);
}

function showTableMessage(message) {
  body.replaceChildren();
  const cell = body.insertRow().insertCell();
  cell.colSpan = table.tHead.rows[0].cells.length;
  cell.textContent = message;
}

function render() {
  if (!data) return;
  const code = type.value;
  const target = data.profiles.find(p => p.name + " · " + p.team === targetSelect.value);
  type.disabled = secondary.disabled = Boolean(target);
  document.querySelector("#usage-heading").textContent = target ? "Style distance (lower is closer)" : "Season usage";
  document.querySelector("#details-heading").textContent = target ? "Usage vs. " + target.name : "Other season scoring types";
  const [top, runnerUp] = target ? Object.entries(target.types)
    .filter(([, share]) => share > 0)
    .sort((a, b) => b[1] - a[1]) : [];
  const requiredPrimary = runnerUp && top[1] - runnerUp[1] >= 0.08 - Number.EPSILON ? top[0] : null;
  const profileMatches = new Map();
  let insufficientCoverage = 0;
  const players = data.players.filter(player => {
    if (target) {
      if (playerKey(player.name) === playerKey(target.name) || !coverage(player.types)) return false;
      if (requiredPrimary && player.types[requiredPrimary] !== Math.max(...Object.values(player.types))) return false;
      const compared = comparableProfile(player.types, target.types, data.types);
      if (!compared) {
        insufficientCoverage++;
        return false;
      }
      profileMatches.set(player, compared);
      return true;
    }
    if (requestedPlayer) return false;
    const share = player.types[code];
    const shares = Object.values(player.types);
    if (!(share > 0 && share === Math.max(...shares))) return false;
    if (!secondary.value) return true;
    const secondaryShare = player.types[secondary.value];
    if (!(secondaryShare > 0)) return false;
    const rank = 1 + shares.filter(value => value > secondaryShare).length;
    return rank === 2 || rank === 3;
  });
  const starts = players.flatMap(player => player.games.map(game => ({ player, game })));
  const sort = sortByMode[target ? "comparison" : "usage"];
  const metric = player => target ? profileMatches.get(player).distance : player.types[code];
  const comparisons = {
    name: (a, b) => a.player.name.localeCompare(b.player.name),
    metric: (a, b) => metric(a.player) - metric(b.player),
    date: (a, b) => a.game.date.localeCompare(b.game.date),
    points: (a, b) => a.game.points - b.game.points,
  };
  starts.sort((a, b) => sort.direction * comparisons[sort.key](a, b)
    || comparisons.name(a, b) || comparisons.date(b, a));
  for (const button of table.tHead.querySelectorAll("button[data-sort]")) {
    if (button.dataset.sort === sort.key) {
      button.parentElement.setAttribute("aria-sort", sort.direction === 1 ? "ascending" : "descending");
    } else {
      button.parentElement.removeAttribute("aria-sort");
    }
  }
  const copyPlayers = new Set();
  if (target) {
    const eligible = players.filter(player => player.games.length && metric(player) <= 0.30)
      .sort((a, b) => metric(a) - metric(b) || a.name.localeCompare(b.name));
    for (const player of eligible) {
      copyPlayers.add(playerKey(player.name));
      if (copyPlayers.size === 15) break;
    }
  }
  const entries = [];
  const maxPoints = starts.reduce((max, { game }) => Math.max(max, game.points), 1);
  body.replaceChildren();
  for (const { player, game } of starts) {
    const row = body.insertRow();
    const name = row.insertCell();
    name.textContent = player.name;
    name.appendChild(document.createElement("small")).textContent = player.team;
    const usage = row.insertCell();
    usage.className = "number";
    usage.textContent = target ? percent(profileMatches.get(player).distance) : percent(player.types[code]);
    const compared = profileMatches.get(player);
    if (compared && Math.min(compared.leftCoverage, compared.rightCoverage) < 0.8) {
      usage.appendChild(document.createElement("small")).textContent = "Limited shared coverage";
    }
    const date = row.insertCell().appendChild(document.createElement("time"));
    date.dateTime = game.date;
    date.textContent = game.date;
    const points = row.insertCell();
    points.className = "number";
    points.textContent = game.points;
    points.style.setProperty("--points-bar", (game.points / maxPoints * 54) + "px");
    if (!target || (compared.distance <= 0.30 && copyPlayers.has(playerKey(player.name)))) {
      entries.push(`${game.date} | ${player.name} | ${game.points} ${game.points === 1 ? "point" : "points"}`);
    }
    const other = Object.entries(player.types).filter(([key]) => key !== code).sort((a, b) => b[1] - a[1]);
    const cell = row.insertCell();
    if (target) {
      profileDetails(cell, player, target, compared);
    } else if (other.length) {
      const details = cell.appendChild(document.createElement("details"));
      details.appendChild(document.createElement("summary")).textContent = other.length + " types";
      const list = details.appendChild(document.createElement("ul"));
      for (const [key, value] of other) {
        list.appendChild(document.createElement("li")).textContent = (names[key] || key) + " · " + percent(value);
      }
    } else {
      cell.textContent = "None reported";
    }
  }
  const team = teamToggle.textContent;
  const question = `For each start listed below against the ${team} during the ${data.season} regular season, what was the player's pregame points prop line, and did they go over, go under, or push?`;
  copyPrompt = entries.length ? [question, "", ...entries].join("\n") : "";
  copyStatus.textContent = "";
  const comparisonName = target?.name || requestedPlayer;
  const defenseTitle = teamFilterTitle(team, Object.fromEntries(gameFilters), data.game_count);
  startsDefenseLabel.textContent = comparisonName
    ? "Similar scorers to " + comparisonName + " · Defense: " + defenseTitle
    : "Starter matchups · Defense: " + defenseTitle;
  if (!starts.length) {
    const message = requestedPlayer ? "Select a scoring profile for " + requestedPlayer + " to compare starters."
      : !data.game_count ? "No games match the selected game filter for " + team + "."
      : !data.players.length ? "No opposing starts are available for the selected games."
      : target ? "No opposing starters meet the profile comparison criteria for " + target.name + " in the selected games."
      : "No opposing starters match the selected scoring types.";
    showTableMessage(message);
  }
  copyNames.hidden = !entries.length;
  copyNames.textContent = target ? "Copy games for up to 15 closest players (≤30% distance)" : "Copy question and game results";
  if (starts.length && !entries.length) copyStatus.textContent = "No games within 30% style distance to copy.";
  const count = players.length ? players.length + (players.length === 1 ? " matching starter" : " matching starters") : "No matching starters";
  statusLine.textContent = count + " · " + data.season + " regular season · Synergy usage as of " + data.as_of.slice(0, 10);
  const scope = gameFilters.get("synergy_scope");
  const presence = gameFilters.get("synergy_presence");
  if (scope?.startsWith("last")) statusLine.textContent += " · Last " + scope.slice(4) + " team games (" + data.game_count + " available)";
  if (presence === "with" || presence === "without") {
    statusLine.textContent += " · " + data.game_count + " games " + presence + " " + gameFilters.get("synergy_player");
  }
  if (requiredPrimary) {
    statusLine.textContent += " · " + (names[requiredPrimary] || requiredPrimary) + " must rank first";
  }
  if (target) {
    const fraction = coverage(target.types);
    statusLine.textContent += " · " + target.name + " coverage " + percent(fraction)
      + (fraction < 0.8 ? " (low)" : "") + ". Distance uses play types reported for both players and pools the rest as Other or unreported. "
      + "Each player needs at least " + (minimumSharedCoverage * 100) + "% shared coverage and both top types reported for both players to be ranked.";
    if (insufficientCoverage) statusLine.textContent += " · Insufficient shared data for " + insufficientCoverage
      + (insufficientCoverage === 1 ? " starter" : " starters");
  }
  if (requestedPlayer) statusLine.textContent = "Choose a profile for " + requestedPlayer + ". " + statusLine.textContent;
  const missing = data.players.filter(player => !Object.keys(player.types).length).length;
  if (missing) statusLine.textContent += " · Missing scoring profiles for " + missing + (missing === 1 ? " starter" : " starters");
}

function revealResults() {
  window.scrollBy(0, table.getBoundingClientRect().top - startsDefenseLabel.offsetHeight);
}

async function loadTeam(reveal = false) {
  currentRequest?.abort();
  const request = new AbortController();
  currentRequest = request;
  data = null;
  copyPrompt = "";
  copyStatus.textContent = "";
  copyNames.hidden = retry.hidden = targetSelect.disabled = type.disabled = secondary.disabled = true;
  showTableMessage("Loading starts against " + teamToggle.textContent + "…");
  startsDefenseLabel.textContent = "Starter matchups · Defense: " + teamFilterTitle(teamToggle.textContent, Object.fromEntries(gameFilters));
  statusLine.textContent = "Loading starts against the " + teamToggle.textContent + "…";
  try {
    const query = new URLSearchParams(gameFilters);
    query.set("team_id", teamPicker.querySelector(":checked").value);
    const response = await fetch("/starter-matchups?" + query, {signal: request.signal});
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || "Starter stats are unavailable.");
    }
    const result = await response.json();
    if (request !== currentRequest) return;
    data = result;
    const previousTarget = targetSelect.value;
    const catalog = data.profiles.filter(p => coverage(p.types) > 0);
    targetSelect.replaceChildren(new Option("Filter by scoring type", ""), ...catalog.map(p => new Option(p.name + " · " + p.team)));
    if (requestedPlayer) {
      const matches = catalog.filter(p => playerKey(p.name) === playerKey(requestedPlayer));
      if (matches.length === 1) {
        targetSelect.value = matches[0].name + " · " + matches[0].team;
        requestedPlayer = "";
      }
    } else if ([...targetSelect.options].some(o => o.value === previousTarget)) {
      targetSelect.value = previousTarget;
    }
    targetSelect.disabled = false;
    const previous = requestedPrimary || type.value;
    requestedPrimary = "";
    type.replaceChildren(...data.types.map(key => new Option(names[key] || key, key)));
    if (data.types.includes(previous)) type.value = previous;
    updateSecondaryOptions();
    type.disabled = secondary.disabled = false;
    render();
    if (reveal === true) revealResults();
  } catch (error) {
    if (request !== currentRequest) return;
    statusLine.textContent = "Couldn’t load starter stats for " + teamToggle.textContent + ". " + error.message;
    showTableMessage(statusLine.textContent);
    retry.hidden = false;
    if (reveal === true) revealResults();
  }
}
copyNames.addEventListener("click", async () => {
  const text = copyPrompt;
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    if (text === copyPrompt) copyStatus.textContent = "Question and game results copied.";
  } catch {
    if (text === copyPrompt) copyStatus.textContent = "Allow clipboard access and try again.";
  }
});
function positionTeamPicker() {
  if (!teamPicker.matches(":popover-open")) return;
  const button = teamToggle.getBoundingClientRect();
  teamPicker.style.left = Math.max(8, Math.min(button.left, innerWidth - teamPicker.offsetWidth - 8)) + "px";
  teamPicker.style.top = Math.max(8, Math.min(button.bottom + 4, innerHeight - teamPicker.offsetHeight - 8)) + "px";
}
teamPicker.addEventListener("toggle", () => {
  if (teamPicker.matches(":popover-open")) {
    positionTeamPicker();
    teamPicker.querySelector(":checked").focus({ preventScroll: true });
  }
});
window.addEventListener("resize", positionTeamPicker);
teamPicker.addEventListener("change", event => {
  gameFilters = new URLSearchParams();
  teamToggle.textContent = event.target.labels[0].textContent.trim();
  loadTeam();
});
teamPicker.addEventListener("click", event => {
  if (event.target.matches("input") && event.detail > 0) teamPicker.hidePopover();
});
teamPicker.addEventListener("keydown", event => {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    teamPicker.hidePopover();
    teamToggle.focus();
  }
});
type.addEventListener("change", () => {
  updateSecondaryOptions();
  render();
});
secondary.addEventListener("change", render);
targetSelect.addEventListener("change", () => {
  requestedPlayer = "";
  render();
  if (targetSelect.value) revealResults();
});
retry.addEventListener("click", loadTeam);
function applyAnalysisSelection() {
  const params = new URLSearchParams(location.hash.slice(1));
  const team = params.get("team")?.trim().toLowerCase();
  const primary = params.get("primary");
  const player = params.get("player");
  if (!team || (!player && !Object.hasOwn(names, primary))) return false;
  const filters = new URLSearchParams();
  for (const key of ["synergy_scope", "synergy_presence", "synergy_player"]) {
    if (params.get(key)) filters.set(key, params.get(key));
  }
  const sameFilters = filters.toString() === gameFilters.toString();
  gameFilters = filters;
  requestedPlayer = player || "";
  targetSelect.value = "";
  const options = [...teamPicker.querySelectorAll("input")];
  const matches = options.filter(option => {
    const name = option.labels[0].textContent.trim().toLowerCase();
    return option.dataset.abbr.toLowerCase() === team || name === team || name.endsWith(" " + team) || name.startsWith(team + " ");
  });
  if (matches.length !== 1) {
    currentRequest?.abort();
    currentRequest = null;
    data = null;
    copyNames.hidden = true;
    type.disabled = secondary.disabled = true;
    startsDefenseLabel.textContent = "";
    statusLine.textContent = `Choose a defensive team to match “${params.get("team")}”.`;
    showTableMessage(statusLine.textContent);
    return true;
  }
  const option = matches[0];
  const sameTeam = option.checked;
  option.checked = true;
  teamToggle.textContent = option.labels[0].textContent.trim();
  secondary.value = "";
  history.replaceState(null, "", location.pathname + location.search);
  if (sameTeam && sameFilters && data && data.types.includes(primary)) {
    type.value = primary;
    updateSecondaryOptions();
    render();
    revealResults();
  } else {
    requestedPrimary = primary;
    loadTeam(true);
  }
  return true;
}
window.addEventListener("hashchange", applyAnalysisSelection);
if (!applyAnalysisSelection()) loadTeam();
