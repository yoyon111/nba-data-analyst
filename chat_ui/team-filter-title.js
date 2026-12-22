function teamFilterTitle(team, { synergy_scope, synergy_presence, synergy_player }, gameCount) {
  const player = synergy_player?.trim();
  const counted = Number.isInteger(gameCount) ? `${gameCount} ${gameCount === 1 ? "game" : "games"}` : "";
  if (player && ["with", "without"].includes(synergy_presence)) {
    return `${team} (${counted || "games"} ${synergy_presence} ${player})`;
  }
  const recent = /^last(\d+)$/.exec(synergy_scope);
  if (recent) {
    const difference = counted && gameCount !== Number(recent[1]) ? `, ${counted} counted` : "";
    return `${team} (last ${recent[1]} ${recent[1] === "1" ? "game" : "games"}${difference})`;
  }
  return counted ? `${team} (${counted})` : team;
}
