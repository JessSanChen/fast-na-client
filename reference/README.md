# Reference clients (read-only)

Unmodified copies of the two clients we started from. They are kept for comparison and are not used by our code.

- `jake/` - the example client from RTX BBN (fastna_cloud_client.tgz). Its `usage` command stopped working when the
  usage report changed shape on or before 2026-12-02 (see `docs/FINDINGS.md`).
- `evan/` - Evan Seeyave's patched copy (LatchBio): per-request polling, retries, input caps, one scan at a time per sandbox.
