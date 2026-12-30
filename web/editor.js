'use strict'

const $ = id => document.getElementById(id)
const audio = $('audio')
const video = $('video')
const tuning = [64, 59, 55, 50, 45, 40]
const harmonicIntervals = {5: 24, 7: 19, 12: 12}
const techniqueNames = {slide_up: 'Slide up', slide_down: 'Slide down', hammer_on: 'Hammer-on', pull_off: 'Pull-off', bend: 'Bend', harmonic: 'Natural harmonic'}
const previewDuration = 1.5
const strumMicroseconds = 55000  // timing.STRUM_US
let clip, notes, current, buttons, stopAt, videoUrl, timingSource
let synthContext, synthMaster, synthPlayback
const synthBuffers = new Map()
const undo = []

function status(id, text = '', error = false) {
  $(id).textContent = text
  $(id).classList.toggle('error', error)
}

async function check(response) {
  if (response.ok) return response
  const {detail} = await response.json().catch(() => ({}))
  throw Error(Array.isArray(detail) ? detail.map(d => d.msg).join(' · ') :
    detail || 'Request failed. Check that TabThat is running.')
}

function conflict(note, exclude) {
  return notes.find(n => n !== exclude && note.string === n.string &&
    note.start < n.end && n.start < note.end)
}
function pitch(note) {
  const interval = note.technique === 'harmonic' ? harmonicIntervals[note.fret] : note.fret
  return tuning[note.string - 1] + clip.capo + interval
}
function noteName(midi) {
  const names = ['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B']
  return names[midi%12] + (Math.floor(midi/12)-1)
}
function slide(note) {
  return note.technique === 'slide_up' || note.technique === 'slide_down'
}
function legato(note) {
  if (slide(note)) return true
  return note.technique === 'hammer_on' || note.technique === 'pull_off'
}
function predecessor(note, exclude = null) {
  return notes.findLast(n => n !== exclude && n.string === note.string && n.start < note.start)
}
function validLink(note, previous) {
  if (slide(note)) return previous && !['harmonic','bend'].includes(previous.technique) &&
    previous.fret > 0 && note.fret > 0 &&
    (note.technique === 'slide_up' ? previous.fret < note.fret : previous.fret > note.fret)
  return previous && previous.technique !== 'harmonic' &&
    (note.technique === 'hammer_on' ? previous.fret < note.fret : previous.fret > note.fret)
}
// Mirror fingering.playable_shape. A barre cannot cross a lower sounding fret.
function playableShape(frets) {
  const held = [...new Set(frets.filter(f => f > 0))]
  if (Math.max(...held) - Math.min(...held) > 7) return false
  let fingers = 0
  for (const fret of held) {
    let barring = false
    for (const f of frets) {
      if (f === fret) {
        if (!barring) fingers++
        barring = true
      } else if (f != null && f < fret) barring = false
    }
  }
  return fingers <= 4
}
// Always measure from the original onsets, never from a previous edit.
// Nearest wins inside the strum window, including a shift to an untracked
// played attack. Unmeasured discarded noise does not define a new attack.
function recordedAttack(start) {
  if (manualSession) return null
  const onset = Math.round(start * 1e6)
  let nearest = null, distance = strumMicroseconds
  for (const events of [clip.notes, clip.dropped]) {
    for (const n of events) {
      if (events === clip.dropped && !n.physical_bounds) continue
      const gap = Math.abs(Math.round(n.start * 1e6) - onset)
      if (gap > distance) continue
      if (gap === distance && nearest &&
          (n.start > nearest.start || (n.start === nearest.start && nearest.physical_bounds))) continue
      nearest = n
      distance = gap
    }
  }
  return nearest
}
function recordedBounds(note) {
  return recordedAttack(note.start)?.physical_bounds
}
function spanIssue(note, bounds) {
  const physical = note.fret + clip.capo
  if (bounds && note.fret && (physical < bounds[0] || physical > bounds[1]))
    return 'Video limits this attack to physical frets '+bounds.join('–')+'. Check the tracking or use Audio only.'
}
function validatePlacement(draft, exclude, bounds = recordedBounds(draft)) {
  if (!Number.isInteger(draft.string) || draft.string < 1 || draft.string > 6 ||
      !Number.isInteger(draft.fret) || draft.fret < 0 || draft.fret + clip.capo > 19)
    return 'Choose a valid string and fret for this capo.'
  if (!(0 <= draft.start && draft.start < draft.end && draft.end <= clip.duration_s))
    return 'End must follow start and stay within the recording.'
  const issue = spanIssue(draft, bounds)
  if (issue) return issue
  const occupied = conflict(draft, exclude)
  if (occupied) return 'String ' + draft.string + ' is busy from ' +
    time(occupied.start) + ' to ' + time(occupied.end) + ' s.'
  const live = notes.filter(n => n !== exclude && n.start < draft.end && draft.start < n.end)
  for (const at of [draft.start, ...live.map(n => Math.max(n.start, draft.start))]) {
    const shape = Array(6).fill(null)
    for (const n of live) if (n.start <= at && at < n.end) shape[n.string-1] = n.fret
    shape[draft.string-1] = draft.fret
    if (!playableShape(shape)) return 'These simultaneous frets exceed one hand’s reach. Adjust the timing or fingering.'
  }
  if (legato(draft) && !validLink(draft, predecessor(draft, exclude))) {
    if (slide(draft)) return 'A slide needs a previous fretted note on this string in the chosen direction.'
    const direction = draft.technique === 'hammer_on' ? 'lower' : 'higher'
    return 'The previous note on this string must have a ' +
      direction + ' fret and cannot be a harmonic.'
  }
}
function alternatives(note) {
  // Consider every position in a stable ring so repeated clicks reach each
  // valid string, including ones freed since the prediction was generated.
  const options = positions(note.pitch, note.technique)
  const i = options.findIndex(p => p.string === note.string)
  const bounds = recordedBounds(note)
  return [...options.slice(i + 1), ...options.slice(0, i)].filter(p =>
    !validatePlacement({...note, ...p}, note, bounds))
}
function time(value) { return Number(value.toFixed(4)) }
function needsReview(note) {
  return (note.confidence != null && note.confidence < .5) ||
    (slide(note) && note.partial_glide) ||
    note.placement_conflict || note.placement_alternative || note.ambiguous_contact || note.technique_suggestion ||
    note.damped || note.audio_end > note.end
}

function tabPosition(p) {
  return (p.string ? 'S' + p.string + ' ' : '') + 'fret ' + p.fret
}

function placementDetail(note) {
  const c = note.vision_contact
  const other = note.placement_alternative
  const detail = []
  if (note.vision_used || note.audio_position || note.contact_status || note.physical_bounds) {
    detail.push('Tab ' + tabPosition(note))
  }
  if (note.physical_bounds) {
    const [lo, hi] = note.physical_bounds
    detail.push('Physical fret limit '+(lo === hi ? lo : lo+'–'+hi) +
      (note.fret === 0 ? ' · Open string' : clip.capo ? ' · Capo '+clip.capo : ''))
  }
  if (note.audio_position) detail.push('Audio alone chose ' + tabPosition(note.audio_position))
  if (c) {
    const who = c.finger ? c.finger[0].toUpperCase()+c.finger.slice(1) : 'Finger'
    const scores = 'fret score '+c.fret_score.toFixed(2) +
      (c.string ? ', string score '+c.string_score.toFixed(2) : ', string inferred from pitch')
    detail.push(who+' at '+tabPosition(c)+' ('+scores+')')
    if (c.reasons?.length) detail.push(c.reasons.join(', '))
    if (note.placement_conflict) {
      const busy = notes.some(n => n !== note && n.string === c.string &&
        n.start < note.end && n.end > note.start)
      detail.push(note.technique_source === 'audio+video' ? 'Gesture changed the placement' :
        busy ? 'Contact conflicts with a ringing string' : 'Contact conflicts with the chosen fingering')
    }
  } else {
    if (note.vision_used && (!note.physical_bounds || note.technique_source === 'audio+video')) {
      detail.push(note.vision_evidence)
    }
    if (note.contact_status) detail.push(note.contact_status)
    if (note.audio_position && !note.vision_used) detail.push('Changed with neighboring notes')
  }
  if (other && alternatives(note).some(p => p.string === other.string && p.fret === other.fret)) {
    detail.push('Close alternative · '+tabPosition(other))
  }
  if (note.technique_suggestion) {
    detail.push('Possible '+techniqueNames[note.technique_suggestion].toLowerCase()+
      ' · Kept the observed fret')
  }
  return detail
}

function resetVerification() {
  $('verified').checked = false
  $('verified').onchange()
  status('export-status')
}
$('verified').onchange = () => {
  document.querySelector('[data-download=json]').textContent =
    $('verified').checked ? 'Verified JSON' : 'Draft JSON'
}
$('export-id').oninput = resetVerification

function techniqueInfo() {
  const technique = $('technique').value
  $('bend').disabled = $('bend-field').hidden = technique !== 'bend'
  const messages = []
  if (technique && current?.technique === technique && $('cancel').hidden) {
    const source = current.technique_source
    if (source === 'audio' || source === 'audio+video') {
      messages.push('Suggested by ' + (source === 'audio+video' ? 'audio and video' : 'audio') + '.')
      if (current.technique_evidence) messages.push(current.technique_evidence)
    }
  }
  const fret = $('fret').valueAsNumber
  const touch = technique === 'harmonic' && fret in harmonicIntervals
  const hint = {
    harmonic: touch
      ? 'Touch fret ' + fret + ' lightly for ' + noteName(pitch({fret, technique, string:Number($('string').value)})) + '.'
      : 'Enter the touch fret (5, 7 or 12) relative to the capo.',
    bend: 'Enter the starting fret. A full bend raises it by two semitones.',
    slide_up: 'Slide from a lower fretted note on this string.',
    slide_down: 'Slide from a higher fretted note on this string.',
    hammer_on: 'Hammer onto this fret from a lower fret on the same string.',
    pull_off: 'Pull off to this fret from a higher fret on the same string.'
  }
  if (technique) messages.push(hint[technique])
  $('technique-info').textContent = messages.join(' ')
}
function fields(note) {
  timingSource = note
  $('string').value = note.string
  $('fret').value = note.fret
  $('start').value = time(note.start)
  $('end').value = time(note.end)
  $('cancel').hidden = Boolean(current)
  $('technique').value = note.technique || ''
  $('bend').value = note.bend_semitones ?? 2
  techniqueInfo()
  $('apply').textContent = current ? 'Apply' : 'Add note'
  $('cycle').hidden = $('delete').hidden = !current
  const other = current ? alternatives(note) : []
  $('cycle').disabled = !other.length
  $('choices').textContent = !current ? '' : other.length
    ? 'Alternatives · ' + other.map(p => 'String ' + p.string + ', fret ' + p.fret).join(' / ')
    : note.physical_bounds ? 'No other free position within the fret limit' : 'No other free candidate for this pitch'
}

function select(note, listen = false) {
  if (!canLeaveNote()) return
  current = note
  status('feedback')
  const index = notes.indexOf(note)
  $('prev').disabled = index <= 0
  $('next').disabled = index < 0 || index === notes.length - 1
  $('replay').disabled = $('add').disabled = !current
  $('uncertain').disabled = !current || !notes.some(needsReview)
  $('next-technique').disabled = !current
  showChord(note)
  selectWrittenNote(note, listen)
  $('edit').hidden = !current
  for (const [n, button] of buttons) {
    button.classList.toggle('selected', n === current)
    button.setAttribute('aria-pressed', n === current)
    button.classList.toggle('active', n.column === current?.column)
  }
  if (!current) return
  fields(current)
  const score = note.contour_only ? 'Pitch estimated from waveform · Check by ear' :
    note.confidence == null ? 'Manual' : 'Audio score ' + note.confidence.toFixed(2)
  $('selection').textContent = noteName(note.pitch) +
    ' · Selected ' + (index+1) + ' of ' + notes.length
  $('note-detail').textContent = [score,
    ...placementDetail(note),
    note.audio_end > note.end ? 'Vision shortened sustain by ' +
      Math.round((note.audio_end - note.end) * 1000) + ' ms' : '',
    note.detected_end > note.end ? (note.damped ? 'Finger released' : 'String reused') +
      ' · original end ' + time(note.detected_end) + ' s' : '',
    note.connected_attack ? 'Fast pitch change recovered' : note.short_attack ? 'Short attack recovered' : '',
    note.position?.shift ? 'Position shift '+note.position.shift : '',
    note.position?.held ? 'Position estimated across tracking gap' : '',
    note.recovered ? 'Possible additional chord tone' : ''
  ].filter(Boolean).join(' · ')
  const button = buttons.get(current)
  if (listen || audio.paused) revealRow(button.parentElement)
  if (listen) {
    button.focus({preventScroll: true})
    listenTo(current)
  }
}

// Rebuild columns after a change, leaving the original onset times intact.
function render(note) {
  pauseTransport()
  resetVerification()
  notes.sort((a, b) => a.start - b.start || a.pitch - b.pitch)
  const columns = []
  for (const n of notes) {
    let col = columns.at(-1)
    if (!col || Math.round(n.start * 1e6) - Math.round(col.start * 1e6) > strumMicroseconds || col[n.string]) {
      col = {start: n.start}
      columns.push(col)
    }
    col[n.string] = n
    n.column = columns.length - 1
  }
  chords = chordGroups(columns)
  $('stats').textContent = [clip.sample_id, 'Standard tuning', 'Capo ' + clip.capo,
    notes.length+' notes', Array.from(chords.values()).filter(g=>g.name).length+' named chords',
    notes.filter(needsReview).length+' flagged'].filter(Boolean).join('  ·  ')
  const techniques = notes.filter(n => n.technique).length
  $('technique-key').hidden = !techniques
  $('next-technique').textContent = 'Next technique (' + techniques + ')'
  updateDroppedReview()
  drawScore(columns)
  if (sheetView) drawSheet()
  $('undo').disabled = !undo.length
  select(note)
  showTracking(audio.currentTime)
  if (!notes.length) status('feedback', 'Seek in the recording and use + At playhead to add a note.')
}

$('prev').onclick = () => select(notes[notes.indexOf(current) - 1], true)
$('next').onclick = () => select(notes[notes.indexOf(current) + 1], true)
function nextMatching(test) {
  const rest = notes.slice(notes.indexOf(current) + 1)
  const next = rest.find(test) || notes.find(test)
  if (next) select(next, true)
}
$('uncertain').onclick = () => nextMatching(needsReview)
$('next-technique').onclick = () => nextMatching(n => n.technique)
$('replay').onclick = () => listenTo(current)
let beforeAdd
function add(note, restoring = false) {
  if (!canLeaveNote()) return
  if (current || !notes.includes(beforeAdd)) beforeAdd = current
  select(null)
  $('edit').hidden = false
  $('selection').textContent = 'New note'
  $('note-detail').textContent = ''
  fields(note)
  $('fret').focus()
  $('fret').select()
  pendingEdit = true
  resetVerification()
  if (!restoring) saveDraft()
}
function positions(midi, technique) {
  if (technique === 'harmonic') {
    return tuning.flatMap((_, i) => Object.keys(harmonicIntervals)
      .map(fret => ({string:i+1, fret:Number(fret)}))
      .filter(p => p.fret + clip.capo <= 19 && pitch({...p, technique}) === midi))
  }
  return tuning.map((base, i) => ({string: i + 1, fret: midi - base - clip.capo}))
    .filter(p => p.fret >= 0 && p.fret <= 19 - clip.capo)
}
// Resolution follows the note through edits, draft recovery, deletion and Undo.
function detectionKey(n, index) {
  return JSON.stringify([index, n.start, n.pitch])
}
const resolvedDetections = new Set()
function updateDroppedReview() {
  resolvedDetections.clear()
  for (const n of notes) if (n.detection) resolvedDetections.add(n.detection)
  const list = $('dropped')
  const selected = list.value
  list.replaceChildren(...clip.dropped.map((n, i) => {
    const resolved = resolvedDetections.has(detectionKey(n, i))
    const label = [time(n.start)+' s', 'MIDI '+n.pitch, n.reason].join(' · ')
    const option = new Option(resolved ? 'Resolved · '+label : label, i)
    option.disabled = resolved
    return option
  }))
  const available = [...list.options].filter(o => !o.disabled)
  list.value = (available.find(o => o.value === selected) || available[0] || list.options[0])?.value ?? ''
  $('hear').disabled = $('restore').disabled = !available.length
}
$('hear').onclick = () => listenToOriginal(clip.dropped[$('dropped').value].start)
$('restore').onclick = () => {
  if (!canLeaveNote()) return
  const index = $('dropped').selectedIndex
  const n = clip.dropped[index]
  if (!n || resolvedDetections.has(detectionKey(n, index))) return
  const options = positions(n.pitch, n.technique)
  const pick = options.find(p => !validatePlacement({...n, ...p}, null))
  // An impossible pitch can still be corrected in the form. Never default
  // to a different pitch and silently resolve the original conflict.
  add({...n, ...(pick || options[0] || {string: 1, fret: ''}), detection: detectionKey(n, index)})
  if (!pick) status('feedback', 'No available position fits this attack. Correct the note or use Audio only.', true)
}
function insert(start, end) {
  const string = [1, 2, 3, 4, 5, 6].find(string => !conflict({start, end, string}))
  if (!string) return status('feedback', 'No free string for that duration. Shorten a ringing note or adjust the times.', true)
  add({start, end, string, fret: 0})
}
$('add').onclick = () => insert(current.start, current.end)
$('insert').onclick = () => {
  pauseTransport()
  const start = audio.currentTime
  if (start >= clip.duration_s) return status('feedback', 'Move the playhead before the end.', true)
  insert(start, Math.min(clip.duration_s, start + .25))
}
$('cancel').onclick = () => {
  pendingEdit = false
  select(current || beforeAdd)
  saveDraft()
}
$('edit').oninput = () => {
  pendingEdit = true
  $('cancel').hidden = false
  $('cycle').disabled = true
  techniqueInfo()
  resetVerification()
  saveDraft()
}
function change(replacement) {
  if (replacement) {
    const bounds = recordedBounds(replacement)
    const issue = validatePlacement(replacement, current, bounds)
    if (issue) return status('feedback', issue, true)
    if (bounds) replacement.physical_bounds = bounds
    else delete replacement.physical_bounds
    const detection = timingSource.detection
    if (detection) replacement.detection = detection
  }
  pendingEdit = false
  undo.push({notes: [...notes], current: current || beforeAdd})
  const index = notes.indexOf(current)
  const links = new Map(notes.filter(legato).map(n => [n, predecessor(n)]))
  if (index === -1) notes.push(replacement)
  else if (replacement) notes[index] = replacement
  else notes.splice(index, 1)
  // Moving or deleting the source of a slur can invalidate its destination.
  // Clone that note so undo restores both ends of the gesture.
  notes.sort((a, b) => a.start - b.start || a.pitch - b.pitch)
  let cleared = false
  notes = notes.map(n => {
    if (n === replacement || !legato(n)) return n
    const expected = links.get(n) === current ? replacement : links.get(n)
    const previous = predecessor(n)
    if (previous === expected && validLink(n, previous)) return n
    cleared = true
    const {technique, technique_source, technique_evidence, slide_origin, glide_start, partial_glide, ...plain} = n
    return plain
  })
  render(replacement || notes[index] || notes.at(-1))
  saveDraft()
  if (cleared) status('feedback', 'A linked technique lost its starting note. Undo restores it.')
}
$('undo').onclick = () => {
  if (!canLeaveNote()) return
  const previous = undo.pop()
  notes = previous.notes
  render(previous.current)
  saveDraft()
}
$('delete').onclick = () => { if (canLeaveNote()) change(null) }
$('cycle').onclick = () => {
  const next = alternatives(current)[0]
  if (!next) return
  const {pitch, start, end, confidence, contour_only, technique, bend_semitones} = current
  change({...next, pitch, start, end, confidence, contour_only, technique, bend_semitones,
    technique_source: technique ? 'manual' : undefined})
}
$('edit').onsubmit = event => {
  event.preventDefault()
  const draft = {string: Number($('string').value), fret: Number($('fret').value)}
  for (const field of ['start', 'end']) {
    const value = Number($(field).value)
    // Preserve the unrounded timestamps of untouched fields.
    draft[field] = time(timingSource[field]) === value ? timingSource[field] : value
  }
  const technique = $('technique').value
  if (technique) {
    draft.technique = technique
    draft.technique_source = 'manual'
    if (technique === 'bend') draft.bend_semitones = $('bend').valueAsNumber
    if (technique === 'harmonic' && !(draft.fret in harmonicIntervals)) {
      return status('feedback', 'A natural harmonic needs a touch at fret 5, 7 or 12.', true)
    }
  }
  draft.pitch = pitch(draft)
  if (current && ['start','end','string','fret','technique','bend_semitones']
    .every(key => (current[key] ?? undefined) === draft[key])) {
    if (pendingEdit) $('cancel').click()
    return
  }
  const onset = attackTime(draft)
  const sameAttack = current && attackTime(current) === onset
  const sameDetection = sameAttack && current.pitch === draft.pitch
  draft.confidence = sameDetection ? current.confidence : null
  if (sameDetection && current.contour_only) draft.contour_only = true
  if (sameDetection && noteIdentity(current, onset) === noteIdentity(draft, onset)) {
    // Keep the original evidence, including flags for shortened sustains.
    // The final placement check always reads limits from this transcription.
    change({...current, ...draft, technique_source: current.technique_source})
    return
  }
  change(draft)
}

function exportPayload() {
  const {source_filename, source_checksum, capo, duration_s} = clip
  const sample_id = $('export-id').checkValidity() ? $('export-id').value : null
  return {
    source_filename, source_checksum, capo, duration_s, sample_id,
    notes: notes.map(({string, fret, pitch, start, end, technique, bend_semitones}) =>
      ({string, fret, pitch, start, end, technique, bend_semitones}))
  }
}

async function download(format) {
  if (pendingEdit) {
    return status('export-status', 'Apply or cancel the pending edit before exporting.', true)
  }
  if (format === 'json' && !$('export-id').reportValidity()) return
  const payload = exportPayload()
  const {sample_id, source_filename} = payload
  payload.verified = format === 'json' && $('verified').checked
  status('export-status', 'Preparing download…')
  try {
    const settings = format === 'musicxml' ? sheetSettings() : ''
    const response = await check(await fetch('/export?format=' + format + settings, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
    }))
    const link = document.createElement('a')
    link.href = URL.createObjectURL(await response.blob())
    link.download = (sample_id || source_filename.replace(/\.[^.]+$/, '')) + '.' + format
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    status('export-status', 'Download requested for ' + link.download)
  } catch (error) {
    status('export-status', error.message, true)
  }
}
for (const button of document.querySelectorAll('[data-download]')) {
  button.onclick = () => download(button.dataset.download)
}
