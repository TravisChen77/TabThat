# TabThat issue register

## Review of 2026-12-30 · main at `efbe246`

**Start with 01–03.** The solver rejected an impossible fretted note in testing. The editor could put it back, or lose the same limit when restoring a draft. Fixing the shared validation path would protect both new edits and previously saved work.

All entries are open. Check a box after verifying the stated outcome. P1 means incorrect results can survive review or export. P2 means a significant editing, playback, scoring or reliability problem. P3 means a narrower usability or maintenance issue. Priorities are recommendations.

**Evidence** — Reproduced means observed in a local test. Chrome probes used controlled note data in the running editor to isolate behavior from detector accuracy. Code review means the path was traced but the end-to-end symptom still needs a test. Limitations and coverage gaps are listed separately.

### P1 · Protect fret limits and exported results

- [ ] **01 · Restoring an edited note loses its fret limit and review flag** — Reproduced in Chrome. [drafts.js](../web/drafts.js#L55), [editor.js](../web/editor.js#L89), [Cycle fingering](../web/editor.js#L405)

  At capo 0, use a string 1 fret 5 note with bounds 5–7 and confidence 0.35. Change only its end from 0.50 to 0.60 s, then restore the saved draft against the same prediction. It becomes a manual note with no flag. Cycle now offers frets 10, 14 and 19. It applied fret 10 even though the regular edit validator rejected it. Draft restoration matches the entire note, including its end, and Cycle trusts the restored metadata.

  **Verify** that duration-only edits retain applicable evidence, confidence and flags after reload. Route Cycle through the same final validation as Apply. Recheck with a capo and preserve the open-string exception.

- [ ] **02 · Restoring a dropped detection ignores its own measured span** — Reproduced with the solver and Chrome. [fingering.py](../tabthat/fingering.py#L526), [editor.js](../web/editor.js#L73), [Restore](../web/editor.js#L337)

  At capo 0, the solver drops MIDI 66 with a measured span of 5–6. If no played note has that exact onset, Restore followed by Apply accepts string 1 fret 2. The bounds lookup searches only played predictions. The dropped entry also remains available for another restore.

  **Verify** that restoring this event preserves the conflict and requires a legal correction or an explicit change of guidance. Mark resolved detections and reverse that state on Undo.

- [ ] **03 · A previous audio-only draft can override a new calibration** — Reproduced in Chrome. [drafts.js](../web/drafts.js#L95), [exports.py](../tabthat/exports.py#L68)

  Save an assisted audio-only edit on string 2 fret 10. Reopen the same source and capo with a confirmed 5–7 span at that attack. Accept Restore. The old fret 10 survives without a conflict warning. All assisted modes share a key, and the export payload carries no measured limits.

  **Verify** that restoring across guidance changes compares saved notes with current evidence and lists conflicts before verification. Keep the old edits recoverable. Distinguish a deliberate audio-only override from a guided result.

- [ ] **04 · Staff and MusicXML timing drift accumulates** — Reproduced in generated XML. [sheet.py](../tabthat/sheet.py#L25)

  Use 11 attacks spaced 190 ms apart, each lasting 180 ms, at 120 BPM. The last starts at 1.90 s. Each gap rounds independently to four divisions, placing the last attack at 2.50 s, **600 ms late**. The tab and recording still use the original clock.

  **Verify** that quantizing absolute attack positions or carrying rounding error forward bounds drift over a long run. Check for positive durations, correct bar totals and stable strum grouping.

### P2 · Editing, review and playback

- [ ] **05 · A 1 ms timing correction removes a measured limit** — Reproduced in Chrome. [editor.js](../web/editor.js#L73), [Apply](../web/editor.js#L413)

  Fret 12 fails at 0.200 s with a 5–7 span but succeeds at 0.201 s. Lookup uses exact floating-point equality. Preserve attack identity through small corrections or re-evaluate the evidence at the new time. A genuine move to a different attack must use that attack’s evidence. Test adjacent strums and quick position changes.

- [ ] **06 · Corrected sheet settings and annotation ID disappear on reload** — Reproduced in Chrome. [drafts.js](../web/drafts.js#L31), [sheet.js](../web/sheet.js#L14), [intake.js](../web/intake.js#L164)

  Change only tempo, meter, first beat and export ID. The editor reports no changes and stores no draft. Even with a note edit, the snapshot omits these fields. Persist and restore valid settings or warn before discarding them. Keep verification off after restore.

- [ ] **07 · Repeat turns a short preview into full playback** — Reproduced in Chrome. [transport.js](../web/transport.js#L313), [previewAt](../web/transport.js#L337)

  Enable Repeat in Original mode and preview near the end of the 4.6 s Scale demo. A preview aimed at 4.5 s sets its stop to 5.5 s. Playback restarted at zero and continued past the preview window. Keep preview state separate from full-track looping. Check note, chord and dropped-note previews at every speed.

- [ ] **08 · Linked techniques can cross long silence** — Reproduced in Chrome, export validation and reference scoring. [editor.js](../web/editor.js#L50), [exports.py](../tabthat/exports.py#L35)

  A fret 5 note ending at 0.20 s can be the source of a slide to fret 7 at 3.00 s, even with 2.8 s of silence. The link checks direction and string but ignores the gap. Add a continuity check or review warning for slides, hammer-ons and pull-offs. Account for measured glide time and small gaps from detection.

- [ ] **09 · Next flagged skips some large release changes** — Reproduced in the solver and Chrome predicate. [fingering.py](../tabthat/fingering.py#L510), [editor.js](../web/editor.js#L120), [pipeline.py](../tabthat/pipeline.py#L176)

  Give MIDI 41 and 42 confidence 0.9, one-second durations and starts at 0 and 0.20 s. String reuse cuts 800 ms from the first note. It has `detected_end` with `damped=false`, so the inspector explains the cut but Next flagged skips it. Include substantial reuse cuts in both review predicates or document a threshold. Verify the highlight and navigation agree.

- [ ] **10 · Standalone tracking can show downloads for an earlier calibration** — Code review. [vision.html](../web/vision.html)

  After an analysis, change a fret number, undo a point or clear the grid. The edit handler hides the player but leaves the earlier export links active. A failed replacement upload can also leave the earlier recording and calibration selected. Invalidate or clearly label old results on input changes. Test a failed second upload and a changed calibration before rerunning analysis.

### P2 · Transcription, tracking and notation

- [ ] **11 · Guidance can look like enforcement when no attack is constrained** — Reproduced on the local acoustic barre-chord example. [hints.py](../tabthat/hints.py#L362), [pipeline.py](../tabthat/pipeline.py#L142), [intake.js](../web/intake.js#L167)

  With the matching older palm-based trace, 42 of 42 played notes used guidance, 13 changed strings and **0 of 42 had a hard fret limit**. The summary omits the limit count when both limit and conflict counts are zero. Without saved tracking, Auto used audio alone. These are expected fallback rules. The ambiguity is in the summary. Always show guided and constrained counts separately and explain when recalibration would help. Retain soft handling of palm-only estimates.

- [ ] **12 · Auto can prefer an older analysis of the same recording** — Code review. [app.py](../app.py#L104)

  Without a manifest, put two matching JSONL files in `out/vision/`, with the older palm-only trace alphabetically first. The first checksum match wins regardless of tracking format, coverage or calibration. Display which analysis was selected and provide a choice or a documented preference. Verify that renaming a file alone cannot silently change the effective limits.

- [ ] **13 · Different sustain lengths are lost in staff output** — Reproduced in generated XML. [sheet.py](../tabthat/sheet.py#L25)

  Start two strings together, releasing at 0.25 and 1.50 s. Start a third at 0.50 s. At 120 BPM both initial notes receive eight divisions, or 0.50 s each. The short note grows and the ringing note is cut. The current single-rhythm design is an approximation. Support independent voices and ties or state that limitation prominently before MusicXML export. Use MIDI or JSON for individual release times in the meantime.

- [ ] **14 · Sheet playback skips systems with only rests or tied continuations** — Code review. [sheet.js](../web/sheet.js#L83)

  Follow a long sustained note or a multi-system rest on a narrow screen. Only initial note fragments create time anchors. A system without an attack is excluded from the cursor and click-to-seek map. Test a multi-page sustain and long silence, mapping all systems to their corresponding time intervals.

- [ ] **15 · Calibration failures are hard to diagnose** — Code review, with a native graphics failure observed in the restricted test environment. [vision/bridge.py](../tabthat/vision/bridge.py#L15), [pipeline.py](../tabthat/pipeline.py#L108)

  Setup checks whether Python is executable. A broken tracker installation can still appear available. The worker discards stderr and several failure modes share a generic audio-only message. Provide a lightweight readiness check and bounded local diagnostics. Set a consistent fallback flag when a worker warning returns no tracking file. Verify missing dependencies, unavailable graphics, busy worker and timeout individually.

### P2 · Evaluation and local reliability

- [ ] **16 · The evaluator accepts references rejected by the editor** — Reproduced. [evaluate.py](../tools/evaluate.py#L128), [exports.py](../tabthat/exports.py#L68)

  Simultaneous string 1 fret 1 and string 2 fret 15 fail the editor’s hand-shape check but load as verified for evaluation. Separately, a reference declaring seven seconds loaded against ten seconds of audio with matching identity and in-range notes. Share validation or explicitly report exceptions for human-playable shapes outside the model. Check declared duration with a documented tolerance when present.

- [ ] **17 · A supplied sample ID can disagree with the matched manifest** — Reproduced with FastAPI TestClient. [app.py](../app.py#L134), [intake.js](../web/intake.js#L8)

  A fixture matched to TT-9999 but submitted as TT-1234 returned HTTP 200 labeled TT-1234. Saved tracking and capo are selected using the matched identity. Filename-based autofill can trigger this without deliberate relabeling. Show a mismatch warning and require deliberate resolution before saving a verified annotation. Keep custom IDs available for unmatched recordings.

- [ ] **18 · File size and temporary storage are unevenly bounded** — Code review. [app.py](../app.py#L120), [vision/web.py](../tabthat/vision/web.py#L19)

  The main app copies media and hints before duration checks and has no explicit file-byte limit. The standalone tracker caps each request but retains uploads, failed jobs and generated files until process cleanup. Repeated large reviews can fill local disk. Add clear size feedback, bounded storage and cleanup for abandoned jobs. Verify in a temporary directory with small test limits while preserving active downloads.

### P3 · Usability and maintenance

- [ ] **19 · Blank sessions still run the full transcription pipeline** — Code review. [intake.js](../web/intake.js#L123), [pipeline.py](../tabthat/pipeline.py#L72)

  The browser requests a full prediction, optionally runs tracking, then hides the results and starts with an empty list. Manual review inherits the latency and possible failures of detection. Provide a decode-only path for blank sessions. Verify that a playable recording can open even if the model is unavailable and that no prediction data reaches the blind review.

- [ ] **20 · Sheet controls may label an outdated proposal as current** — Code review. [sheet.js](../web/sheet.js#L14), [intake.js](../web/intake.js#L171)

  The initial tempo estimate runs before restoring a draft. A blank session starts at 120 BPM without observations, and adding or restoring notes never re-estimates it. Offer an explicit re-estimate action and distinguish the default from a measured tempo. Preserve intentional user overrides.

- [ ] **21 · Some relevant project guidance is stale** — Documentation review. [EVALUATION.md](EVALUATION.md#L46), [VISION.md](VISION.md#L284), [REPORT.md](REPORT.md#L46)

  The annotation field list omits `slide_up` and `slide_down`. Older passages describe a separate analyzer and soft preferences, while the current editor can launch a worker and enforce measured spans. Mark historical behavior by version and link to the current workflow. Clarify that editor calibration is temporary and Auto requires a separately saved analysis.

- [ ] **22 · The local app environment cannot run the documented pip commands as written** — Reproduced on this checkout only. [README.md](../README.md#L7)

  The existing app interpreter reported `No module named pip` and initially lacked Playwright. The app itself ran. Document how to check for pip or install optional test dependencies using the environment’s package manager. Verify setup from a fresh environment separately. No project dependency files were changed during review.

### Measured limitations and missing coverage

These items need further evidence or design decisions. They are separate from the defect count.

- **Chord detection.** Six local runs of [generate_texture](../tools/synth.py) with seeds 291–296 produced 389 one-to-one pitch/onset matches out of 390 expected notes, one miss and 27 extras after fingering. The 50 ms comparison used [benchmark_models.matches](../tools/benchmark_models.py#L18). Seed 292 had the miss. Seed 294 had six extras. These are variations of a single synthetic generator, so they cannot establish real acoustic chord accuracy. Add independently annotated strums, including muted strings, ringing bass, capo changes and uneven picks.
- **Tracking and playability.** Occlusion, camera drift, hovering fingers and uncertain string identity can produce incomplete or wrong evidence. The seven-fret and four-finger checks approximate reach. Open strings remain legal outside the hand span by design. Compare measured spans and accepted contacts against reviewed frames before changing thresholds.
- **Techniques.** Chord overlaps, short slides and ambiguous bends remain difficult. [TECHNIQUES.md](TECHNIQUES.md) documents the limits. Synth can use measured slide timing while MIDI approximates it. Review TT-0024 with separate labels for picked notes and slide landings as proposed in [REPORT.md](REPORT.md).
- **Evaluation.** No matching private batch, fresh TT-0009/TT-0010 outputs or human-verified reference set was available here. Real pitch, placement, release and technique accuracy and the time benefit over manual entry remain unverified. A clip with no technique labels is excluded from technique precision even when a reviewer deliberately confirmed there were none. Consider a separate completion field for technique review.
- **Scope.** The supported workflow is a trusted local editor for a single standard-tuned guitar, up to two minutes and physical fret 19. Other tunings and longer recordings were outside this review. The Chrome smoke run includes a phone-sized viewport. Physical phones, other browsers, long-running workload tests and a clean installation were not tested.

### Verification record

| Check | Result |
| --- | --- |
| `.venv/bin/python -m unittest -v` | 142 discovered, 140 passed, 2 skipped for missing local evaluation outputs |
| `.venv-vision/bin/python -m unittest -v tests.vision_tests` | 17 passed with native graphics access. Three initially failed under restricted OpenGL access |
| `.venv/bin/python -m tests.browser_smoke --port 18741` with a temporary local server and Playwright 1.52.0 | Passed in headless Chrome |
| Targeted Chrome checks with controlled editor data | Reproduced the draft, bounds, timing, flag and repeat cases above |
| Targeted Python checks | Exercised solver output, reference validation, MusicXML timing, manifest identity, six synthetic chord variations and one legacy acoustic trace |

The targeted probes were temporary. Turn 01–05 into permanent regression tests first. Use [browser_smoke.py](../tests/browser_smoke.py) for editor state, [test_fingering.py](../tests/test_fingering.py) for physical bounds, [test_sheet.py](../tests/test_sheet.py) for timing and [test_evaluate.py](../tests/test_evaluate.py) for reference acceptance. No recordings, tracking files or user annotations are included in this register.
