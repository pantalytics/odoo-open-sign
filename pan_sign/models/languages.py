"""Which language a reader gets. A mail and a page are for one person, a document is for
everybody who signs it."""


def reads(env, partner, company=None):
    """The language of this contact, or that of the company that asks."""
    company = company or env.company
    for lang in (partner.sudo().lang, company.sudo().partner_id.lang, env.lang):
        if lang and (code := env["res.lang"]._get_code(lang)):
            return code
    return "en_US"


def shared(env, partners, company=None):
    """The language all of these read, or else that of the company."""
    company = company or env.company
    langs = {reads(env, partner, company) for partner in partners}
    return langs.pop() if len(langs) == 1 else reads(env, company.partner_id, company)
