'use strict'

// Only edit data is stored. A recording and a confirmed verification are
// never serialized. Blind transcription and assisted review stay separate.
const editFields = ['string', 'fret', 'start', 'end', 'technique', 'bend']
function draftNote({string, fret, start, end, technique, bend_semitones, detection}) {
  return {string, fret, start, end, technique, bend_semitones, detection}
}
// End time is editable independently of the original attack and articulation.
function noteIdentity(n, start = n.start) {
  return JSON.stringify([start, n.string, n.fret, n.technique, n.bend_semitones])
}
function attackTime(note) {
  return recordedAttack(note.start)?.start ?? note.start
}
let pendingEdit = false
let draftKey, savedDraft, manualSession

function hasChanges() { return pendingEdit || undo.length > 0 }

function canLeaveNote() {
  if (!pendingEdit) return true
  status('feedback', 'Apply or cancel this edit before changing notes or recordings.', true)
  return false
}

window.addEventListener('beforeunload', event => {
  if (!hasChanges()) return
  event.preventDefault()
  event.returnValue = true
})

function draftStatus(message, error = false) {
  $('draft').hidden = !message
  status('draft-status', message, error)
}

function saveDraft() {
  const pending = pendingEdit ? {
    adding: !current, detection: timingSource.detection, start: timingSource.start, end: timingSource.end,
    values: editFields.map(key => $(key).value)
  } : null
  const snapshot = hasChanges() ? JSON.stringify({
    duration: clip.duration_s, applied: Boolean(undo.length), pending,
    selected: notes.indexOf(current || beforeAdd),
    notes: notes.map(draftNote)
  }) : null
  try {
    if (localStorage.getItem(draftKey) !== savedDraft) {
      draftStatus('Another tab changed the local draft. Export this version before leaving.', true)
      return
    }
    if (snapshot) localStorage.setItem(draftKey, snapshot)
    else localStorage.removeItem(draftKey)
    savedDraft = snapshot
    draftStatus(snapshot ? 'Draft saved in this browser. Reopen the same recording with this capo and review mode to resume.' : '')
  } catch {
    draftStatus('Browser storage unavailable. Export your changes before leaving.', true)
  }
}

function readDraft(raw) {
  const data = JSON.parse(raw)
  if (data.duration !== clip.duration_s || !Array.isArray(data.notes)) throw Error()
  const last = new Map()
  let previous = 0
  // Reuse prediction metadata only when the note still matches this run.
  const original = new Map(notes.map(n => [noteIdentity(n), n]))
  const detections = new Set(clip.dropped.map(detectionKey))
  const restored = data.notes.map(row => {
    const n = draftNote(row)
    const {string, fret, start, end, technique, bend_semitones} = n
    const prior = last.get(string)
    if (!Number.isInteger(string) || string < 1 || string > 6 ||
        !Number.isInteger(fret) || fret < 0 || fret + clip.capo > 19 ||
        !Number.isFinite(start) || !Number.isFinite(end) || previous > start ||
        (prior && prior.end > start) || start >= end || end > clip.duration_s ||
        (technique != null && !Object.hasOwn(techniqueNames, technique)) ||
        (legato(n) && !validLink(n, prior)) ||
        (technique === 'harmonic' && !(fret in harmonicIntervals)) ||
        (technique === 'bend' ? !Number.isFinite(bend_semitones) ||
          bend_semitones < .5 || bend_semitones > 4 : bend_semitones != null)) throw Error()
    previous = start
    last.set(string, n)
    const shape = Array(6).fill(null)
    for (const held of last.values()) if (held.end > start) shape[held.string-1] = held.fret
    if (!playableShape(shape)) throw Error()
    const attack = recordedAttack(start)
    const bounds = attack?.physical_bounds
    if (spanIssue(n, bounds)) throw Error()
    if (!detections.delete(n.detection)) delete n.detection
    const prediction = original.get(noteIdentity(n, attack?.start ?? start))
    const result = prediction ? {...prediction, ...n} : {...n, pitch: pitch(n), confidence: null,
      technique_source: technique ? 'manual' : undefined}
    if (bounds) result.physical_bounds = bounds
    return result
  })
  const {pending, selected} = data
  if (typeof data.applied !== 'boolean' || !Number.isInteger(selected) ||
      selected < -1 || selected >= restored.length) throw Error()
  // Existing Day 3 drafts have four fields and no articulations.
  if (Array.isArray(pending?.values) && pending.values.length === 4) pending.values.push('', '2')
  if (pending && ((!pending.adding && selected < 0) ||
      !Number.isFinite(pending.start) || !Number.isFinite(pending.end) ||
      !Array.isArray(pending.values) || pending.values.length !== editFields.length ||
      !pending.values.every(v => typeof v === 'string'))) throw Error()
  if (pending && !detections.has(pending.detection)) delete pending.detection
  return {restored, selected, pending, applied: data.applied}
}

function startDraft(blank) {
  manualSession = blank
  pendingEdit = false
  draftStatus('')
  draftKey = ['tabthat-v1', clip.source_checksum, clip.capo, blank ? 'manual' : 'assisted'].join(':')
  savedDraft = null
  let draft
  try {
    savedDraft = localStorage.getItem(draftKey)
    if (savedDraft) draft = readDraft(savedDraft)
  } catch {
    draftStatus(savedDraft ? 'Could not restore this draft. Check the recording or discard the saved copy.'
      : 'Browser storage unavailable. Export your changes before leaving.', true)
  }
  if (!draft || !confirm('Restore your local draft for this recording? Cancel to use a fresh tab. Your next edit will replace the saved copy.')) {
    if (draft) draftStatus('A saved draft is available. Your next edit will replace it.')
    render(notes[0])
    return
  }
  // Treat a restored set of applied edits as one undoable action.
  if (draft.applied) undo.push({notes, current: notes[0]})
  notes = draft.restored
  render(notes[draft.selected] || notes[0])
  if (draft.pending) {
    const {adding, start, end, values, detection} = draft.pending
    if (adding) add({start, end, detection, string: 1, fret: 0}, true)
    editFields.forEach((key, i) => { $(key).value = values[i] })
    pendingEdit = true
    $('cancel').hidden = false
    $('cycle').disabled = true
    techniqueInfo()
  }
  draftStatus('Local draft restored. Check the notes before verifying.')
}

$('discard-draft').onclick = () => {
  if (!confirm('Discard all edits to this draft and return to the initial tab?')) return
  pendingEdit = false
  beforeAdd = null
  undo.length = 0
  notes = manualSession ? [] : clip.notes.map(n => ({...n}))
  render(notes[0])
  saveDraft()
}
