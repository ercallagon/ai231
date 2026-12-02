# Voice routing checkpoint

Isolated from Claude's consolidated `5b44495`. The comparison used its [recorded readiness and stage timings](READINESS.md) and the saved web search spans in `scratch/voice-latency-20261202`. The rejected compressed prompt remains outside this branch.

## Where the time goes

- Claude's 53 Pi turns put ASR finalization at 0.33–0.67 s, first TTS byte at 0.55–0.91 s, routing at 0.9–2.0 s when used, and the agent loop at 2.6–16.9 s. The fresh WSL traces already support overlapping the first time-sensitive web fallback on the consolidated candidate. Explicit publisher requests keep sequential grounded lookup.
- Direct conversations already generate an answer during the routing call and stream it from the existing Pipecat path. A second classifier would add a call. The router can safely disappear when a request unambiguously selects an existing verified route. Early speech on a cited turn would require evidence verification before emission. Keep the existing speech gate.
- The general agent already executes through LangChain's native agent graph on LangGraph with Swift's tool guards. An offline two-model-round arithmetic replay with model IO stubbed measured 17.0 ms warm p50, 42.0 ms p95 (20 runs), and 78.7 ms cold including graph construction and execution. It measures the local orchestration floor for one uncomplicated tool, leaving complex local IO and retrieval outside the estimate.
- The same cached Lumen+IEA turn previously took 2.47 s via two model calls on the combined route and 7.23 s via five calls when routed through the general agent. Both answered and cited correctly. The cold Marrowfen NOAA query similarly took 4.1 s on the data route and 13.4 s on the agent route at separate checkpoints. Neither justifies a general engine replacement. Keep flexible agent execution for dependent tasks and prioritize fewer provider rounds on independently verifiable reads.

## Bounded candidate

A standalone factual question followed by an explicit `Use <domain>` or `Check <domain>` directive can take the existing grounded research path directly. The fixture sends only the question to the search call and keeps the full original instruction for domain enforcement. Conversation history, local evidence/filenames, visual questions, apparent personal scope, calculations, compound requests, GitHub and matching connected tools retain existing routing. Publisher filtering, original quotes, freshness, spend, interruption and the verified speech path are unchanged.

The live laptop replay used saved public packets, the normal answer path, and Google AI Studio. It measured wall time from final transcript entry to the verified answer. It also captured the actual slow-route callback, which marks ready-to-acknowledge in the coordinator. No speech provider was called.

| Case | Calls, existing → candidate | Verified answer wall time | Ack callback | Exact result |
| --- | ---: | ---: | ---: | --- |
| When was the IEA founded? Use iea.org. | 2 → 1 | 2.817 → 1.146 s | 1.467 s → 2.0 ms | 1974 and the IEA history URL |
| Lando Norris's 2024 points, formula1.com | 2 → 1 | 2.826 → 1.025 s | 1.256 s → 2.9 ms | 374 and the official standings row |

Both pairs returned the same exact publisher quote. OpenRouter billed $0.00621375 across six calls. No Tavily credits or other provider credits were used. The final guard was narrowed after live replay to exclude personal and generic local-document wording. Both exact live prompts still qualify under the final guard. Focused tests finished with 13 passes and 27 subtests, including publisher spoofing, mixed-source handling, contextual follow-ups, integration selection and absence of unverified streaming.

Recommend this narrow bypass for integration review after the ongoing release. The two paired samples show it removes a provider round and cuts the measured turns by 1.67–1.80 s. These cached laptop results do not establish physical voice latency, corpus-wide coverage, or the readiness matrix's voice p50 gates. Raw traces and the framework measurement are ignored under `scratch/voice-routing/`.
