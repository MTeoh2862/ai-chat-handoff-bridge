# Offline integration tests

On Linux or macOS with Python 3.10+ and Node, run these from the repository root:

```sh
chmod +x tests/fake_codex
python3 tests/test_bridge.py
```

The fixture does not contact Codex or make API calls. GitHub web uploads may not preserve the fixture’s executable bit; the first command sets it on your local copy.
