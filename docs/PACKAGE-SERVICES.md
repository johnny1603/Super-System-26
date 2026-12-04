# What a client's package covers (2026-12-04)

`core/package_services.py`. Tests: `tests/test_package_services.py`.

## The hole

Every package gate - the organic report and audit, the organic plan, branding, the connection checklist,
"not in your package" - reads `client_journey._chosen_package`. That read returned the package of the ORIGINAL
checkout (or, for an account the owner created, the services ticked on the day it was created) and nothing
else. Payment rows marked `upgrade` were skipped on purpose (they carry no package id) and then forgotten.

So a service added after the first day never became part of the package:

- an upgrade paid through the self-service ladder (more platforms, the full package with organic, the avatar
  add-on, the YouTube add-on) changed the fee and the package NAME, and no gate heard about it;
- an upgrade offered in the chat (organic, branding, a new site, automation) ends in an alert to the owner,
  who closes it by hand - and there was no step at all by which it entered the package.

The system could sell a service and then answer `not_covered`.

## The rule

    covered = purchased + every upgrade since + what the owner added - what the owner removed

One rule for every service. `_chosen_package` = `package_services.apply(client_id, *_purchased(client_id))`,
so every existing gate reads it without being changed.

- **Upgrades.** `/api/upgrade-success` now records on the payment row which services it adds (`tier_id`,
  `services`). `TIER_GRANTS` maps every self-service tier to its services; a tier without an entry fails the
  tests, and if one is ever paid for anyway the owner is alerted by name. Rows written before this date carry
  only a package name and are read from it (`upgrade_keys`). A row that cannot be read adds NOTHING and is
  shown to the owner as unmapped - never guessed.
- **The owner's edit.** Admin -> a client's card -> "services in the package"
  (`GET` / `PUT /api/admin/clients/{id}/services`, admin session). Stored as the difference from what was
  purchased and upgraded (`client_services:<id>`, with its history), so a later upgrade still adds to it. It
  changes what the gates read; it never bills, never touches a connection and never starts anything.
  **This is the step that completes an upgrade closed by hand.** The alert for an in-chat upgrade offer says so.
- **A new account.** The "New Client" form offers the same list, now with organic and branding.

A package that cannot be read stays unreadable and every gate fails closed, as before. An owner's edit never
stands in for a paying client's unreadable purchase.

## A test account is a billing exemption, never a gate exemption

The rule never reads `billing_exempt` to decide what is covered: an internal account without organic is
refused like anyone, and gets it the way a client does - through the edit. (The flag is read in one place: an
owner-created account with no grant row at all may be given its first services from the same edit.)

Two places used to open a gate for an internal account whatever its package said; both were closed on
2026-12-05, after the owner marked the services on client 27's card: `core/branding.coverage` (branding) and
the default of `client_settings.article_package_check` (an article asked for in the chat). The Gmail agent's
`gmail_agent_internal_access` is different and stays: an explicit per-client decision of the owner, off by
default.

## Not verified against production

Whether real upgrade rows exist, and what they look like, was not read (no production access from the
development machine). The owner's view lists every upgrade row of a client with how it was read
(`recorded` / `tier` / `name` / `unmapped`) - that is the check against real data.
