# 02 — Users, sign-in and access control

Scope: users and the administrator, optional passwords and second factor, passkeys, property
roles and sharing, isolation of each user's data.

## Users

### ACC-001 Users and property ownership

**Statement.** Creating a property SHALL make its creator an owner of it. A user SHALL only see the
properties they are a member of, on every page and list.

**Verified by:**
- `tests/test_app.py::test_user_and_property_creation_assigns_creator_as_owner`
- `tests/test_app.py::test_users_only_see_properties_they_belong_to`
- `tests/test_multi_user.py::test_global_documents_lists_only_member_properties`

### ACC-002 A property always keeps an owner

**Statement.** When the last owner of a property is deleted, a remaining member SHALL be promoted
to owner so that the property is never left without one.

**Verified by:**
- `tests/test_app.py::test_deleting_last_owner_promotes_a_viewer`

### ACC-003 Administrator

**Statement.** When `ADMIN_USERNAME` is set, only the user with that name (case and accents
ignored) SHALL create, rename and delete users and give a first password. When it is empty, every
user MAY manage users.

**Verified by:**
- `tests/test_admin.py::test_is_admin_rules`
- `tests/test_admin.py::test_only_admin_manages_users`

## Sign-in

### ACC-010 Passwords are optional

**Statement.** As long as no user has a password, the application SHALL work with the simple user
switcher and no sign-in page.

**Rationale.** Family use on a home network; sign-in is turned on when the app is exposed.

**Verified by:**
- `tests/test_auth.py::test_without_passwords_nothing_changes`

### ACC-011 First password turns sign-in on

**Statement.** Setting a first password SHALL sign the current browser in and SHALL require every
other browser to sign in. A signed-in user MAY give a first password to another user.

**Verified by:**
- `tests/test_auth.py::test_first_password_signs_this_browser_in_and_locks_others`
- `tests/test_auth.py::test_signed_in_user_gives_a_first_password_to_another`

### ACC-012 Password storage and rules

**Statement.** Passwords SHALL be stored as salted scrypt hashes (`scrypt$...`), never in clear. A
new password SHALL meet a minimum length and be typed twice identically.

**Verified by:**
- `tests/test_auth.py::test_password_hash_round_trip`
- `tests/test_auth.py::test_new_password_rules`

### ACC-013 Sign-in, sign-out and brute-force protection

**Statement.** Users SHALL sign in by choosing their name and typing their password, and SHALL be
able to sign out. A wrong password SHALL answer 400; after five failures, further attempts SHALL
answer 429 for a while. The `next` parameter SHALL only redirect inside the application.

**Verified by:**
- `tests/test_auth.py::test_login_logout_and_rate_limit`
- `tests/test_auth.py::test_login_refuses_external_next`

### ACC-014 Session cookie is authoritative

**Statement.** Once sign-in is on, the signed session SHALL decide who the user is; a forged
`current_user_id` cookie SHALL be ignored.

**Verified by:**
- `tests/test_auth.py::test_session_cookie_overrides_a_forged_user_cookie`

### ACC-015 Second factor (TOTP)

**Statement.** A user MAY enable an authenticator app code (RFC 6238 TOTP, 30 s, 6 digits). Once
enabled, the code SHALL be required at sign-in.

**Verified by:**
- `tests/test_auth.py::test_totp_matches_rfc_6238_vector`
- `tests/test_auth.py::test_authenticator_code_is_required_once_enabled`

### ACC-016 Devices

**Statement.** Users SHALL see their signed-in devices and MAY sign any of them out.

**Verified by:**
- `tests/test_auth.py::test_devices_can_be_signed_out`

### ACC-017 Recovery script

**Statement.** `scripts/reset_password.py` SHALL let an administrator with shell access reset or
remove a user's password and close their sessions; when no password remains, sign-in SHALL be
off. An unknown user name SHALL be an error.

**Verified by:**
- `tests/test_auth.py::test_reset_password_script_turns_sign_in_off`

### ACC-018 Passkeys

**Statement.** A signed-in user MAY register passkeys (WebAuthn, ES256 or RS256 keys, « none » attestation) and sign in with them. The
server SHALL verify origin, challenge, signature and user verification, and SHALL refuse the
assertion when any of them is wrong. A passkey MAY be deleted. The CBOR and base64url decoders
SHALL be implemented with the standard library.

**Verified by:**
- `tests/test_passkeys.py::test_add_a_passkey_then_sign_in_with_it`
- `tests/test_passkeys.py::test_passkey_refuses_wrong_origin_signature_or_missing_verification`
- `tests/test_passkeys.py::test_passkey_can_be_deleted`
- `tests/test_passkeys.py::test_base64url_round_trip`
- `tests/test_passkeys.py::test_cbor_decoder_handles_nested_values`

## Roles and sharing

### ACC-020 Property roles

**Statement.** A member of a property SHALL have one role: owner, manager or viewer. A viewer SHALL
read everything and change nothing (403 on every change). A manager SHALL edit but SHALL NOT
share. Only an owner SHALL add members and change roles.

**Verified by:**
- `tests/test_sharing.py::test_owner_shares_and_changes_roles`
- `tests/test_sharing.py::test_viewer_reads_but_cannot_change_anything`
- `tests/test_sharing.py::test_manager_edits_but_cannot_share`

### ACC-021 Last owner

**Statement.** The last owner of a property SHALL NOT leave it nor be demoted.

**Verified by:**
- `tests/test_sharing.py::test_last_owner_cannot_leave_or_be_demoted`

### ACC-022 Links between objects stay inside accessible properties

**Statement.** A link from one object to another (document, contact, property) SHALL be refused
when the target belongs to a property the user cannot access (for example a parking attached to
another user's apartment). Invalid numbers (such as a surface of `NaN`) SHALL be refused.

**Verified by:**
- `tests/test_app.py::test_invalid_surface_and_inaccessible_link_are_rejected`

### ACC-023 Private contacts

**Statement.** Contacts SHALL be private to the user who created them, including when the property
they are linked to is shared.

**Verified by:**
- `tests/test_contacts.py::test_contacts_are_private_to_their_owner`
- `tests/test_multi_user.py::test_contacts_are_owned_and_invisible_to_other_users`
