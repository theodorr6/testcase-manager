# tcm — the Test Case Manager client

A small command-line client for the Test Case Manager JSON API. It exists so
a command run from the automation repo can push a test case derived from an
automation test: one call, no file left behind.

It is a separate package from the app on purpose: installing it pulls in
httpx and nothing else, and it knows nothing about the server's database —
it talks to a running app over HTTP, with TLS verified.

## Install

```bash
uv tool install .
```

(From this directory. The command is `tcm`.)

## Configure

Two environment variables; each can be overridden by a flag (`--base-url`,
`--token`):

```bash
export TCM_BASE_URL=https://tcm.example.com
export TCM_TOKEN=tcm_...
```

Get the token from an admin, who mints it on the server
(`python -m app.cli create-token`). **A token is a password equivalent:**
hand it over by direct message or a secret manager, never a shared channel.

If the server uses a self-signed or internal CA, point
`TCM_CA_BUNDLE` at the CA file. Verification is never turned off.

Check the setup works:

```bash
tcm whoami
```

## Use

```bash
tcm teams                       # the names to use in a payload
tcm types
tcm folders --team Azimuth
tcm get 42                      # read a case back to verify a push

tcm create-case <<'EOF'
{
  "external_id": "tests/test_login.py::test_good_credentials",
  "name": "Login with good credentials",
  "team": "Azimuth",
  "folder": "Login flow",
  "type": "Regression",
  "is_automated": true,
  "jira_key": "QA-1234",
  "steps": [
    {"action": "Open the login page", "expected_result": "Username and password fields are shown"}
  ]
}
EOF
```

The same payload with a different `external_id` creates a new case; with an
existing one it updates that case instead of duplicating it. A saved payload
file works too: `tcm create-case --file payload.json`.

Attach a file to a case:

```bash
tcm attach --case 42 --file screenshot.png
```

Everything that succeeds prints JSON to stdout; errors go to stderr.
The API's own message comes through on errors — a 400 for a wrong team name
lists the valid ones.

Exit codes: `0` success, `1` the API refused or could not be reached, `2`
the command was used wrongly (missing environment variable, no payload on a
terminal, malformed JSON).

## Tests

The client's tests are not run by the repo root's `pytest` — `testpaths =
tests` there, and `tcm_client` is not installed in the app's environment.
Run them from here with the client's own environment:

```bash
cd client
uv sync
uv run pytest
```
