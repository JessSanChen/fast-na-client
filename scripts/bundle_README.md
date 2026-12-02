# FAST-NA client and gateway (draft for review)

Two small Python projects, written while connecting FAST-NA Cloud to workflows where many agents share one account.
Corrections and suggestions are very welcome. Python 3.11 or newer.

| Folder | What |
|---|---|
| `fastna-client/` | A careful client for the FAST-NA Cloud API, an in-memory fake server for tests, recorded API replies, and probes. Start with its README. |
| `fastna-gateway/` | A gateway that sits between many agents and one FAST-NA account: it holds the key, spaces calls, combines and caches work, enforces per-agent limits, and keeps a log. Existing clients only need a different base URL. Built on `fastna-client`. |

```bash
pip install -e "./fastna-client[dev]" -e "./fastna-gateway[dev]"
```

```bash
(cd fastna-client && python -m pytest)
```

```bash
(cd fastna-gateway && python -m pytest)
```

No FAST-NA credentials are needed to run the tests or to try the gateway (`fastna-gateway serve --fake-upstream`).
All test sequences are harmless. No licence has been chosen yet.
