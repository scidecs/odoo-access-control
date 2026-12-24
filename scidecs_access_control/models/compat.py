# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 18, 19 and 20."""
from odoo import api, models, release
from odoo.http import request

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields


# Odoo 20 moved ``ormcache`` to ``odoo.api``; importing it from tools warns there.
if hasattr(api, "ormcache"):
    ormcache = api.ormcache
else:
    from odoo.tools import ormcache  # noqa: F401

# All groups of a user, implied ones included.
USER_GROUPS_FIELD = "all_group_ids" if ODOO_MAJOR >= 19 else "groups_id"

# List views were called "tree" up to Odoo 17.
LIST_VIEW = "list" if ODOO_MAJOR >= 18 else "tree"


def user_group_ids(user):
    """Ids of all groups of a user, implied ones included."""
    return set(user._get_group_ids() if hasattr(user, "_get_group_ids") else user.groups_id.ids)


def clear_caches(env):
    """Drop the per-user caches in every worker (signalled at commit)."""
    if ODOO_MAJOR >= 20:
        env.transaction.invalidate_ormcache()
    else:
        env.registry.clear_cache()


# ``method`` of an XML-RPC call: the body was already consumed, so the caller must assume the worst.
ANY = "*"


def direct_call():
    """The ORM call a user or an API client asked for: ``(model, method, payload)``.

    ``None`` outside a request (cron, shell) and in ordinary web routes, where Odoo's own code decides
    what to write.
    """
    if not request:
        return None
    path = request.httprequest.path
    params = request.params or {}
    if path.startswith(("/web/dataset/call_kw", "/web/dataset/call_button")):
        return params.get("model"), params.get("method"), [params.get("args"), params.get("kwargs")]
    if path.startswith("/json/2/"):
        parts = path.split("/")
        if len(parts) >= 5:
            return parts[3], parts[4], dict(params)
        return ANY, ANY, None
    if path.startswith("/jsonrpc"):
        args = params.get("args") or []
        if params.get("service") != "object" or len(args) < 5:
            return None
        return args[3], args[4], list(args[5:])
    if path.startswith("/xmlrpc"):
        return ANY, ANY, None
    return None


def payload_names(value, with_strings=False):
    """Every dictionary key in a call's payload; with ``with_strings`` also listed column names (imports)."""
    names, stack = set(), [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            names.update(key for key in item if isinstance(key, str))
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif with_strings and isinstance(item, str) and len(item) < 200:
            names.update(item.split("/"))
    return names
