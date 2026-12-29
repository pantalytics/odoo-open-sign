{
    "name": "Sign Pro",
    "summary": "Send documents for signature and keep the signed PDF with its log on the record",
    "version": "19.0.1.7.0",
    "category": "Productivity",
    "author": "Pantalytics",
    "website": "https://pantalytics.com",
    "description": """
<h3>Open source and community</h3>
<p>Open Sign is open source (LGPL-3). Discuss, report issues and contribute on GitHub:</p>
<ul>
<li><a href="https://github.com/pantalytics/odoo-open-sign" target="_blank">Repository</a></li>
<li><a href="https://github.com/pantalytics/odoo-open-sign/issues" target="_blank">Issues</a></li>
<li><a href="https://github.com/pantalytics/odoo-open-sign/discussions" target="_blank">Discussions</a></li>
<li><a href="https://github.com/pantalytics/odoo-open-sign/pulls" target="_blank">Pull requests</a></li>
<li><a href="https://github.com/pantalytics/odoo-open-sign/blob/19.0/CONTRIBUTING.md" target="_blank">CONTRIBUTING.md</a></li>
</ul>
""",
    "license": "LGPL-3",
    "depends": ["sign_oca", "mail", "portal"],
    "data": [
        "security/ir.model.access.csv",
        "security/pan_sign_security.xml",
        "data/sign_data.xml",
        "data/mail_templates.xml",
        "data/ir_cron.xml",
        "data/send_data.xml",
        "views/menus.xml",
        "views/sign_oca_field_views.xml",
        "views/sign_oca_request_views.xml",
        "views/sign_oca_template_views.xml",
        "views/pan_sign_share_views.xml",
        "views/res_config_settings_views.xml",
        "wizards/pan_sign_send_views.xml",
        "wizards/pan_sign_more_views.xml",
        "templates/portal.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "pan_sign/static/src/backend/*",
            "pan_sign/static/src/scss/editor.scss",
            "pan_sign/static/src/js/editor.esm.js",
            "pan_sign/static/src/xml/editor.xml",
        ],
        "oca_sign.assets_frontend_sign": [
            "pan_sign/static/src/scss/sign_portal.scss",
            "pan_sign/static/src/js/signature_window.esm.js",
            "pan_sign/static/src/js/fields.esm.js",
            "pan_sign/static/src/js/guide.esm.js",
            "pan_sign/static/src/js/sign_portal.esm.js",
            "pan_sign/static/src/js/sign_documents.esm.js",
            "pan_sign/static/src/scss/sign_documents.scss",
            "pan_sign/static/src/xml/fields.xml",
            "pan_sign/static/src/xml/sign_portal.xml",
            "pan_sign/static/src/xml/sign_documents.xml",
        ],
        # A tour of sign_oca in the way of Odoo 16. The file stops every browser test of every other app.
        "web.assets_tests": [
            ("remove", "sign_oca/static/src/tests/sign_tour.esm.js"),
        ],
        "sign_oca.sign_assets": [
            "pan_sign/static/src/scss/pdf_viewer.scss",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": True,
}
