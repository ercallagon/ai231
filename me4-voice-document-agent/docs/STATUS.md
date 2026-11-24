# Submission checkpoint

Swift ME4 runs as an authenticated LAN dashboard on a headless Raspberry Pi 5. The submitted workflow covers browser ZIP intake, progressive document search, cited answers, browser-controlled Pi USB voice, web research, and durable task status. The last deployed implementation checkpoint is `16da5e5`. The submission checkpoint adds setup files and documentation for reproducing that deployment.

| Verified workflow | Result |
| --- | --- |
| Pi boot and LAN | HTTPS returned after a real reboot. The dashboard and jobs worker became active at 8.36 s into boot. |
| Pi USB voice | A laptop browser sent Start and Stop without audio frames. Swift returned 73 seconds with Harbor handbook PDF page 2, and the user heard the full reply from the Pi. First reply PCM arrived 4.32 s after Stop. |
| Browser ZIP upload | A 2.69 MiB synthetic archive became searchable in 3.23 s. Swift verified and cited Solstice procedure PDF page 2 while OCR was pending. An invalid ZIP preserved the earlier corpus, and a forced restart resumed the same accepted upload. |
| Progressive scale | A 190 MiB Pi archive fixture produced its first verified citation in 1.81 s after ingest start. The run finished in 7 min 19 s with a forced restart and preserved committed native and OCR work. |
| Polished dashboard | Chromium verified desktop and mobile layout, source citations, tasks, and Pi Start/Stop. A simulated service restart reconnected without replaying the interrupted turn. |
| Web research | Prior live Tavily qualification returned verified quotes on two scoped questions and abstained on a missing fact. The Pi worker uses the same SQLite job state and retry rules. |

## Shared agent turn

- The browser composer and finalized Pi transcripts share automatic dispatch. Eight frozen offline cases verified routing, provider dispatch, known answers, a missing fact, and a document follow-up. The tests used real FTS5 and citation verification with simulated providers and audio. Fifty focused regressions passed. Local Chromium displayed both citation types and carried follow-up context in the composer.
- One live synthetic combined turn returned the beacon's 41-second delay from `Lumen handbook.md` line 3 and Python 3.14.0's October 7, 2025 release date from the cited web page. Total time was 6.90 s, including 1.92 s routing, 2.78 s Tavily, and 2.17 s quote selection. Two earlier routes chose the correct source types but failed the copied-query validation. Numbered user-text clauses resolved that failure. Total usage was four OpenRouter calls ($0.004433) and one Tavily credit.
- Follow-ups carry one prior question in the open dashboard. Persistent context, broader live routing accuracy, and Pi performance with the coordinator remain unqualified. The deployed Pi checkpoint was outside this test.

## Speech MCP

- Offline x86-64 integration replayed a 3.54 s synthetic WAV through the two real stdio children and the existing Deepgram adapters against loopback provider doubles. Both browser PCM and authenticated Pi controls reached the real document coordinator, verified the Lumen handbook line 3 quote, and delivered matching reply PCM to the selected sink. Captured audio was byte-identical at the ASR double. The focused suite passed 38 tests and 27 subtests, including provider HTTP failure, out-of-order append, cancellation, and reconnect.
- Local cold service checks took 0.82–1.03 s per child with parallel startup. Warm MCP ASR finalization took 5.3–5.6 ms. Stop to first reply PCM took 19.2–20.1 ms with local provider doubles and an immediate model fixture. These measurements cover the local transport, application, and fixture processing. New cloud, ARM64, and acoustic measurements are pending.
- The speech tools expose bounded operations and cancellation while the host retains ownership of turn policy and playback.

## Local wake and VAD

- In an offline x86-64 replay, the original ME3 Sherpa INT8 assets detected both synthetic “Hey Swift” WAVs. The wake-only clip, “Hey switch” clip, and silence produced zero ASR opens. Silero ended two document turns in one hands-free session. The shared agent verified Lumen handbook line 3 and both real speech MCP children delivered expected PCM with loopback provider doubles. The replay verified exclusive capture, inactivity and long-turn timeouts, disarm during an active turn, disconnect cleanup, and push-to-talk fallback. The focused suite passed 25 tests and 22 subtests.
- The gate initialized in 1.03 s, peaked at 103 MiB RSS in its standalone process, and took 0.74 ms p95 per 40 ms audio block across 452 blocks. Synthetic wake detection arrived at 1.12 s into both positive clips. VAD endpoint to first reply PCM was 1.58 s when the MCP children started cold and 30.4 ms on the warm follow-up. Those timings use local provider doubles and begin after the VAD endpoint.
- Hands-free is opt-in. A Chromium control simulation verified Arm, disabled push-to-talk while armed, and restored push-to-talk after Disarm. Wake accuracy in a room, Pi resource use of the gate, and acoustic latency remain unqualified. Without echo control the host holds microphone admission during playback.

## Wake-once sessions and speech barge-in

- Replay on the Pi 5 qualified ME3's PipeWire 1.4.2 WebRTC echo-cancel contract on virtual endpoints. The echo path is simulated: a seeded 250 ms room response, loudspeaker compression, 48 ms delay, and echo at −18 dBFS. A second level is 8 dB louder. The reply deliberately contains “Hey Swift”, and near-end questions omit the wake phrase. Nine scenes cover playback only, double-talk, natural barge-in with playback stopped, repeated interruption, and the louder echo.
  - Echo return loss enhancement was 36.8 dB on playback only (residual −54.8 dBFS) and 34.8 dB during double-talk.
  - Near-end speech without playback changed by −0.46 dB, with envelope correlation 0.993.
  - The canceller used 3.1–3.6% of one Pi core and 12.4–12.9 MiB peak RSS, with a 10 ms processing quantum.
- On the echo-cancelled replay, ME4's real Sherpa and Silero gate measured:
  - **False interruptions**: zero at both echo levels, and zero with the residual raised by up to 40 dB. The raw microphone interrupted Swift seven times in one reply. ME3's listening threshold of 0.7 interrupted once at baseline.
  - **Detection**: every near-end onset was detected. Natural questions interrupted 280–300 ms after speech onset. A “Hey Swift” question interrupted after 220 ms. When WebRTC ducked speech during continuous loud playback, the repeated-interruption scene took 1.04 s and 1.92 s.
  - **Retained speech**: with playback stopped after barge-in, the question segment began within 10 ms of the first word and covered 99.5% of the speech. If playback had continued, WebRTC suppression would have truncated it to 66–68%.
  - **Gate cost**: about 10 ms of x86 CPU per audio second while Swift answers, with two Silero detectors. Pi ARM gate cost is unmeasured because the deployed Pi environment has no Sherpa assets.
- A silent real-device smoke rendered the deployment template for the Pi's USB microphone and speaker. ME4's PipeWire capture and Speaker paths linked only to the echo-cancel nodes. Capture delivered 1.46 s of a 1.5 s window at a −62 dBFS room floor, and stopping a playing reply took 0.6 ms. The ALSA devices closed and no ME4 nodes remained afterwards. The deployed dashboard was not changed.
- Deterministic session tests used real MCP children and the real agent with a held TTS stream. They verified:
  - one wake followed by follow-ups without it, and the wake phrase required again after “goodbye” or inactivity, with a new session ID and no carried context;
  - speech barge-in during reply audio and during thinking, then a third interruption in a row;
  - zero stale PCM after each interruption, no synthesis for a reply interrupted while thinking, and zero active ASR and TTS operations;
  - the interrupted user question carried as follow-up context, and “stop” handled without a model call or speech.

  Disabling the cancel or the context rule made the tests fail. The suite passed 94 tests and 52 subtests with replay assets, and 86 tests with 8 asset-gated skips without them.
- Remaining Pi gate: one short room trial with the real speaker. Measure the real speaker level and nonlinearity, false interruptions during a full reply, speech-onset-to-silence latency, and a live provider turn on the echo-cancel nodes. Enabling echo control moves both USB devices under PipeWire, so the ALSA standalone F8 recorder cannot run at the same time.

The professor's archive remains unknown. Rehearse boot through browser upload and citation using a representative demo-size archive and check whether the submission requires DOCX or XLSX support. Those formats are currently skipped. CSV is retained for separate calculations.

[Pi setup](../deploy/pi/README-lan.md) · [ZIP intake](ZIP-INTAKE.md) · [Architecture decisions](DECISIONS.md)
