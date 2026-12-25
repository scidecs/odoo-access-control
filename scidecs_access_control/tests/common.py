# -*- coding: utf-8 -*-
import json

from odoo.fields import Command

from ..models.compat import ODOO_MAJOR

USER_GROUPS = "group_ids" if ODOO_MAJOR >= 19 else "groups_id"


class AccessControlMixin:
    """Two companies, a limited user, a free user and helpers to write rules in one line."""

    @classmethod
    def _set_up_access_control(cls):
        env = cls.env
        cls.Rule = env["access.control.rule"]
        cls.company_a = env["res.company"].create({"name": "Access A"})
        cls.company_b = env["res.company"].create({"name": "Access B"})
        cls.group = env["res.groups"].create({"name": "Access Test Team"})
        cls.boss_group = env["res.groups"].create({"name": "Access Test Boss"})
        cls.limited = cls._user("limited", cls.group)
        cls.boss = cls._user("boss", cls.group | cls.boss_group)
        cls.free = cls._user("free", env["res.groups"])
        cls.partner_model = env["ir.model"]._get("res.partner")
        cls.partner = env["res.partner"].create({"name": "Contact", "phone": "123", "comment": "note"})

    @classmethod
    def _user(cls, name, groups, admin=False):
        base = cls.env.ref("base.group_user") | cls.env.ref("base.group_partner_manager") | cls.env.ref(
            "base.group_allow_export")
        if admin:
            base |= cls.env.ref("base.group_system")
        companies = cls.company_a | cls.company_b
        return cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": name, "login": "access_%s" % name, "password": "access_%s" % name,
            "email": "%s@example.com" % name, "company_id": cls.company_a.id,
            "company_ids": [Command.set(companies.ids)], USER_GROUPS: [Command.set((base | groups).ids)]})

    @classmethod
    def _rule(cls, records=None, fields=None, elements=(), menus=(), model="res.partner", **vals):
        """records: flags; fields: {name: mode}; elements: technical names."""
        ir_model = cls.env["ir.model"]._get(model)
        if records:
            vals["model_line_ids"] = [Command.create(dict({"model_id": ir_model.id}, **{flag: True for flag in records}))]
        if fields:
            vals["field_line_ids"] = [Command.create({
                "model_id": ir_model.id, "mode": mode,
                "field_id": cls.env["ir.model.fields"]._get(model, name).id}) for name, mode in fields.items()]
        if elements:
            found = cls.env["access.control.element"]._sync(ir_model)
            vals["element_line_ids"] = [Command.create({
                "model_id": ir_model.id,
                "element_id": found.filtered(lambda e: name in (e.technical_name, e.label))[:1].id}) for name in elements]
        if menus:
            vals["menu_ids"] = [Command.set([menu.id for menu in menus])]
        vals.setdefault("name", "Test rule")
        if "user_ids" not in vals:
            vals.setdefault("group_ids", [Command.set(cls.group.ids)])
        return cls.Rule.create(vals)

    @staticmethod
    def _can(records, operation):
        if ODOO_MAJOR >= 18:
            return records.has_access(operation)
        return records.check_access_rights(operation, raise_exception=False)

    def _rpc(self, model, method, args=(), kwargs=None, url="/web/dataset/call_kw", context=None):
        """A web client call; returns ``(result, error text)``."""
        kwargs = dict(kwargs or {}, context=context or {})
        response = self.url_open(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "call", "params": {
            "model": model, "method": method, "args": list(args), "kwargs": kwargs}}),
            headers={"Content-Type": "application/json"})
        body = response.json()
        error = body.get("error")
        return body.get("result"), error and (error.get("data") or {}).get("message", "error")
