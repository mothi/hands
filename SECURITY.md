# Security policy

## Reporting a vulnerability

In GitHub, open the repository's **Security** tab and choose **Report a vulnerability** to
send a private report. Include what you found, how to reproduce it, and your OS and provider
CLI versions. Expect a first reply within a week.

## Trust boundary

Every seat is a coding agent running as you. It can read and write your files, run commands
and use the network. A worktree or scratch directory scopes the working directory. See the
[security model](README.md#security-model) for permissions and environment details.

Provider CLIs keep their own logins. The OpenCode quota gauge reads the existing Go token
from the CLI's `auth.json` and passes it to `curl` on stdin. It does not store the raw response.

Hands strips driver session variables before starting a provider CLI. Older job directories
can contain a `driver` file with a session address or Claude Code messaging token. A
`send` removes that legacy file before delivering the next turn. Job dirs also hold
prompts, results and mail and should remain private.

Report mail writing through an unsafe path, job files another local user can read or replace,
credential leaks, and unintended sweep deletions. For vulnerabilities in the provider CLIs,
contact the provider.
