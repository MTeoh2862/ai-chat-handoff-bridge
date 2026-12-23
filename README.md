# AI Chat Handoff Bridge

A local inbox for handing work between AI chats without losing the request,
decision, file references or reply. This is an independent community project,
not an official integration.

| Destination | What happens |
| --- | --- |
| ChatGPT or Dot | Copy the handoff, open the intended chat, and submit it yourself. Log the reply in the inbox. |
| A local Codex CLI session | Optionally submit an explicitly confirmed read-only turn to an exact session UUID and collect its reply. |
| Arbitrary desktop or cloud project chats | Not connected. The app cannot wake them or post into their conversation history. |

## Quick start

Requires Python 3.10 or newer. No Python packages or API key are needed for the
inbox. From the extracted repository:

```powershell
py .\project_bridge.py
```

On macOS or Linux use `python3 project_bridge.py`. The app opens on a loopback
address in your browser. Keep the terminal open and press Ctrl+C to stop it.

Try **Add example handoff**, then **Copy for chat**. Use **Log reply** to return
the result to the original sender. Export and import handoff JSON to move it
between machines. Imports never send messages. File references are text; the
app does not upload the files. An optional ChatGPT conversation link is only
opened when you click it and does not grant access.

## Optional Codex relay

Install and sign in to the [official Codex CLI](https://developers.openai.com/codex/cli/).
Use an exact, accessible local session UUID and an absolute workspace folder.
The relay requires approval for every submission and uses the official
[`codex exec resume`](https://developers.openai.com/codex/noninteractive) command
in read-only mode. If the executable is not on PATH, launch with
`--codex /path/to/codex` (use a native `codex.exe` on Windows).
Normal Codex usage applies.

A verified receipt requires the exact session ID, one successful completion
and a returned reply. Uncertain sends are never automatically retried. The
relay was verified with simulated events, not a live account. It is not an
extension, does not reuse browser cookies, and cannot bypass platform access.

## Privacy

Notes and exports are plaintext. Do not open this app to the network, publish
your exports, or include credentials or sensitive project material in an issue.
Only an approved Codex relay hands content to the external CLI. An opened
conversation or copied note is not a delivery receipt.

## Tests

On Linux/macOS with Python and Node installed, run `python3 tests/test_bridge.py`.
The test uses an isolated inbox and a fake executable; it incurs no live model
usage. It checks API behavior, duplicate protection, relay receipts, round-trip
replies and browser JavaScript syntax. The native Windows CLI route still needs
a live smoke test before any stability claim.

## License

MIT. See [LICENSE](LICENSE).
