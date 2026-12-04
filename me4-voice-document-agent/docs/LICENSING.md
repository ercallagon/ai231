# Licensing and third-party review

**No licence is granted for Swift ME4's own code.** As with ME3, choosing a licence is for the copyright holder and is deliberately left open here. ME2 (`../../me2-vcm`) is MIT. ME3 states that it has no licence grant. Until a licence is added, the public repository can be read, but redistribution needs the copyright holder's permission.

This review lists what that decision must take into account. It is a dependency inventory, not legal advice.

## Python dependencies (the Pi's `deploy/pi/requirements-aarch64.lock`, 140 wheels)

Licence metadata was read from the installed wheels (`importlib.metadata`, 2026-11-29). 132 of 140 are permissive (MIT, BSD, Apache-2.0, ISC, PSF, Unlicense). The other 8 need attention:

| Package | Licence | Why it matters |
| --- | --- | --- |
| `PyMuPDF` 2.1 (PDF text, rendering) | **AGPL-3.0**, or a commercial licence from Artifex | ME4 imports it (`index.py`, `progressive.py`, `visual.py`). Distributing ME4 together with PyMuPDF, or offering it as a network service, carries AGPL obligations unless a commercial licence is held. This is the main constraint on the licence choice. |
| `pymupdf-layout` 2.1, `pymupdf4llm` 2.1 | No licence metadata in the wheels | They come in only as PyMuPDF 2.1 requirements; ME4 never imports them. Check Artifex's terms before redistributing the wheel bundle. |
| `num2words` 0.5.14 (Pipecat text normalisation) | LGPL | Used unmodified as a library |
| `soxr` 1.0.0 (Pipecat resampling) | LGPL-2.1-or-later | Used unmodified as a library |
| `certifi`, `tqdm`, `orjson` | MPL-2.0 (partly dual-licensed) | File-level copyleft; used unmodified |

`py-rust-stemmers` 0.1.8 has no metadata, but its licence file is MIT. The Git repository contains no third-party code or wheels. The wheel bundle that `build_release.py` makes is copied only to the operator's own Pi; the 1.3.14 publication includes source and checksum metadata only, with no public ARM64 bundle, model, or dependency wheels.

## Models and data files (downloaded at install, never committed)

| Asset | Source (pinned in `deploy/pi/setup.py`, hashes in `PI-ASSETS.sha256`) | Terms |
| --- | --- | --- |
| BGE small en v1.5, ONNX (FP16 weights; the optional INT8 file is built from it by `deploy/pi/build_int8_bge.py`) | `Qdrant/bge-small-en-v1.5-onnx-Q` at a fixed revision, a quantisation of BAAI's model | BAAI publishes BGE under MIT; check the Qdrant model card at that revision |
| Tesseract `eng.traineddata` (fast) | `tesseract-ocr/tessdata_fast` 4.1.0 | Apache-2.0 |
| "Hey Swift" keyword spotter (optional hands-free) | ME3's Sherpa-ONNX GigaSpeech Zipformer KWS | k2-fsa releases are Apache-2.0. The model was trained on GigaSpeech, which has its own dataset terms. |
| Silero VAD (optional hands-free) | The Sherpa-ONNX export ME3 used | MIT |
| Official GitHub MCP server v2.1.0 (optional) | `github/github-mcp-server` release archive, checksum-verified | MIT |
| Headless Chromium (optional) | Raspberry Pi OS package | BSD-style and others, per Debian |

## Services (accounts and terms of the operator)

| Service | Used for | Notes |
| --- | --- | --- |
| OpenRouter (Gemini 3.1 Flash Lite, provider-pinned) | Routing, grounded answers, agent, planning | Paid. The question and retrieved evidence are sent; see the README's data section. |
| Deepgram (Nova-3, Aura-2) | Speech recognition and synthesis | Paid. Audio leaves the Pi only after the local wake word or push-to-talk. |
| Tavily | Web search | Paid credits. Only a phrase from the user's question is sent. |
| Open-Meteo | Weather | Free for non-commercial use. Its data is CC BY 4.0, so replies credit Open-Meteo. |
| Spotify Web API | Music control | Premium account; one-time OAuth (`python -m me4_voice.spotify_auth`) |
| GitHub | Reads, publishing, management | Fine-grained token chosen by the operator |
| Home Assistant (optional) | Smart home through its MCP Server integration | The operator's own instance and token |

## Evaluation data

The class benchmark (`me4-rag-bench`, ViDoRe V3 packs) is fetched by its own tool under its own terms. None of it is committed. The curated results in [evidence/](evidence/) are numbers measured by this project.
