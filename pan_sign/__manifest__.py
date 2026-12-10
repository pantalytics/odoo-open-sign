{
    "name": "Sign Pro",
    "summary": "Send any document for signature from the record it belongs to; the signed PDF with its audit trail comes back on that record",
    "version": "19.0.1.0.0",
    "category": "Productivity",
    "author": "Pantalytics",
    "website": "https://pantalytics.com",
    "license": "LGPL-3",
    "depends": ["sign_oca", "mail", "portal"],
    "data": [
        "security/ir.model.access.csv",
        "data/sign_data.xml",
        "data/mail_templates.xml",
        "data/ir_cron.xml",
        "views/sign_oca_request_views.xml",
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
