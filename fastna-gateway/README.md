# fastna-gateway

One process that sits between many agents and one FAST-NA Cloud account. Agents talk to the gateway using the same
paths, headers and reply shapes as FAST-NA, so an existing client only needs a different base URL and credentials.
It is built on `fastna-client` (the sibling folder) and shared as a draft for review.

## Why

With one account shared by many agents, the account's limits are shared too: one call every 5 seconds, a weekly
sequence quota, and a cap on pending requests. Per-agent rules in a prompt or in each sandbox cannot coordinate across
sandboxes, and the real key sits where the agents are. The gateway moves all of that into one place.

## What it does

- **Holds the real key.** Agents get gateway tokens. The FAST-NA key never reaches a sandbox.
- **Makes the FAST-NA calls itself,** spaced as documented, one request at a time. Agents poll the gateway, which is cheap.
- **Combines work.** Sequences from different agents are packed into shared FAST-NA requests, fairly (one record per
  agent in turn), and identical sequences are screened once.
- **Caches verdicts** for a day (configurable). A newer FAST-NA rule set invalidates older cached verdicts.
- **Enforces limits in code, per agent,** with messages an agent can act on: sequences and bases per request, lifetime
  requests, requests pending at once.
- **Keeps agents apart.** An agent can only read or delete its own requests. `GET /api/` lists only that agent's ids.
- **Fails closed.** If FAST-NA is unavailable, rejects a sequence, or the gateway restarts mid-batch, the agent gets
  `status: "error"` with a reason, never `no match`. A restart never resubmits blindly.
- **Never spends the last sequences:** a configurable weekly reserve is kept.
- **Writes an audit log** (JSON lines) of every submission and verdict: agent, request, sequence hash and length,
  status, cached or not, rule set. Sequence text is left out unless you turn it on.

## Try it (no key, no quota)

```bash
pip install -e ../fastna-client -e ".[dev]"
```

```bash
export GATEWAY_TOKENS=$(fastna-gateway token)   # prints and uses a new token
fastna-gateway serve --fake-upstream --port 8080
```

In another shell, with the same token as the API key:

```bash
FASTNA_USER_ID=my-agent FASTNA_API_KEY=<the token> fastna-cloud scan --url http://127.0.0.1:8080/scan --min-interval 0 my.fasta
```

`--fake-upstream` uses the in-memory fake from `fastna_client.testing`, so nothing is sent to FAST-NA.

## Run it for real

```bash
export FASTNA_USER_ID=...  FASTNA_API_KEY=...        # the real account, for the gateway only
fastna-gateway check --config gateway.toml
fastna-gateway serve --config gateway.toml
```

See `gateway.example.toml` for every setting. Agents use `http://HOST:PORT/scan` as their base URL, with any
`x-account-id` they like as their name and a gateway token as `x-api-key`.

## Behaviour

| Call | Reply |
|---|---|
| `POST /api/` | `201 {"request_id", "status": "uploaded"}` |
| `GET /api/{id}`, running | `202 {"status": "still processing file"}` |
| `GET /api/{id}`, done | `200` with `results` in the FAST-NA schema (tested against the OpenAPI file), `query_id`s as the agent sent them |
| `DELETE /api/{id}` | `204` |
| `GET /api/` | this agent's finished request ids |
| `GET /api/usage` | the agent's limits and use (same dict shape as FAST-NA) |
| `GET /health` | open, for container health checks |
| bad login | `400` missing headers, `401` bad token or name |
| over a limit | `422` (size) or `429` (budget, pending) with a plain `detail` message |

The gateway does not send `X-Service-Usage`. The example clients parse that header with code that breaks on the newer
usage format, and they log "no usage information" and carry on when it is absent. Paths with a doubled slash
(`/scan//api/`) work, as they do on the real service.

## Checked so far

- 37 tests: service logic against the fake FAST-NA in virtual time (including every failure path above), the HTTP
  layer on a real local port, and `fastna-client` talking to it end to end, alone and with two agents at once.
- One real run through the gateway to FAST-NA with 2 harmless sequences.
- Jake's example client and Evan's patched client, unmodified, completing a scan through the gateway (against the fake
  upstream, with only the URL and credentials changed).

## Known limits

- **Not load tested.** It screens one FAST-NA batch at a time, so throughput is bounded by the 5-second spacing and
  the batch size. It uses Python's built-in threading HTTP server, which is fine for modest load.
- **No TLS.** Run it on a private network or behind a TLS proxy.
- **Agent names are self-declared.** Tokens identify a group of agents, not one agent. Limits stop accidents and loops;
  an agent that can read its token could invent new names. If that matters, give each sandbox its own token and bind
  names to tokens (not built yet).
- **One process, SQLite.** No clustering. Results survive a restart; work in flight at the moment of a restart is failed
  (not resubmitted).
- **No Dockerfile yet.**
- Sequences in the request are sent upstream as received. The accepted alphabet is whatever FAST-NA accepts; a rejected
  sequence is reported as an error for that agent only, and the rest of its batch is screened.

## Layout

| Path | What |
|---|---|
| `src/fastna_gateway/service.py` | the logic: validation, batching, cache, failure handling |
| `src/fastna_gateway/server.py` | HTTP layer |
| `src/fastna_gateway/store.py` | SQLite: requests, budgets, cache |
| `src/fastna_gateway/{config,audit,worker,cli}.py` | settings, audit log, background worker, command line |
| `tests/` | `test_service.py` (logic), `test_http.py` (server and end-to-end) |

```bash
python -m pytest
```
