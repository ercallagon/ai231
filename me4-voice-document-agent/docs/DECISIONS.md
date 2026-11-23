# Architecture decisions

| Decision | Behavior and qualification |
| --- | --- |
| Pi-hosted services | Aiohttp serves the dashboard on authenticated HTTPS. Chromium sends Start and Stop over the existing WebSocket. USB capture and playback stay on the Pi. Systemd runs the dashboard and research worker as lingering user services. A live voice turn and a real reboot were verified separately. |
| ZIP intake | The browser streams the original archive to the Pi. The validated extractor preserves nested paths and reports skipped files. Each accepted import has its own originals and database. The previous corpus remains active until the new one has searchable passages. |
| Progressive local retrieval | SQLite FTS5 provides the first searchable evidence. Selective Tesseract OCR and quantized CPU BGE run afterward. Completed indexes fuse lexical and semantic ranks. The original file digest and location stay attached to each passage. |
| Original-source answers | Gemini 3.1 Flash Lite through OpenRouter selects exact text excerpts by evidence ID. Swift checks the original digest and quote before answering. The opt-in CLI visual path uses verified original pixels. Imported visual descriptions help retrieval and stay outside the answer context. |
| Web research and jobs | Tavily supplies web evidence and source URLs. An OpenRouter call selects verifiable quotes. The SQLite worker preserves job IDs and completed stages. An interrupted provider call waits for explicit retry because its outcome may be unknown. |
| UI and routing | The unified dashboard uses native HTML, CSS, and JavaScript with existing APIs. Documents and Pi voice use the active local corpus. The Web research action opts into web results. |
