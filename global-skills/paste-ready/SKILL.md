---
name: paste-ready
description: Use when giving the user text they will paste outside the terminal, such as an email, reply, ticket, form field or post. Not for code, commands or repo files.
---

# paste-ready

Text copied from a terminal picks up line breaks, indents and markdown marks. Give the user clean files as well.

1. Write the final text and pipe it to the script. It's next to this file:

   ```bash
   python3 ~/.claude/skills/paste-ready/paste_ready.py landlord-tap <<'DRAFT'
   Subject: Dripping kitchen tap

   Hi Renée,

   The kitchen tap has dripped since Monday.
   DRAFT
   ```

   For a form, put `=== Field name` on its own line before each field.

2. Reply with the text, then the script's copy command for each field, each in its own code block.

If the text changes, run it again and give the new commands. Add `--keep-lines` when every line break matters, as in a poem.
The script only writes files, in `~/paste` or `$PASTE_READY_DIR`. The user does the copying and sending.
