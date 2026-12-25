# -*- coding: utf-8 -*-
"""Real requests, as a browser or an API client sends them: the screens are not involved."""
import json
import xmlrpc.client

from odoo import http
from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from ..models.compat import LIST_VIEW, ODOO_MAJOR
from .common import AccessControlMixin


@tagged("post_install", "-at_install")
class TestAccessControlHttp(AccessControlMixin, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._set_up_access_control()

    def _refused(self, *args, **kwargs):
        with mute_logger("odoo.http"):
            _result, error = self._rpc(*args, **kwargs)
        self.assertTrue(error, "The call must be refused")
        self.assertIn("Access Control", error)

    def _allowed(self, *args, **kwargs):
        result, error = self._rpc(*args, **kwargs)
        self.assertFalse(error)
        return result

    def _csrf_token(self):
        # Odoo 20 has it on the test class
        return self.csrf_token() if hasattr(self, "csrf_token") else http.Request.csrf_token(self)

    def test_record_limits(self):
        self._rule(["no_create", "no_unlink", "no_copy", "no_archive", "no_export"])
        self.authenticate("access_limited", "access_limited")
        ids = self.partner.ids
        self._refused("res.partner", "create", [{"name": "x"}])
        self._refused("res.partner", "web_save", [[], {"name": "x"}], {"specification": {}})
        self._refused("res.partner", "name_create", ["x"])
        self._refused("res.partner", "unlink", [ids])
        self._refused("res.partner", "copy", [ids])
        self._refused("res.partner", "action_archive", [ids])
        self._refused("res.partner", "write", [ids, {"active": False}])
        self._refused("res.partner", "web_save", [ids, {"active": False}], {"specification": {}})
        self._refused("res.partner", "export_data", [ids, ["name"]])
        self._allowed("res.partner", "write", [ids, {"phone": "9", "active": True}])
        self.assertEqual(self.partner.phone, "9")
        self.assertTrue(self.partner.active)

    def test_export_route(self):
        self._rule(["no_export"])
        self.authenticate("access_limited", "access_limited")
        data = {"model": "res.partner", "ids": self.partner.ids, "domain": [], "groupby": [], "import_compat": False,
                "fields": [{"name": "name", "label": "Name", "type": "char"}]}
        with mute_logger("odoo.http", "odoo.addons.web.controllers.export"):
            response = self.url_open("/web/export/csv", data={
                "data": json.dumps(data), "csrf_token": self._csrf_token()})
        self.assertGreaterEqual(response.status_code, 400)
        self.assertIn("Access Control", response.text)

    def test_readonly_field(self):
        self._rule(fields={"phone": "readonly"})
        self.authenticate("access_limited", "access_limited")
        ids = self.partner.ids
        self._refused("res.partner", "write", [ids, {"phone": "9"}])
        self._refused("res.partner", "web_save", [ids, {"phone": "9"}], {"specification": {}})
        self._refused("res.partner", "create", [{"name": "x", "phone": "9"}])
        # An import reports problems as messages instead of an error
        result = self._allowed("res.partner", "load", [["name", "phone"], [["Imported", "9"]]])
        self.assertFalse(result["ids"])
        self.assertIn("Access Control", result["messages"][0]["message"])
        self.assertFalse(self.env["res.partner"].search([("name", "=", "Imported")]))
        self._refused("res.partner", "write", [ids, {"child_ids": [[0, 0, {"name": "child", "phone": "9"}]]}])
        self.assertEqual(self.partner.phone, "123")
        self._allowed("res.partner", "write", [ids, {"name": "Renamed"}])
        self._allowed("res.partner", "create", [{"name": "New", "phone": False}])
        self.authenticate("access_free", "access_free")
        self._allowed("res.partner", "write", [ids, {"phone": "9"}])

    def test_readonly_translation(self):
        self._rule(fields={"name": "readonly"}, model="res.partner.category")
        category = self.env["res.partner.category"].create({"name": "Tag"})
        self.authenticate("access_limited", "access_limited")
        self._refused("res.partner.category", "update_field_translations", [category.ids, "name", {"en_US": "Other"}])
        self._refused("res.partner.category", "web_override_translations", [category.ids, {"name": "Other"}])
        self.assertEqual(category.name, "Tag")

    def test_other_methods_run_odoo_logic(self):
        """A button may archive, copy or set a read-only field: only direct edits are refused."""
        self._rule(["no_archive", "no_copy"], {"phone": "readonly"})
        Partner = self.env.registry["res.partner"]

        def action_access_test(self):
            self.write({"phone": "from button"})
            self.copy({"name": "copied"})
            self.action_archive()
            return True
        setattr(Partner, "action_access_test", action_access_test)
        self.addCleanup(lambda: delattr(Partner, "action_access_test"))
        self.authenticate("access_limited", "access_limited")
        self._allowed("res.partner", "action_access_test", [self.partner.ids], url="/web/dataset/call_button")
        self.partner.invalidate_recordset()
        self.assertEqual((self.partner.phone, self.partner.active), ("from button", False))
        self.partner.write({"phone": "1", "active": True})
        self.assertTrue(self.xmlrpc_object.execute_kw(
            self.env.cr.dbname, self.limited.id, "access_limited", "res.partner", "action_access_test", [self.partner.ids]))
        self.partner.invalidate_recordset()
        self.assertEqual((self.partner.phone, self.partner.active), ("from button", False))

    def test_xmlrpc_and_jsonrpc(self):
        self._rule(["no_unlink", "no_copy", "no_archive"], {"phone": "readonly"})
        db, uid, password = self.env.cr.dbname, self.limited.id, "access_limited"
        ids = self.partner.ids
        calls = [("unlink", [ids]), ("copy", [ids]), ("write", [ids, {"phone": "9"}]), ("write", [ids, {"active": False}])]
        for method, args in calls:
            with mute_logger("odoo.http", "odoo.addons.rpc.controllers.xmlrpc", "odoo.addons.base.controllers.rpc"):
                with self.assertRaises(xmlrpc.client.Fault) as caught:
                    self.xmlrpc_object.execute_kw(db, uid, password, "res.partner", method, args)
                self.assertIn("Access Control", caught.exception.faultString)
                response = self.url_open("/jsonrpc", headers={"Content-Type": "application/json"}, data=json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "call", "params": {
                        "service": "object", "method": "execute_kw",
                        "args": [db, uid, password, "res.partner", method, args]}}))
            self.assertIn("Access Control", response.json()["error"]["data"]["message"])
        self.assertTrue(self.xmlrpc_object.execute_kw(db, uid, password, "res.partner", "write", [ids, {"name": "ok"}]))

    if ODOO_MAJOR >= 19:  # /json/2 and views stored in the browser are new in 19
        def test_json2(self):
            self._rule(["no_unlink", "no_copy"], {"phone": "readonly"})
            self.authenticate("access_limited", "access_limited")
            # Accepted by Odoo in place of an API key for a signed-in user
            headers = {"Content-Type": "application/json", "Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate",
                       "Sec-Fetch-Site": "none", "Sec-Fetch-User": "?1"}
            for method, body in (("unlink", {}), ("copy", {}), ("write", {"vals": {"phone": "9"}})):
                with mute_logger("odoo.http"):
                    response = self.url_open("/json/2/res.partner/%s" % method, headers=headers,
                                             data=json.dumps(dict(body, ids=self.partner.ids)))
                self.assertEqual(response.status_code, 403, response.text[:200])
                self.assertIn("Access Control", response.text)
            self.assertTrue(self.partner.exists())

        def test_browser_cache_follows_limits(self):
            """From Odoo 19 the browser shows stored views first, unless this value changed."""
            def version(login):
                self.authenticate(login, login)
                return self.url_open("/web/session/get_session_info", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"params": {}})).json()["result"]["registry_hash"]
            before, free = version("access_limited"), version("access_free")
            rule = self._rule(["no_unlink"])
            limited = version("access_limited")
            self.assertNotEqual(limited, before)
            self.assertEqual(version("access_limited"), limited)
            self.assertEqual(version("access_free"), free)
            rule.model_line_ids.no_create = True
            self.assertNotIn(version("access_limited"), (before, limited))
            self.Rule.action_pause_all()
            self.assertNotEqual(version("access_free"), free)
            self.Rule.action_resume_all()
            rule.active = False
            self.assertEqual(version("access_limited"), before)

    def test_company_menu_choice_applies_to_menus(self):
        root = self.env["ir.ui.menu"].create({"name": "Access Root", "action": "ir.actions.act_window,%d" % self.env.ref(
            "base.action_partner_form").id})
        self._rule(menus=[root], company_ids=self.company_a.ids)
        self.authenticate("access_limited", "access_limited")
        url = "/web/webclient/load_menus" + ("/1" if ODOO_MAJOR < 19 else "")
        for company, visible in ((self.company_a, False), (self.company_b, True)):
            self.opener.cookies.set("cids", str(company.id))
            response = self.url_open(url)
            self.assertEqual(str(root.id) in response.json(), visible)

    def test_actions_menu_in_browser(self):
        """Tick a contact in a real browser and read the Actions menu."""
        action = self.env["ir.actions.act_window"].create({
            "name": "Access contacts", "res_model": "res.partner", "view_mode": "%s,form" % LIST_VIEW,
            "domain": [("id", "in", self.partner.ids)]})
        # Always there, so the menu opens for the limited user too
        self.env["ir.actions.server"].create({
            "name": "Access marker", "model_id": self.partner_model.id, "state": "code", "code": "pass",
            "binding_model_id": self.partner_model.id, "binding_view_types": "%s,form" % LIST_VIEW})
        url = "/odoo/action-%d" % action.id if ODOO_MAJOR >= 18 else "/web#action=%d&view_type=list" % action.id
        code = """
            (async () => {
                const until = async (find) => {
                    for (let i = 0; i < 100; i++) {
                        const found = find();
                        if (found) { return found; }
                        await new Promise((done) => setTimeout(done, 100));
                    }
                    throw new Error("Not found: " + find);
                };
                const row = await until(() => document.querySelector(".o_data_row"));
                const create = Boolean(document.querySelector(".o_list_button_add"));
                (row.querySelector(".o_list_record_selector input")).click();
                await until(() => document.querySelector(".o_list_selection_box, .o_selection_box"));
                [...(await until(() => document.querySelector(".o_cp_action_menus"))).querySelectorAll("button")].pop().click();
                const read = () => [...document.querySelectorAll(".o-dropdown-item, .dropdown-item")].map(
                    (e) => e.textContent.trim());
                await until(() => read().includes("Access marker"));
                const labels = read();
                const wrong = ["Export", "Archive", "Unarchive", "Duplicate", "Delete"].filter(
                    (label) => labels.includes(label) !== %s);
                if (wrong.length || create !== %s) {
                    throw new Error("Wrong: " + wrong + "; New button: " + create + "; menu: " + labels);
                }
                console.log("test successful");
            })().catch((error) => console.error(error.message));
        """
        self._rule(["no_create", "no_unlink", "no_copy", "no_archive", "no_export"])
        ready = "Boolean(document.querySelector('.o_data_row'))"
        for login, shown in (("access_free", "true"), ("access_limited", "false")):
            with self.subTest(login=login):
                self.browser_js(url, code % (shown, shown), ready, login=login)
