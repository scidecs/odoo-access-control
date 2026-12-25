# -*- coding: utf-8 -*-
"""Check a User: everything that applies to one user, and which rule causes it."""
from odoo import api, fields, models
from odoo.fields import Command

from .access_control_rule import MODEL_LIMITS


class AccessControlPreview(models.TransientModel):
    _name = "access.control.preview"
    _description = "Access Control: check a user"

    user_id = fields.Many2one("res.users", string="User", required=True, domain=[("id", "!=", 1)])
    company_ids = fields.Many2many("res.company", string="Companies Selected",
                                   domain="[('id', 'in', user_company_ids)]",
                                   help="The companies ticked in the company menu. Empty: all companies of the user.")
    user_company_ids = fields.Many2many("res.company", compute="_compute_user_company_ids")
    message = fields.Char(compute="_compute_message")
    line_ids = fields.One2many("access.control.preview.line", "preview_id", string="Limits",
                               compute="_compute_line_ids", store=True)

    @api.depends("user_id")
    def _compute_display_name(self):
        for preview in self:
            preview.display_name = preview.user_id.name or self.env._("Check a User")

    @api.depends("user_id")
    def _compute_user_company_ids(self):
        for preview in self:
            preview.user_company_ids = preview.user_id.sudo().company_ids

    @api.onchange("user_id")
    def _onchange_user_id(self):
        self.company_ids = False

    def _matches(self):
        self.ensure_one()
        user = self.user_id._origin
        if not user:
            return [], ""
        own = user.sudo().company_ids
        return self.env["access.control.rule"]._applicable(user, ((self.company_ids._origin & own) or own).ids)

    @api.depends("user_id", "company_ids")
    def _compute_message(self):
        for preview in self:
            preview.message = preview._matches()[1]

    @api.depends("user_id", "company_ids")
    def _compute_line_ids(self):
        for preview in self:
            preview.line_ids = [Command.clear()] + [
                Command.create(vals) for rule, reason in preview._matches()[0]
                for vals in self._rule_lines(rule, reason)]

    @api.model
    def _rule_lines(self, rule, reason):
        base = {"rule_id": rule.id, "reason": reason}
        flags = rule.model_line_ids._fields
        lines = []
        for line in rule.model_line_ids:
            for flag in MODEL_LIMITS:
                if line[flag]:
                    lines.append({"kind": "record", "target": line.model_id.name, "enforced": "server",
                                  "effect": flags[flag]._description_string(self.env)})
        for line in rule.field_line_ids:
            hide = line.mode == "hide"
            lines.append({"kind": "field", "target": "%s: %s" % (line.model_id.name, line.field_id.field_description),
                          "effect": self.env._("Hidden") if hide else self.env._("Read-only"),
                          "enforced": "screen_export" if hide else "server_direct"})
        for line in rule.element_line_ids:
            lines.append({"kind": line.element_id.kind, "target": "%s: %s" % (line.model_id.name, line.element_id.label),
                          "effect": self.env._("Hidden"), "enforced": "screen"})
        for menu in rule.menu_ids:
            lines.append({"kind": "menu", "target": menu.complete_name, "effect": self.env._("Hidden"), "enforced": "screen"})
        return [dict(base, **line) for line in lines]


class AccessControlPreviewLine(models.TransientModel):
    _name = "access.control.preview.line"
    _description = "Access Control: limit found for a user"
    _order = "kind, target, id"

    preview_id = fields.Many2one("access.control.preview", ondelete="cascade")
    kind = fields.Selection([("record", "Records"), ("field", "Field"), ("button", "Button"), ("tab", "Tab"),
                             ("menu", "Menu")], string="Type")
    target = fields.Char(string="What")
    effect = fields.Char(string="Limit")
    enforced = fields.Selection([
        ("server", "Server: screens and API"),
        ("server_direct", "Server: direct edits, import and API"),
        ("screen_export", "Screens and export only"),
        ("screen", "Screens only"),
    ], string="Where It Holds")
    rule_id = fields.Many2one("access.control.rule", string="Rule", ondelete="cascade")
    reason = fields.Char(string="Why This User")
