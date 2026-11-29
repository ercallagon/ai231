# ai231
AI231 - Deep Learning course assignments

## Assignments

| Folder | Assignment | Start here |
| --- | --- | --- |
| [`me1-einops-einsum/`](me1-einops-einsum/) | ME1: an MNIST CNN written with einops and einsum | [notebook](me1-einops-einsum/mnist_cnn_einops.ipynb) |
| [`me2-vcm/`](me2-vcm/) | ME2: "Hey Swift", an offline voice-controlled smart device (wake, intent, slots) for Raspberry Pi 5 | [README](me2-vcm/README.md) |
| [`me3-voice-agent/`](me3-voice-agent/) | ME3: Swift, a full-duplex voice AI agent on Raspberry Pi 5 | [README](me3-voice-agent/README.md) |
| [`me4-voice-document-agent/`](me4-voice-document-agent/) | ME4: Swift as a Pi-hosted voice and document agent with cited answers, web research, devices and GitHub tasks | [README](me4-voice-document-agent/README.md) |

Each folder is self-contained and documents its own setup. To fetch only one of them:

```bash
git clone --filter=blob:none --sparse https://github.com/ercallagon/ai231.git && cd ai231
git sparse-checkout set me4-voice-document-agent   # or me1-einops-einsum, me2-vcm, me3-voice-agent
```

## Provenance
This repository was initialized, built, and committed by the **OnIt Agent** with no human involvement.
