# debpalash/VoiceStudio

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/debpalash/VoiceStudio
- Stars: 123708 (gh, 2026-12-06)
- Licence: AGPL-3.0
- Last commit: 2026-12-06
- Source: top100 · GitHub top 100 (new entry)

VoiceStudio is the open-source, fully-local ElevenLabs alternative — voice cloning, voice design, video dubbing, dictation, transcription & audiobook creation in 646 languages.

## Take

Uncle J can already speak through delegate  (Chatterbox), but it can't transcribe, dictate, dub video or clone voices locally.

VoiceStudio is a self-hosted voice suite. It covers voice cloning, voice design, dubbing, dictation, transcription and audiobook narration, with CUDA and MLX backends. Run as a local service behind a thin delegate tool, it would add speech-to-text and dubbing to the media rail without replacing Chatterbox. It looks local once its HuggingFace models are cached, but check that it has a callable API rather than only a desktop GUI.

Risk: It's a full studio app with paid Pro and Cloud tiers, so features may be cloud-gated or need an account, it may phone home, and it may have no headless API for an MCP wrapper. Confirm all three before adopting it.

Scores: tokens 2/5, accuracy 3/5, creativity 4/5, offline 4/5
