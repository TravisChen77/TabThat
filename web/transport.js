function pluckBuffer(midi, duration) {
  const cacheable = duration === previewDuration
  if (cacheable && synthBuffers.has(midi)) return synthBuffers.get(midi)

  const {sampleRate} = synthContext
  const buffer = synthContext.createBuffer(1, Math.ceil(sampleRate * duration), sampleRate)
  const samples = buffer.getChannelData(0)
  const frequency = 440 * 2 ** ((midi - 69) / 12)
  const delay = sampleRate / frequency
  // The two-sample average adds half a sample to the feedback delay.
  const whole = Math.floor(delay - .5)
  const fraction = delay - .5 - whole
  const burstLength = whole + 2
  for (let i = 0; i < burstLength; i++) samples[i] = Math.random() * 2 - 1
  for (let i = burstLength; i < samples.length; i++) {
    const tap = i - whole
    const average = (samples[tap] + samples[tap - 1]) * .5
    const previousAverage = (samples[tap - 1] + samples[tap - 2]) * .5
    samples[i] = .996 * (average + fraction * (previousAverage - average))
  }
  if (cacheable) synthBuffers.set(midi, buffer)
  return buffer
}

function finishSynth(playback) {
  if (synthPlayback !== playback) return
  synthPlayback = null
}

function stopSynth() {
  if (!synthPlayback) return
  const playback = synthPlayback
  finishSynth(playback)
  for (const source of playback.sources) source.stop()
}

async function playSynth(events, wholeTab = false) {
  stopSynth()
  if (!wholeTab) audio.pause()
  const sources = new Set()
  const playback = {sources, wholeTab}
  synthPlayback = playback

  try {
    if (!synthContext) {
      const Context = window.AudioContext || window.webkitAudioContext
      if (!Context) throw Error('Synth playback is unavailable in this browser.')
      synthContext = new Context()
      synthMaster = synthContext.createGain()
      synthMaster.gain.value = .15
      synthMaster.connect(synthContext.destination)
    }
    if (synthContext.state !== 'running') await synthContext.resume()
    if (synthPlayback !== playback) return

    const lengths = new Map()
    for (const {note, duration} of events) {
      if (note.technique === 'harmonic') continue
      // A raised pitch consumes the buffer faster. Legato skips the noisy pick.
      const rise = slide(note) ? Math.max(0, predecessor(note).pitch-note.pitch) : note.bend_semitones || 0
      const needed = duration * 2 ** (rise / 12) + (legato(note) ? .012 : 0)
      lengths.set(note.pitch, Math.max(lengths.get(note.pitch) ?? previewDuration, needed))
    }
    const buffers = new Map()
    for (const [midi, duration] of lengths) buffers.set(midi, pluckBuffer(midi, duration))

    const start = synthContext.currentTime + .02
    for (const {note, offset, duration, elapsed=0, glideDuration} of events) {
      const onset = start + offset
      const end = onset + duration
      const harmonic = note.technique === 'harmonic'
      const source = harmonic ? synthContext.createOscillator() : synthContext.createBufferSource()
      if (harmonic) source.frequency.value = 440 * 2 ** ((note.pitch - 69) / 12)
      else source.buffer = buffers.get(note.pitch)
      if (slide(note)) {
        const ramp = glideDuration ?? Math.min(.15, .6 * (elapsed + duration))
        const cents = 100 * (predecessor(note).pitch - note.pitch)
        source.detune.setValueAtTime(cents * Math.max(0, 1-elapsed/ramp), onset)
        if (elapsed < ramp) source.detune.linearRampToValueAtTime(0, onset + ramp - elapsed)
      } else if (note.technique === 'bend') {
        // Match the MIDI ramp and resume partway through it after a seek.
        const ramp = .6 * (elapsed + duration)
        const cents = 100 * note.bend_semitones
        source.detune.setValueAtTime(cents * Math.min(1, elapsed/ramp), onset)
        if (elapsed < ramp) source.detune.linearRampToValueAtTime(cents, onset + ramp - elapsed)
      }
      const gain = synthContext.createGain()
      const level = Math.max(0, Math.min(1, note.confidence ?? .8)) *
        (harmonic ? .45 : legato(note) ? .7 : 1)
      const attack = harmonic || legato(note) ? .01 : .001
      gain.gain.setValueAtTime(0, onset)
      gain.gain.linearRampToValueAtTime(level, onset + Math.min(attack, duration / 4))
      gain.gain.linearRampToValueAtTime(harmonic ? level * .15 : level, end - Math.min(.03, duration / 2))
      gain.gain.linearRampToValueAtTime(0, end)
      source.connect(gain).connect(synthMaster)
      source.onended = () => {
        sources.delete(source)
        source.disconnect()
        gain.disconnect()
        if (!sources.size) finishSynth(playback)
      }
      if (harmonic) source.start(onset)
      else source.start(onset, legato(note) ? .012 : 0)
      source.stop(end)
      sources.add(source)
    }
  } catch (error) {
    if (synthPlayback !== playback) return
    stopSynth()
    status('feedback', error.message, true)
  }
}

// The decoded recording is the common clock, including during synth playback.
// Reschedule voices after seeks, speed changes, stalls and mode switches.
let animation
function clock(t) {
  return Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0')
}
function pauseTransport() {
  stopAt = null
  audio.pause()
  video.pause()
  stopSynth()
  cancelAnimationFrame(animation)
  $('play').setAttribute('aria-label','Play')
  $('play').querySelector('use').setAttribute('href','#i-play')
}
function seekTo(seconds) {
  stopAt = null
  audio.currentTime = Math.min(clip.duration_s,Math.max(0,seconds))
  updateProgress()
  syncVideo(true)
}
function syncVideo(force=false) {
  if ($('watch').hidden || !video.videoWidth) return
  if (audio.currentTime >= video.duration) {
    video.pause()
    if (!video.ended && !video.seeking) video.currentTime = video.duration
    return
  }
  if (force || Math.abs(video.currentTime-audio.currentTime) > .12) {
    if (!video.seeking || force) video.currentTime = audio.currentTime
  }
  if (audio.paused || audio.seeking || audio.readyState < 3) video.pause()
  else if (video.paused) video.play().catch(e=>{
    if (e.name !== 'AbortError') {
      showVideo(false)
      status('feedback','Video unavailable. Audio playback is still active.')
    }
  })
}
$('tracking').onclick = () => {
  const on = $('tracking').getAttribute('aria-pressed') !== 'true'
  $('tracking').setAttribute('aria-pressed', on)
  $('tracking').textContent = on ? 'Hide tracking' : 'Show tracking'
  $('tracking-label').hidden = !on
  $('tracking-layer').hidden = !on || !clip.tracking_trace
  if (on) showVideo(true)
  showTracking(audio.currentTime)
}

function paintTracking(pose) {
  const layer = $('tracking-layer')
  if (layer.hidden || !video.videoWidth) return
  // Match the original aspect ratio. Both elements use object-fit:contain.
  const scale = 1024 / Math.max(video.videoWidth, video.videoHeight)
  const w = Math.round(video.videoWidth*scale), h = Math.round(video.videoHeight*scale)
  if (layer.width !== w || layer.height !== h) {
    layer.width = w
    layer.height = h
  }
  const ctx = layer.getContext('2d')
  ctx.clearRect(0,0,w,h)
  if (!pose) return
  if (pose.band) {
    ctx.beginPath()
    for (const [x,y] of pose.band) ctx.lineTo(x*w,y*h)
    ctx.closePath()
    const strong = pose.confidence >= .85
    ctx.strokeStyle = strong ? '#b9fb63' : '#ffcc63'
    ctx.fillStyle = strong ? '#b9fb6338' : '#ffcc6328'
    ctx.lineWidth = 4
    ctx.fill()
    ctx.stroke()
  }
  ctx.font = 'bold 26px system-ui'
  ctx.lineWidth = 5
  ctx.strokeStyle = '#101624'
  for (const [name,[u,v,,supported]] of Object.entries(pose.tips)) {
    const x = w*u, y = h*v
    ctx.beginPath()
    ctx.arc(x,y,10,0,Math.PI*2)
    ctx.fillStyle = supported ? '#b9fb63' : '#ffcc63'
    ctx.stroke()
    ctx.fill()
    const letter = name[0].toUpperCase()
    ctx.strokeText(letter,x+11,y-11)
    ctx.fillText(letter,x+11,y-11)
  }
}

function showTracking(t) {
  const label = $('tracking-label')
  if (label.hidden) return
  const clock = video.paused || video.seeking ? t : video.currentTime
  const frame = (clip.tracking_trace || clip.tip_trace)?.findLast(([time]) => time <= clock+.0001)
  const data = frame && clock-frame[0] <= (clip.tip_display_s ?? .06) ? frame[1] : null
  const pose = clip.tracking_trace && data
  paintTracking(pose)
  const tips = Object.entries(pose?.tips || data || {}).map(([finger,tip]) => {
    const fret = pose ? tip[2] : Math.round(tip)
    return finger[0].toUpperCase()+' '+(fret ?? '—')+(pose && fret && !tip[3] ? '?' : '')
  })
  const span = pose?.span ? '\nHand span  '+(pose.span[0] === pose.span[1]
    ? pose.span[0]+' · one visible fret' : pose.span.join('–')+
      (pose.confidence < .85 ? ' · partial evidence' : '')) : ''
  const active = notes.filter(n => n.start <= t && t < n.end)
  const review = clip.dropped.filter((n, i) => n.range_conflict && n.start <= t && t < n.end &&
    !resolvedDetections.has(detectionKey(n, i)))
  const contacts = active.filter(n => n.vision_contact).map(n => tabPosition(n.vision_contact))
  const limits = [...new Set([...active, ...review].filter(n => n.physical_bounds)
    .map(n => n.physical_bounds.join('–')))]
  const tabFrets = active.map(tabPosition)
  const position = active.find(n => n.position)?.position
  const state = position?.shift ? ' · Shift '+position.shift : position?.held ? ' · Bridged gap' : ''
  const relative = clip.capo ? ' (capo '+clip.capo+')' : ''
  label.textContent = 'Physical frets  ' + (tips.join('   ') || 'unavailable') + span +
    (limits.length ? '\nEnforced at onset  ' + limits.join(' / ') :
      active.length ? '\nEnforced at onset  No confirmed span' : '') +
    (review.length ? '\nSent to review  ' + review.length : '') +
    '\nOnset contacts'+relative+'  ' + (contacts.join(' / ') || '—') +
    '\nTab'+relative+'  ' + (tabFrets.join(' / ') || '—') + state
}

function updateProgress() {
  const t = audio.currentTime
  $('elapsed').textContent = clock(t)
  $('video-time').textContent = clock(t)+'.'+Math.floor((t%1)*10)
  $('seek').value = t
  $('seek').style.setProperty('--pct', (100*t/clip.duration_s)+'%')
  showTracking(t)
  moveHead(t)
}
function tick() {
  updateProgress()
  if (stopAt && audio.currentTime >= stopAt) return pauseTransport()
  syncVideo()
  if (!audio.paused) animation = requestAnimationFrame(tick)
}
function synthEvents(t, rate) {
  // Automatic slides are timestamped at the landing. Play the measured
  // sweep before that time, shortening the source so the voices don't double.
  const windows = new Map(notes.map(n => [n, {start: n.start, end: n.end}]))
  for (const n of notes) {
    if (!slide(n) || !(n.glide_start < n.start)) continue
    const prev = predecessor(n)
    if (!prev || prev.start !== n.slide_origin || n.glide_start <= prev.start) continue
    windows.get(prev).end = Math.min(prev.end, n.glide_start)
    windows.get(n).start = n.glide_start
  }
  const events = []
  for (const [note, {start, end}] of windows) {
    if (end <= t) continue
    events.push({
      note, offset: Math.max(0, start-t)/rate,
      duration: (end-Math.max(start,t))/rate,
      elapsed: Math.max(0,t-start)/rate,
      glideDuration: start < note.start ? (note.start-start)/rate : undefined
    })
  }
  return events
}
function scheduleVoices() {
  stopSynth()
  audio.muted = $('synth').checked
  if (!audio.muted || audio.paused || audio.seeking) return
  const events = synthEvents(audio.currentTime, audio.playbackRate)
  if (events.length) playSynth(events, true)
}
function startTransport() {
  stopSynth()
  audio.muted = $('synth').checked
  audio.play().catch(e=>{if(e.name!=='AbortError') status('feedback',e.message,true)})
}
function togglePlayback() {
  if (!audio.paused) return pauseTransport()
  stopAt = null
  if (audio.ended) seekTo(0)
  startTransport()
}
audio.onplaying = () => {
  if (audio.paused) return
  $('play').setAttribute('aria-label','Pause')
  $('play').querySelector('use').setAttribute('href','#i-pause')
  scheduleVoices()
  cancelAnimationFrame(animation)
  tick()
}
// A queued pause or seek event from the recording can arrive after a
// separate one-note preview has already started. Let the preview finish.
audio.onwaiting = audio.onseeking = () => {
  if (synthPlayback?.wholeTab) stopSynth()
  video.pause()
}
audio.onseeked = () => {
  updateProgress()
  syncVideo(true)
  if (!audio.paused) scheduleVoices()
}
audio.onpause = () => {
  if (audio.paused && (!synthPlayback || synthPlayback.wholeTab)) pauseTransport()
}
audio.onended = () => {
  updateProgress()
  if ($('repeat').getAttribute('aria-pressed') === 'true') {
    seekTo(0)
    startTransport()
  }
}
$('play').onclick = $('video-play').onclick = togglePlayback
$('seek').oninput = e => seekTo(+e.target.value)
$('speed').onchange = () => {
  audio.playbackRate = video.playbackRate = Number($('speed').value)
  scheduleVoices()
}
for (const id of ['repeat','follow']) {
  $(id).onclick = () => {
    $(id).setAttribute('aria-pressed',$(id).getAttribute('aria-pressed')!=='true')
    if (id==='follow') moveHead(audio.currentTime)
  }
}
$('playback-mode').onchange = scheduleVoices
function listenToOriginal(t) {
  $('original').checked = true
  previewAt(t)
}
function previewAt(t) {
  pauseTransport()
  seekTo(t-.5)
  stopAt = audio.currentTime + previewDuration
  startTransport()
}
function listenTo(note) {
  if (!$('synth').checked) return previewAt(note.start)
  pauseTransport()
  seekTo(note.start)
  if (legato(note)) {
    const previous = predecessor(note)
    if (previous) return playSynth([{note:previous, offset:0, duration:.3},
      {note, offset:.3, duration:previewDuration-.3}])
  }
  playSynth([{note,offset:0,duration:previewDuration}])
}

function showVideo(visible) {
  $('watch').hidden = !visible
  $('show-video').setAttribute('aria-pressed',visible)
  if (visible) syncVideo(true)
  else video.pause()
}
$('show-video').onclick = () => showVideo($('watch').hidden)
video.onloadedmetadata = () => {
  $('show-video').hidden = !video.videoWidth
  showVideo(!!video.videoWidth)
  showTracking(audio.currentTime)
}
video.onerror = () => {
  $('show-video').hidden = true
  showVideo(false)
  if (video.hasAttribute('src')) status('feedback','Video codec unavailable in this browser. Audio and tab are ready.',true)
}
function resetPlayer(file, audioUrl) {
  pauseTransport()
  $('original').checked = true
  $('speed').value = '1'
  $('seek').max = clip.duration_s
  $('length').textContent = clock(Math.round(clip.duration_s))
  audio.src = audioUrl
  audio.muted = false
  audio.playbackRate = video.playbackRate = 1
  showVideo(false)
  $('show-video').hidden = true
  if (videoUrl) URL.revokeObjectURL(videoUrl)
  video.removeAttribute('src')
  video.load()
  if (/\.(mov|mp4)$/i.test(file.name)) {
    videoUrl = URL.createObjectURL(file)
    video.src = videoUrl
  }
}
document.addEventListener('keydown',e=>{
  if ($('results').hidden || document.querySelector('dialog[open]') ||
      e.altKey || e.ctrlKey || e.metaKey || e.target.matches('input,select,textarea')) return
  if (e.key===' ' && !e.target.matches('button:not(.note)')) {
    e.preventDefault()
    togglePlayback()
  } else if (['ArrowLeft','ArrowRight'].includes(e.key)) {
    e.preventDefault()
    $(e.key==='ArrowLeft'?'prev':'next').click()
  }
})
