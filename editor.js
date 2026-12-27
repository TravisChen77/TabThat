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
function recordedBounds(note) {
  if (manualSession) return null
  return clip.notes.find(n => n.physical_bounds && n.start === note.start)?.physical_bounds
}
function positionIssue(draft, exclude) {
  const live = notes.filter(n => n !== exclude && n.start < draft.end && draft.start < n.end)
  for (const at of [draft.start, ...live.map(n => Math.max(n.start, draft.start))]) {
    const shape = Array(6).fill(null)
    for (const n of live) if (n.start <= at && at < n.end) shape[n.string-1] = n.fret
    shape[draft.string-1] = draft.fret
    if (!playableShape(shape)) return 'These simultaneous frets exceed one hand’s reach. Adjust the timing or fingering.'
  }
  const bounds = recordedBounds(draft)
  if (bounds && draft.fret && (draft.fret + clip.capo < bounds[0] || draft.fret + clip.capo > bounds[1]))
    return 'Video limits this attack to physical frets '+bounds.join('–')+'. Check the tracking or use Audio only.'
}
function alternatives(note) {
  // Consider every position in a stable ring so repeated clicks reach each
  // valid string, including ones freed since the prediction was generated.
  const options = positions(note.pitch, note.technique)
  const i = options.findIndex(p => p.string === note.string)
  const others = notes.filter(n => n !== note && note.start < n.end && n.start < note.end)
  const busy = new Set(others.map(n => n.string))
  const shapes = []
  let live = []
  for (const n of others) {
    live = live.filter(old => old.end > n.start)
    live.push(n)
    const shape = Array(6).fill(null)
    for (const old of live) shape[old.string - 1] = old.fret
    shapes.push(shape)
  }
  return [...options.slice(i + 1), ...options.slice(0, i)].filter(p => {
    if (note.physical_bounds && p.fret) {
      const [lo, hi] = note.physical_bounds
      if (p.fret + clip.capo < lo || p.fret + clip.capo > hi) return false
    }
    const option = {...note, ...p}
    if (legato(note) && !validLink(option, predecessor(option, note))) return false
    return !busy.has(p.string) && shapes.every(shape => {
      const test = shape.slice()
      test[p.string - 1] = p.fret
      return playableShape(test)
    })
  })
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
$('hear').onclick = () => listenToOriginal(clip.dropped[$('dropped').value].start)
$('restore').onclick = () => {
  const n = clip.dropped[$('dropped').value]
  const options = positions(n.pitch, n.technique)
  if (!options.length) {
    return status('feedback', 'This pitch is outside the fret range. Add a corrected pitch at the playhead.', true)
  }
  const pick = options.find(p => !conflict({...n, ...p}) && !positionIssue({...n, ...p}))
  add({...n, ...(pick || options[0])})
  if (!pick) status('feedback', 'No available position fits this attack. Check timing and tracking.', true)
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
    physical_bounds: current.physical_bounds,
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
  if (draft.end <= draft.start || draft.end > clip.duration_s) {
    return status('feedback', 'End must follow start and stay within the recording.', true)
  }
  const occupied = conflict(draft, current)
  if (occupied) {
    return status('feedback', 'String ' + draft.string + ' is busy from ' +
      time(occupied.start) + ' to ' + time(occupied.end) + ' s.', true)
  }
  const issue = positionIssue(draft, current)
  if (issue) return status('feedback', issue, true)
  const bounds = recordedBounds(draft)
  if (bounds) draft.physical_bounds = bounds
  const technique = $('technique').value
  if (technique) {
    draft.technique = technique
    draft.technique_source = 'manual'
    if (technique === 'bend') draft.bend_semitones = $('bend').valueAsNumber
    if (technique === 'harmonic' && !(draft.fret in harmonicIntervals)) {
      return status('feedback', 'A natural harmonic needs a touch at fret 5, 7 or 12.', true)
    }
    if (legato(draft) && !validLink(draft, predecessor(draft, current))) {
      if (slide(draft)) return status('feedback', 'A slide needs a previous fretted note on this string in the chosen direction.', true)
      const direction = technique === 'hammer_on' ? 'lower' : 'higher'
      return status('feedback', 'The previous note on this string must have a ' +
        direction + ' fret and cannot be a harmonic.', true)
    }
  }
  draft.pitch = pitch(draft)
  if (current && ['start','end','string','fret','technique','bend_semitones']
    .every(key => (current[key] ?? undefined) === draft[key])) {
    if (pendingEdit) $('cancel').click()
    return
  }
  const samePitch = current && current.pitch === draft.pitch
  draft.confidence = samePitch ? current.confidence : null
  if (samePitch && current.contour_only) draft.contour_only = true
  if (samePitch && current.start === draft.start && current.string === draft.string &&
      current.fret === draft.fret && current.technique === draft.technique) {
    for (const key of ['position','physical_bounds','vision_used','vision_evidence','vision_changed','audio_position',
                       'vision_contact','contact_status','ambiguous_contact','placement_alternative','technique_suggestion',
                       'placement_conflict','short_attack','connected_attack','recovered',
                       'slide_origin','glide_start','partial_glide']) {
      if (key in current) draft[key] = current[key]
    }
    if (current.end === draft.end) {
      for (const key of ['detected_end','audio_end','damped']) {
        if (key in current) draft[key] = current[key]
      }
    }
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
