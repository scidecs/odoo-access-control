# -*- coding: utf-8 -*-
"""Screens: menus, fields, buttons, tabs and the actions a view offers."""
import hashlib
import re

from odoo import api, models

from .access_control_element import node_key, node_label
from .compat import LIST_VIEW

GROUP_BY = re.compile(r"group_by['\"]\s*:\s*\[?\s*['\"]([a-z0-9_]+)")
FIELD_IN_DOMAIN = re.compile(r"\(\s*['\"]([a-z0-9_]+)")
# Limit -> attributes the web client reads on the root of a view
VIEW_FLAGS = {
    "create": ("create",),
    "write": ("edit",),
    "unlink": ("delete",),
    "copy": ("duplicate",),
    "export": ("export_xlsx", "scidecs_no_export"),
    "archive": ("scidecs_no_archive",),
}


def _stable(value):
    """The same text for the same limits, in every worker."""
    if isinstance(value, dict):
        return "{%s}" % ",".join(sorted("%s:%s" % (_stable(key), _stable(item)) for key, item in value.items()))
    if isinstance(value, (set, frozenset)):
        return "{%s}" % ",".join(sorted(_stable(item) for item in value))
    if isinstance(value, (list, tuple)):
        return "(%s)" % ",".join(_stable(item) for item in value)
    return repr(value)


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    # From Odoo 19 the browser keeps views and menus on disk and shows those before asking the server.
    # They are kept per ``registry_hash``: change it with the limits, so nobody sees an old screen first.
    def session_info(self):
        info = super().session_info()
        Rule = self.env["access.control.rule"]
        restrictions = Rule._restrictions(use_cookie=True)
        paused = Rule._paused()
        if info.get("registry_hash") and (restrictions or paused):
            text = "%s|%s|%s" % (info["registry_hash"], bool(paused), _stable(restrictions))
            info["registry_hash"] = hashlib.sha256(text.encode()).hexdigest()
        return info


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    # Both methods are cached per user by Odoo, while a rule can depend on the selected company:
    # filter a copy of the cached answer.
    @api.model
    def load_menus(self, debug):
        menus = super().load_menus(debug)
        hidden = self._scidecs_hidden_menus()
        if not hidden:
            return menus
        kept = {key: dict(menu) for key, menu in menus.items()}
        doomed = [menu_id for menu_id in hidden if menu_id in kept]
        while doomed:
            doomed.extend((kept.pop(doomed.pop(), None) or {}).get("children") or ())
        # A folder whose entries are all hidden goes too
        while True:
            for menu in kept.values():
                menu["children"] = [child for child in menu["children"] if child in kept]
            empty = [key for key, menu in kept.items() if key != "root" and not menu["children"]
                     and not menu["action_id" if "action_id" in menu else "action"] and menus[key]["children"]]
            if not empty:
                return kept
            for key in empty:
                del kept[key]

    @api.model
    def load_menus_root(self):
        root = super().load_menus_root()
        hidden = self._scidecs_hidden_menus()
        if not hidden:
            return root
        return dict(root, children=[menu for menu in root["children"] if menu["id"] not in hidden],
                    all_menu_ids=[menu_id for menu_id in root["all_menu_ids"] if menu_id not in hidden])

    @api.model
    def _scidecs_hidden_menus(self):
        restrictions = self.env["access.control.rule"]._restrictions(use_cookie=True)
        return restrictions["menus"] if restrictions else frozenset()


class IrUiView(models.Model):
    _inherit = "ir.ui.view"

    def _postprocess_access_rights(self, tree):
        restrictions = self.env["access.control.rule"]._restrictions()
        if restrictions and tree.get("model_access_rights"):
            self._scidecs_limit(tree, tree.get("model_access_rights"), restrictions, tree.tag)
        return super()._postprocess_access_rights(tree)

    @api.model
    def _scidecs_limit(self, node, model, restrictions, view_type):
        """Apply the limits to ``node`` and below; ``model`` follows lists and forms embedded in a field."""
        if not isinstance(node.tag, str):  # comments
            return
        if node.tag != "field" and node.get("model_access_rights"):
            model, view_type = node.get("model_access_rights"), node.tag
            for limit in restrictions["limits"].get(model, ()):
                for flag in VIEW_FLAGS[limit]:
                    node.set(flag, "1" if flag.startswith("scidecs_") else "0")
        hidden = restrictions["hidden"].get(model, ())
        if node.tag == "field":
            if node.get("name") in hidden:
                self._scidecs_hide(node, view_type)
            if node.get("name") in restrictions["readonly"].get(model, ()):
                node.set("readonly", "1")
                node.attrib.pop("force_save", None)
        elif node.tag == "label" and node.get("for") in hidden:
            self._scidecs_hide_label(node, view_type)
        elif node.tag == "filter" and hidden:
            used = set(GROUP_BY.findall(node.get("context") or "")) | set(FIELD_IN_DOMAIN.findall(node.get("domain") or ""))
            if node.get("date"):
                used.add(node.get("date"))
            if used & set(hidden):
                self._scidecs_hide(node, view_type)
        else:
            elements = restrictions["elements"].get(model)
            key = elements and node_key(node)
            if key and any(kind == key[0] and name == key[1] and (name or node_label(node) in labels)
                           for kind, name, labels in elements):
                self._scidecs_hide(node, view_type)
        for child in node:
            self._scidecs_limit(child, model, restrictions, view_type)

    @api.model
    def _scidecs_hide_label(self, label, view_type):
        """Hide a label. If its field sits in a ``<div>`` beside it, that box stays and needs the label's cell:
        leave the cell empty, or the box would slip under it and every label below would shift."""
        box = next((node for node in label.itersiblings() if isinstance(node.tag, str)), None)
        if box is None or box.tag != "div" or label.get("for") not in [node.get("name") for node in box.iter("field")]:
            return self._scidecs_hide(label, view_type)
        for child in list(label):
            label.remove(child)
        label.tag, label.text = "span", None
        for name in list(label.attrib):
            if name not in ("invisible", "__groups_key__"):
                del label.attrib[name]

    @api.model
    def _scidecs_hide(self, node, view_type):
        node.set("invisible", "1")
        parent = node.getparent()
        if view_type == LIST_VIEW and parent is not None and parent.tag == LIST_VIEW:
            node.set("column_invisible", "1")
