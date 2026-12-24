# Platform support matrix (AUD-003-002)

Status values are exactly: **Supported**, **Tested**, **Unsupported**,
**NOT_CHECKED**. A platform may be Supported without being Tested only
when the claim is backed by a real run on that platform; otherwise it is
NOT_CHECKED.

## Matrix

| Runtime | Identity mechanism | Status | Evidence |
| --- | --- | --- | --- |
| Linux (x86_64, arm64) and WSL2 | POSIX uid via `os.getuid()` | Supported / Tested | `tests/negative/test_identity_platform_adapters.py`; Linux CI job |
| macOS | POSIX uid via `os.getuid()` | NOT_CHECKED | adapter implemented; no macOS runner in this repository |
| Native Windows | Windows SID via `advapi32` (`OpenProcessToken` + `GetTokenInformation` + `ConvertSidToStringSidW`) | NOT_CHECKED (adapter implemented; native verification pending) | `_windows_sid()` and `_principal_from_sid()`; unit tests with fakes; no Windows runner in this environment |

## Rules

1. The principal id is the OS account identifier: POSIX uid or Windows
   SID. It is **never** derived from `USER`, `LOGNAME` or any other
   environment variable, so changing those cannot alter identity.
2. If the platform is not supported, or the OS identity cannot be
   established, the process fails closed with an actionable
   `IdentityError`. It does not synthesise an identity from a username
   or a file-lock fallback.
3. A file-lock fallback elsewhere in the codebase is not evidence of
   end-to-end platform support.
4. Documentation must not claim native Windows support based solely on
   unrelated compatibility fallbacks. Native Windows is NOT_CHECKED
   until a real Windows run completes.

## Consequence for authorization

Separation-of-duties comparisons use `PrincipalIdentity.principal_id`.
Because the id is the OS account identifier, the same account always
produces the same id across adapters, while different accounts always
produce different ids. This keeps Requester/Approver/Executor checks
stable whether the process runs on POSIX or Windows.