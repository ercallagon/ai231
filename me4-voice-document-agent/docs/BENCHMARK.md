# Round 12: gold-page budget and page images (2026-12-02; laptop, held-out ViDoRe, no official data)

Raw data is in ignored `scratch/bench-readiness/r12/`. The judge is crb's ViDoRe prompt with `openai/gpt-5-mini`, an approximate stand-in for the official judge.

**Gold-page budget: adopted on `main`.** Gold mode now uses 48,000 characters (`GOLD_CONTEXT_CHARS`); end-to-end mode stays at 24,000. crb sends every gold page, highest relevance first, so the 24k cut dropped supplied evidence.

| Held-out pack (all questions) | Gold contexts over 24k | Over 48k |
| --- | --- | --- |
| Pharma (364) | 15 | 0 |
| Finance (309) | 109 | 36 |
| Energy (308) | 28 | 8 |
| Physics (302) | 1 | 0 |

Round 11 measured +1 correct of 6 affected questions at 48k. The extra cost falls only on truncated contexts. This is not a verification relaxation, and Swift's own answers are unchanged.

**Page images for visual-content gold questions: screened, not promoted** (`experiments/benchmark/experiment_i.py`).
- *Why it was tested:* the adapter attaches an original page image only for visual wording or near-empty markdown. On held-out questions whose content type is Image, Infographic or Chart, that happens for 5 of 152 physics, 5 of 168 pharma and 0 of 80 energy questions. crb's ADAPTER.md allows gold mode to use `image_path`.
- *Picks:* fixed before any answer was seen. Four per pack from physics, pharma and energy, taken by stride over the visual-content questions whose first two gold pages have a PNG.

| Arm (n=12) | Correct | Partial | Missing | Calls | Tokens in / out | $ | p50 / max s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Text (committed) | 3 | 1 | 8 | 19 | 63.7k / 7.9k | 0.028 | 3.3 / 5.4 |
| Plus first two gold page images | 3 | 4 | 5 | 15 | 77.3k / 8.4k | 0.027 | 5.4 / 12.0 |

- *What changed:* images turned three abstentions into partial answers. They gained energy-309 (LNG 271 TWh over pipeline, from the chart) and lost pharma-221 (an abstention).
- *Decision:* only `Correct` scores in ViDoRe, so correctness is unchanged, latency is +2.1 s at the median and the arm is not promoted. It remains the first candidate for a CS-heavy pack if more evidence appears.
- *Spend:* answers $0.0549 (34 calls) plus judge $0.0058, $0.0608 in total under the shared ledger (ceiling $2.6773).

# Round 11: extract-then-synthesize and complete evidence (2026-12-02; laptop, held-out ViDoRe, no official data)

This ends the synthesis workstream for now. Raw data is in ignored `scratch/bench-readiness/r11/`. Judge: crb ViDoRe prompt with gpt-5-mini.

**Judge-explanation audit (offline; about 45 questions with partial labels).**

| What the "partial" label reflects | Questions |
| --- | --- |
| A whole side, entity or part the question asks for is missing (for example finance-89's Bank of America figures, finance-84's Citigroup) | about 8 |
| Items of a requested list are missing (GDUFA II elements, REMS guidance, default conditions) | about 17 |
| A reference-specific detail or wording preference ("stochastic recovery correlation model", "unit-of-use", network size) | about 19 |
| Factual error (wrong dates, misattributed series) | about 4 |

About half are genuinely missing required content.

**Extract-then-synthesize** (map-reduce in two calls, as in LangChain map-reduce, LlamaIndex tree-summarize and quote-first extraction; `experiment_h.py` arm `extract`).
1. Call 1 lists the question's parts and every relevant fact per part, each with an evidence ID and a verbatim quote.
2. Call 2 is production `grounded.answer`, guided by that fact sheet, over the same evidence with the same verifier.

| 8 recorded gold-page questions (Round 8) | Correct | Partial | Missing | Reference-token recall | Calls | Tokens in / out | $ | p50 / max s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Champion (recorded) | 4 | 4 | 0 | 0.54 | 9 | 31.9k / 4.6k | 0.015 | 2.0 / 4.3 |
| Extract then synthesize | 4 | 3 | 1 | 0.43 | 19 | 67.6k / 15.7k | 0.040 | 7.1 / 10.5 |

- **Rejected.** One gain, one loss, one refusal; lower coverage at 2.7x cost and 3.5x latency.
- For finance-89 the extraction missed Bank of America's figures because those pages never reached the model.

**Complete gold evidence** (same champion, 48k-character budget; the 6 Round 8 questions that lost gold pages at 24k).

| Budget | Correct | Partial | Missing | Incorrect | Tokens in | $ |
| --- | --- | --- | --- | --- | --- | --- |
| 24k (recorded) | 1 | 2 | 2 | 1 | 63.1k | 0.024 |
| 48k | 2 | 2 | 1 | 1 | 86.5k | 0.031 |

- finance-89 and finance-259 went from partial to correct once their dropped pages were visible.
- finance-274 went from correct to missing on a quote refusal.

**Combined with wider evidence: fresh end-to-end holdout.** 16 compare-contrast and open-ended questions at indices 2, 7, 12, ..., never used before. Ranked passages filling 48k against the champion's top 5 pages within 24k, same model, style and verifier.

| Arm (n=16) | Correct | Partial | Missing | Incorrect | Gold-page coverage | Calls | Tokens in / out | $ | p50 / max s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Champion | 1 | 5 | 7 | 3 | 46% | 23 | 94.0k / 12.9k | 0.043 | 2.9 / 7.0 |
| Passages filling 48k | 2 | 3 | 8 | 3 | 66% | 26 | 326.3k / 17.4k | 0.108 | 5.2 / 8.2 |

- **Not promoted.** +1 correct out of 16, with fewer partial and more missing, at 2.5x cost, 3.5x input tokens and +2.3 s median latency.
- Unsupported claims were unchanged (3 incorrect in each arm).

**Outcome and stop.** Across Rounds 8-11, these left fully correct synthesis answers within noise on matched questions:
- verification policy;
- claim-level checking;
- decomposition;
- wider evidence;
- stronger models;
- answer length;
- extract-then-synthesize;
- complete evidence.

The synthesis workstream is paused, with wider evidence still an unpromoted challenger. Round 11 cost $0.24 per the provider (generation $0.22, judging $0.02).

# Round 10: why answers are partial (2026-12-02; laptop, held-out ViDoRe, no official data)

Offline diagnosis of every recorded partial answer, then a 10-question screen of a longer answer style against recorded champion answers. Raw data is in ignored `scratch/bench-readiness/r10/`. Judge: crb ViDoRe prompt with gpt-5-mini; its explanations come from the judge caches.

**Effective production policy.** In-depth document questions (`__main__.in_depth`) take 8 retrieved passages and one `grounded.answer` call in `complete` style:
- an answer of at most 120 words;
- a hard 900-character refusal limit;
- six verbatim quotes;
- `max_tokens` 1200, which counts reasoning;
- at most two attempts.

The same text is shown and spoken.

**Diagnosis: 40 distinct partial answers (Flash Lite, `complete`, Rounds 7-9).** Each cause is measured as the share of the reference answer's content words missing from the answer that appear in the evidence shown.

| Cause | Answers |
| --- | --- |
| Model omission: the missing facts were in the evidence (≥60%) | 20 |
| Mixed: some missing facts absent from the evidence | 13 |
| Retrieval: the reference facts were mostly absent from the evidence (≤40% present) | 7 |
| Verification or length rejection | 0 (partial answers passed verification by definition) |
| Context construction | *Corrected in Round 11:* not 0. This diagnosis measured pages without the adapter's 24k budget, which drops whole gold pages for 13 of 60 recorded gold-page questions. |

- *Length:* answers had a median of 88 words against the references' 61. Only 8 of 40 reached 100 words.
- *Length refusals:* across 460 recorded Flash Lite runs, at most 6 refusals were invalid model responses, a category that includes length.
- *Judge explanations:* the answers name the main points but leave out further distinct items (another model, a second bank's figures, further guidance documents).

**Challenger: complexity-adaptive complete synthesis** (`experiments/benchmark/experiment_h.py`, arm `thorough`). One call with identical gold pages, the same model and verifier.
- Work out each part of the question.
- Give every distinct supported point for each part.
- Use about 60 words for a single part and up to 220 for several, with up to 8 quotes.

| Style (10 questions, every third of Round 8's) | Correct | Partial | Missing | Words (median) | Tokens in / out | $ | p50 / max s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `complete`, champion (recorded Round 8) | 5 | 4 | 1 | 72 | 35.1k / 6.2k | 0.018 | 2.0 / 4.5 |
| `thorough` | 5 | 4 | 1 | 57 | 36.0k / 7.7k | 0.021 | 2.4 / 8.1 |

- Every label was unchanged. The model wrote shorter answers despite the extra room.
- The 120-word voice-oriented limit is not what makes answers partial. The model selects a subset of the supported points whatever its allowance.
- Wider evidence is not retested; the condition, a synthesis gain, was not met. It stays an unpromoted challenger (Round 9: synthesis coverage 36% to 57% offline).

**Outcome.** No promotion. Round 10 cost $0.03 per the provider (generation $0.021, judging $0.007).

# Round 9: wider evidence and stronger generators (2026-12-02; laptop, held-out ViDoRe, no official data)

Offline retrieval first, then 10-question screens against recorded champion answers, so no baseline was re-run. Raw data is in ignored `scratch/bench-readiness/r9/`. The judge was crb's ViDoRe prompt with gpt-5-mini, used only for answered replies (an abstention scores Missing at no cost).

**Evidence selection (offline, deterministic, 240 held-out questions, one retrieval each).** Each cell gives gold-page coverage / gold-answer token recall, then the mean characters sent.

| Policy | Synthesis (113) | Other types (127) |
| --- | --- | --- |
| Benchmark adapter: top 5 pages, 24k budget | 35.8% / 56.0%, 10.9k | 52.8% / 69.6%, 14.3k |
| Production in-depth: top 8 passages | 44.1% / 60.7%, 13.1k | n/a |
| Top 16 passages | 53.5% / 70.9%, 26.4k | n/a |
| Ranked passages filling 24k | 56.9% / 72.3%, 24.0k | 67.5% / 74.5%, 24.0k |
| Ranked passages filling 48k | 63.9% / 78.3%, 45.6k | 77.2% / 80.4%, 45.8k |

Short pages leave the 5-page adapter using under half its budget.

**Wider evidence (10 of Round 7's fresh end-to-end questions; Gemini 3.1 Flash Lite; production `complete` style).** The champion answers are the recorded Round 7 ones.

| Evidence | Gold coverage | Correct | Partial | Missing | Incorrect | Tokens in / out | $ | p50 s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Champion: top 5 pages (recorded) | 59% | 3 | 3 | 3 | 1 | 57.7k / 6.0k | 0.023 | 2.9 |
| Passages filling 24k | 81% | 3 | 3 | 4 | 0 | 105.0k / 7.1k | 0.037 | 3.0 |

- No correctness gain for +58% cost, so the change is not expanded or promoted.
- The new refusals were verifier refusals, not missing evidence.

**Stronger generators (10 of Round 8's gold-page synthesis questions, every third; production `complete` style and verifier).** The champion is Round 8's recorded run.

| Model ($/M in, out) | Verified correct | Unverified draft correct | Tokens in / out | $ | p50 / max s |
| --- | --- | --- | --- | --- | --- |
| **Gemini 3.1 Flash Lite (0.25, 1.50), champion** | **5** (1 missing) | 6 (Round 8 unfiltered) | 35.1k / 6.2k | 0.018 | 2.0 / 4.5 |
| Gemini 3.8 Flash (0.825, 4.125) | 4 (5 missing) | 6 | 40.4k / 6.0k | 0.053 | 6.4 / 10.7 |
| Claude Haiku 5.5 (0.10, 0.50) | 2 (5 missing) | 4 | 64.5k / 8.0k | 0.011 | 4.2 / 12.4 |
| DeepSeek V4 Flash via DeepInfra (0.09, 0.18; text only) | 2 (7 missing) | 4 | 48.9k / 17.4k | 0.008 | 22.9 / 32.4 |

- No stronger model beats the champion, verified or unverified, so the screen is not expanded.
- DeepSeek has no first-party endpoint on OpenRouter.

**Verifier finding (offline, free).** Correct drafts from the stronger models were refused as `unsupported_figure` for:
- list markers "(1)…(5)";
- label numbers: "Phase 3", "Level 3", "section 351(k)(4)";
- date parts.

Round 7's branch covers only the dates. These refusals hit verbose models, and the champion's model gains nothing from them, so this is recorded as a candidate, not built.

**Outcome.** No promotion; production is unchanged. Round 9 cost $0.125 per the provider (generation $0.106, judging $0.022 per the ledger). A DeepSeek route error was refused at no cost.

**Next highest-impact action: answer completeness against long reference answers.** Across Rounds 8 and 9, verification, evidence width and model strength each left correct answers unchanged on matched questions. Partial answers are the largest remaining loss. A free first step: measure gold-answer token recall of the recorded partial answers against their evidence. That shows whether the omitted facts were in front of the model (a synthesis, length or format limit, such as `complete` style's 120 words) or absent (retrieval).

# Round 8: synthesis review and matched challengers (2026-12-02; laptop, held-out ViDoRe, no official data)

A focused review of mature approaches to Round 7's synthesis weakness, then the cheapest decisive tests. Raw data is in ignored `scratch/bench-readiness/r8/`. The judge was crb's ViDoRe prompt with gpt-5-mini. Fresh picks were compare-contrast and open-ended questions at indices 4, 9, 14, ... (15 per pack, none used before). Generator: Gemini 3.1 Flash Lite.

**Literature screen.**

| Approach (source) | Verdict here |
| --- | --- |
| Long context over RAG and Self-Route ([Li et al., EMNLP 2024](https://arxiv.org/abs/2407.16833); [2501.01880](https://arxiv.org/pdf/2501.01880)) | Long context wins when resourced; RAG wins on cost. Already measured: 8 pages answered nothing more (Round 4), and production already uses 8 passages for in-depth questions. Not repeated. |
| Claim-level citation and verification ([ALCE](https://arxiv.org/pdf/2305.14627), [LongCite](https://arxiv.org/pdf/2408.04568), [VeriCite](https://arxiv.org/pdf/2510.11394), [G-Cite vs P-Cite](https://arxiv.org/html/2509.21557v1)) | Tested as Experiment H; rejected (below). |
| Query decomposition with per-part retrieval ([2507.00355](https://arxiv.org/html/2507.00355v1); mixed in [2606.05658](https://arxiv.org/pdf/2606.05658)) | Tested for retrieval; rejected (below). |
| IRCoT, RAPTOR, HippoRAG ([IndexRAG comparison](https://arxiv.org/pdf/2603.16415); RAPTOR weak at corpus scale, [2605.00529](https://arxiv.org/pdf/2605.00529)) | Iterative or graph indexing: extra model calls per page or per hop. Not run; the cheaper decomposition test showed no recall gain. |
| Reranking, late interaction, visual retrievers ([ViDoRe V3](https://arxiv.org/abs/2601.08620)) | ViDoRe V3 reports gains from textual reranking and late interaction. Already measured or screened for the Pi: MiniLM rerank hurt finance tables; ColBERT, ColPali and contextual retrieval exceed Pi memory or ingestion budgets (round 2 table). Not repeated. |

**Experiment H: claim-level verification** (`experiments/benchmark/experiment_h.py`; gold pages, so retrieval is excluded).
- *Challenger:* the answer as up to ten standalone claims, each with its own quote, checked one by one by the production verifier. Unverified claims are dropped; the challenger abstains only when none verify.
- *Unfiltered:* the same claims with no check, a free no-verification ceiling.

| Arm (n=30) | Correct | Partial | Missing | Incorrect | $ / 30 | Median s |
| --- | --- | --- | --- | --- | --- | --- |
| Champion: `complete` style, committed verifier | **12** | 7 | 9 | 2 | 0.071 | 3.0 |
| Claim-level verification | 8 | 15 | 4 | 3 | 0.057 | 2.5 |
| Claims unfiltered (no verification) | 12 | 11 | 3 | 4 | — | — |

- **Rejected.** Dropping the 41 of 135 claims that failed (31 inexact quotes) turned answers into partial ones.
- **Verification is not the binding constraint on synthesis.** The champion equals the no-verification ceiling (12 of 30) with half its incorrect answers.
- **Compare-contrast is 5 of 14 correct on gold pages**, not 0. Round 7's 0/30 was about 8 questions.

**Retrieval completeness** (113 synthesis questions, local and free except decomposition at $0.03). Each cell is the mean share of gold pages retrieved, with the share of questions that got at least one gold page in brackets.

| Ranking | Top 5 | Top 8 |
| --- | --- | --- |
| Swift hybrid (current) | 35.8% (70%) | 44.1% (79%) |
| Decomposed into ≤3 sub-queries, merged round-robin | 35.4% (74%) | 41.3% (79%) |

- Other question types reach 53% at 5. Many synthesis questions have 8-25 gold pages, so a 5-8 page budget cannot hold them.
- Decomposition is rejected.

**Outcome.** No challenger was promoted, and production code is unchanged.

**Next highest-impact action: completeness of multi-page synthesis within a fixed budget.** Partial answers (7 of 30) and missing gold pages are now the losses, not verification. The one untested lever is a stronger generator for in-depth questions only, on the champion's verifier. Round 6 tested stronger models only on mixed questions in short style. Run a matched 30-question test after a credit top-up (about $0.15).

**Spend.** Round 8 used $0.22 of OpenRouter per the provider (generation, decomposition and judging). The account balance is about $0.88 of $5.00.

# Round 7: general verification and answer quality (2026-12-02; laptop, held-out ViDoRe, no official data)

At the owner's direction, benchmark-oriented experimentation stopped and the findings were applied to Swift's own verifier and written-answer path, `grounded.answer` in `complete` style, which the dashboard and voice document answers use. Raw data is in ignored `scratch/bench-readiness/r7/`. The judge was crb's ViDoRe prompt with gpt-5-mini; labels are approximate.

**Diagnosis.** Production's written style was re-run on the 60 round-6 questions with full replies recorded, then replayed offline against the page text.
- *Gold pages:* 14 of 30 refused.
- *End to end:* 17 of 30 refused.
- *False refusals:*
  - a day or year of a date restated from the cited page but not quoted (about 14 of 22 figure refusals);
  - OCR-damaged source words that the model quoted correctly ("withdrawa", "managec");
  - exact quotes over the 400-character limit (402-538 characters).
- *Correct refusals:* a table row paired with values not on the page, scans too damaged to repair, and an OCR "$" read as "5" next to a figure.

**Corrections and result.** See DECISIONS, "General verification before benchmark scoring".
- *Offline replay:* 11 refused answers recovered; 0 accepted answers lost.
- *Matched live run on 60 fresh questions:* correct 18 → 17, missing 25 → 22, incorrect 2 → 6. The new rules admitted 4 answers (1 correct, 2 partial, 1 incorrect, the last for its comparison, not an admitted figure).
- *Outcome:* safe but not a substantial gain, so the corrections are kept on branch `codex/verifier-false-rejections` and not promoted.

**Failure origin on the 120 fresh judgments (both verifiers).**

| Source of loss | Evidence |
| --- | --- |
| Retrieval | A gold page was in the top 5 for 27 of 30 end-to-end questions, but only 52% of each question's gold pages were retrieved. All correct end-to-end answers had a gold page. |
| Synthesis | Compare-contrast **0/30** judgments correct; open-ended 8/36; enumerative 3/10. Extractive 11/22, numerical 5/8, boolean 5/8. *Corrected in Round 8:* the 30 compare-contrast judgments covered about 8 distinct questions, run 4 times each. |
| Visual content | Chart 9/20, image 4/16, infographic 4/24 against text 35/118 correct. The ViDoRe markdown already transcribes these, so captions and page images are not the next lever on this data. No caption or vision spend. |
| Generator | Round 6: Gemini 3.5 Flash Lite and 3.8 Flash abstained more under strict verification (3.8 Flash 30% gold at 2.3x cost). |
| Judged incorrect | 5 of 6 were accepted by the committed verifier too: grounded quotes that answer a narrower question than the gold, or a gold figure absent from its page (finance-11, $545M). |

**Next highest-impact weakness (superseded by Round 8): multi-part synthesis** (compare-contrast and open-ended, 55% of judgments, 8 of 66 correct). The `complete` style must quote every claim within six quotes. Multi-page answers draw on several pages that are only half retrieved. A bounded next experiment:
1. Plan the parts the question asks for.
2. Retrieve per part (both sides of a comparison).
3. Answer each part with its own verified quotes.
4. Compose.

Measure it on fresh compare-contrast and open-ended questions against the committed path, with the unsupported-claim count tracked.

**Spend.** Round 7 used $0.38 of OpenRouter per the provider, plus about $0.15 of judging. The account balance is about $1.1 of $5.00.

# Round 6: 1.3.6 readiness and answer policy (2026-12-02)

**Contract.** me4-rag-bench is unchanged since `eef79dd`. ViDoRe gold and end-to-end accuracy count only `Correct`. CRAG truthfulness is +1 accurate, 0 missing and -1 hallucinated (METHOD.md). Published rows: gold 70.4-86.5% correct and end to end 55.7-86.5% (Gemini 3 Pro, GPT-5.2 and others).

**Experiment G** (`experiments/benchmark/experiment_g.py`; raw data in ignored `scratch/bench-readiness/r6/`). Picks were fixed before any answer was seen and were never used in an earlier round: ho_pharma and ho_finance indices 3, 13, ... for gold and 8, 18, ... for end to end, 15 of each per pack. The judge was crb's own ViDoRe prompt with `openai/gpt-5-mini`, a cheaper stand-in for the official gpt-5.2, so the result is labelled approximate. Judge variance was about ±2 questions per arm.

| Gold pages (n=30) | Correct | Partial | Missing | Incorrect | $/answer | p50 / p90 s |
| --- | --- | --- | --- | --- | --- | --- |
| Champion: short, verified, 3.1 Flash Lite | 37-40% | 5-6 | 10 | 3 | 0.0015 | 1.3 / 3.7 |
| Complete, verified | 43% | 5-7 | 9 | 1-3 | 0.0022 | 2.2 / 5.0 |
| Complete, best-effort | 50% | 9 | 1 | 5 | same calls | same |
| **Complete, guided, best-effort (adopted)** | **53%** | 8 | 2 | 4 | 0.0023 | 2.5 / 6.9 |
| 3.5 Flash Lite, complete: verified / best-effort | 40% / 47% | | 13 / 8 | | 0.0019 | 1.2 / 3.2 |
| 3.8 Flash, complete: verified / best-effort | 30% / 47% | | 15 / 7 | | 0.0052 | 4.5 / 11.0 |

| End to end (n=30; Swift's hybrid ranking, top 5; a gold page was in the top 5 for 20 of 30) | Correct | Missing | $/answer | p50 / p90 s |
| --- | --- | --- | --- | --- |
| Champion: short, verified | **17%** | 15 | 0.0020 | 1.6 / 4.0 |
| **Complete, best-effort (adopted)** | **47%** | 5 | 0.0025 | 1.9 / 4.9 |

**Outcome.** The score-aware policy is evidence only: it stays on branch `codex/bench-answer-policy-experiment` and is not released (DECISIONS). A larger generator does not help while strict verification binds.

**Other readiness checks**

- **Installed 1.3.6 on the Pi** (`2dcc543e5eb3`, Pi 5, 4 GB). crb `eef79dd` and the dev packs were installed in `~/benchmarks` (174 MB). The installed adapter ran under a 2 GB transient unit against a loopback mock model at $0. `crb check --smoke --no-judge`: 10/10 checks. `crb run --smoke --no-judge`: 30/30, 0 errors, hybrid retrieval, adapter peak 315 MiB, 52.9 °C, not throttled. This is protocol evidence only.
- **Defect fixed on `main`:** `/health` reported the version of the Git checkout around the release (`7e9329f60be0`). It now reads the release's `RELEASE` file.
- **Page ids, original images, CRAG isolation, streaming and the proxy** are unchanged from round 5.
- **Captions:** still off. ViDoRe pages all have markdown. The held-out packs have almost no PNGs (122 of 2,313 pharma pages), so a caption or page-image challenger cannot be tested locally without fetching images. Published page-image rows gain on CS (gold 86.5 against 80.9) but not on HR (71.1 against 72.3). This is the next accuracy candidate after the policy.
- **Not verified:** Pi ingest time for the full HR and CS packs (estimated 23-32 minutes against 60), real-model answers on the Pi, and the official judge.

**Spend and projection.** Round 6 used $0.735 of OpenRouter, as reported by the provider. The account holds $5.00 of credits, of which $3.33 is used, leaving **$1.67**. The key's own $100 limit does not apply first. Projection for the adopted configuration: 400 ViDoRe answers × $0.0024 plus 400 CRAG answers × $0.0014 ≈ **$1.5 for the system (range $1.3-2.0)**. Judges cost about $1.9 on the class judge key (`CRB_JUDGE_KEY`, not present here), or about $3.4 in total on one account. Retrieval and captions cost $0. A top-up is needed before the official run.

# Class RAG benchmark readiness (2026-11-28; laptop only, Pi offline, nothing deployed)

Swift runs the class benchmark [me4-rag-bench](https://github.com/airimonda/me4-rag-bench) through a thin HTTP adapter, `src/me4_voice/bench_adapter.py`. It reuses Swift's own components and adds no separate RAG engine. All evidence below is from the laptop (x86_64 WSL2). Every Pi number is an estimate until the Pi gates pass.

| Item | Value |
| --- | --- |
| Benchmark revision | `eef79dd7a35edd1df27b7f8884e28c5a8e9754fc` (crb 0.1.0), cloned read-only at `~/benchmarks/me4-rag-bench`; its 74 tests pass (2 skipped) |
| Swift base | Baseline 3+ `5d4d36a` (release candidate `e1bff4cbf355`), preserved unchanged |
| Branch | `codex/me4-bench-readiness`, worktree `~/worktrees/me4-bench` (local only, not pushed) |
| Commits | Round 1 (reference candidate `f11262f`, tag `me4-bench-readiness-rc-f11262f91413`): `a88ddf0` adapter and tests; `0bc8461` ingest deadline; `d250ee2` cumulative spend ledger; `79fbbd3` pruning threshold; `7e55513` table-row quotes and rejection details; `269d4df` punctuation and retry feedback. Round 2: `b92cbc1` pinned retrieval mode; `107aea3` elided quotes; `5c147b4` score-fusion hybrid; `42067e7` opt-in reply recording. Round 3: `4cccb4b` token cap, text pages listed as images, qualifier-safe and wrap-aware elisions |
| Regression | Full suite with assets at `4cccb4b` (round 3): 361 passed, 1 skipped, 188 subtests, 180 s, 491 MiB peak RSS, 0 non-loopback connections. At `42067e7`: 357 passed, 1 skipped. Baseline 3+: 335 passed |
| Deployment candidate | `swift-me4-95789df6cbc1-aarch64.tar.gz` (round 3; code only on the deployed `57e7ecf065f2`; requirements unchanged), SHA-256 `23405c08d72575e8c8458c7c130fb03f853dc5ed3ecad573139519f8a574ef2c`, in ignored `scratch/bench-readiness/release/`; extracted checksums and 39 focused tests pass from the bundle. Earlier candidates, kept: round 2 `swift-me4-f5211d82c3da-aarch64.tar.gz` (`e07c7cc8…8cfb`, tag `me4-bench-readiness-rc-f5211d82c3da`) and round 1 `swift-me4-f11262f91413-aarch64.tar.gz` (`ba106fd2…a5b5`) |
| Evidence | Ignored `scratch/bench-readiness/` (scripts, results, logs). Benchmark runs are in `~/benchmarks/runs/`; the spend ledger is `~/benchmarks/spend/` |

## Readiness matrix

The matrix uses these labels:
- **met**: verified on the laptop;
- **met (mock)**: verified with offline doubles;
- **Pi**: needs the Pi;
- **official**: needs the class run.

| Requirement (ADAPTER.md, METHOD.md, GUIDE.md) | Swift implementation | Status |
| --- | --- | --- |
| `GET /health` returns name and version | `swift-me4` plus a 12-hex commit and the model | met (crb check) |
| `POST /ingest {collection, dir}` returns `{ok, pages}` when ready, within 3,600 s | Progressive ingest into one SQLite index per collection and source folder: native text, then OCR, then local BGE. Each page's `.md` is its text, and its `.png` is kept as the original image (OCRed only when the markdown is empty). A repeated ingest resumes in 2–4 s. By the deadline (default 3,300 s), it replies `complete: false, retrieval: lexical` while vectors finish in the background. The collection stays pinned to FTS5 for every question until its next `/ingest`, so the scored ranking never changes mid-run; `/ingest` and `/health` declare the mode. | met (mock); Pi duration unverified |
| Page ids `<doc_id>__p<n>` | Passage path stem, so no mapping table is needed | met |
| `POST /retrieve` returns at most k distinct page ids, best first, within 30 s | Swift's hybrid ranking: normalised BGE cosine and FTS5 bm25 combined with equal weight over each ranking's top 100 passages, BGE's query instruction, heading matches by reciprocal rank. Taken at depth max(3k, 24), mapped to pages and deduplicated. Unknown collection: `{"pages": []}`. No model call at query time. | met (laptop p50 118–157 ms, p90 under 200 ms) |
| Collection isolation | Separate database and source folder per collection | met (mock) |
| `/answer` mode `e2e` | Top 5 pages from the collection's own ranking, with full page markdown (8,000 characters per page, 24,000 total), then a verified short answer | met (dev and held-out) |
| `/answer` mode `gold` (no search) | Only the supplied `context` pages; the index is never touched. `image_path` None is accepted (the preflight probe). | met (mock, dev smoke) |
| `/answer` mode `web` (5 HTML files and `query_time` only) | stdlib HTML text extraction (scripts, styles and head dropped; table cells kept apart), 1,500-character chunks, and Swift's lexical ranking in a throwaway in-memory index (top 8). Page name, URL and last-modified date label each passage, and `query_time` is in the prompt. No Tavily and no internet: a test fails if `research.search` is called. | met (mock, dev smoke) |
| CRAG: "I don't know" and "invalid question" | Abstention returns "I don't know". "invalid question" is allowed only in web mode, only when the model flags a false premise. crb scores "invalid question" on a valid question as −1, so the premise prompt is conservative. | met (mock); untested on real CRAG |
| Short answers, citations | `grounded.py`: a phrase answer plus 1–4 verbatim quotes by evidence ID. A quote may mark skipped words or table cells with "..." only when every piece occurs, in order, on one source line (one paragraph or table row), with bounded skips that never hide a negation or a qualifier (may, if, up to, approximately, …). A sentence hard-wrapped across lines counts as one line; table rows and list items never combine. A text page listed as an image is ignored and never grants pixel support. Every figure must appear in a quote (an accounting "(27)" also supports −27) or the question, or be the exact result of a stated calculation over quoted operands. A pixel reading must name an attached original image. One correction is allowed; otherwise it abstains. `cited` lists the page ids of the quotes and images; `[]` in web mode. | met |
| Streaming (SSE `delta`, then `done`) | Genuine SSE, but the answer is released as one delta only after verification (Swift's verified-before-spoken rule). TTFT equals total answer time; crb scores this the same as JSON. Laptop dev smoke: TTFT p50 1.47 s, p90 1.99 s. | met; streaming the answer itself is a deliberate non-goal |
| Token proxy `http://127.0.0.1:8790/v1` | `ME4_OPENROUTER_BASE` redirects every OpenRouter call (`openrouter.endpoint()`). Plain HTTP is accepted only on loopback; credentials in the URL are refused. | met: 22/22 smoke calls in `proxy.jsonl`, cost equal to the adapter ledger; round 2 re-checked with a mock upstream (22/22, $0) |
| Resume (`crb run --resume`) | crb skips answered questions. Re-ingest reuses the index (2–4 s). | met (re-ingest); resume itself not exercised |
| Report and preflight | `crb check --smoke`: 0 failed (vcgencmd WARN on the laptop). `crb run --smoke --no-judge` completed 30/30 with 0 errors: live at `269d4df`, and at `42067e7` against a mock upstream (`CRB_UPSTREAM`; no model, $0), nDCG@10 81.7 → 83.3. | met (live round 1; mock round 2) |
| Bounded spend | `ME4_BENCH_BUDGET_USD` with a shared `ME4_BENCH_LEDGER` re-read before each answer; each answer is admitted only if spent + $0.005 ≤ ceiling | met (mock) |
| Integrity | No class-v1 questions, answers, qrels or judge output were used. Tuning used only crb's dev packs and independent ViDoRe V3 packs (pharmaceuticals, finance_en, energy). The evaluator, sampling and metrics are untouched. | met |
| ARM64, dependencies, storage | The adapter uses only the stdlib plus existing Swift dependencies (FastEmbed and numpy, already on the Pi). Import costs 0.12 s and 28 MiB. crb needs its own venv (`requests`; `pyarrow` to build packs). Indexes are 13–26 MiB per 2.2k–2.9k-page pack. | met on paper; Pi |
| Ingest time on the Pi | Laptop: 2,313 pages in 592 s; 2,942 in 961 s; 2,225 in 758 s (2 BGE threads; 4 threads were not faster). Pi estimate: HR about 23 min, CS about 32 min, against a 60 min limit. | Pi |
| Official run | Not run. `--official` and `--full` were never used. | official |

## Changes and why

1. **Retrieval depth.** `index.retrieve`, `progressive.retrieve_dense` and `retrieve_evidence` take a `limit`. The default of 6 is unchanged for every existing caller.
2. **Ingest filter.** `progressive.ingest(include=)` lets the adapter skip each page's PNG when its markdown has text. This avoids indexing a page twice (OCR text plus markdown) and avoids hours of Pi OCR.
3. **Proxy routing.** `openrouter.endpoint()` reads `ME4_OPENROUTER_BASE`.
4. **Short verified answers.** `grounded.py` supplies short verified answers (see the matrix). Swift's existing cited answers are verbatim quotes; that path is unchanged.
5. **Common-word pruning only above 20,000 passages** (was 1,000). On the held-out packs, dropping words found in more than 5% of passages removed topical words:

   | Pack | Production nDCG@10 | Unpruned nDCG@10 |
   | --- | --- | --- |
   | Finance | 41.3 | 50.9 |
   | Pharma | 55.2 | 56.7 |
   | Energy | 21.0 | 25.2 |

   The extra cost is about 10 ms per query (pharma lexical p50 13 → 23 ms). The 71k-passage site keeps its latency fix, and site-24 (659 passages) is unchanged.
6. **Table-row quotes.** Quote matching ignores markdown table and emphasis marks, typographic quotes and dashes, and sentence punctuation at word ends. Words and figures must still match exactly. Finance pages are mostly `| cell |` tables, so 3 of 12 held-out answers had failed verification. Misread figures, skipped cells, ellipses and corrected source text are still refused, as checked offline against the recorded rejections.
7. **Rejection details.** The retry feedback names the rejected quote, and every rejection's reason and quote are kept in the usage ledger.
8. **Ingest deadline** and an optional `ME4_BGE_THREADS` setting.

## Evidence (laptop)

### Dev packs (`crb fetch --dev`; synthetic, 12 pages, 8 + 6 questions; no judge)

`runs/0000000/20261128-100553`:
- **Retrieval:** nDCG@10 81.7, recall@10 100.
- **Gold:** 8/8 answered, all matching the reference by inspection.
- **e2e:** 7/8 answered. dv-4 said "Dock D" (the future dock, wrong). dv-8 abstained, because its second gold page ranked 6th.
- **CRAG:** answered dc-1 and dc-6. Abstained on dc-2 to dc-5, whose synthetic pages say only "Fact: X." without the subject, or nothing at all (see benchmark observations).
- **Cost and speed:** $0.0178 for 22 calls (proxy = ledger); TTFT p90 1.99 s; adapter RSS max 441 MiB.

### Held-out page retrieval (crb's metric code; no model calls; final code)

Independent ViDoRe V3 packs that are not in the class benchmark, built in crb's page layout by `scratch/bench-readiness/heldout_pack.py`:

| Pack (pages, English questions) | Swift nDCG@10 / recall@10 | crb reference BM25 | Swift p50 / p95 |
| --- | --- | --- | --- |
| Pharmaceuticals (2,313, 364) | **56.7** / 63.0 | 55.9 / 61.4 | 56 / 108 ms |
| Finance (2,942, 309) | 50.9 / 57.3 | **53.1** / 57.7 | 94 / 149 ms |
| Energy: French documents, English questions (2,225, 308) | **25.2** / 32.4 | 16.4 / 21.3 | 66 / 113 ms |

Pharma and energy were used to choose the change; finance confirmed it. Before the pruning change, Swift's means were 39.2 overall and 48.3 on the English packs. After it, Swift averages 44.3 overall and 53.8 on the English packs, against 41.8 and 54.5 for BM25. Dense BGE-small is the weak component on English (finance dense alone: 36.9). On English the hybrid is at parity with BM25; its advantage is cross-lingual.

### Held-out end-to-end answers (live; 12 fixed picks, indices 0, 5, … 25 of pharma and finance)

These were judged by my own reading against the gold answers, not by the class judge.

| | Baseline 3+ `ask` (its own code) | Benchmark adapter |
| --- | --- | --- |
| Answered | 8/12 | 7/12 (one recovered by the image-ID fix in a labelled re-run of the 5 verification failures) |
| Clearly wrong | 1 (finance-20: a generic strategy sentence instead of the allocation) | 0 |
| Form | verbatim quote fragments, often long table rows | short phrases ("1962", "Yes, …") |

The remaining adapter abstentions are honest:
- 4 quotes failed verification for real reasons: a misread 493 → 49, stitched table cells, an ellipsis, and model-corrected source text;
- 1 was insufficient evidence.

The source text of finance-15 (`citigroup_2024__p108`) is scrambled in the dataset's markdown, which no verbatim check can pass.

## Round 2: benchmark-driven optimisation (after `f11262f`; laptop, no paid inference)

### Retrieval diagnosis (stored vectors, crb's metric code; `diagnose*.json`, `lexical-*.json`)

| Component (nDCG@10 / recall@100) | Pharmaceuticals | Finance | Energy (French pages) |
| --- | --- | --- | --- |
| FTS5 bm25 alone | 56.2 / 83.3 | 52.2 / 88.6 | 17.8 / 56.4 |
| BGE alone, as queried in production (no instruction) | 50.3 / 83.1 | 36.9 / 70.8 | 22.1 / 56.8 |
| BGE alone with its query instruction | 53.0 / 84.9 | 37.4 / 71.3 | 24.1 / 60.2 |
| Production hybrid at `f11262f` (RRF over 30 candidates) | 56.7 / — | 50.9 / — | 25.2 / — |
| Hybrid recall@100 (any fusion) | about 88 | about 88 | about 67 |

Root causes:
- **Ranking, not candidate generation (English).** Relevant pages are in the top 100 for about 88% of English questions, but production keeps only 30 candidates per list and fuses by rank, so a strong match in one list counts no more than a weak one. Energy also misses a third of its relevant pages in the top 100: cross-lingual matching is the limit there.
- **The dense component is weak on English.** BGE-small alone trails FTS5 by 3 points on pharma and 15 on finance. Its documented retrieval instruction was missing (worth 0.5–2.7 points on its own).
- **Long pages are truncated for BGE.** 81% of finance and 78% of energy pages exceed 512 tokens (median 826 and 901), so BGE sees the first part of the page only. Table pipes spend part of that window.
- **Lexical variants don't help.** Porter stemming: finance −1.3, pharma +0.8, energy +3.4. Pruning was already fixed in round 1.

### Changes adopted

1. **Score fusion** (`progressive.retrieve_dense`, `5c147b4`): a convex combination of min-max-normalised BGE cosine and FTS5 bm25, equal weight (untuned), over each ranking's top 100 passages, with BGE's query instruction. Heading matches still fuse by reciprocal rank, as in FTS-only retrieval. Stored vectors are unchanged, so no re-embedding is needed and the change applies to every existing index, including Swift's own document answers. Basis: Bruch et al., "An Analysis of Fusion Functions for Hybrid Retrieval" (ACM TOIS 2023), which finds convex combination at least as good as RRF; the BGE v1.5 model card for the instruction.
2. **Pinned retrieval mode** (`b92cbc1`): a collection whose ingest hits the deadline is pinned to FTS5 until its next `/ingest`, instead of switching to the hybrid when vectors land mid-run.
3. **Verifiable elided quotes** (`107aea3`): see the matrix. This replaces the old retry advice to quote a row label and a value separately, which tied neither to a row.
4. **Opt-in reply recording** (`42067e7`): `ME4_BENCH_REPLIES` keeps each parsed reply with its evidence IDs, so verification changes can be replayed offline (`scratch/bench-readiness/replay.py`). It is for development and held-out runs only, never class-v1.

### Results (held-out ViDoRe V3, crb's metric code, through the adapter's `ranked_pages`)

| Pack | `f11262f` nDCG@10 / recall@10 | Round 2 nDCG@10 / recall@10 | crb BM25 | Round 2 latency p50 / p90 |
| --- | --- | --- | --- | --- |
| Pharmaceuticals | 56.7 / 63.0 | **58.9** / 64.6 | 55.9 / 61.4 | 118 / 169 ms |
| Finance | 50.9 / 57.3 | **53.0** / 59.0 | 53.1 / 57.7 | 157 / 198 ms |
| Energy | 25.2 / 32.4 | **28.0** / 34.1 | 16.4 / 21.3 | 125 / 178 ms |

Swift now leads BM25 on pharma (+3.0) and energy (+11.6), and is level on finance (−0.1). The fusion cost is about 20 ms per question on the laptop. On a synthetic 74.5k-passage index, the deeper lexical list costs 14 ms more (p50 63 → 77 ms), so the large-site latency fix holds. Fusion weight sensitivity, finance: 0.4 gives 54.6, 0.5 gives 53.0, 0.6 gives 48.9; pharma and energy vary by under 1 point between 0.4 and 0.6 except energy at 0.4 (25.9). The weight stays at the a-priori 0.5, not the best held-out value.

Evidence that reaches the e2e answer call (top 5 pages within the 24,000-character budget; `e2e-coverage.txt`):

| Pack | Any gold page shown, `f11262f` → round 2 | All gold pages shown |
| --- | --- | --- |
| Pharmaceuticals | 83.8% → 84.9% | 35.4% → 35.2% |
| Finance | 80.3% → 82.8% | 25.6% → 28.8% |
| Energy | 40.9% → 42.9% | 15.9% → 16.2% |

On English packs, about 5 in 6 questions already show the model a gold page, so the 7/12 answer rate is mostly a verification and reasoning limit. Multi-page completeness is the weak point: 8 pages would show any gold page for 88–91%, at about 60% more prompt tokens per e2e answer. That needs a paid A/B (below).

### Answer coverage: recorded rejections, re-checked offline

| Held-out case | Rejected quote | Cause | Round 2 |
| --- | --- | --- | --- |
| pharma-15 (`CDER_SEND…__p5`) | "… IND NDA/BLA 49 151 46" | misread figure: the page says 493 | still refused (correct) |
| finance-0 (`jpmorgan_chase_2024__p41`) | "Third quarter 6,361 October 1,345 …" | row label and cells with other cells skipped, unmarked | accepted if marked: "Third quarter ... 6,361" (same row only) |
| finance-15 (`citigroup_2024__p108`) | "… driven by higher funding costs in …" | the dataset's text is scrambled; the model unscrambled it | still refused (correct) |
| finance-25 (`bank_of_america_2024__p16`) | "Widening regional conflicts... could result …" | faithful elision | accepted |
| finance-25, second quote | "… including responses by the U.S." | sentence punctuation | accepted since `269d4df` |

Two of the four remaining verification failures (finance-0 and finance-25) are faithful quotes that the old verifier could not express; the other three are correctly refused. Whether the model uses "..." as instructed needs the paid re-run below; the earlier replies were not recorded, so the full answers can't be replayed.

### Latency

| Stage (laptop dev smoke, proxy log) | Prompt tokens p50 | Completion tokens p50 | Latency p50 / max |
| --- | --- | --- | --- |
| Gold | 1,334 | 205 | 1.59 / 2.02 s |
| e2e | 2,688 | 236 | 1.57 / 2.50 s |
| CRAG | 696 | 165 | 1.09 / 1.33 s |

The `answer` field is the last 1–64 (median about 25) of about 200 output tokens; the rest is low-effort reasoning and quotes, at roughly 200 tokens/s. Streaming the answer after the quotes verify would save about 0.1–0.3 s, while an answer whose figure later fails could not be retracted. The verified single delta stays. The levers that matter:
- **Fewer corrections.** A rejected first reply doubles the time: held-out answers took 1.6–2.9 s at the first attempt and 3.6–5.7 s with a correction. The elision change removes two such corrections.
- **Reasoning effort.** Swift's routing A/B (DECISIONS, "Routing effort") measured minimal effort at p50 about 1.0 s against 1.3 s for low, with equal accuracy on routing. For grounded answers this needs a paid A/B before any change.
- **Prompt size.** Score fusion adds no tokens.

### Paid validation proposed (not run; no paid inference was authorised for round 2)

| Experiment | Questions | Estimated cost | Pass criterion |
| --- | --- | --- | --- |
| A. Round 2 adapter on the same 12 held-out picks, replies recorded | 12 | about $0.03 | answered ≥ 7/12 with 0 clearly wrong; finance-0 and finance-25 answered with "..." quotes |
| B. Reasoning effort minimal vs low, 24 new held-out picks (indices 1, 6, … of pharma and finance) | 24 × 2 | about $0.09 | minimal: answered and wrong counts no worse than low, total latency p50 at least 0.2 s lower |
| C. E2E pages 5 vs 8, same 24 picks | 24 × 2 | about $0.14 | 8 pages answer more with no more wrong answers; cost per answer within +60% |

Total at most about $0.26. Experiment A ran in round 3 (below; $0.024161, answered 8/12, 0 wrong). B and C were not run and are re-assessed there.

## Round 3: live answer validation and evidence selection (after `2357c9c`)

Authorised: a further $0.04 OpenRouter on the same shared ledger (ceiling $0.110828). Spent: $0.032752 in 22 calls. 0 Tavily, 0 Deepgram. The 12 picks below are regression questions that earlier rounds already inspected, so they are not independent evidence of generalisation. Grades are an agent's reading against the gold answer, not crb's judge.

### Experiment A (live; the round-1 picks through the adapter's HTTP `/answer` SSE path, replies recorded)

| | Round 1 (`f11262f`, first pass) | Round 2 code (`2357c9c`) |
| --- | --- | --- |
| Answered | 6/12 (7/12 after a separate re-run of the 5 failures) | **8/12** in one pass |
| Correct / partial / no answer / wrong | 4 / 2 / 6 / 0 (5 / 2 / 5 / 0 after the re-run) | **5 / 3 / 4 / 0** |
| Model calls (corrections) | 17 (5) | 16 (4) |
| Answer time p50 / mean / max | 2.83 / 2.97 / 5.30 s (in-process) | **2.01 / 2.55 / 5.29 s** (over loopback HTTP) |
| First SSE delta | same as total (one verified delta) | total minus 0–1 ms |
| Cost | $0.026284 ($0.00219 per question) | $0.024161 ($0.00201 per question) |

| Pick | Round 1 | Round 2 code | Gold page ranks (top 30) | Where it fails |
| --- | --- | --- | --- | --- |
| pharma-0 (year) | correct | correct | 1, 4 | — |
| pharma-5 (SEND categorical results) | correct | partial (misses the LBSTRESN issue) | 1, 3; 4 of 6 outside 30 | retrieval depth; sampling (the same page was available) |
| pharma-10 (biosimilar evidence tiers) | correct | correct | 1, 2, 3, 5 | — |
| pharma-15 (SEND growth) | no answer | no answer | 4, 5 | generation: the model misreads the chart's 493 as 49 both times; verification correct |
| pharma-20 (REMS portal) | correct | correct | 1 | — |
| pharma-25 (biosimilar approval steps) | partial | partial | best 20 (3 of 6 in the top 30) | retrieval: no gold page shown |
| finance-0 (JPM buyback) | no answer | no answer | 2, 3 | disputed gold: the model's "No, $10,674 million" matches the new $30 billion program's table (Q3 6,361 + Q4 4,313, $19,326 million left); the gold's "$18.841 billion" is the full year across two programs. Its "$15 billion" was not quoted or calculated, so it is refused correctly. |
| finance-5 (Level 3 derivative types) | partial (4 of 5 types) | correct (5 types) | 6, 9 | first reply cut off at the token cap (fixed below) |
| finance-10 (revenue and efficiency ratio) | no answer (answered on re-run) | correct ("14% … 77% to 71%") | 1, 21 | — |
| finance-15 (Citi net interest income) | no answer | no answer | 3, 26; 3 of 5 outside 30 | source: the dataset's page text is column-interleaved and the model "unscrambles" it; the retry was cut off at the token cap |
| finance-20 (BofA pension allocation) | no answer | no answer (honest abstention) | 19, 21 | retrieval: neighbours p148 and p151 were shown, the gold p147 and p150 were not |
| finance-25 (BofA geopolitical risk) | no answer | partial (impacts; says mitigations are not in the text) | best 8 (5 of 8 outside 30) | retrieval: four other banks' pages outranked BofA's |

### End-to-end against gold pages (live, 4 diagnostic `gold`-mode calls, $0.008591)

| Pick | e2e | With the gold pages | Origin |
| --- | --- | --- | --- |
| finance-25 | partial | answered with impacts and mitigations (models, capital planning, liquidity) | retrieval |
| pharma-5 | partial | answered, including the LBSTRESN misplacement | retrieval depth |
| finance-20 | no answer | refused twice: empty cells quoted as "0", then a figure whose quote was dropped | retrieval, then generation; both refusals correct |
| pharma-25 | partial | refused: one quote bridged a hard-wrapped sentence with "..." | retrieval, then **verification too strict**; fixed below, and the recorded reply now verifies offline ("…biosimilar to a reference product, has no clinically meaningful differences…, and is produced in a facility meeting standards…") |

Remaining failures by origin, across the 12 picks: retrieval or depth 4 (pharma-5, pharma-25, finance-20, finance-25); generation misreads 2 (pharma-15, plus finance-20 with gold pages); a scrambled source 1 (finance-15); disputed gold 1 (finance-0); verification too strict 1 (pharma-25 with gold pages, fixed). No answer was wrong.

### Verification changes (`4cccb4b`; offline replay of every recorded reply: 0 of 12 e2e outcomes change, 1 of 4 gold-page outcomes becomes answered)

1. **Token cap 700 → 1,200.** `max_tokens` includes reasoning. 7 of 50 held-out e2e calls reasoned for 488–672 tokens, and 3 were cut off (finance-5's first reply, finance-15's retry, one round-1 call). Typical reasoning does not grow with the cap: median about 110 tokens at 700 (e2e), 1,024 (Baseline 3+ `ask`) and 1,200 (six round-3 gold calls, 74–123 plus one at 329). A call that runs long now finishes instead of costing a correction.
2. **A text page listed as an image is ignored.** It was refused as `unknown_visual_evidence_id` (3 of 16 replies). It now adds no source and never grants pixel support. Pixel support is now derived from the images actually attached, not from the reply's list; before, a listed image disabled the figure and calculation checks.
3. **Elisions never skip a qualifier.** Besides negations, a skip may not hide a hedge, modal, bound or condition (may, could, would, if, only, about, approximately, up to, at least, less than, more than, estimated, expected, projected, subject to, …). Every skip in the 8 live elided quotes was table cells or a parenthetical ("principally due to …"), so none is refused.
4. **Hard-wrapped sentences.** A line without closing punctuation continues when the next starts in lower case. 37–40% of held-out pages wrap sentences mid-line. Table rows, and list items ending in ";" or ".", still never combine.

### Abbreviated-quote safety (item 3)

**Figures.** An elided quote supports only the figures in its verbatim pieces. Joining pieces never forms a new number (tested), and a skipped cell or figure supports nothing (tested).

**Qualifiers and conditions.** A skip cannot hide a negation or one of the qualifiers above. Words inside a piece must match exactly, so "up to 12%" can't become "12%" within a piece.

**Rows and items.** Every piece must lie on one row, sentence or list item, so a label can't pair with another row's value. Pieces must be in source order, and each skip is at most 400 characters.

**Not covered**, as before the elision change:
- A table cell's unit or year sits in the column header, not on the row. "Third quarter ... 6,361" doesn't carry "(in millions)".
- Only the answer's figures are checked, not its wording. A qualifier dropped from the answer itself isn't caught.

These are generation risks that exist with plain quotes too. A plain one-word quote such as "12%" could always support a figure.

### Multi-page evidence (offline, every held-out question; `evidence_selection.py`, `r3/evidence-selection.json`)

The "25–35%" figure is all gold pages shown over all questions (pharma 35.2%, finance 28.8%, energy 16.2%). Over questions with two or more gold pages it is 12.1%, 11.6% and 2.2%. Three things make full coverage out of reach:
- **Large gold sets:** median 5 gold pages per multi-page question (mean 5.4–6.3), as many as the whole context holds.
- **Weak recall:** 38%, 45% and 64% of those gold pages rank outside the top 30.
- **Little gain from depth:** ranks 6–8 hold only 4–9% of them.

81–90% of multi-page gold sets lie in one document.

Strategies after page_evidence's 8,000/24,000-character budget, as gold pages shown % / all gold shown on multi-page questions % / mean characters sent:

| Strategy | Pharma (364) | Finance (309) | Energy (308) |
| --- | --- | --- | --- |
| Top 5 (current) | 52.9 / 12.1 / 5.0k | 48.3 / 11.6 / 20.5k | 25.4 / 2.2 / 13.6k |
| Top 6 | 56.1 / 14.8 / 6.1k | 50.1 / 12.9 / 22.4k | 28.3 / 3.9 / 16.2k |
| Top 4 + neighbours of the top page (same page count as top 6) | 53.8 / 13.2 / 5.8k | 48.3 / 10.7 / 22.1k | 28.7 / 4.4 / 16.0k |
| Top 5 + neighbours of the top page | 57.1 / 16.3 / 6.8k | 50.4 / 13.3 / 22.9k | 30.2 / 4.4 / 18.4k |
| Top 8, budget-capped (adaptive: finance stops at 6.1 pages) | **60.6 / 17.9 / 8.1k** | **51.1 / 14.2 / 23.5k** | **30.6 / 5.6 / 20.7k** |
| Top 5, near-duplicate pages removed (word Jaccard ≥ 0.8) | 51.6 / 11.3 | 48.1 / 11.6 | 25.8 / 2.2 |
| Document focus (page + document RRF over the top 20) | 40.9 / 12.8 | 48.0 / 14.2 | 20.4 / 3.3 |
| Top page's document first | 52.4 / 15.2 | 48.8 / 13.7 | 26.7 / 3.3 |

**No selection change is committed.**
- **Removing near-duplicates** finds almost no duplicates and does no better.
- **Neighbouring pages** perform like the same number of extra ranked pages. Page ids are spec-defined (`<doc_id>__p<n>`), so they would be legitimate, but they are not better.
- **Document focus** raises complete coverage slightly but loses any-gold coverage on every pack. It would have helped finance-25 and lost elsewhere.
- **Depth is the only consistent gain:** +3 to +8 points of gold pages shown, or about 25% more e2e prompt tokens on finance (24k cap) and about 60% more on pharma and energy. The 24k cap already makes depth adaptive: short pharma pages get all 8, while long finance pages stop near 6.

Its effect on answers (distraction, corrections, latency) is unmeasured, so it remains Experiment C. In Experiment A, 8 pages would have added a gold page for 2 of 12 picks (finance-5 rank 6, finance-25 rank 8).

### Recommendations (not run)

| Experiment | Justified? | Design and cost |
| --- | --- | --- |
| C. Context depth, 5 vs 8 pages (24k cap) | **Yes, first.** Retrieval or depth is the largest failure origin (4 of the 7 imperfect picks), and depth is the only selection lever that measured consistently. | 24 new held-out picks (indices 1, 6, … 26 of pharma and finance), both arms, replies recorded: about $0.12–0.14. Adopt 8 if more questions are correct, none more are wrong, and cost per answer stays within +60%. |
| B. Reasoning effort, minimal vs low | **Yes, second.** Latency is dominated by corrections (4 of 16 calls) and by the 14% of calls that reason for 500+ tokens (finance-5: 5.3 s). Quote accuracy at minimal effort is the risk. | The same 24 picks: about $0.09. Adopt minimal only if answered and wrong are no worse and p50 drops by at least 0.2 s. |
| Alternative generator | **Not yet.** No answer was wrong, and only 2 of the remaining failures are misreads that a stronger model might fix. | Run it after B and C, on the same 24 picks, priced per model before approval. |

## Round 4: live document intelligence (after `f61a56a`)

Authorised: a further $0.15 OpenRouter on the shared ledger (ceiling $0.25358). Spent: **$0.142965** (Experiment C $0.047341; acceptance $0.095624, including a $0.000516 runner bug). 0 Tavily, 0 Deepgram. Laptop (WSL x86) only; the Pi was offline and not contacted. Grades are an agent's reading against the gold answer (Experiment C) or the frozen pass criteria (acceptance), not crb's judge.

### Experiment C: 5 vs 8 e2e pages (live, bench adapter at `f61a56a`, paired, arm order alternating)

14 fresh held-out questions fixed before any answer was seen (pharma 1, 6, … 36, 38, 41; finance 1, 6, 11, 17), 10 of them multi-page. Replies recorded (`scratch/bench-readiness/r4/exp-c*.jsonl`, `exp-c-summary.json`).

| Arm | Correct | Partial | Incorrect | Missing | Calls (corrections) | Prompt tokens | Median / max total | Gold pages in evidence | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 5 pages | 2 | 3 | 2 | 7 | 18 (4) | 48,941 | 1.93 / 5.29 s | 23 of 69 | $0.020206 |
| 8 pages | 2 | 5 | 0 | 7 | 20 (6) | 69,654 | 2.05 / 6.61 s | 25 of 69 | $0.027135 |
| Adaptive (post hoc, rule fixed in advance: in-depth wording or 12+ words → 8) | 2 | 4 | 2 | 6 | 19 (5) | 63,181 | 2.02 / 6.61 s | 23 of 69 | $0.025085 |

Single-page: 5 pages 1/0/1/2, 8 pages 1/0/0/3. Multi-page: 5 pages 1/3/1/5, 8 pages 1/5/0/4. First SSE delta equals the total (the verified answer is one delta).

**Decision: keep 5 pages for the benchmark; do not adopt 8.** It turned the 2 incorrect answers into partial ones but answered nothing more, for +42% prompt tokens and +34% cost. Extra pages added a gold page in only 2 of 14 questions. 5 of the 14 pairs differ: 3 better at 8 pages, 1 better at 5, and 1 incorrect answer that became an abstention. 4 of those 5 differences came with the same gold pages in both arms, so they reflect generation and verifier variance rather than context. Extra context does not help because depth is not the binding constraint.

Of the 14 missing answers (7 per arm), 7 were refused replies:
- 2 slide lists quoted across lines (both now accepted, below);
- 2 on a scrambled OCR page;
- 2 finance calculations;
- 1 elided legal passage.

The other 7 were the model's own abstentions. In 2 of them no gold page was retrieved.

The production in-depth path uses 8 passages (weak evidence, below).

### Live production acceptance (`/api/turn` through `voice_server.build_app`, as the dashboard calls it)

- **Corpus.** Six unfamiliar mixed-format files built from public ViDoRe V3 pages (CC BY 4.0) with no answer hints (`scratch/live-acceptance/build_corpus.py`):
  - a 33-page PDF of slide images with a text layer;
  - a 25-slide PPTX of text and picture;
  - a DOCX brief;
  - a two-page scanned PDF (OCR);
  - a text-only 2017 PDF that contradicts the 2021 brief;
  - an XLSX with titled statement sheets.
- **Ingest.** Progressive, with BGE and OCR: 102 passages in 91 s.
- **Questions.** 14 scenarios (direct, explanation, synthesis, cross-document comparison, chart, calculation, table qualifier, conditions and exceptions, contradiction, OCR list, abstention, two follow-ups). Expected answers and pass criteria were frozen before any run (`questions.json`, `frozen.sha256`).
- **Settings.** Web disabled. `ME4_VISUAL_ANSWERS=1`, without the paid visual-hint step.
- **Ledger.** Every call was admitted and recorded by the shared ledger.

| Run | Correct | Partial | Incorrect | Missing | Calls | Prompt / completion tokens | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Baseline `f61a56a` (round-3 release) | 7 | 1 | 2 | 4 | 52 | 76,778 / 9,708 | $0.033757 |
| Candidate `a440663` (one full run) | 9 | 0 | 1 | 4 | 53 | 93,117 / 12,036 | $0.041333 |
| Latest measurement per case (`a440663`, reruns at `841f113` and `e33cd75`) | 12 | 1 | 0 | 1 | — | — | — |

The last row combines runs. q01–q03, q05, q08, q09 and q12–q14 were last measured at `a440663`. Their in-depth answers predate two later prompt sentences (each list item its own quote; the chart rule), and they were not re-measured.

| Case | Baseline | Latest | Seconds (baseline → latest) | What changed |
| --- | --- | --- | --- | --- |
| q01 lookup, q02 follow-up | correct | correct | 4.31 → 4.26; 3.32 → 5.00 | written sentence instead of raw slide text (q02 needed one correction) |
| q03 explanation | correct (two raw quotes) | correct, complete | 3.61 → 3.70 | all PDUFA V features and all PDUFA VI changes, five cited lines |
| q04 synthesis | missing | correct | 3.62 → 4.37 | written answer; figure-free list quotes may span lines |
| q05 cross-document comparison | missing (agent, 11.3 s) | correct (agent) | 11.34 → 13.50 | 40 (CY 2017 so far) vs 45 (FY 2019), "not directly comparable" |
| q06 chart | incorrect (raw axis text) | missing, says why | 3.24 → 4.97 | a label paired with a value from an unaligned series is refused |
| q07 change between columns | missing (24.4 s, 15 calls) | correct | 24.44 → 3.39 | titled-sheet header, `change` operation, every row label shown to the planner |
| q08 period-end vs average | incorrect (summed both) | correct | 3.17 → 2.30 | section rows; values reported per section |
| q09 conditions and exceptions | correct (two quotes) | correct, complete | 3.12 → 3.69 | adds rulemaking, no approved food additive, no GRAS basis |
| q10 contradiction | partial ("documents consistently identify four") | partial (one document's four); missing in the full run | 5.89 → 2.78 | the 2017 page is never retrieved (below) |
| q11 OCR list | missing | correct (2 of 3 runs) | 2.45 → 3.21 | all seven uncertainties |
| q12 abstention | correct | correct | 3.95 → 2.64 | — |
| q13 average across columns | correct (agent) | correct (agent) | 10.35 → 9.15 | — |
| q14 follow-up | correct | correct | 3.13 → 3.24 | — |

**Latency.** Medians, baseline → candidate full run:

| Class | Baseline | Candidate | Target |
| --- | --- | --- | --- |
| Direct | 3.95 s | 4.26 s | 1–3 s |
| In-depth | 3.24 s | 3.87 s | 3–6 s |
| Complex | 8.62 s | 9.53 s | 5–10 s |

Using the latest measurement per case, the direct median is 3.39 s and the in-depth median 3.70 s.
- **Direct lookups miss the 1–3 s target.** Every documents turn makes two sequential model calls: the router (median 1.1 s, 0.9–1.7 s) and the answer (median 1.7 s). Only table answers (2.3 s) and abstentions (2.6 s) fall inside 3 s. A correction adds another answer call (q02, 5.0 s).
- **In-depth answers are within 3–6 s.**
- **Agent-composed comparisons take 9–13.5 s** (5–7 tool calls). q05 exceeds the 10 s target.

### Changes, each with an offline fixture

- **Tables (`85709a6`, `af2b105`, `e33cd75`):**
  - titled sheets get their real header;
  - section rows label the rows beneath them, and a section closes at its total row;
  - a lookup across sections reports each section's value;
  - a `change` operation computes column minus `compare_column` per row with Decimal arithmetic, both values and the percentage;
  - the planner sees every row label of tables with up to 40 labels.
  Existing indexes keep their parse until a workbook is re-imported; the progressive version is unchanged.
- **Written answers (`a440663`).** In-depth questions get `grounded.answer` in a new `complete` style over 8 passages. In-depth means explain, describe, why, compare, list, summarise or differ; "how" followed by a verb ("how does", "how is", "how to"); or 12 or more words, judged on a follow-up's current question.
  - The answer has at most 120 words and up to six verbatim quotes, each cited by file and locator and rechecked against the original. Every figure must be quoted or calculated, and there is one correction.
  - "How many", "how long" and "how much" lookups keep exact quotes.
  - The benchmark prompt is byte-identical.
- **Verification, all styles:**
  - **Whole lines.** An elided quote may join whole lines (slide bullets, rows), or continue across lines when the pieces after the first hold no figure. Skips stay guarded against negations and qualifiers, and a later line's figure is never joined to an earlier label.
  - **Bounds.** A figure every quote bounds ("up to 12%") must keep a bound in the answer.
  - **Charts (`841f113`).** An answer pairing a label and a value from a chart's unaligned text runs ("2014 … 2019 36 32 27 25 17 10") is refused unless it was read from an attached image.
- **Replay of every recorded reply** (Rounds 3 and 4; `r4/replay-new4-*.txt`): 2 of the 28 Experiment C records change, both from abstained to the correct answer (pharma-31 at 5 pages, pharma-36 at 8 pages). 2 more answers no longer need a correction. No other outcome changes, and the two new refusal rules affect no recorded reply.

### Alternatives investigated

| Option | Evidence | Outcome |
| --- | --- | --- |
| Fixed 8 e2e pages | Experiment C | Not adopted for the benchmark (above). Production uses 8 only for in-depth questions, on weak evidence: q04's second page ranks 7th, and the adaptive rule gained 1 answer post hoc. |
| Start the documents answer while the router reply streams | recorded live router streams (`scratch/acceptance/framework/f2b-route-stream-probe.json`): first content 1,384–1,933 ms, complete 84–148 ms later | **Rejected:** under about 0.1 s saved, for a second concurrency path and refitting 26 test doubles. Implemented, measured offline, reverted. |
| Speculative documents answer in parallel with the router | design review | Rejected: it pays for an answer on every non-document turn with document matches, and the router may rewrite the query |
| Prompt-only rule against pairing chart labels and values | live q06 | Failed: the model paired them anyway. Replaced by the deterministic `unaligned_series` check. |
| Visual chart reading | `visual.candidates` needs owner-built visual hints | Not run: hints are a paid captioning step (about $0.01–0.02 for the 33-page PDF). Without them Swift now says why it cannot pair the values. |
| Stronger or alternative generator | — | **Not run (budget).** A paired run of the 14 acceptance and 14 Experiment C questions costs about $0.05 on Gemini 3.1 Flash Lite, and about $0.15–0.25 for a model priced 3–5× higher. The remaining failures are retrieval (q10), router latency and agent latency, which a stronger generator would not fix. |
| LangGraph / LangChain for the documents path | the agent route already runs on LangChain `create_agent` | No change: the documents path is one retrieval and one verified call, and a framework would add latency without capability |

### Remaining weaknesses

- **Router latency** keeps direct document lookups at 2.3–5.0 s on the laptop, against the 1–3 s target.
- **Agent latency.** Agent-composed comparisons take 9–13.5 s.
- **Cross-document retrieval.** For q10 the 2017 page is never in the top 12: the question says "cannabis", the older deck says "marijuana", and 10 of the 12 passages come from one document. The answer then reports one document's count without the contradiction.
- **Charts** need visual hints (paid) before their values can be read.
- **Variance.** q11 was missing in 1 of 3 runs, and q10 varied between missing and partial.
- **Benchmark finance.** Multi-page finance questions remain unanswered in Experiment C (0 of 4).
- **Not independent evidence.** I authored the questions on a corpus I built, and the q04 and q07 fixes were developed against those failing cases. Experiment C's questions are fresh but few (14).
- **No Pi performance is claimed.** All timings are laptop WSL.

## Round 5: targeted live performance and reliability (after `1e85c7f`)

Commits `b7777d5`..`054c41a`, laptop WSL only, Pi not contacted. OpenRouter spend $0.058352 of the further $0.08 (ledger $0.304897, ceiling $0.326545); 0 Tavily; 0 Deepgram. Evidence is in the ignored `scratch/` (`live-acceptance/`, `route-fast/`, `crossdoc/`, `bench-readiness/r5/`).

### Live acceptance (frozen before any round-5 run)

`scratch/live-acceptance/questions-r5.json` (SHA-256 `9f47029d…b7c7`): 9 fresh scenarios on the unchanged round-4 corpus, plus 7 regression cases. The fresh scenarios cover a lookup, a follow-up, a technical explanation, a contradiction across documents, a composed comparison, a section-qualified change, an average across years, a chart and an abstention. Expected answers came from the source text, the table rows and the original page image (2019 Update page 10). Settings: `ME4_VISUAL_ANSWERS=1`, web research refused, no visual captions. The index is a copy of the round-4 index, upgraded in place by the new spreadsheet stamp (1 workbook re-parsed, 0.9 s).

**One uninterrupted final sequence at `3993058`** (`final-3993058.jsonl`, all 16 cases):

| Group | Correct | Correct abstention | Partial | Missing | Wrong |
| --- | --- | --- | --- | --- | --- |
| Fresh (9) | 6 | 1 | 1 (f06) | 1 (f04) | 0 |
| Regression (7) | 5 | 0 | 1 (q06) | 1 (q10) | 0 |
| All (16) | 11 | 1 | 2 | 2 | 0 |

The sequence made 30 model calls for $0.023597. Every answer carried citations, and 14 of 16 cases met the upper latency target.

| Class | Median | Max | Target |
| --- | --- | --- | --- |
| Direct (8) | 1.89 s | 4.97 s (f01 through the router) | 1–3 s |
| In-depth (4) | 3.26 s | 3.60 s | 3–6 s |
| Complex (4) | 4.22 s | 10.96 s (q05, agent) | 5–10 s |

**Regression cases, round 4 (latest measurement) → round 5 final.** Timings are seconds.

| Case | Round 4 | Round 5 final |
| --- | --- | --- |
| q01 lookup | correct, 4.26 | correct, 2.39 (no router) |
| q04 synthesis | correct, 4.37 | correct, 3.44 |
| q05 comparison | correct, 13.50, 8 calls | correct, 10.96, 6 calls |
| q06 chart | missing, says why | partial from pixels: 10 (2014) to 27 (2019), no 2018 peak, no mis-paired year |
| q07 change | correct, 3.39 | correct, 1.24 (no router) |
| q10 contradiction | partial/missing | missing |
| q13 average over years | correct, 9.15 (agent, 7 calls) | correct, 1.50 (table `row_average`, 1 call) |

**Targeted reruns after the final sequence** (reported separately, never merged into the pass rate):

| Run | Case | Result |
| --- | --- | --- |
| `7fbee68` | f06 | correct: period-end only, −64,586, 2.31 s |
| `7fbee68` | f04 | missing: invalid router reply, so Swift asked for clarification |
| `eccfec9` (agreement questions straight to the agent) | f04 | missing after 16.5 s, $0.0077: the agent searched the wrong deck |
| `eccfec9` | q10 | partial: four products, but it called the documents "consistent". Change superseded. |
| `054c41a` (agreement questions on the documents path) | f04 | partial, 2.61 s: both years quoted from their own documents (2017; 2016), disagreement not stated |
| `054c41a` | q10 | partial, 7.93 s: four products (2021 count); the 2017 page is not retrieved |

Pre-checks before the final run (`precheck-2eaa13b`, `trace-*`):
- q01 took 1.82 s without the router.
- f08 was answered from the uncaptioned chart's pixels in 4.45 s.
- The q05 trace showed three web searches in the agent's first step. That led to `3993058`, which cut q05 to 9.55 s, 5 calls and $0.0034.

### Changes, each with an offline test

- **Fast path for plain document questions (`b7777d5`, `ee2a7b9`, `054c41a`).**
  - When a question's own terms are all in the top indexed passages (named words and figures included, at least 60% stem coverage), Swift answers it directly without the router.
  - Tables go to the table executor.
  - Questions about the web, the present, actions, tasks, comparisons, opinions, follow-ups, figures not in the passage, and prose calculations still go to the router.
  - An abstention also falls back to the router, and is never asked twice.
  - Labelled set (`scratch/route-fast/labelled.json`, 63 questions over two indexes):
    - 13 of 15 plain document questions, 4 of 5 table questions and 2 of 2 agreement questions take the fast path;
    - 0 of 36 router questions fire it, with 0 wrong kinds;
    - the check takes at most 3.2 ms.
- **Table `row_sum` / `row_average` (`b7777d5`).** A total or average across 2–24 year columns per row, in exact Decimal arithmetic, with the operands shown. q13 went from the agent (9.15 s, 7 calls) to one planner call (1.50 s).
- **Named table section (`7fbee68`).** When the matched rows span two or more section headings and the question has a word that only one heading has, Swift uses that section. Calculation words ("average", "total") don't count.
- **Accounting negatives (`12f2da8`).** A figure "(27)" in a quote supports "−27" in the answer.
- **Uncaptioned figure pages (`811be14`).** With visual answers opted in, a visual question sends the top retrieved PDF page or picture slide whose original is a raster or vector figure, even without a paid caption.
  - Slides with body text still answer from text.
  - f08 and q06 read the chart pixels; no year–value pair was wrong.
- **Spreadsheet re-parse (`939c7fb`).** Each spreadsheet's source row records `tables.PARSER`. The next ingest re-parses only stale spreadsheets; the progressive version is unchanged.
  - Round-4 baseline index copy: 1 workbook re-parsed and 5 files reused, in 0.9 s against 91 s for a full ingest.
- **Agent.**
  - The prompt asks for independent lookups in one step (`2eaa13b`).
  - The router's matched file names now reach the agent's prompt: search them first, and use the web only for what they don't answer (`3993058`). q05 was traced at 13.6 s with 3 wasted web calls; after the change it took 9.55–10.96 s.
- **Combined without web (`7bcde78`).** A combined route answers from verified document quotes when web research is off, as the web route already did.

### Investigated and rejected

| Option | Evidence | Outcome |
| --- | --- | --- |
| Per-document cap, complementary co-occurrence retrieval, rare-term boost (q10) | 102 independent held-out multi-document questions (`scratch/crossdoc/variants-*.json`). Complementary retrieval lowered gold recall (pharma 36.8 → 34.0, finance 22.9 → 21.7). The cap gained 1–3 points of document coverage and cost single-document recall (pharma 64.4 → 61.9). | Rejected. Synonym lists cannot reach the 2017 page, which says "MJ". |
| Agreement questions straight to the agent | targeted live: f04 missing, 16.5 s, $0.0077; q10 partial but called the documents consistent | Superseded by the documents path |
| Agreement questions through the router | final run: f04 to combined, refused; rerun: invalid reply | Replaced |
| `MAX_PIECES` 6 | finance replay | Reverted to 4: no recorded reply needed it |
| Stronger generator | the remaining failures are retrieval (q10), router inconsistency and missing synthesis of a disagreement | Not run |

### Benchmark failure analysis (Experiment C, recorded replies; no new benchmark calls)

- **Retrieval:** finance-17 (0 of 2 gold pages shown), finance-6 (1 of 10), finance-1 at 5 pages.
- **Scrambled source text:** pharma-21.
- **Comprehension:** the model abstained with the gold page shown (pharma-1, pharma-26).
- **Correct refusal:** finance-1 at 8 pages. Its elided quote would hide "at least three semi-annual … Dividend Periods".
- **Verification too strict:** finance-11 rejected "(27)" as −27.
  - Now fixed: both arms answer, giving a $4M gain at 5 pages and $25M at 8 pages.
  - The gold answer's $545M is not on its gold page.
- **Replay at round-5 code** (`bench-readiness/r5/replay-r5b-*`):
  - Experiment C: 4 of 28 records change (pharma-31, pharma-36 and finance-11 ×2), all from abstained to answered.
  - Experiment A: 0 of 12 change.
  - Gold pages: 1 of 4 change.

### Remaining weaknesses

- **q10.** The 2017 page is ranked 46th dense and 22nd lexical, so the answer gives only the 2021 count.
- **Disagreement not stated.** f04 shows both years with their sources, but the quote-only answer doesn't say they differ.
- **Router-path latency.** Direct questions with "percentage" or other calculation words still use the router (f01, 4.97 s). Router replies for agreement questions vary.
- **Agent comparisons.** These take 9.5–11 s: the searches run one at a time, about 1.5 s each.
- **q06 trend summary.** It gave the endpoints without the 2018 peak.
- **Not independent evidence.** I wrote the fresh scenarios on a corpus I built. The f04, f06 and agent fixes were made after the final run exposed them, so their reruns are targeted evidence only.
- **No Pi performance is claimed.** All timings are laptop WSL.

## SOTA screen for the demonstrated gaps

| Gap | Candidate | Label | Outcome |
| --- | --- | --- | --- |
| English page ranking (dense component weak) | Cross-encoder rerank (FastEmbed `TextCrossEncoder`, local, no provider calls) | measured (`rerank-*.json`) | **Rejected.** `Xenova/ms-marco-MiniLM-L-6-v2` over the top 30 pages (2,000 characters each): pharma nDCG@10 56.4 → 60.7, but 2.8 s p50 per question on the laptop (about 10 s on the Pi). Over the top 20 pages (1,000 characters each): pharma 56.3 → 58.1 at 1.24 s p50, but finance 49.3 → **39.6** at 1.9 s p50; the MS MARCO model misranks table-heavy pages. `jina-reranker-v1-tiny-en` was stopped after 12 min on 364 questions (about 1 GB RSS), already slower than MiniLM. |
| Hybrid fusion (round 2) | RRF k=60/10, weighted RRF, convex score fusion at weight 0.3–0.7, depth 30/100/300, with and without BGE's query instruction | measured (`diagnose-*.json`, `fusion-*.json`) | **Adopted:** convex 0.5, depth 100, instruction (+2.1 to +2.8 nDCG@10 on all three packs). Depth 300 adds 30–50 ms without a consistent gain. |
| Lexical representation (round 2) | FTS5 Porter stemming | measured (`lexical-*.json`) | Rejected: finance −1.3, pharma +0.8, energy +3.4 (cross-lingual only) |
| Dense representation (round 2) | Same BGE on markup-free text (table pipes and emphasis removed before embedding) | measured, finance (`embed/`) | Not adopted: dense 37.4 → 39.2, fused +1.1 on finance only (pharma and energy pages have almost no table markup), and it needs every existing index re-embedded, including the Pi's site corpus |
| Long-page truncation (round 2) | BGE over up to four 480-token windows per page, best window per page (markup-free) | measured, finance | Rejected: 2.2× the vectors (6,305 for 2,924 pages) and ingest, yet dense 37.4 and fused 51.3 against 39.2 and 53.5 for one window per page; later windows of long table pages add noise |
| Dense model (round 2) | snowflake-arctic-embed-xs (22M) and -s (33M), markup-free text | measured, finance | Not adopted: fused 53.1 (xs) and 53.4 (s) against 53.5 for BGE on the same text. Arctic-xs embeds about 2.3× faster than BGE-small (laptop), so it is the fallback if the Pi ingest-time gate fails; it would need a new Pi model asset and a re-embed. |
| Dense model, long context (round 2) | granite-embedding-small-english-r2 (8,192 tokens), jina-embeddings-v2-small-en (8,192) at 1,024 tokens | measured throughput (200 pages) | Rejected on ingest cost: 0.91 and 1.76 pages/s against 3.44 for BGE-small, a 2–4× longer Pi ingest that would exceed the 60 min limit for CS |
| Static embeddings (round 2) | Model2Vec potion-retrieval-32M (4,096 tokens) | measured, finance | Rejected: 60× faster than BGE (210–260 pages/s) but dense 30–31 against 37 and fused 49–50 against 52–53 |
| Late interaction (round 2) | answerai-colbert-small-v1 (33M, 96-dim token vectors); LightOn LateOn (0.6 GB) | read; throughput inferred from same-size encoders | Rejected: about 570 MB of float32 token vectors per 2.9k-page pack, held in memory for MaxSim, against the 2G adapter limit; re-encoding 30 candidates at query time would cost about 9 s on the laptop at 3.4 pages/s |
| Enrichment-augmented indexing (round 2) | LLM page summaries or contextual chunk prefixes (contextual retrieval, MIDR-style) | read | Not run: one model call per page (about 2,470 class pages at about 1,500 input and 150 output tokens, $1–1.5 at Flash Lite prices), which needs paid authorisation; captions already exist as an opt-in path |
| Remote embedding service (round 2) | Pi-initiated hosted embedder at ingest | read | Not adopted: adds a network dependency and paid calls during the scored ingest window for a dense component that moves the fused score by about 1 point |
| Same | Larger or multilingual embedders (bge-base, multilingual-e5-small, BGE-M3) | read | Not adopted: 3–15× BGE-small's ingest compute, against a Pi ingest already estimated at 23–32 min of the 60 min limit |
| Visual pages | ColPali / ColModernVBERT page embeddings | measured earlier (`SOTA.md`, Baseline 3+) | Rejected: 2.4 GiB RSS after one image; 26.7 s per image |
| Visual pages | Selective cloud captions (Baseline 3+ `visual_captions`) | measured earlier | Available but off. ViDoRe pages all have markdown, and captioning 2,470 class pages would spend the budget. Answers use the original page image when the question is visual or the markdown is under 200 characters. |
| Multi-page completeness | More e2e pages; near-duplicate removal; neighbouring pages; document-level fusion; adaptive (character-budget) depth | measured coverage, every held-out question (round 3, `r3/evidence-selection.json`); accuracy not measured | Not changed. Only depth gains consistently (+3 to +8 points of gold pages shown at 8 pages, budget-capped); multi-page gold sets (median 5 pages, 38–64% outside the top 30) bound full coverage. Paid A/B C recommended first. |
| Generator model | Alternatives to Gemini 3.1 Flash Lite | read | Not changed: no paid validation was authorised. The proposed A/B experiments use the current model; a generator comparison would reuse experiment A's 12 picks. |
| CRAG temporal and false premise | Swift research period checks (`research.period`, `dated`) as a hard filter | read | Not used as a filter; CRAG page dates are often absent. `query_time` and each page's last-modified date are given to the model instead. |
| Streaming | Release the answer while the model writes it | measured token split (proxy log, recorded answers) | Rejected: the answer field is about 25 of about 200 output tokens (0.1–0.3 s), and crb's answer cannot be retracted after a failed check. Fewer corrections (elided quotes) and reasoning effort (proposed A/B B) are the levers. |

## Expected official costs and resources (class-v1: 533 retrieval questions; 200 gold, 200 e2e and 400 CRAG answers)

| Item | Estimate | Basis |
| --- | --- | --- |
| System model cost | about $1.4 (range $1.1–1.9) | Gemini 3.1 Flash Lite at $0.25/M input and $1.50/M output. Held-out e2e cost $0.0022 per answer including corrections; gold about $0.002; CRAG (8 × 1,500-character chunks) about $0.0014. |
| System tokens | about 4M | 1–7k prompt tokens per call; about 1.4 calls per answer |
| Judges | about $1.90 on the class judge key | GUIDE.md |
| Captioning | $0 | Captions off; original images are attached at answer time only |
| Retrieval | $0 | Local |
| Ingest | HR about 23 min, CS about 32 min on the Pi (estimate) | Laptop page rate × 3.7, the laptop:Pi BGE ratio from site-24 and site-360 |
| Total wall time | about 1.5 h plus ingest | GUIDE.md plus the above |
| Memory | adapter peak about 1.0 GiB during ingest, 0.44 GiB while answering | laptop RSS |
| Disk | crb data 1.2 GB; indexes about 40 MiB; crb venv 0.2 GB | measured |

## Pi setup, preflight and smoke (for the next Pi session; not run)

Prerequisites:
- the Pi is reachable;
- this branch's code is staged as a release folder (`deploy/pi/UPGRADE.md` step 1) at `~/swift-me4/releases/<rev>`;
- the production services stay as they are.

The adapter reuses the installed Swift venv, because requirements are unchanged.

```bash
# 1. crb in its own venv (about 2.5 GB free needed), then the dev packs (offline)
git clone https://github.com/airimonda/me4-rag-bench ~/me4-rag-bench && cd ~/me4-rag-bench && git checkout eef79dd7a35e
bash scripts/install_pi.sh && . .venv/bin/activate && crb fetch --dev

# 2. Start the adapter as a transient user unit: secrets come from the env file, never through a shell
E=~/ai231/me4-voice-document-agent/var/config/pi-lan.env  # 1.3.x layout
PY=$(sed -n 's/^ME4_PYTHON=//p' $E)
BGE=$(sed -n 's/^ME4_BGE_MODEL=//p' $E)
TESS=$(sed -n 's/^ME4_TESSDATA=//p' $E)
SRC=$(sed -n 's/^PYTHONPATH=//p' $E)  # the installed release's src
systemd-run --user --unit swift-bench -p MemoryMax=2G -p EnvironmentFile=$E -p EnvironmentFile=$(dirname $E)/credentials/openrouter.env \
  -E PYTHONPATH=$SRC -E ME4_OPENROUTER_BASE=http://127.0.0.1:8790/v1 -E ME4_BENCH_BUDGET_USD=<approved> \
  -E ME4_BENCH_LEDGER=%h/bench-state/openrouter-ledger.jsonl \
  $PY -m me4_voice.bench_adapter --state %h/bench-state --tessdata $TESS --bge-model $BGE
curl -s http://127.0.0.1:8000/health

# 3. Preflight and the smoke run (dev packs; no judge spend)
crb check --smoke --no-judge
crb run --smoke --no-judge
# Protocol-only variant at $0: point the proxy at a loopback mock model
# ($REL/experiments/benchmark/mock_llm.py is not in the code-only bundle; copy it from the tag's checkout,
# ~/swift-me4/src/me4-voice-document-agent/experiments/benchmark/mock_llm.py; run it with: python3 -I mock_llm.py 8791),
# e.g. CRB_UPSTREAM=http://127.0.0.1:8791 crb run --smoke --no-judge (label the result mock)

# 4. Official run, only after approval. The official packs are already fetched on the Pi (see "Official dataset
#    readiness" below); it needs only the class judge key and the approved budget
set -a; . ~/.config/crb/judge.env; set +a   # key stored owner-only (FINAL-ACCEPTANCE step 0), never typed inline
crb check && crb run          # default mode is --official; never --full
```

## Remaining gates (none verified)

Status on 2026-11-29: Swift 1.3.1 is installed on the Pi and completed live batch 2 (3 PASS, 5 PARTIAL, 1 FAIL: a wrong chart figure; HANDOVER, "Pi live acceptance, batch 2"), but no class-benchmark gate has been run on the Pi. The laptop rounds above are the only benchmark evidence; the official run has not started.

| Gate | Pass criterion |
| --- | --- |
| Pi smoke | `crb check --smoke --no-judge` passes with 0 failures. `crb run --smoke --no-judge` gives 30/30 with 0 errors, and `proxy.jsonl` cost equals the adapter ledger. |
| Pi ingest time | Each class pack finishes (`complete: true, retrieval: hybrid`) inside 3,300 s. A deadline reply (`retrieval: lexical`) is a declared reduced configuration: keep it fixed for that run, record it, and report it with the results; `/health` lists each collection's mode. |
| Pi memory and thermals | Adapter under `MemoryMax=2G`; crb health shows no throttling during ingest. Swift's production services may need to stay idle during the run. |
| Official run | The approved budget is set as `ME4_BENCH_BUDGET_USD`; the class judge key is provided; `crb run` completes; the report is kept. |
| Keys and authorizations | The OpenRouter key is already in `pi-lan.env`. Still needed: an authorized system budget for the official run (about $1.4–1.9, above this task's $0.0908), the teaching team's `CRB_JUDGE_KEY` (judges about $1.90), and permission to download the 1.2 GB packs on the Pi. |


## Official dataset readiness on the Pi (2026-12-02, verified, $0)

The class-v1 packs are already in `~/crb-data/packs` on the Pi (fetched 2026-12-02 12:52, 1.2 GB), so no `crb fetch` remains. Every file was checked against its pack manifest's SHA-256: none missing, none mismatched.

| Pack | Files | Pages | Questions | Qrels |
| --- | --- | --- | --- | --- |
| `vidore_v3_hr` | 2,222 | 1,110 | 318 | 1,731 |
| `vidore_v3_computer_science` | 2,722 | 1,360 | 215 | 1,049 |
| `crag_task1` | 13,351 | 6,675 | 1,335 | — |

`crb check --no-judge` (official mode) reports all three packs present; its only failure is the adapter, which runs only during a benchmark. The $0 mock smoke on installed 1.3.9 gave 10/10 checks and 30/30 answers with 0 errors (adapter peak 279 MiB, 51.8 °C, not throttled). Remaining before the official run: the class judge key (stored owner-only in `~/.config/crb/judge.env` and sourced only in the `crb` shell, never in Swift's configuration) and the approved `ME4_BENCH_BUDGET_USD`. OpenRouter credit on 2026-12-02: $10.06, against a projected $1.3–2.0 of system inference plus about $1.9 of judging.

## Benchmark observations (reported separately; nothing was changed in crb)

1. **Dev CRAG pages don't exercise grounded answering.** Each dev page states "Fact: X." without the subject (dc-2 to dc-4), or contains no fact (dc-5). A system that answers only from page text abstains; a system that guesses scores. Suggestion: write the fact with its subject.
2. **Misleading `crb check` hint.** Without `--smoke`, `crb check` fails on a dev-only data folder ("Sample 'class-v1' not found"). Its hint, "run `crb fetch` (or `crb fetch --dev`)", does not help in the `--dev` case: the fix is `crb check --smoke`.
