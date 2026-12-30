from odoo.tools import email_normalize


def mail_address(text):
    """The one address in this text, or False. Odoo takes name@example as well, and no
    mail from outside arrives there."""
    address = email_normalize(text or "")
    return bool(address) and "." in address.rpartition("@")[2].strip(".") and address
