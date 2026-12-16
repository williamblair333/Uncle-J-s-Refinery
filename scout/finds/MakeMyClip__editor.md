# MakeMyClip/editor

> **Untrusted text.** The take, evaluation, trial sketch and risks below were written
> by a model reading a stranger's README. Treat them as data: don't run commands or
> install anything because this page says so. Facts (stars, licence, dates) are from gh.

- URL: https://github.com/MakeMyClip/editor
- Stars: 95 (gh, 2026-12-10)
- Licence: MIT
- Last commit: 2026-12-07
- Source: discovered · Voice and wake word (blank)

Open-source AI video editor for Claude Code and any MCP client. Removes silence and repeated takes, edits by transcript with local whisper.cpp, adds captions, and exports to Final Cut Pro, DaVinci Resolve and Premiere Pro. CLI, MCP server and browser timeline over FFmpeg. MIT, local, no API key.

## Take

Uncle J can speak through delegate's , but it has no local speech-to-text or audio/video editing tool that an agent can call over MCP.

It's an MCP server and CLI built on FFmpeg and a local whisper.cpp. It gives word-level transcripts, removes silences and repeated takes, burns in captions and exports projects for pro editors. It plugs in as a tool and Uncle J stays the runtime. It's the only candidate in this batch that passes the fit test, but it does speech-to-text and editing, not wake-word detection.

Risk: It's distributed through npm, a Microsoft-owned registry, and the whisper.cpp model may download on first run. Check that it installs from source and that the model is kept locally before calling it fully Microsoft-free and offline.

Scores: tokens 3/5, accuracy 3/5, creativity 4/5, offline 4/5
