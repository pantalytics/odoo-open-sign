from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestScreens(TransactionCase):
    def arch(self, model):
        user = self.env.user
        user.group_ids = [(4, self.env.ref("sign_oca.sign_oca_group_admin").id)]
        return etree.fromstring(self.env[model].get_view(view_type="form")["arch"])

    def test_the_status_bar_starts_with_draft(self):
        requests = self.env["sign.oca.request"]
        states = [key for key, _label in requests.fields_get()["state"]["selection"]]
        self.assertEqual(states, ["1_draft", "0_sent", "2_signed", "3_cancel"])
        bar = self.arch("sign.oca.request").find(".//header/field[@name='state']")
        self.assertEqual(bar.get("statusbar_visible"), "1_draft,0_sent,2_signed")

    def test_the_ribbon_has_one_word(self):
        ribbons = self.arch("sign.oca.request").iterfind(
            ".//widget[@name='web_ribbon']"
        )
        self.assertIn("Signed", [ribbon.get("title") for ribbon in ribbons])

    def test_the_status_is_beside_the_name(self):
        columns = self.arch("sign.oca.request").find(
            ".//field[@name='signer_ids']/list"
        )
        names = [column.get("name") for column in columns.iterfind("field")]
        self.assertEqual(names[names.index("partner_id") + 1], "pan_status")
        for button in columns.iterfind("button"):
            self.assertTrue(button.get("title") and button.get("icon"))
            self.assertFalse(button.get("string"))

    def test_no_setting_that_does_nothing(self):
        """Every signer of a request of ours gets the signed document."""
        field = self.arch("res.config.settings").find(
            ".//field[@name='sign_oca_send_sign_request_copy']"
        )
        self.assertEqual(field.getparent().get("invisible"), "1")
