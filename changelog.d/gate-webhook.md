## 2026-12-25: clean-install gate and GitHub webhook

- **Fixed:** the clean-install gate said "pass" when its container was killed after `install.sh` but before the checks finished. It now fails.
- **Security:** the optional GitHub webhook server reviewed pull requests with a Claude that had full access to the machine, and the diff can hold text from a stranger. The review call now has no tools, MCP servers or settings.
- **Security:** the webhook server refuses every request when no secret is set; it used to accept them all.
- **Fixed:** a failed review is no longer posted on GitHub as a review. The reason goes to Telegram and the log.
