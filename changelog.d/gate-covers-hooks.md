## 2027-01-01

- **The clean-install check also runs when a hook outside `hooks/` changes.** 19 of the 55 hook files registered on the main PC were missing from its list, among them the post-merge hook and the prompt triggers, so a change to them merged without it. A test compares the list with the registered hooks.
