# -*- coding: utf-8 -*-
import json

from lxml import etree

from odoo import SUPERUSER_ID
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Command
from odoo.tests import Form, TransactionCase, tagged

from ..models.access_control_rule import EMPTY, PAUSED
from ..models.compat import LIST_VIEW, ODOO_MAJOR, USER_GROUPS_FIELD
from ..models.scidecs_usage import MODULE, set_config_param
from .common import USER_GROUPS, AccessControlMixin


@tagged("post_install", "-at_install")
class TestAccessControl(AccessControlMixin, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._set_up_access_control()

    def _arch(self, user, view_type="form", model="res.partner", **context):
        view = self.env[model].with_user(user).with_context(**context).get_view(view_type=view_type)
        return etree.fromstring(view["arch"])

    # ------------------------------------------------------------------ nothing changes without rules
    def test_no_rules_changes_nothing(self):
        self.assertFalse(self.Rule.with_context(active_test=False).search([]), "The app installs without rules")
        for user in (self.limited, self.boss, self.free, self.env.ref("base.user_admin")):
            self.assertIs(self.Rule.with_user(user)._restrictions(), EMPTY)
        partner = self.partner.with_user(self.limited)
        partner.write({"phone": "1"})
        partner.copy().unlink()
        partner.export_data(["name", "phone"])
        partner.action_archive()
        arch = self._arch(self.limited)
        self.assertNotIn("scidecs_no_export", arch.attrib)
        self.assertNotEqual(arch.get("create"), "0")

    # ------------------------------------------------------------------ create, edit, delete
    def test_record_limits_on_the_server(self):
        self._rule(["no_create", "no_write", "no_unlink"])
        partner = self.partner.with_user(self.limited)
        self.assertEqual(partner.name, "Contact", "Reading is never limited")
        with self.assertRaises(AccessError) as caught:
            partner.create({"name": "x"})
        self.assertIn("Access Control", str(caught.exception))
        with self.assertRaises(AccessError):
            partner.write({"name": "x"})
        with self.assertRaises(AccessError):
            partner.unlink()
        for operation in ("create", "write", "unlink"):
            self.assertFalse(self._can(partner, operation))
            self.assertFalse(self._can(partner.browse(), operation))
            if ODOO_MAJOR >= 18:
                self.assertFalse(partner._filtered_access(operation))
        self.assertTrue(self._can(partner, "read"))
        for tag, view_type in (("form", "form"), (LIST_VIEW, LIST_VIEW), ("kanban", "kanban")):
            arch = self._arch(self.limited, view_type)
            self.assertEqual((arch.tag, arch.get("create"), arch.get("edit"), arch.get("delete")), (tag, "0", "0", "0"))

    def test_only_targeted_users_and_operations(self):
        self._rule(["no_unlink"])
        self.partner.with_user(self.limited).write({"name": "still editable"})
        other = self.env["res.partner"].create({"name": "Other"})
        other.with_user(self.free).unlink()
        self.assertFalse(other.exists())

    def test_sudo_cron_and_superuser_are_free(self):
        self._rule(["no_create", "no_write", "no_unlink", "no_copy", "no_export", "no_archive"],
                   {"phone": "readonly"}, group_ids=[Command.set(self.env.ref("base.group_user").ids)], include_admins=True)
        as_user = self.partner.with_user(self.limited)
        as_user.sudo().write({"phone": "2"})
        copied = as_user.sudo().copy()
        copied.action_archive()
        copied.unlink()
        self.assertIs(self.Rule.with_user(SUPERUSER_ID).sudo(False)._restrictions(), EMPTY)
        cron = self.env["ir.cron"].create({
            "name": "Access test", "model_id": self.partner_model.id, "state": "code", "interval_type": "days",
            "code": "env['res.partner'].browse(%d).write({'phone': 'from cron'})" % self.partner.id,
            "user_id": SUPERUSER_ID})
        # What the scheduler runs, without its own transaction
        cron.with_user(cron.user_id).ir_actions_server_id.run()
        self.assertEqual(self.partner.phone, "from cron")

    def test_scheduled_job_repeats(self):
        """Until Odoo 17 a job stops after ``numbercall`` runs: -1 means never."""
        cron = self.env.ref("scidecs_access_control.cron_scidecs_usage")
        self.assertTrue(cron.active)
        self.assertEqual(cron.numbercall if "numbercall" in cron._fields else -1, -1)

    # ------------------------------------------------------------------ targeting
    def test_except_and_user_targets(self):
        rule = self._rule(["no_unlink"], except_group_ids=[Command.set(self.boss_group.ids)])
        self.assertFalse(self._can(self.partner.with_user(self.limited), "unlink"))
        self.assertTrue(self._can(self.partner.with_user(self.boss), "unlink"))
        self.assertEqual(rule._affected_users(), self.limited)
        rule.write({"except_group_ids": [Command.clear()], "except_user_ids": [Command.set(self.limited.ids)],
                    "user_ids": [Command.set(self.free.ids)]})
        self.assertTrue(self._can(self.partner.with_user(self.limited), "unlink"))
        self.assertFalse(self._can(self.partner.with_user(self.boss), "unlink"))
        self.assertFalse(self._can(self.partner.with_user(self.free), "unlink"))
        self.assertEqual(rule._affected_users(), self.boss | self.free)
        self.assertEqual(rule.affected_count, 2)
        rule.company_ids = self.env["res.company"].create({"name": "Nobody works here"})
        self.assertFalse(rule.affected_count)

    def test_cache_follows_every_change(self):
        partner = self.partner.with_user(self.limited)
        self.assertTrue(self._can(partner, "unlink"))
        rule = self._rule(["no_unlink"])
        self.assertFalse(self._can(partner, "unlink"))
        rule.active = False
        self.assertTrue(self._can(partner, "unlink"))
        rule.active = True
        rule.model_line_ids.write({"no_unlink": False, "no_create": True})
        self.assertTrue(self._can(partner, "unlink"))
        self.assertFalse(self._can(partner, "create"))
        self.limited.write({USER_GROUPS: [Command.unlink(self.group.id)]})
        self.assertTrue(self._can(partner, "create"), "Leaving the group frees the user")
        self.limited.write({USER_GROUPS: [Command.link(self.group.id)]})
        self.assertFalse(self._can(partner, "create"))
        self.free.write({USER_GROUPS: [Command.link(self.group.id)]})
        self.assertFalse(self._can(self.partner.with_user(self.free), "create"))
        rule.unlink()
        self.assertTrue(self._can(partner, "create"))

    def test_cached_answer_needs_no_query(self):
        self._rule(["no_unlink"])
        Rule = self.Rule.with_user(self.limited)
        Rule._restrictions()
        with self.assertQueryCount(0):
            for _i in range(50):
                Rule._restrictions()

    def test_multi_company(self):
        self._rule(["no_unlink"], company_ids=[Command.set(self.company_a.ids)])
        partner = self.partner.with_user(self.limited)
        a, b = self.company_a.id, self.company_b.id
        self.assertFalse(self._can(partner.with_context(allowed_company_ids=[a]), "unlink"))
        self.assertTrue(self._can(partner.with_context(allowed_company_ids=[b]), "unlink"))
        self.assertFalse(self._can(partner.with_context(allowed_company_ids=[b, a]), "unlink"))
        self.assertFalse(self._can(partner, "unlink"), "No company named: all of the user's companies count")
        foreign = self.env["res.company"].create({"name": "Access C"})
        self.assertTrue(self.Rule.with_user(self.limited).with_context(allowed_company_ids=[foreign.id])._restrictions(),
                        "Naming a company the user doesn't have is no way out")

    # ------------------------------------------------------------------ lock-out protection
    def test_administrators_are_protected(self):
        everyone = [Command.set(self.env.ref("base.group_user").ids)]
        rule = self._rule(["no_write"], group_ids=everyone)
        admins = self.Rule._administrators()
        self.assertTrue(admins)
        for admin in admins:
            self.assertTrue(self._can(self.partner.with_user(admin), "write"), "Off by default for administrators")
        second = self._user("second_admin", self.env["res.groups"], admin=True)
        rule.include_admins = True
        admins = self.Rule._administrators()
        free = admins.filtered(lambda admin: self._can(self.partner.with_user(admin), "write"))
        self.assertEqual(free, admins[0], "One administrator always stays free")
        self.assertFalse(self._can(self.partner.with_user(second), "write"))
        rule.except_user_ids = second
        self.assertEqual(self.Rule._administrators().filtered(
            lambda admin: self._can(self.partner.with_user(admin), "write")), second)

    def test_own_app_cannot_be_limited(self):
        with self.assertRaises(ValidationError):
            self._rule(menus=[self.env.ref(MODULE + ".menu_scidecs_access_control_root")])
        with self.assertRaises(ValidationError):
            self._rule(menus=[self.env.ref(MODULE + ".menu_access_control_rule")])
        with self.assertRaises(ValidationError):
            self._rule(["no_write"], model="access.control.rule")

    def test_pause_and_resume(self):
        self._rule(["no_unlink"])
        partner = self.partner.with_user(self.limited)
        with self.assertRaises(UserError):
            self.Rule.with_user(self.limited).action_pause_all()
        admin = self.env.ref("base.user_admin")
        list_view = self.env.ref(MODULE + ".view_access_control_rule_list").id
        names = lambda: [b.get("name") for b in etree.fromstring(  # noqa: E731
            self.Rule.with_user(admin).get_view(list_view, LIST_VIEW)["arch"]).iter("button")]
        self.assertEqual(names(), ["action_pause_all"])
        self.Rule.with_user(admin).action_pause_all()
        self.assertTrue(self._can(partner, "unlink"))
        self.assertEqual(names(), ["action_resume_all"])
        self.Rule.with_user(admin).action_resume_all()
        self.assertFalse(self._can(partner, "unlink"))
        # The documented recovery from a shell
        set_config_param(self.env, PAUSED, "1")
        self.assertTrue(self._can(partner, "unlink"))

    def test_normal_user_cannot_see_or_change_rules(self):
        rule = self._rule(["no_unlink"])
        for record in (rule, rule.model_line_ids):
            with self.assertRaises(AccessError):
                record.with_user(self.limited).read(["id"])
            with self.assertRaises(AccessError):
                record.with_user(self.limited).unlink()
        with self.assertRaises(AccessError):
            self.env["access.control.preview"].with_user(self.limited).create({"user_id": self.free.id})

    # ------------------------------------------------------------------ bad input
    def test_bad_input(self):
        with self.assertRaises(ValidationError):
            self.Rule.create({"name": "nobody"})
        self.Rule.create({"name": "draft", "active": False})
        with self.assertRaises(ValidationError):
            self._rule(["no_write"], model="base.language.install")
        with self.assertRaises(ValidationError):
            self.Rule.create({"name": "x", "group_ids": self.group.ids, "model_line_ids": [
                Command.create({"model_id": self.partner_model.id})]})
        with self.assertRaises(ValidationError):
            self.Rule.create({"name": "x", "group_ids": self.group.ids, "field_line_ids": [Command.create({
                "model_id": self.partner_model.id, "field_id": self.env["ir.model.fields"]._get("res.users", "login").id})]})

    # ------------------------------------------------------------------ fields
    def test_fields_on_screens(self):
        self._rule(fields={"phone": "readonly", "email": "hide"})
        arch = self._arch(self.limited)
        phones = [n for n in arch.iter("field") if n.get("name") == "phone" and not any(
            up.tag == "field" for up in n.iterancestors())]
        self.assertTrue(phones)
        for node in phones:
            self.assertEqual(node.get("readonly"), "1")
        emails = arch.xpath("//field[@name='email']")
        self.assertTrue(emails)
        self.assertEqual({node.get("invisible") for node in emails}, {"1"}, "Also in the embedded contact form")
        columns = self._arch(self.limited, LIST_VIEW).xpath("//field[@name='email']")
        self.assertEqual({node.get("column_invisible") for node in columns}, {"1"})
        info = self.env["res.partner"].with_user(self.limited).fields_get(["phone", "email", "name"])
        self.assertTrue(info["phone"]["readonly"])
        self.assertFalse(info["email"]["searchable"])
        self.assertFalse(info["email"].get("exportable", False))
        self.assertTrue(info["name"]["searchable"])
        untouched = self._arch(self.free)
        self.assertFalse(untouched.xpath("//field[@name='email'][@invisible='1']"))
        self.assertTrue(self.env["res.partner"].with_user(self.free).fields_get(["email"])["email"]["searchable"])

    def test_hidden_label_keeps_its_cell(self):
        """The box beside a hidden label stays, so the label's cell must too, or the labels below would shift."""
        self._rule(fields={"phone": "hide"})
        view = self.env["ir.ui.view"].create({"name": "box", "model": "res.partner", "type": "form", "arch": """
            <form><group>
                <label for="phone" string="Call" invisible="not active"/><div><field name="phone"/><field name="active"/></div>
                <label for="phone"/><field name="phone" nolabel="1"/>
                <label for="website"/><div><field name="website"/></div>
            </group></form>"""})

        def cells(user):
            arch = etree.fromstring(self.env["res.partner"].with_user(user).get_view(view.id, "form")["arch"])
            return [(node.tag, node.get("for"), node.get("string"), node.get("invisible")) for node in arch.xpath("//group/*")
                    if node.tag != "field"]
        self.assertEqual(cells(self.limited), [
            ("span", None, None, "not active"), ("div", None, None, None), ("label", "phone", None, "1"),
            ("label", "website", None, None), ("div", None, None, None)])
        self.assertEqual(cells(self.free)[0], ("label", "phone", "Call", "not active"))

    def test_hidden_field_leaves_filters(self):
        self._rule(fields={"parent_id": "hide", "user_id": "hide"})
        search = self._arch(self.limited, "search")
        filters = search.xpath("//filter[contains(@context, \"'user_id'\") or contains(@context, \"'parent_id'\")]")
        self.assertTrue(filters)
        self.assertEqual({node.get("invisible") for node in filters}, {"1"})

    def test_business_code_may_set_a_readonly_field(self):
        self._rule(["no_copy", "no_archive"], {"phone": "readonly"})
        partner = self.partner.with_user(self.limited)
        partner.write({"phone": "set by a button"})  # no web request: Odoo's own logic
        partner.copy()
        partner.action_archive()
        self.assertFalse(partner.active)

    # ------------------------------------------------------------------ export
    def test_export(self):
        rule = self._rule(["no_export"])
        partner = self.partner.with_user(self.limited)
        with self.assertRaises(AccessError):
            partner.export_data(["name"])
        user = self.limited.with_user(self.limited)
        user.export_data(["login", "partner_id/id"])
        with self.assertRaises(AccessError):
            user.export_data(["login", "partner_id/phone"])
        rule.model_line_ids.unlink()
        self._rule(fields={"phone": "hide"})
        partner.export_data(["name"])
        for paths in (["phone"], ["parent_id/phone"], ["child_ids/phone"]):
            with self.assertRaises(AccessError):
                partner.export_data(paths)
        self.partner.with_user(self.free).export_data(["name", "phone"])

    def test_view_flags(self):
        self._rule(["no_export", "no_archive", "no_copy"])
        for view_type in ("form", LIST_VIEW, "kanban"):
            arch = self._arch(self.limited, view_type)
            self.assertEqual([arch.get(flag) for flag in ("duplicate", "export_xlsx", "scidecs_no_export", "scidecs_no_archive")],
                             ["0", "0", "1", "1"])
            self.assertNotEqual(arch.get("create"), "0")

    # ------------------------------------------------------------------ buttons and tabs
    def test_buttons_and_tabs(self):
        found = self.env["access.control.element"]._sync(self.partner_model)
        self.assertIn("internal_notes", found.mapped("technical_name"))
        self.assertTrue(found.filtered(lambda e: e.kind == "button"))
        self.assertEqual(self.env["access.control.element"]._sync(self.partner_model), found, "Listed once")
        button = found.filtered(lambda e: e.kind == "button" and e.technical_name)[0]
        self._rule(elements=["internal_notes", button.technical_name])
        arch = self._arch(self.limited)
        self.assertEqual(arch.xpath("//page[@name='internal_notes']")[0].get("invisible"), "1")
        nodes = [n for view_type in ("form", LIST_VIEW, "kanban") for n in self._arch(self.limited, view_type).iter("button", "a")
                 if n.get("name") == button.technical_name]
        self.assertTrue(nodes)
        self.assertEqual({n.get("invisible") for n in nodes}, {"1"})
        self.assertNotEqual(self._arch(self.free).xpath("//page[@name='internal_notes']")[0].get("invisible"), "1")

    def test_tab_without_a_technical_name(self):
        self.env["ir.ui.view"].create({
            "name": "access.test.tab", "model": "res.partner", "inherit_id": self.env.ref("base.view_partner_form").id,
            "arch": "<xpath expr='//notebook' position='inside'><page string='Secret Tab'><field name='ref'/></page></xpath>"})
        self._rule(elements=["Secret Tab"])
        self.assertEqual(self._arch(self.limited).xpath("//page[@string='Secret Tab']")[0].get("invisible"), "1")

    def test_line_form_lists_the_elements(self):
        self.env["access.control.element"].search([]).unlink()
        with Form(self.Rule) as form:
            form.name = "From the screen"
            form.group_ids.add(self.group)
            with form.element_line_ids.new() as line:
                line.model_id = self.partner_model
                line.element_id = self.env["access.control.element"].search([("technical_name", "=", "internal_notes")])
            with form.field_line_ids.new() as line:
                line.model_id = self.partner_model
                line.field_id = self.env["ir.model.fields"]._get("res.partner", "phone")
        self.assertEqual(form.save().summary, "Fields: 1, Buttons and tabs: 1")

    # ------------------------------------------------------------------ menus
    def test_menus(self):
        Menu = self.env["ir.ui.menu"]
        action = self.env.ref("base.action_partner_form")
        root = Menu.create({"name": "Access Root"})
        folder = Menu.create({"name": "Folder", "parent_id": root.id})
        leaf = Menu.create({"name": "Leaf", "parent_id": folder.id, "action": "ir.actions.act_window,%d" % action.id})
        other = Menu.create({"name": "Other", "parent_id": root.id, "action": "ir.actions.act_window,%d" % action.id})
        menus = lambda user, **ctx: Menu.with_user(user).with_context(**ctx).load_menus(False)  # noqa: E731
        self.assertLessEqual({root.id, folder.id, leaf.id, other.id}, set(menus(self.limited)))
        rule = self._rule(menus=[leaf])
        seen = menus(self.limited)
        self.assertIn(other.id, seen)
        self.assertNotIn(leaf.id, seen)
        self.assertNotIn(folder.id, seen, "An empty folder goes too")
        self.assertEqual(seen[root.id]["children"], [other.id])
        self.assertIn(leaf.id, menus(self.free), "The shared cache is not touched")
        self.assertIn(leaf.id, menus(self.env.ref("base.user_admin")))
        rule.menu_ids = root
        seen = menus(self.limited)
        self.assertFalse({root.id, folder.id, leaf.id, other.id} & set(seen))
        self.assertNotIn(root.id, seen["root"]["children"])
        self.assertNotIn(root.id, Menu.with_user(self.limited).load_menus_root()["all_menu_ids"])
        self.assertNotIn(root.id, Menu.with_user(self.limited).load_web_menus(False))
        rule.company_ids = self.company_a
        self.assertIn(root.id, menus(self.limited, allowed_company_ids=self.company_b.ids))
        self.assertNotIn(root.id, menus(self.limited, allowed_company_ids=self.company_a.ids))

    # ------------------------------------------------------------------ check a user
    def test_check_a_user(self):
        Preview = self.env["access.control.preview"]
        menu = self.env.ref("base.menu_administration")
        rule = self._rule(["no_unlink", "no_export"], {"phone": "hide", "email": "readonly"}, ["internal_notes"], [menu],
                          company_ids=[Command.set(self.company_a.ids)])
        preview = Preview.create({"user_id": self.limited.id})
        self.assertFalse(preview.message)
        self.assertEqual(sorted(preview.line_ids.mapped("kind")), ["field", "field", "menu", "record", "record", "tab"])
        self.assertEqual(preview.line_ids.rule_id, rule)
        self.assertIn("Access Test Team", preview.line_ids[0].reason)
        where = {line.target.split(": ")[-1]: line.enforced for line in preview.line_ids if line.kind == "field"}
        self.assertEqual(set(where.values()), {"screen_export", "server_direct"})
        self.assertFalse(Preview.create({"user_id": self.limited.id, "company_ids": self.company_b.ids}).line_ids)
        for user in (self.free, self.env.ref("base.user_admin")):
            preview = Preview.create({"user_id": user.id})
            self.assertTrue(preview.message)
            self.assertFalse(preview.line_ids)
        with Form(Preview) as form:
            form.user_id = self.limited
            self.assertEqual(len(form.line_ids), 6)

    def test_preview_agrees_with_enforcement(self):
        self._rule(["no_unlink"])
        for user in self.env["res.users"].search([(USER_GROUPS_FIELD, "in", self.env.ref("base.group_user").ids)]):
            lines = self.env["access.control.preview"].create({"user_id": user.id}).line_ids
            self.assertEqual(bool(lines), bool(self.Rule.with_user(user)._restrictions()))

    # ------------------------------------------------------------------ usage report
    def test_stats_are_counts_only(self):
        self._rule(["no_unlink"], {"phone": "hide"}, name="Very secret rule name")
        stats = self.env["access.control.usage"]._stats()
        self.assertEqual((stats["rules"], stats["record_limits"], stats["field_limits"]), (1, 1, {"hide": 1}))
        self.assertNotIn("secret", json.dumps(stats))
