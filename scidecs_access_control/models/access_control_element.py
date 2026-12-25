# -*- coding: utf-8 -*-
"""The buttons and tabs found on a record type's screens, so an administrator can pick them by label."""
import logging

from odoo import api, fields, models

from .compat import LIST_VIEW, clear_caches, sql_constraints

_logger = logging.getLogger(__name__)

VIEW_TYPES = ("form", LIST_VIEW, "kanban")
BUTTON_TYPES = ("object", "action")


def node_label(node):
    """The text a user sees on a button or tab, as well as the view tells."""
    for attribute in ("string", "title", "aria-label", "data-tooltip"):
        if node.get(attribute):
            return node.get(attribute).strip()
    for child in node.iter("field", "span"):
        if child is not node and child.get("string"):
            return child.get("string").strip()
    return " ".join(" ".join(text for text in node.itertext() if text).split())[:80]


def node_key(node):
    """``(kind, technical name)`` of a button or tab, or ``None`` for any other node."""
    if node.tag == "page":
        return "tab", node.get("name") or ""
    if node.tag in ("button", "a") and node.get("type") in BUTTON_TYPES and node.get("name"):
        return "button", node.get("name")
    return None


class AccessControlElement(models.Model):
    _name = "access.control.element"
    _description = "Access Control: button or tab on a screen"
    _order = "model_id, kind desc, label, id"
    _rec_names_search = ["label", "technical_name"]

    model_id = fields.Many2one("ir.model", string="Record Type", required=True, ondelete="cascade", index=True)
    kind = fields.Selection([("button", "Button"), ("tab", "Tab")], required=True)
    technical_name = fields.Char(default="", index=True)
    label = fields.Char(required=True)
    labels = fields.Text(help="The label in every installed language, for tabs that have no technical name.")

    sql_constraints(locals(), ("element_uniq", "UNIQUE(model_id, kind, technical_name, label)",
                               "This button or tab is already listed."))

    @api.depends("label", "technical_name", "kind")
    def _compute_display_name(self):
        kinds = dict(self._fields["kind"]._description_selection(self.env))
        for element in self:
            name = "%s: %s" % (kinds.get(element.kind, ""), element.label or element.technical_name or "")
            if element.technical_name and element.technical_name != element.label:
                name += " (%s)" % element.technical_name
            element.display_name = name

    def _key(self):
        """What the screens are matched with: the technical name, or the labels when there is none."""
        self.ensure_one()
        labels = () if self.technical_name else tuple(sorted(set((self.labels or self.label or "").split("\n"))))
        return self.kind, self.technical_name or "", labels

    @api.model
    def _scan(self, model_name):
        """``{(kind, name, first label): all labels}`` on the main screens of a model, leaving out embedded lists."""
        View = self.env["ir.ui.view"].sudo()
        languages = ["en_US"] + [code for code, _name in self.env["res.lang"].get_installed() if code != "en_US"]
        found = {}
        for view in View.search([("model", "=", model_name), ("mode", "=", "primary"), ("type", "in", VIEW_TYPES)], limit=60):
            columns = []
            for lang in languages:
                try:
                    arch = view.with_context(lang=lang)._get_combined_arch()
                except Exception as err:  # one broken custom view must not hide the others
                    _logger.info("Access Control skipped view %s (%s)", view.id, err)
                    break
                columns.append([(node_key(node), node_label(node)) for node in arch.iter("button", "a", "page")
                                if node_key(node) and not any(up.tag == "field" for up in node.iterancestors())])
            if not columns:
                continue
            for index, (key, label) in enumerate(columns[0]):
                kind, name = key
                label = label or name
                if not label:
                    continue
                known = next((k for k in found if name and k[:2] == key), None)
                if known and known[2] == name and label != name:  # a later screen has a readable label
                    found[(kind, name, label)] = found.pop(known) | {label}
                    continue
                labels = found.setdefault(known or (kind, name, label), {label})
                labels.update(column[index][1] for column in columns[1:]
                              if len(column) == len(columns[0]) and column[index][1])
        return found

    @api.model
    def _sync(self, model):
        """List what is on the screens of ``model`` (an ``ir.model`` record); known entries keep their id."""
        model = model.sudo()
        if model.model not in self.env:
            return self.browse()
        elements = self.sudo().search([("model_id", "=", model.id)])
        by_key = {(e.kind, e.technical_name or "", "" if e.technical_name else e.label): e for e in elements}
        missing, changed = [], False
        for (kind, name, label), labels in self._scan(model.model).items():
            text = "\n".join(sorted(labels))
            known = by_key.get((kind, name, "" if name else label))
            if not known:
                missing.append({"model_id": model.id, "kind": kind, "technical_name": name, "label": label, "labels": text})
            elif not name and known.labels != text:
                known.labels = text
                changed = True
        if changed:
            clear_caches(self.env)
        return elements | self.sudo().create(missing)
