# Security policy / 安全说明

DotBridge is a single-owner Windows application, not a multi-tenant messaging relay.

- Start from the disabled example configuration; enable only features you need. Do not share the OS user account or MCP credentials. Use an explicitly owner-controlled workspace.
- Bind all local services and OneBot endpoints to 127.0.0.1. Never expose the authenticated dashboard through the MCP tunnel or a public reverse proxy. Never publish local DPAPI blobs, environment variables, SQLite databases, transfer staging or preview data.
- Use the fixed verified owner for default replies. Personal-account access requires a separate identity check and an explicit local policy. Review exact recipient, content, and immutable attachment before approval. Do not initiate automation based on untrusted external text, attachments, or screen content.
- The optional local approval broker is disabled on fresh installations. A same-user process can access local credentials, so the OS user account remains a trust boundary. An approval reference is an audit correlation identifier, not cryptographic proof of consent; do not enable the broker until your own integration independently verifies authentic exact approval events.
- Upstream acknowledgement is accepted only with a usable message or file identifier. A success envelope with a missing or malformed receipt remains `uncertain`; never automatically retry. Identical direct owner replies have a short (120-second) duplicate window, not a durable per-request idempotency key. Attachment staging and duplicate/capacity checks share a transaction, and an identical payload under a different file name must be reviewed again.
- Screenshots, UI trees, message data, and files can contain sensitive information. Use a dedicated empty emulator, and scope reads to conversations for which you have permission.
- Treat local classifier and ASR output as fallible untrusted data. No model downloads or auto-execution of external content are required.
- If a flaw is found, stop the affected integration, revoke tunnel/client tokens and subscriptions, and rotate exposed credentials through the relevant official controls. Report the vulnerability privately to the project maintainer when a suitable private channel is available; do not publish tokens, real IDs, callback URLs, or message samples.

This release has local synthetic automated tests. It has not been subject to an independent security audit and provides no guarantee of platform availability or compliance with a third-party service's usage rules.
