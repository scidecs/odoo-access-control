# -*- coding: utf-8 -*-
"""Server-side enforcement. Every hook leaves superuser mode alone and costs one cache lookup otherwise."""
import functools

from odoo import api, models

from .compat import ODOO_MAJOR

if ODOO_MAJOR >= 20:
    from odoo.fields import Domain


class Base(models.AbstractModel):
    _inherit = "base"

    # ------------------------------------------------------------------ create, edit, delete
    if ODOO_MAJOR >= 20:
        @api.model
        def _access_domain(self, operation):
            if operation != "read" and self.env["access.control.rule"]._is_limited(self._name, operation):
                return Domain.FALSE
            return super()._access_domain(operation)

        def _make_access_error_message(self, operation, domain):
            Rule = self.env["access.control.rule"]
            if operation != "read" and Rule._is_limited(self._name, operation):
                return Rule._access_error(self._name, operation)
            return super()._make_access_error_message(operation, domain)
    elif ODOO_MAJOR == 17:
        @api.model
        def check_access_rights(self, operation, raise_exception=True):
            Rule = self.env["access.control.rule"]
            if operation != "read" and Rule._is_limited(self._name, operation):
                if raise_exception:
                    raise Rule._access_error(self._name, operation)
                return False
            return super().check_access_rights(operation, raise_exception)
    else:
        def _check_access(self, operation):
            Rule = self.env["access.control.rule"]
            if operation != "read" and Rule._is_limited(self._name, operation):
                return self, functools.partial(Rule._access_error, self._name, operation)
            return super()._check_access(operation)

    # ------------------------------------------------------------------ read-only fields, archive, duplicate
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            self.env["access.control.rule"]._guard_values(self, vals_list, creating=True)
        return super().create(vals_list)

    def write(self, vals):
        if vals and not self.env.su:
            self.env["access.control.rule"]._guard_values(self, [vals])
        return super().write(vals)

    def copy(self, default=None):
        if not self.env.su:
            self.env["access.control.rule"]._guard_copy(self)
        return super().copy(default)

    def update_field_translations(self, field_name, *args, **kwargs):
        if not self.env.su:
            self.env["access.control.rule"]._guard_translation(self, field_name)
        return super().update_field_translations(field_name, *args, **kwargs)

    # ------------------------------------------------------------------ export
    def export_data(self, fields_to_export):
        if not self.env.su:
            self.env["access.control.rule"]._guard_export(self, fields_to_export)
        return super().export_data(fields_to_export)

    # ------------------------------------------------------------------ what the web client is told about fields
    @api.model
    def fields_get(self, allfields=None, attributes=None):
        res = super().fields_get(allfields, attributes)
        restrictions = self.env["access.control.rule"]._restrictions()
        if restrictions:
            for name in restrictions["readonly"].get(self._name, ()):
                if "readonly" in res.get(name, ()):
                    res[name]["readonly"] = True
            for name in restrictions["hidden"].get(self._name, ()):
                # Out of filters, Group By and the export dialog
                for attribute in ("searchable", "sortable", "groupable", "exportable"):
                    if attribute in res.get(name, ()):
                        res[name][attribute] = False
        return res
