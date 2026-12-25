# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 17, 18, 19 and 20."""
import contextvars
import functools

from odoo import api, models, release
from odoo.http import request
from odoo.service import model as service_model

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


# XML-RPC and /jsonrpc calls run detached from the web request, so nothing there tells which method a
# client asked for. Odoo sends them all through ``execute_cr``: remember the call while it runs.
_external_call = contextvars.ContextVar("scidecs_access_control_call", default=None)


def _remember_external_calls():
    execute_cr = service_model.execute_cr
    if hasattr(execute_cr, "_scidecs_access_control"):
        return

    @functools.wraps(execute_cr)
    def wrapper(cr, uid, obj, method, *args, **kw):
        token = _external_call.set((obj, method, [args, kw]))
        try:
            return execute_cr(cr, uid, obj, method, *args, **kw)
        finally:
            _external_call.reset(token)
    wrapper._scidecs_access_control = True
    service_model.execute_cr = wrapper


_remember_external_calls()


def direct_call():
    """The ORM call a user or an API client asked for: ``(model, method, payload)``.

    ``None`` when nobody asked for one (cron, shell) and in ordinary web routes, where Odoo's own code
    decides what to write.
    """
    external = _external_call.get()
    if external or not request:
        return external
    path = request.httprequest.path
    params = request.params or {}
    if path.startswith(("/web/dataset/call_kw", "/web/dataset/call_button")):
        return params.get("model"), params.get("method"), [params.get("args"), params.get("kwargs")]
    if path.startswith("/json/2/"):
        return params.get("__model__"), params.get("__method__"), dict(params)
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
