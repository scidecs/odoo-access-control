# -*- coding: utf-8 -*-
"""Rules, and the one cached answer the rest of the app asks for: what is limited for this user, now?"""
from collections import defaultdict

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request
from odoo.tools import frozendict

from .compat import (
    LIST_VIEW, USER_GROUPS_FIELD, clear_caches, direct_call, ormcache, payload_names, sql_constraints, user_group_ids)
from .scidecs_usage import MODULE, config_param, set_config_param

PAUSED = MODULE + ".paused"
OWN_PREFIX = "access.control."

# Flag on the rule line -> name used in the restrictions
MODEL_LIMITS = {
    "no_create": "create",
    "no_write": "write",
    "no_unlink": "unlink",
    "no_copy": "copy",
    "no_archive": "archive",
    "no_export": "export",
}
# ORM methods the web client, the import screen and API clients call to change values themselves.
# Anything else (a Confirm button, a wizard) is Odoo's own logic and may still set a read-only field.
WRITE_METHODS = {
    "write", "create", "web_save", "web_save_multi", "web_save_offline", "web_resequence", "name_create",
    "load", "execute_import", "update_field_translations", "web_override_translations",
}
IMPORT_METHODS = {"load", "execute_import"}
ARCHIVE_METHODS = {"action_archive", "action_unarchive", "toggle_active"}

EMPTY = frozendict()


class AccessControlRule(models.Model):
    _name = "access.control.rule"
    _description = "Access Control Rule"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, string="Enabled")
    note = fields.Text(string="Notes")

    group_ids = fields.Many2many("res.groups", "access_control_rule_group_rel", "rule_id", "group_id", string="Groups",
                                 help="Everyone in one of these groups. A group also contains the users of higher "
                                      "groups that include it, e.g. sales managers are in the salesperson group.")
    user_ids = fields.Many2many("res.users", "access_control_rule_user_rel", "rule_id", "user_id", string="Users")
    except_group_ids = fields.Many2many("res.groups", "access_control_rule_except_group_rel", "rule_id", "group_id",
                                        string="Except Groups")
    except_user_ids = fields.Many2many("res.users", "access_control_rule_except_user_rel", "rule_id", "user_id",
                                       string="Except Users")
    company_ids = fields.Many2many("res.company", "access_control_rule_company_rel", "rule_id", "company_id",
                                   string="Companies",
                                   help="Applies while one of these companies is selected in the company menu. "
                                        "Empty: always applies.")
    include_admins = fields.Boolean(
        string="Also Limit Administrators",
        help="Off: users with the Administration / Settings right are never limited by this rule. On: they are, but "
             "one administrator always stays free so nobody can lock the database.")

    menu_ids = fields.Many2many("ir.ui.menu", "access_control_rule_menu_rel", "rule_id", "menu_id",
                                string="Hidden Menus", context={"ir.ui.menu.full_list": True})
    model_line_ids = fields.One2many("access.control.rule.model", "rule_id", string="Record Limits", copy=True)
    field_line_ids = fields.One2many("access.control.rule.field", "rule_id", string="Field Limits", copy=True)
    element_line_ids = fields.One2many("access.control.rule.element", "rule_id", string="Buttons and Tabs", copy=True)

    summary = fields.Char(compute="_compute_summary", string="Limits")
    affected_count = fields.Integer(compute="_compute_affected_count", string="Users Limited")
    is_paused = fields.Boolean(compute="_compute_is_paused")

    # ------------------------------------------------------------------ computes
    @api.depends("menu_ids", "model_line_ids", "field_line_ids", "element_line_ids")
    def _compute_summary(self):
        for rule in self:
            parts = []
            if rule.model_line_ids:
                parts.append(self.env._("Records: %s", len(rule.model_line_ids)))
            if rule.field_line_ids:
                parts.append(self.env._("Fields: %s", len(rule.field_line_ids)))
            if rule.element_line_ids:
                parts.append(self.env._("Buttons and tabs: %s", len(rule.element_line_ids)))
            if rule.menu_ids:
                parts.append(self.env._("Menus: %s", len(rule.menu_ids)))
            rule.summary = ", ".join(parts) or self.env._("Nothing yet")

    @api.depends("group_ids", "user_ids", "except_group_ids", "except_user_ids", "include_admins", "company_ids")
    def _compute_affected_count(self):
        for rule in self:
            rule.affected_count = len(rule._affected_users())

    def _compute_is_paused(self):
        self.is_paused = self._paused()

    # ------------------------------------------------------------------ checks
    @api.constrains("active", "group_ids", "user_ids")
    def _check_target(self):
        for rule in self:
            if rule.active and not rule.group_ids and not rule.user_ids:
                raise ValidationError(self.env._("Choose at least one group or user for the rule \"%s\".", rule.name))

    @api.constrains("menu_ids")
    def _check_menus(self):
        own = self._own_menu_ids()
        for rule in self:
            if own & set(rule.menu_ids.ids):
                raise ValidationError(self.env._("The Access Control menu can't be hidden: you would lose the way back."))

    # ------------------------------------------------------------------ cache
    @api.model_create_multi
    def create(self, vals_list):
        rules = super().create(vals_list)
        clear_caches(self.env)
        return rules

    def write(self, vals):
        res = super().write(vals)
        clear_caches(self.env)
        return res

    def unlink(self):
        res = super().unlink()
        clear_caches(self.env)
        return res

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        if not (default or {}).get("name"):
            for rule, vals in zip(self, vals_list):
                vals["name"] = self.env._("%s (copy)", rule.name)
        return vals_list

    # ------------------------------------------------------------------ who
    @api.model
    def _paused(self):
        return str(config_param(self.env, PAUSED) or "").strip().lower() in ("1", "true", "yes", "on")

    @api.model
    def _own_menu_ids(self):
        root = self.env.ref(MODULE + ".menu_scidecs_access_control_root", raise_if_not_found=False)
        if not root:
            return set()
        return set(self.env["ir.ui.menu"].sudo().with_context(**{"ir.ui.menu.full_list": True, "active_test": False})
                   .search([("id", "child_of", root.id)]).ids)

    def _match_reason(self, user, company_ids=None):
        """Why this rule targets ``user`` (a sentence), or ``False``. Administrators are handled by the caller."""
        self.ensure_one()
        if company_ids is not None and self.company_ids and not set(company_ids) & set(self.company_ids.ids):
            return False
        if user in self.except_user_ids:
            return False
        user_groups = user_group_ids(user)
        if user_groups & set(self.except_group_ids.ids):
            return False
        if user in self.user_ids:
            return self.env._("Chosen by name in the rule")
        matched = self.group_ids.filtered(lambda group: group.id in user_groups)
        if matched:
            return self.env._("Member of %s", ", ".join(matched.mapped("display_name")))
        return False

    @api.model
    def _administrators(self):
        return self.env["res.users"].sudo().search([
            ("share", "=", False), ("id", "!=", SUPERUSER_ID),
            (USER_GROUPS_FIELD, "in", self.env.ref("base.group_system").ids),
        ], order="id")

    @api.model
    def _protected_admin(self):
        """The administrator no rule can touch, needed only when every administrator is limited by some rule."""
        admins = self._administrators()
        strict = self.sudo().search([("include_admins", "=", True)])
        if any(not any(rule._match_reason(admin) for rule in strict) for admin in admins):
            return admins.browse()
        return admins[:1]

    def _affected_users(self):
        """Users this rule limits in at least one company."""
        self.ensure_one()
        rule = self.sudo()
        groups, users = rule.group_ids._origin.ids, rule.user_ids._origin.ids
        if not groups and not users:
            return self.env["res.users"]
        found = self.env["res.users"].sudo().search([
            ("id", "!=", SUPERUSER_ID), "|", ("id", "in", users), (USER_GROUPS_FIELD, "in", groups)])
        if rule.company_ids:
            found = found.filtered(lambda user: user.company_ids & rule.company_ids._origin)
        found -= rule.except_user_ids._origin
        if rule.except_group_ids:
            found -= found.filtered_domain([(USER_GROUPS_FIELD, "in", rule.except_group_ids._origin.ids)])
        admins = self._administrators()
        found -= self._protected_admin() if rule.include_admins else admins
        return found.with_env(self.env)

    @api.model
    def _applicable(self, user, company_ids):
        """``(rules with their reason, why nothing applies)`` for a user working in ``company_ids``."""
        user = user.sudo()
        if self._paused():
            return [], self.env._("All rules are paused.")
        if user.id == SUPERUSER_ID:
            return [], self.env._("OdooBot, the system user, is never limited.")
        matches = []
        for rule in self.sudo().search([]):
            reason = rule._match_reason(user, company_ids)
            if reason:
                matches.append((rule, reason))
        if matches and self.env.ref("base.group_system").id in user_group_ids(user):
            matches = [(rule, reason) for rule, reason in matches if rule.include_admins]
            if not matches:
                return [], self.env._("Administrators are only limited by rules with \"Also Limit Administrators\" on.")
            if user in self._protected_admin():
                return [], self.env._("Every administrator is limited by a rule, so this one is kept free.")
        return matches, "" if matches else self.env._("No rule targets this user in the selected companies.")

    # ------------------------------------------------------------------ what
    @api.model
    def _requested_companies(self, use_cookie=False):
        ids = self.env.context.get("allowed_company_ids")
        if not ids and use_cookie and request:
            # Menus are loaded without a context: the company menu's choice is only in this cookie.
            cookie = request.httprequest.cookies.get("cids") or ""
            ids = [int(part) for part in cookie.replace(",", "-").split("-") if part.isdigit()]
        if not isinstance(ids, (list, tuple)):
            return ()
        return tuple(sorted({i for i in ids if isinstance(i, int)}))

    @api.model
    def _restrictions(self, use_cookie=False):
        """What is limited for the current user; an empty mapping for superuser mode and unlimited users."""
        if self.env.su or not self.env.uid or self.env.uid == SUPERUSER_ID:
            return EMPTY
        return self._restrictions_of(self.env.uid, self._requested_companies(use_cookie))

    @api.model
    @ormcache("uid", "requested")
    def _restrictions_of(self, uid, requested):
        env = self.with_context({}).sudo().env
        user = env["res.users"].browse(uid)
        own = user._get_company_ids()
        # Companies the user doesn't have are ignored; naming none means all of the user's companies.
        company_ids = [i for i in requested if i in own] or list(own)
        matches, _why = env[self._name]._applicable(user, company_ids)
        if not matches:
            return EMPTY
        menus, limits, hidden, readonly, elements = set(), defaultdict(set), defaultdict(set), defaultdict(set), defaultdict(set)
        for rule, _reason in matches:
            menus.update(rule.menu_ids.ids)
            for line in rule.model_line_ids:
                limits[line.model_id.model].update(line._limits())
            for line in rule.field_line_ids:
                target = hidden if line.mode == "hide" else readonly
                target[line.field_id.model].add(line.field_id.name)
            for line in rule.element_line_ids:
                elements[line.model_id.model].add(line.element_id._key())
        menus -= self._own_menu_ids()

        def freeze(mapping):
            return frozendict({model: frozenset(values) for model, values in mapping.items()
                               if model and not model.startswith(OWN_PREFIX)})
        return frozendict(menus=frozenset(menus), limits=freeze(limits), hidden=freeze(hidden),
                          readonly=freeze(readonly), elements=freeze(elements))

    @api.model
    def _is_limited(self, model_name, what):
        restrictions = self._restrictions()
        return bool(restrictions) and what in restrictions["limits"].get(model_name, ())

    # ------------------------------------------------------------------ enforcement
    @api.model
    def _error(self, model_name, text):
        label = self.env["ir.model"].sudo()._get(model_name).name or model_name
        return AccessError("%s\n\n%s" % (
            text % {"model": label},
            self.env._("This is set by a rule in the Access Control app. Ask your administrator if you need it.")))

    @api.model
    def _access_error(self, model_name, operation):
        return self._error(model_name, {
            "create": self.env._("You can't create records of \"%(model)s\"."),
            "write": self.env._("You can't edit records of \"%(model)s\"."),
            "unlink": self.env._("You can't delete records of \"%(model)s\"."),
        }[operation])

    @api.model
    def _guard_copy(self, records):
        """Refuse Duplicate asked for by a user; Odoo's own copies (a backorder, a reversal) go on."""
        if not self._is_limited(records._name, "copy"):
            return
        call = direct_call()
        if call and call[1] == "copy" and call[0] == records._name:
            raise self._error(records._name, self.env._("You can't duplicate records of \"%(model)s\"."))

    @api.model
    def _guard_values(self, records, vals_list, creating=False):
        """Refuse values a user sends for a read-only field, and archiving where it is not allowed."""
        restrictions = self._restrictions()
        if not restrictions:
            return
        name = records._name
        locked = restrictions["readonly"].get(name)
        active = not creating and "archive" in restrictions["limits"].get(name, ()) and records._active_name
        if not locked and not active:
            return
        # On creation an empty value is what a form sends for a field the user could not fill in.
        touched = {field for vals in vals_list for field, value in vals.items()
                   if locked and field in locked and (value or not creating)}
        archiving = active and any(
            active in vals and any(bool(record[active]) != bool(vals[active]) for record in records.sudo())
            for vals in vals_list)
        if not touched and not archiving:
            return
        call = direct_call()
        if not call:
            return
        model, method, payload = call
        if archiving and method in ARCHIVE_METHODS and model == name:
            raise self._archive_error(name)
        if method not in WRITE_METHODS:
            return
        # Values Odoo computes while saving are fine: only what the caller sent counts.
        sent = payload_names(payload, with_strings=method in IMPORT_METHODS)
        touched &= sent
        archiving = archiving and active in sent
        if archiving:
            raise self._archive_error(name)
        if touched:
            raise self._readonly_error(records, touched)

    @api.model
    def _archive_error(self, model_name):
        return self._error(model_name, self.env._("You can't archive or unarchive records of \"%(model)s\"."))

    @api.model
    def _readonly_error(self, records, names):
        labels = records.sudo().fields_get(sorted(names), ["string"])
        text = self.env._("These fields of \"%(model)s\" are read-only for you:")
        return self._error(records._name, text + " " + ", ".join(
            sorted(labels[n]["string"] for n in names if n in labels)).replace("%", "%%"))

    @api.model
    def _guard_translation(self, records, field_name):
        restrictions = self._restrictions()
        if restrictions and field_name in restrictions["readonly"].get(records._name, ()) and direct_call():
            raise self._readonly_error(records, {field_name})

    @api.model
    def _guard_export(self, records, paths):
        """Refuse an export of a limited model or a hidden field, also when reached through a related record."""
        restrictions = self._restrictions()
        if not restrictions:
            return
        limits, hidden = restrictions["limits"], restrictions["hidden"]
        denied = self.env._("You can't export records of \"%(model)s\".")
        if "export" in limits.get(records._name, ()):
            raise self._error(records._name, denied)
        for path in paths:
            model = self.env[records._name]
            for part in str(path).replace(":", "/").split("/"):
                field = model._fields.get(part.split("@")[0].split(".")[0])
                if "export" in limits.get(model._name, ()) and part not in ("id", ".id"):
                    raise self._error(model._name, denied)
                if not field:
                    break
                if field.name in hidden.get(model._name, ()):
                    raise self._error(model._name, self.env._(
                        "A field of \"%(model)s\" in this export is hidden for you. Remove it and try again.")
                        + " (%s)" % field.name)
                if not field.relational:
                    break
                model = self.env[field.comodel_name]

    # ------------------------------------------------------------------ buttons
    @api.model
    def _require_admin(self):
        if not self.env.su and not self.env.user.has_group("base.group_system"):
            raise UserError(self.env._("Only an administrator can do this."))

    @api.model
    def _set_paused(self, paused):
        self._require_admin()
        set_config_param(self.env, PAUSED, "1" if paused else False)
        clear_caches(self.env)
        return {"type": "ir.actions.client", "tag": "reload"}

    @api.model
    def action_pause_all(self, *args):
        return self._set_paused(True)

    @api.model
    def action_resume_all(self, *args):
        return self._set_paused(False)

    def action_affected_users(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Users Limited by %s", self.name),
            "res_model": "res.users",
            "view_mode": "list,form",
            "domain": [("id", "in", self._affected_users().ids)],
            "context": {"create": False},
        }

    # The list shows one of two header buttons: Pause or Resume.
    @api.model
    def _get_view_cache_key(self, view_id=None, view_type="form", **options):
        return super()._get_view_cache_key(view_id, view_type, **options) + (self._paused(),)

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == LIST_VIEW:
            drop = "action_pause_all" if self._paused() else "action_resume_all"
            for node in arch.xpath("//header/button[@name='%s']" % drop):
                node.getparent().remove(node)
        return arch, view


class AccessControlLine(models.AbstractModel):
    """Lines change what a rule does, so they clear the same cache."""
    _name = "access.control.line.mixin"
    _description = "Access Control: line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        clear_caches(self.env)
        return lines

    def write(self, vals):
        res = super().write(vals)
        clear_caches(self.env)
        return res

    def unlink(self):
        res = super().unlink()
        clear_caches(self.env)
        return res

    @api.constrains("model_id")
    def _check_model(self):
        for line in self:
            name = line.model_id.model or ""
            if name.startswith(OWN_PREFIX):
                raise ValidationError(self.env._("Access Control can't limit itself: you would lose the way back."))
            if name in self.env and (self.env[name]._abstract or self.env[name]._transient):
                raise ValidationError(self.env._(
                    "\"%s\" is a temporary screen, not a stored record type. Choose another one.", line.model_id.name))


class AccessControlRuleModel(models.Model):
    _name = "access.control.rule.model"
    _description = "Access Control: record limits"
    _inherit = ["access.control.line.mixin"]
    _order = "rule_id, id"
    _rec_name = "model_id"

    rule_id = fields.Many2one("access.control.rule", required=True, ondelete="cascade", index=True)
    model_id = fields.Many2one("ir.model", string="Record Type", required=True, ondelete="cascade",
                               domain=[("transient", "=", False), ("model", "not like", OWN_PREFIX)])
    no_create = fields.Boolean(string="No Create")
    no_write = fields.Boolean(string="No Edit")
    no_unlink = fields.Boolean(string="No Delete")
    no_copy = fields.Boolean(string="No Duplicate")
    no_archive = fields.Boolean(string="No Archive")
    no_export = fields.Boolean(string="No Export")

    sql_constraints(locals(), ("rule_model_uniq", "UNIQUE(rule_id, model_id)",
                               "This record type is already in the rule. Change its line instead."))

    def _limits(self):
        self.ensure_one()
        return [name for flag, name in MODEL_LIMITS.items() if self[flag]]

    @api.constrains("model_id", *MODEL_LIMITS)
    def _check_something(self):
        for line in self:
            if not line._limits():
                raise ValidationError(self.env._("Switch on at least one limit for \"%s\".", line.model_id.name))


class AccessControlRuleField(models.Model):
    _name = "access.control.rule.field"
    _description = "Access Control: field limits"
    _inherit = ["access.control.line.mixin"]
    _order = "rule_id, id"
    _rec_name = "field_id"

    rule_id = fields.Many2one("access.control.rule", required=True, ondelete="cascade", index=True)
    model_id = fields.Many2one("ir.model", string="Record Type", required=True, ondelete="cascade",
                               domain=[("transient", "=", False), ("model", "not like", OWN_PREFIX)])
    field_id = fields.Many2one("ir.model.fields", string="Field", required=True, ondelete="cascade",
                               domain="[('model_id', '=', model_id)]")
    mode = fields.Selection([("hide", "Hide"), ("readonly", "Read-only")], string="Limit", required=True, default="hide")
    warning = fields.Char(compute="_compute_warning", string="Note")

    sql_constraints(locals(), ("rule_field_mode_uniq", "UNIQUE(rule_id, field_id, mode)",
                               "This field is already in the rule with the same limit."))

    @api.depends("field_id", "mode")
    def _compute_warning(self):
        for line in self:
            field = line.field_id.model in self.env and self.env[line.field_id.model]._fields.get(line.field_id.name)
            line.warning = field and field.required and not field.default and not field.compute and not field.related and (
                self.env._("Required field: these users can't fill it in on new records.")) or False

    @api.onchange("model_id")
    def _onchange_model_id(self):
        if self.field_id.model_id != self.model_id:
            self.field_id = False

    @api.constrains("model_id", "field_id")
    def _check_field(self):
        for line in self:
            if line.field_id.model_id != line.model_id:
                raise ValidationError(self.env._("The field \"%(field)s\" doesn't belong to \"%(model)s\".",
                                                 field=line.field_id.field_description, model=line.model_id.name))


class AccessControlRuleElement(models.Model):
    _name = "access.control.rule.element"
    _description = "Access Control: hidden button or tab"
    _inherit = ["access.control.line.mixin"]
    _order = "rule_id, id"
    _rec_name = "element_id"

    rule_id = fields.Many2one("access.control.rule", required=True, ondelete="cascade", index=True)
    model_id = fields.Many2one("ir.model", string="Record Type", required=True, ondelete="cascade",
                               domain=[("transient", "=", False), ("model", "not like", OWN_PREFIX)])
    element_id = fields.Many2one("access.control.element", string="Button or Tab", required=True, ondelete="cascade",
                                 domain="[('model_id', '=', model_id)]")

    sql_constraints(locals(), ("rule_element_uniq", "UNIQUE(rule_id, element_id)",
                               "This button or tab is already in the rule."))

    @api.onchange("model_id")
    def _onchange_model_id(self):
        if self.element_id.model_id != self.model_id:
            self.element_id = False
        if self.model_id:
            self.env["access.control.element"]._sync(self.model_id._origin or self.model_id)

    @api.constrains("model_id", "element_id")
    def _check_element(self):
        for line in self:
            if line.element_id.model_id != line.model_id:
                raise ValidationError(self.env._("\"%(element)s\" isn't on the screens of \"%(model)s\".",
                                                 element=line.element_id.display_name, model=line.model_id.name))
