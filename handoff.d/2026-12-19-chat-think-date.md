## 2026-12-19 — chat page think/date fix (tc-vmh-01)

- William's "empty answer (finish_reason length)" was Think first on: MiniCPM5's reasoning used all 1024 tokens. The page now says so plainly.
- The date line works with Think first on (it answered "Saturday, December 19, 2026"); with it off, MiniCPM5 Q3_K_S ignored it and looped. Answer quality on tc-vmh-01 is limited by the model, not the page. Open: try `repeat_penalty`/another quant for the loop.
