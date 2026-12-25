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
      lengths.set(note.pitch, Math.max(lengths.get(note.pitch) ?? previewDuration, duration))
    }
    const buffers = new Map()
    for (const [midi, duration] of lengths) buffers.set(midi, pluckBuffer(midi, duration))

    const start = synthContext.currentTime + .02
    for (const {note, offset, duration} of events) {
      const source = synthContext.createBufferSource()
      source.buffer = buffers.get(note.pitch)
      const gain = synthContext.createGain()
      const level = Math.max(0, Math.min(1, note.confidence ?? .8))
      const onset = start + offset
      const end = onset + duration
      gain.gain.value = level
      gain.gain.setValueAtTime(level, end - Math.min(.03, duration / 2))
      gain.gain.linearRampToValueAtTime(0, end)
      source.connect(gain).connect(synthMaster)
      source.onended = () => {
        sources.delete(source)
        source.disconnect()
        gain.disconnect()
        if (!sources.size) finishSynth(playback)
      }
      source.start(onset, 0, duration)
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
function updateProgress() {
  const t = audio.currentTime
  $('elapsed').textContent = clock(t)
  $('video-time').textContent = clock(t)+'.'+Math.floor((t%1)*10)
  $('seek').value = t
  $('seek').style.setProperty('--pct', (100*t/clip.duration_s)+'%')
  moveHead(t)
}
function tick() {
  updateProgress()
  if (stopAt && audio.currentTime >= stopAt) return pauseTransport()
  syncVideo()
  if (!audio.paused) animation = requestAnimationFrame(tick)
}
function scheduleVoices() {
  stopSynth()
  audio.muted = $('synth').checked
  if (!audio.muted || audio.paused || audio.seeking) return
  const t = audio.currentTime
  const events = notes.filter(n => n.end > t).map(note => ({
    note, offset: Math.max(0,note.start-t)/audio.playbackRate,
    duration: (note.end-Math.max(note.start,t))/audio.playbackRate,
  }))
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
