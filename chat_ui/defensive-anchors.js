const defensiveAnchors = [
  'Victor Wembanyama', 'Herb Jones', 'Dyson Daniels', 'Ausar Thompson', 'Rudy Gobert',
  'Cooper Flagg', 'Alex Caruso', 'Zach Edey', 'Walker Kessler', 'Matisse Thybulle',
  'Ryan Dunn', 'Toumani Camara', 'Isaiah Hartenstein', 'Marcus Smart', 'Giannis Antetokounmpo',
  'Evan Mobley', 'Bam Adebayo', 'Chet Holmgren', 'Jaden McDaniels', 'Amen Thompson',
  'Al Horford', 'Brook Lopez', 'Mitchell Robinson', "Day'Ron Sharpe", 'Goga Bitadze',
]

function addDefensiveAnchorNote(header, payload) {
  const normalize = value => value.toLowerCase().replace(/['’‘]/g, '').replace(/\s+/g, ' ')
  const fields = [
    payload.defensive_team, payload.defensive_lineup, payload.defensive_bench,
    payload.injuries, payload.coach_context, payload.synergy_player, payload.shot_zone_player,
  ]
  const text = normalize(fields.flat().join('\n')).replace(/\bherbert jones\b/g, 'herb jones')
  const names = defensiveAnchors.filter(name => new RegExp(`\\b${normalize(name)}\\b`).test(text))
  if (!names.length) return

  const note = document.createElement('p')
  note.className = 'defensive-anchor-note'
  const players = new Intl.ListFormat('en').format(names)
  const role = names.length === 1 ? 'is a defensive anchor' : 'are defensive anchors'
  note.textContent = `${players} ${role} for ${payload.defensive_team || 'this team'}.`
  header.append(note)
}
