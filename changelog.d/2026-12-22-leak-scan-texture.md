## 2026-12-22 — The secret scan stops blocking ordinary code

The scan's last rule now looks at how text changes between small letters, capitals and digits instead of how varied its characters are. On 377 real merges in four repos it flags 3, down from 88. The named-key patterns are unchanged.
