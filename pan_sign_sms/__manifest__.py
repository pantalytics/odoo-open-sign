{
    "name": "Sign Pro: Code by SMS",
    "summary": "A signer confirms their signature with a code sent to their phone",
    "version": "19.0.1.0.0",
    "category": "Productivity",
    "author": "Pantalytics",
    "website": "https://pantalytics.com",
    "license": "LGPL-3",
    "depends": ["pan_sign", "sms"],
    "data": ["views/sign_views.xml"],
    "assets": {
        "oca_sign.assets_frontend_sign": [
            "pan_sign_sms/static/src/sms_step.esm.js",
            "pan_sign_sms/static/src/sms_step.xml",
        ],
    },
    "installable": True,
    "auto_install": True,
}
