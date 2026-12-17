# Isolation proof key: deployment and rotation

Related: ADR-031 (proof MAC), REV-007-F03, `core/contracts/isolation.py`,
`providers/hindsight/.../adapter.py`, `core/execution/guards.py`.

## What the key protects

The 32-byte key signs isolation proofs (`HMAC-SHA256` over the canonical
binding: provider, resource, kind, boundary, state, production, validity,
detail and metadata hash). A proof that is unsigned, modified, or signed
with another key is refused by the guard and by the E2E decision.

The key is held by the composition root / provider adapter (the issuer)
and by the verifier. It is never passed to the `Executor`, to request
handlers, or to code that constructs isolation proofs.

## Generating a key

Any 32-byte random value, base64 or hex text:

    python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"

or:

    openssl rand -base64 32

Store the value as the key (not as a raw binary blob in the file): the
loader decodes base64 or hex and requires exactly 32 bytes.

## Deploying

Preferred: a 0600 file owned by the service user, referenced by the
environment variable `MEMASSURE_ISOLATION_PROOF_KEY_FILE`:

    install -m 600 /dev/null /etc/memassure/isolation-proof.key
    # write the base64/hex key text into that file
    chown memassure:memassure /etc/memassure/isolation-proof.key

The loader refuses a key file that is group/world accessible
(`mode & 0o077 != 0`) or that does not decode to 32 bytes.

Alternative: `MEMASSURE_ISOLATION_PROOF_KEY` with the base64/hex key in
the environment. Use this only where secrets management injects the
environment securely; environment values can leak through process
inspection, crash dumps and child processes.

Do not commit the key. Do not put it in images, CI variables, or the
repository. If the key is exposed, treat it as compromised (see
rotation).

Verification at startup/operations:

    python3 - <<'PY'
    import os
    from memassure.core.contracts.isolation import load_isolation_proof_key
    key = load_isolation_proof_key()
    assert key is not None and len(key) == 32, "proof key missing or invalid"
    print("proof key loaded:", len(key), "bytes")
    PY

With no key configured the system runs in development mode: proofs are
unkeyed evidence and only semantic checks apply. Production must configure
a key; absence is a deployment defect, not a security setting.

## Rotation

The current implementation has a single verification key. Rotating it
immediately invalidates every outstanding proof signed with the old key:
producers and verifiers must swap together, and until they do, writes and
E2E runs are refused (fail closed). That is the intended behaviour, but it
is a short outage window, not a seamless rotation.

Procedure:

1. Generate the new key and store it as the new file/env value.
2. Deploy the new key to producers and verifiers at the same time
   (same release/rollout). Proofs issued with the old key stop
   verifying once the new key is active.
3. Keep the window in mind: the default proof TTL is 900 seconds (15
   minutes), so after the swap no valid proof can be older than the TTL
   that was in flight. If a seamless rotation is required, add a
   verification keyring (current + previous) and retire the previous key
   after the maximum proof TTL; that is a follow-up change, not part of
   this design.
4. Verify after rollout: the key loads (32 bytes), a signed proof from
   the adapter is accepted, and an unsigned/tampered proof is refused
   (the F03 tests cover the logic, not the deployment).

Compromise: rotate immediately, assume proofs signed with the old key
are forgeable, and review evidence/E2E records produced during the
exposure window. Do not wait for the TTL.

## Operating notes

- Proof TTL is a constructor argument (`ttl_seconds`, default 900). Keep
  it short relative to key rotation; do not set it to 0 (proofs then do
  not expire).
- Key file permissions are enforced on load (0600 or stricter). If a
  deployment cannot meet that, fix the deployment; the loader refuses
  rather than weakens the check.
- Rotating the key changes the MAC of every proof; cached or stored
  proofs from before the swap are invalid by design. Do not cache proof
  MACs across key generations.