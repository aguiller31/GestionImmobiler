# Security

The application holds personal data (tenants, identity documents, bank details, income). It is
designed for a home network, used by a family, and hardened for the case where it is reached
through a VPN or a reverse proxy. This page describes the threat model, the controls and the
operator's duties. Requirements: [02-access.md](specs/02-access.md) and
[01-platform.md](specs/01-platform.md#http-security).

## Threat model

| Threat | Control |
| --- | --- |
| Someone on the LAN or the internet opens the app | Optional sign-in (password, TOTP, passkeys); recommended VPN instead of an open port. |
| A family member sees or changes another's data | Property roles; private contacts; private mail, calendar and API settings. |
| A malicious site makes the browser post to the app (CSRF) | `Sec-Fetch-Site` / `Origin` check on every state-changing request. |
| Brute force on passwords | Five failures per address lock sign-in for 15 minutes; scrypt hashes. |
| Path traversal or hostile file names | One sanitizer for every disk name; `resolve` refuses paths outside the library; user names never used raw. |
| Oversized or fake uploads | Size limits, streamed upload, content checks (images opened with Pillow, PDFs checked). |
| XML bombs in imported call logs | XML with entities refused. |
| Theft of a backup | Database encrypted with `APP_BACKUP_PASSPHRASE` (AES-256-GCM, scrypt key). |
| Leaking a token or link from the database | API keys and tenant portal tokens stored as SHA-256 only. |
| Sensitive documents exposed to other tools | Excluded from the text index, JSON exports, AI prompts and suggestions; marked in ZIPs only on request. |
| Webhook spoofing | HMAC-SHA256 signature of the body with a per-webhook secret. |

Out of scope: an attacker with shell access to the server, or with access to a Nextcloud folder
synchronising the library (files on disk are not encrypted).

## Authentication

- **Off by default.** While nobody has a password, the user switcher in the header is enough
  (cookie `current_user_id`).
- **Passwords.** At least 10 characters, typed twice, hashed with scrypt and a random salt
  (`scrypt$...`). Setting the first password turns sign-in on for every device; the current
  browser stays signed in.
- **Sessions.** A random token in an `HttpOnly`, `SameSite=Lax` cookie, `Secure` over HTTPS; only
  its hash is stored. Sessions expire 30 days after the last visit and are listed per user with a
  « Déconnecter » button. Once sign-in is on, the session decides who the user is and the
  `current_user_id` cookie is ignored.
- **Second factor.** TOTP (RFC 6238, SHA-1, 30 s, 6 digits), asked at every sign-in once enabled.
- **Passkeys.** WebAuthn with ES256 or RS256 keys, « none » attestation, discoverable credentials;
  origin, challenge, signature and user verification are verified. Browsers require HTTPS (or
  `localhost`) and the same host name as when the passkey was created.
- **Recovery.** `python -m scripts.reset_password "Name"` on the server.
- **Administrator.** `ADMIN_USERNAME` restricts user management to one user.
- **Updates from the interface.** Off unless `APP_SELF_UPDATE=1`; then only for the administrator
  signed in with a password or passkey. Git and pip run as argument lists (no shell), with
  timeouts and no prompts; branch names are checked against the remote's branches; only
  fast-forwards; the remote's address is shown without its credentials. The automatic check only
  fetches (it never changes the checkout) and only the administrator sees what it found.

## Authorization

| Role | Read | Change | Share, merge, delete the property |
| --- | --- | --- | --- |
| Owner | ✓ | ✓ | ✓ |
| Manager | ✓ | ✓ | — |
| Viewer (« Lecture seule ») | ✓ | — (403 on every change under `/properties/<id>/`) | — |

A property always keeps an owner. Every service that loads a property or links two objects
checks that the user is a member; links to objects of inaccessible properties are refused.
Contacts, mail accounts, calendar accounts, API keys and webhooks belong to one user.

## HTTP protections

Implemented in `app/middleware.py`, applied to every response:

- `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: same-origin`.
- **Cross-site requests.** POST, PUT, PATCH and DELETE are refused (403) when `Sec-Fetch-Site` is
  `cross-site` or `same-site`, or `Origin` does not match the host. Behind a reverse proxy, forward
  the original `Host` header.
- **Rate limit.** 1,200 requests a minute per address; 120 on the tenant portal and the API (429).
- **Input.** Empty query parameters are dropped (no 422 from browsers); every form goes through a
  `parse_*` function that validates types, ranges and lengths.

## Data protection

- **Sensitive flag** on documents (identity papers, tax notices, bank details...): hidden from the
  text index (unless `FTS_INDEX_SENSITIVE=1`), JSON exports, AI prompts and filing suggestions;
  included in application ZIPs only when asked. A folder can make its documents sensitive; moving a
  document never clears the flag.
- **Candidates.** Their documents are never stored; only which ones were checked. Closed candidates
  are purged three months after their last change.
- **Former tenants.** Listed for anonymization `PRIVACY_RETENTION_YEARS` after the lease end;
  anonymizing keeps the accounting amounts.
- **Right of access.** A contact's data can be exported as JSON.
- **Tenant portal.** A random token in the link, stored hashed, invalidated when a new link is
  created, when revoked, or some time after the lease ends. The portal shows only that lease.
- **Secrets at rest.** Gmail app passwords, SMTP and CalDAV passwords are stored in the database
  (an account may instead name an environment variable). Protect the database and the backups:
  `chmod 600 .env`, data directory readable by the service account only, encrypted backups.

## Operator duties

1. Never commit `data/`, `.env`, backups, WireGuard `.conf`, `*.crt`, `*.key`, `.p12` (they are in
   `.gitignore` and `.dockerignore`).
2. Never copy a private key (`ca.key`, `server.key`, `.p12`) to a device; install only `ca.crt`.
3. Turn sign-in on before exposing the application beyond the home network; prefer the VPN.
4. Set `APP_BACKUP_PASSPHRASE` and keep it outside the server.
5. Keep the system and the dependencies updated (`pip install -r requirements.txt` after `git pull`).

## Reporting a vulnerability

Open a private security advisory on the repository (GitHub « Security → Report a vulnerability »)
rather than a public issue. Include the release (`/status`), the steps to reproduce and the impact.
