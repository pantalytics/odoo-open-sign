{
    "name": "Sign Pro",
    "summary": "Send documents for signature and keep the signed PDF with its log on the record",
    "version": "19.0.1.3.0",
    "category": "Productivity",
    "author": "Pantalytics",
    "website": "https://pantalytics.com",
    "license": "LGPL-3",
    "depends": ["sign_oca", "mail", "portal"],
    "data": [
        "security/ir.model.access.csv",
        "security/pan_sign_security.xml",
        "data/sign_data.xml",
        "data/mail_templates.xml",
        "data/ir_cron.xml",
        "views/sign_oca_request_views.xml",
        "views/sign_oca_template_views.xml",
        "wizards/pan_sign_send_views.xml",
        "templates/portal.xml",
    ],
    "assets": {
        "oca_sign.assets_frontend_sign": [
            "pan_sign/static/src/scss/sign_portal.scss",
            "pan_sign/static/src/js/sign_portal.esm.js",
            "pan_sign/static/src/xml/sign_portal.xml",
        ],
        "sign_oca.sign_assets": [
            "pan_sign/static/src/scss/pdf_viewer.scss",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": True,
}
