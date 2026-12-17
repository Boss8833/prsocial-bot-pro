# Security Specification & Hardened Rules Audit

## Data Invariants
1. Every document under `/users/{userId}/bot_state/{docId}`, `/users/{userId}/task_records/{taskId}`, `/users/{userId}/sequence_analyses/{analysisId}`, and `/users/{userId}/session_vault/{vaultId}` belongs strictly to the authenticated, email-verified user (`request.auth.uid == userId` AND `incoming().ownerId == request.auth.uid`).
2. `ownerId` and `createdAt` (on `sequence_analyses`) are immutable after creation; `updatedAt` and `createdAt` must equal `request.time`.
3. All path IDs match `^[a-zA-Z0-9_\-]+$` with length <= 128; all strings enforce `maxLength` and enums matching `firebase-blueprint.json`.
4. No unauthenticated access or cross-user `get` / `list` / `write` access is allowed; default-deny catch-all closes every unspecified path.
5. All `allow list` rules explicitly verify `resource.data.ownerId == request.auth.uid`.
6. `session_vault` enforces ciphertext size <= 65000, cookieCount in [0, 500], and strict owner-only read/write isolation.

## Dirty Dozen Adversarial Payloads (Must Return PERMISSION_DENIED)
1. Unauthenticated read or write on `/users/u1/bot_state/summary`.
2. Unverified email (`email_verified: false`) writing `/users/u1/session_vault/primary`.
3. Cross-user read/list by `u2` on `/users/u1/task_records/task_1` or `/users/u1/session_vault/primary`.
4. Identity spoofing: `u1` creates `session_vault/primary` with `ownerId: "u2"`.
5. Shadow field injection: extra undeclared key `isAdmin: true` in `BotSummary` or `plaintextCookies` in `SessionVault`.
6. Client timestamp spoofing: `updatedAt` set to a custom client timestamp instead of server `request.time`.
7. Owner mutation on update: changing `ownerId` in `TaskRecord` or `SessionVault`.
8. Invalid path ID poisoning: 200-char or slash-containing `taskId` / `vaultId`.
9. Oversized string DoW payload: `engineReason` > 500 chars or `ciphertext` > 65000 chars.
10. Invalid enum value: `TaskRecord.status = "hacked"` or `cookieCount = 9999`.
11. `SequenceAnalysis` update attempt trying to mutate `createdAt` or `recommendedCommand` after creation.
12. Write to undeclared collection `/admins/u1` or `/users/u1/secrets/tokens`.
