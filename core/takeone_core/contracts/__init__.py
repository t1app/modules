"""The contracts: every boundary between our modules and the AI, the platform and each
other, in one package (docs/modules/standard.md).

Rules:

- The one entry point. A module imports from `takeone_core` only `takeone_core.contracts`
  and the plain utilities in the boundary test's allow-list. The platform and the hub know
  a module only through `contracts.declaration`.
- Definitions only. The contracts hold dataclasses, protocols, exceptions, signals, small
  helpers over them, and the one-line hook lookups. They hold no models, requests, jobs or
  mounting. From the rest of core they import only `capabilities`, `money`, `refusals`,
  `tenancy.context` and `themes.project`; defaults that live in machinery are named by
  dotted path, never imported. The exceptions import core's machinery inside the function,
  never at import time: `modules.py`'s reads and `visit_me`, `platform.py`'s addresses
  and `site_details`, `exports.py`'s service functions, `media.py`, `files.py`,
  `notify.py` and `happenings.py`'s `kinds`.
- One package. A new boundary goes into one of these files, never into a new top-level
  core module.
- Only `platform.py` reads a hook's setting.
- No legacy. Nothing is re-exported from an old path, and this file imports nothing.

The files:

- `declaration.py`: what a module offers, in groups it fills only when it has them
  (`Settings`, `Doors`, `Website`, `Data`, `Assistant`), and the registry of declared
  modules.
- `tools.py`: the AI's tool contract, which the platform serves over its MCP server,
  `module_event`, which tells a turn how work its tool started went, and the website's switch
  over the AI's live actions (`Tool.live`, `require_live`).
- `platform.py`: what the platform provides: the hooks it fills, one function each
  (`site_owner`, `site_email`, `change_site`, `capabilities_of`, `plan_limit`), with
  `SITE_CHANGE_ACTION`; the website's details (`site_details`) and its name (`site_name`);
  and the addresses `site_address`, `dashboard_link`, `content_link`, `settings_page` and
  `website_settings_page`.
- `notify.py`: `email_owner`, `email_visitor` and `email_client`, the only way a module sends
  an email.
- `happenings.py`: what happened to a client (`Happening`, `record`), the kinds a module
  declares (`Kind`, `Value`, `kinds`); the module that keeps them registers the
  implementation (`register_happenings`).
- `modules.py`: what a module asks of the module registry: `is_enabled`,
  `require_enabled` (`ModuleOff`), `values`, and the signals `module_switched`,
  `settings_changed`, `prefix_changed` and `media_changed`; a module's regular work inside
  every website (`Sweep`), and a visit at a time of its own (`visit_me`). The machinery
  (`takeone_core.modules.service`, `takeone_core.tenancy.visits`) is imported inside the
  functions.
- `exports.py`: a module's data as a download: `Export`, `Table`, `Column` (what the module
  declares), `page` (one page of a queryset), and core's service, which the content API's
  downloads call: `start`, `get`, `open_file` (`Download`, `Prepared`, `ExportRefused`).
- `screens.py`: a module's status panels in the app's settings, as a schema: `Panel`, `Field`
  and `Action`.
- `content.py`: the content types a module declares: `ContentType` with its `Field`s,
  `Column`s, `Filter`s and `Action`s, and what its functions get and answer (`ListQuery`,
  `Saved`, `Done`, `Attachment`). Core builds the API from them (`takeone_core.content`).
- `media.py`: `adopt`, with which a module takes over the photos its item names, and the
  website's image library (`pictures`, `replace_picture`, `delete_picture` and others).
- `files.py`: the files that visitors of a website send: `check`, `keep`, `keep_until`,
  `open_file` and `drop`.
- `payments.py`: the payments contract modules share.
- `visitors.py`: who is signed in on the website, as a `Profile` any module may read
  (`signed_in_visitor`), and the signal `visitors_removed`; the visitors module registers
  the implementation (`register_visitors`).
- `testing.py`: every stand-in for tests (`FakePayments`, `fake_payments`,
  `declarations_restored`), and `ContentClient`, which asks the content API as a member's
  browser or a program does.
"""
