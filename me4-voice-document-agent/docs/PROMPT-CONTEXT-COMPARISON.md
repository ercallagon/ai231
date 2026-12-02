# Swift prompt and context comparison

Offline reconstruction from ME4 main `5e8fddc` (Swift 1.3.10). The experiment branch changes no release metadata. Raw synthetic bodies, including tool schemas and request limits, are in ignored `scratch/prompt-context/` in the experiment worktree.

## What ME3 established

| Area | ME3 source and evidence | ME4 1.3.10 behavior |
| --- | --- | --- |
| Prompt compression | The [voice V2/V3 comparison](../../me3-voice-agent/docs/architecture_modernization/BENCHMARKS.md) retained the tested stable fact with a shorter answer, 336 → 254 spoken characters. Actual prompt tokens were 1,279 → 1,291 and ASR-final to first output was 3.645 → 3.598 s. This qualifies output concision in one case. | Direct chat normally uses the same router call that returns the answer. Its policy repeated stable-fact and independent mixed-read instructions and serialized the full question twice. |
| Context retention | ME3's `conversation_context.prepare_context` bounded a request-local copy to recent turn groups and kept tool calls and results paired. The final implementation preserves canonical transcript and receipt identity. The [reliability handoff](../../me3-voice-agent/docs/architecture_modernization/PHASE7_RELIABILITY_HANDOFF.md) records focused offline checks and an earlier failure when history was mutated. | The router already sends three recent turns, user questions capped at 400 characters and answers at 200 characters. The general agent uses the same recent projection. Dedicated QA, table planning and research selectors use the resolved question and current evidence. Keep the durable store and this projection. |
| Evidence compaction | ME3 commit `4e50803` trimmed redundant discovery snippets. The retrieved-source projection bounded query-relevant excerpts to 2,400 characters and preserved source ID, URL, status and hash. Offline tests checked citation identity. | ME4 keeps original evidence and exact locators outside chat history and uses bounded retrieved passages for QA. The research selector can still send up to five pages with 12,000 characters each per search. The current replay uses one short page. Savings and evidence recall with long pages are unmeasured. |
| Dynamic tools | ME3 `NativeApplication.available_tool_schemas` gates search/retrieval on capability and remaining requests, and verification on retained sources. Recovery exposes only research tools. | GitHub and service MCP schemas are already selected by request. Built-in tools still shipped schemas for absent task and device backends. Search exposure used global key availability instead of the turn's explicit web setting. |
| Token and request budgets | ME3 enforced pre-dispatch conservative estimates plus aggregate limits. One cited profile was 32,000 estimated input tokens per request and 500,000 aggregate. Its recorded estimate was materially higher than provider tokens. Separate profiles used different bounds. | Router output is capped at 2,048 and the ordinary tool round at 1,024. The tool loop uses limits of 8 model calls, 12 tools, 90 s and 80,000 reported tokens. Site generation allows 16,000 output tokens and GitHub planning 8,000. Existing research and artifact gates are unchanged. ME4 has no equivalent general pre-dispatch estimate in this path. |

## Matched serialized requests

The replay captured actual OpenRouter request bodies at the transport boundary with fixed synthetic model and search replies. Bytes are the sum of the encoded HTTP JSON bodies, including request envelopes. WordPiece estimates count message contents and serialized schema or tools with the previously cached BGE tokenizer. They measure relative size and omit provider formatting and overhead. They are neither Gemini billing tokens nor evidence of a latency change.

| Workflow | Model calls | HTTP bytes before → after | Input token proxy before → after |
| --- | ---: | ---: | ---: |
| Stable chat | 1 | 8,704 → 7,925 | 2,082 → 1,925 (−7.5%) |
| Contextual document follow-up | 2 | 12,009 → 11,226 | 2,902 → 2,744 (−5.4%) |
| Standalone document QA | 1 | 2,979 → 2,979 | 722 → 722 |
| CSV calculation and count | 1 | 3,788 → 3,788 | 1,066 → 1,066 |
| Explicit-domain web | 2 | 11,567 → 10,774 | 2,719 → 2,555 (−6.0%) |
| Local two-round agent with web, tasks and devices disabled | 2 | 12,719 → 6,877 | 3,552 → 1,610 (−54.7%) |
| Same agent with every built-in capability connected | 2 | 12,719 → 12,719 | 3,552 → 3,552 |
| Evidence-backed durable site generation and factual audit | 2 | 3,882 → 3,882 | 854 → 854 |

The candidate makes clause 1 implicit in the router and leaves the original server-side clause map and source constraints intact. It also withholds built-in schemas for capabilities unavailable to the current turn. The paired replay kept the same chat answer, follow-up source, document locator, exact CSV answer (19 units over two North rows), IEA URL, arithmetic result and durable artifact citation. Site generation, browser verdict and independent factual verdict used fixtures. Focused routing, context and tool tests passed. There was no live inference or latency measurement.

The remaining opportunities are query-relevant web excerpts and avoiding duplicated facts in the task goal and exact evidence snapshot. Keep current evidence until a held-out comparison shows that shorter requests retain the answer-bearing spans, dates, units and competing claims. Table routing needs column names while exact execution needs row labels and sample values. The one-shot table path already avoids a router request in the measured case.

## Paired live router decision

The control was `70c9ee0` and the candidate was `5fbe2d5`, so both used the same tool exposure code. Six laptop turns used Gemini 3.1 Flash Lite via Google AI Studio. The follow-up used the frozen synthetic Canberra/ACT packet. The mixed turn paired the Lumen handbook with the same saved IEA search in both arms. The release path executed normally through its evidence filters and verifiers. Search replies were served from disk and latency is turn wall time with cached acquisition.

| Turn | Route control → candidate | Calls | Provider input tokens | Provider output tokens | Wall time |
| --- | --- | ---: | ---: | ---: | ---: |
| Stable capital question | direct → direct | 1 → 1 | 1,468 → 1,317 | 114 → 114 | 1.440 → 1.120 s |
| Contextual Canberra population | web → web | 2 → 2 | 2,055 → 1,903 | 169 → 169 | 1.885 → 1.817 s |
| Lumen dates and IEA domain | combined → agent | 2 → 5 | 9,935 → 11,585 | 290 → 691 | 2.468 → 7.231 s |
| Total | 3/3 → 2/3 routing matches | 5 → 8 | 13,458 → 14,805 | 573 → 974 | 5.794 → 10.167 s |

Both arms answered Canberra without search, then correctly attributed the frozen 400,000 figure to the city rather than the ACT. Both follow-up answers used the same shorter contiguous quote. The first scorer required the entire sentence, so both follow-ups initially showed false failures. A replay of the stored results verified the exact quote, city URL and source date (2026-11-29) without additional calls. Both mixed answers established Lumen service in 2021 and the IEA founding in 1974 from the same local locator and IEA history page. The candidate routed through the general agent and stayed within `iea.org`. It spent three extra calls planning and verifying the two independent reads.

Router-only input fell from 4,564 to 4,090 tokens across the three turns (−10.4%). Total input increased 10.0% and the mixed turn took 2.93× as long. This is one paired sample per case and establishes an observed routing regression, with no general live latency estimate. OpenRouter billed $0.00938625 for 13 calls with complete usage metadata. The control was $0.004224 and the candidate was $0.00516225. No Tavily, Deepgram or Pi use. Raw calls, route replies and reviewed scores are saved under ignored `scratch/prompt-context/`.

## Saved trace sizing for evidence

Two completed artifact traces contained facts and citations in both the build goal and the separately persisted evidence. Manually preserving task intent and removing repeated facts from the goal saved 52 of 755 WordPiece proxy tokens (6.9%, 153 encoded bytes) for the reservoir and IEA brief, and 50 of 781 (6.4%, 139 bytes) for the generator brief. The full evidence remained in both requests. These are generation-input opportunities only. The separate factual audit still needs its original evidence, and the tested alternative requires distinguishing factual repetition from task requirements. Keep the existing handoff.

The web screen replayed serialized selector and synthesis requests from the saved IEA and standings packets. It compared the full retained text, a 2,400-character prefix per page, and up to four overlapping query-ranked windows per long page. The query windows cut the IEA founding request from 43,300 to 13,199 encoded bytes and from 9,290 to 2,771 WordPiece proxy tokens (−70.2%). The standings request went from 16,297 to 13,858 bytes and from 4,599 to 3,830 proxy tokens (−16.7%). Both projections preserved the four previously used IEA and standings spans. Both dropped all three independent late-page IEA spans needed for the emergency exercise lookup and the two-part stockholding answer. The full retained text preserved 7/7. Query window eligibility was scored with original source URLs and exact quotes. No model was called on these counterfactuals. Reject blanket clipping and overlap-only filtering for now.

**Consolidation.** Recommend `70c9ee0` for unavailable-tool filtering. Hold `5fbe2d5` because of the mixed-route regression. Preserve the current evidence payloads and all existing budgets.
