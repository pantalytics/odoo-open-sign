{
    "name": "Sign Pro",
    "summary": "Send documents for signature and keep the signed PDF with its log on the record",
    "version": "19.0.1.1.0",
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
            "pan_sign/static/src/xml/sign_portal.xml",
        ],
    },
    "installable": True,
    "application": True,
}
