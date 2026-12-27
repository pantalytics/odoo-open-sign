from odoo.addons.pan_sign.tests.test_dutch import DutchCase
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDutchComplete(DutchCase, TransactionCase):
    module = "pan_sign_certificate"
    allow_inherited_tests_method = True
