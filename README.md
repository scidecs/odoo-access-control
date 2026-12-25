# Access Control Lite

Hide menus, fields, buttons and tabs, and take away Create, Edit, Delete, Duplicate, Archive or Export, per user or
group. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise. Published by [Scidecs](https://www.scidecs.com).

## Install

Copy `scidecs_access_control` into your addons folder, restart Odoo, update the apps list and install
**Access Control Lite**. Nothing changes for anyone until you create a rule.

## Use

1. **Access Control > Rules > New.** Choose groups and/or users, and exceptions if needed. A group also holds the
   users of higher groups that include it: sales managers are in the salesperson group too.
2. Add limits on the tabs **Records**, **Fields**, **Buttons & Tabs** and **Menus**.
3. **Access Control > Check a User** lists what applies to one user, which rule causes it, why, and where it holds.

Users see screen changes after reloading the page.

## What is enforced, and where

| Limit | Screens | Server |
|---|---|---|
| No Create, Edit, Delete | yes | Yes, like an Odoo access right: import, XML-RPC, JSON-RPC and `/json/2` too |
| No Duplicate, No Archive | yes | Yes for the user's own request. Odoo's own steps (a backorder is a copy) still work |
| No Export | yes | Yes, also when the records are reached through another record type |
| Read-only field | yes | Yes for direct edits, imports and API calls. A button such as Confirm may still update it |
| Hidden field | yes, with filters and Group By | Exports only. **A technical user can still read it through the API** |
| Hidden button, tab or menu | yes | **No.** A saved link to the page still opens it |

For data that must stay secret, use Odoo's own access rights and record rules as well. Scheduled actions and code that
run as OdooBot or in superuser mode are never limited. Reading is never limited by this app.

A user who may create records but not duplicate them can still type a copy by hand or send one through the API.
A user who may read records can still copy text from the screen, and download a pivot or graph.

## You can't lock yourself out

- Administrators (Administration / Settings) are not limited unless a rule has *Also Limit Administrators* on.
- Even then one administrator always stays free. OdooBot is never limited.
- This app's own menu and records can't be limited.
- **Pause All Rules** on the rules list switches everything off with one click, and *Resume* brings it back unchanged.

Recovery without the screens, in `odoo-bin shell -d <database>`:

```python
params = env["ir.config_parameter"].sudo()
(getattr(params, "set_str", None) or params.set_param)("scidecs_access_control.paused", "1")
env.cr.commit()
```

Or add the system parameter `scidecs_access_control.paused` with the value `1` under Settings > Technical.

## Companies

A rule with companies applies while one of them is ticked in the company menu. An API call that names no company
counts as all the user's companies.

## Limits to know about

- Custom screens that draw a field with their own code may still show a hidden field.
- Don't make a required field without a default read-only or hidden for people who create records. The rule warns you.
- A tab without a technical name is matched by its label. After adding a language, open the rule and choose the record
  type again so the new label is learned.
- Report (PDF) contents, dashboards, Enterprise spreadsheets and the *Download (vCard)* action on contacts are not changed:
  they can still show a hidden field.
- *Merge* on contacts can't be hidden with a rule and removes the duplicates with Odoo's own full rights, as it does for people without delete rights.
- Limits on one record type don't follow to related ones: to block contacts reached from users, limit contacts. An
  opportunity has its own *Email* field, so hide it there too if you hide it on contacts.

## Development

`scripts/make_series.py <17|18|19|20> <dest>` writes the module for one Odoo version. The tests include real HTTP,
XML-RPC, JSON-RPC and `/json/2` requests that go around the screens.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and
set-up help. *Skip* sends no contact details and is not asked again.

The app checks once a day for updates and critical fixes and shows them in *Access Control > Updates & Alerts*. The daily report
contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts,
record counts for this app and an alert contact if you entered one. Never user names, roles, menu, model or field names, or any business data.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.
