# 13 — Integrations

Scope: Nextcloud agenda and tasks (CalDAV), Web Push notifications, read-only API and webhooks,
progressive web app (installation, offline page, share target).

## Calendar and tasks (CalDAV)

### INT-001 First synchronisation

**Statement.** The first synchronisation with a user's Nextcloud SHALL create one calendar named
« Gestion immobilière » holding both events (VEVENT) and tasks (VTODO), and SHALL send every
deadline and task. Existing calendars SHALL be reused (found by name, including in their URL) and
checked for support of both component types.

**Verified by:**
- `tests/test_calendar_sync.py::test_first_sync_creates_the_calendar_and_sends_everything`
- `tests/test_calendar_sync.py::test_existing_calendars_are_reused_and_checked`
- `tests/test_calendar_sync.py::test_calendar_found_by_the_name_in_its_url`

### INT-002 Two-way changes

**Statement.** Changes made in the application SHALL be sent within seconds and removed items SHALL
be deleted from the server. Tasks ticked, renamed or deleted in Nextcloud SHALL come back to the
application at the next synchronisation. Only the actions that change deadlines SHALL trigger a
synchronisation.

**Verified by:**
- `tests/test_calendar_sync.py::test_changes_in_the_app_are_sent_and_removed_items_deleted`
- `tests/test_calendar_sync.py::test_tasks_ticked_renamed_or_deleted_in_nextcloud_come_back`
- `tests/test_calendar_sync.py::test_changes_that_trigger_a_sync`

### INT-003 Server address and parsing

**Statement.** The server address MAY be given as the Nextcloud root, the DAV root or a calendar URL.
iCalendar data SHALL be unfolded and unescaped when read.

**Verified by:**
- `tests/test_calendar_sync.py::test_server_url_layouts`
- `tests/test_calendar_sync.py::test_parse_vtodo_unfolds_and_unescapes`

### INT-004 Errors and certificates

**Statement.** Authentication, HTTP and network errors SHALL be explained in French and recorded
with the date of the last attempt. A self-signed certificate MAY be accepted when the user asks;
certificate verification SHALL be skipped only in that case.

**Verified by:**
- `tests/test_calendar_sync.py::test_errors_are_explained_and_recorded`
- `tests/test_calendar_sync.py::test_network_errors_are_explained`
- `tests/test_calendar_sync.py::test_self_signed_certificate_can_be_accepted`
- `tests/test_calendar_sync.py::test_http_transport_skips_verification_only_when_asked`

### INT-005 Settings and agenda pages

**Statement.** The settings page SHALL save the server, login and app password and offer a
synchronisation now; the agenda page SHALL show the synchronisation state.

**Verified by:**
- `tests/test_calendar_sync.py::test_settings_and_agenda_routes`

## Push notifications

### INT-006 Contacts sent to Nextcloud

**Statement.** A contact SHALL be sent to its owner's Nextcloud address book only when that user has
a Nextcloud account in their settings (one per user; otherwise the button is disabled and the
request refused). It SHALL become a vCard 3.0 (name, every e-mail and phone, address, roles and
notes, special characters escaped) in the address book named in the settings (« Contacts » by
default, created when missing); sending again SHALL replace the same card, never duplicate it.
Another user SHALL NOT send someone else's contact.

**Verified by:**
- `tests/test_carddav.py::test_contact_becomes_a_vcard_and_is_updated_not_duplicated`
- `tests/test_carddav.py::test_named_addressbook_is_created_and_no_account_means_no_sending`
- `tests/test_carddav.py::test_send_button_only_with_a_nextcloud_account`

### INT-010 Web Push protocol

**Statement.** Notifications SHALL be sent with the Web Push protocol implemented on the standard
library and `cryptography`: payload encryption (RFC 8291, aes128gcm) and VAPID authentication
(RFC 8292) with a server key generated once and kept. Subscriptions with invalid keys SHALL be
refused.

**Verified by:**
- `tests/test_push.py::test_encryption_round_trip`
- `tests/test_push.py::test_vapid_key_is_kept_and_header_verifies`
- `tests/test_push.py::test_subscribe_rejects_bad_keys`

### INT-011 Delivery

**Statement.** A notification SHALL be delivered to every device of the user; a device the push
service reports as gone (404 or 410) SHALL be forgotten.

**Verified by:**
- `tests/test_push.py::test_notify_user_delivers_and_forgets_gone_devices`

### INT-012 Daily digest

**Statement.** A digest of the day's deadlines SHALL be sent once a day, after `NOTIFY_HOUR`, and
SHALL NOT be sent when there is nothing to say. The settings page SHALL offer to turn notifications on.

**Verified by:**
- `tests/test_push.py::test_digest_once_a_day_after_the_hour`
- `tests/test_push.py::test_digest_is_empty_without_deadlines`
- `tests/test_push.py::test_settings_page_offers_notifications`

### INT-013 Weekly summary by e-mail

**Statement.** A user who asks for it SHALL receive on Monday, once, after `NOTIFY_HOUR`, an e-mail
sent from their own mail account to their profile address listing the unpaid rents, the late
deadlines and those of the coming seven days; nothing SHALL be sent when there is nothing to say.
The setting SHALL require a profile address and SHALL offer to send the summary at once.

**Verified by:**
- `tests/test_digest.py::test_weekly_summary_lists_unpaid_rents_late_and_coming_deadlines`
- `tests/test_digest.py::test_weekly_summary_goes_on_monday_once_to_users_who_asked`
- `tests/test_digest.py::test_weekly_summary_setting_and_send_now`

## API and webhooks

### INT-020 Read-only API

**Statement.** The API under `/api/v1/` SHALL require a bearer token created in the settings; only a
hash of the token SHALL be stored; a missing or wrong token SHALL answer 401; a token SHALL only
read the data of its user's properties.

**Verified by:**
- `tests/test_api.py::test_api_needs_a_key_and_reads_only_own_data`
- `tests/test_api.py::test_settings_page`

### INT-021 Signed webhooks

**Statement.** Each activity on a property SHALL be posted as JSON to the webhooks of its members
only, in the background, with headers `X-Immobilier-Event` (the action) and
`X-Immobilier-Signature: sha256=<HMAC-SHA256 of the body with the webhook secret>`. The last delivery
status SHALL be recorded.

**Verified by:**
- `tests/test_api.py::test_webhooks_are_signed_and_sent_for_members`

## Progressive web app

### INT-030 Installable

**Statement.** The manifest SHALL be valid for installation and every file it names SHALL exist.
Every page SHALL link the manifest and offer an install button.

**Verified by:**
- `tests/test_pwa.py::test_manifest_is_installable_and_every_file_exists`
- `tests/test_pwa.py::test_pages_link_the_manifest_and_the_install_button`

### INT-031 Service worker and updates

**Statement.** The service worker SHALL be served from the root with the version of the shell files;
the version SHALL change when a shell file changes, so that clients update. The offline page SHALL
work without a user.

**Verified by:**
- `tests/test_pwa.py::test_service_worker_is_served_from_the_root_with_its_version`
- `tests/test_pwa.py::test_asset_version_changes_with_the_shell_files`
- `tests/test_pwa.py::test_offline_page_needs_no_user`

### INT-032 App badge

**Statement.** The app icon badge SHALL count the overdue items of the current user.

**Verified by:**
- `tests/test_pwa.py::test_badge_counts_overdue_items_of_the_current_user`

### INT-033 Share target

**Statement.** Files shared to the installed app SHALL open a page listing the user's properties and
folders, then be stored in the chosen folder. Without a service worker the share target SHALL
redirect to that page. Bad input and properties of other users SHALL be refused. Folder choices
SHALL be loaded with one query per call.

**Verified by:**
- `tests/test_pwa.py::test_share_page_lists_properties_and_folders`
- `tests/test_pwa.py::test_share_target_without_worker_redirects_to_the_share_page`
- `tests/test_pwa.py::test_shared_files_are_stored_in_the_chosen_folder`
- `tests/test_pwa.py::test_share_upload_rejects_bad_input_and_other_users_properties`
- `tests/test_pwa.py::test_folder_choices_use_one_query_per_call`
