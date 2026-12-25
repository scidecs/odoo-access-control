# -*- coding: utf-8 -*-
{
    "name": "Access Control Lite",
    "summary": "Hide menus, fields and buttons per user or role",
    "description": """
Access Control Lite
===================
Hide menus, fields and buttons per user or role. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
""",
    "version": "17.0.1.0.1",
    "category": "Extra Tools",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-access-control",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "web", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "views/access_control_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "assets": {"web.assets_backend": ["scidecs_access_control/static/src/js/hide_actions.js"]},
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
