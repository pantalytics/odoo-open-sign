"""Our Dutch must not go out over a mail somebody rewrote."""

import polib

from odoo.tools import file_path, html2plaintext

LANG = "nl_NL"


def words(text):
    return " ".join(html2plaintext(text or "", include_references=False).split())


def keep(env):
    """Give a mail its own English text as Dutch when it is not the one that was shipped
    and has no Dutch yet. What has none after this gets ours."""
    if not env["res.lang"]._get_code(LANG):
        return
    env.flush_all()
    for entry in polib.pofile(file_path("pan_sign/i18n/nl.po")):
        for place, _line in entry.occurrences:
            if place.startswith("model:mail.template,"):
                name, xml_id = place.split(",", 1)[1].split(":", 1)
                _keep(env, entry.msgid, name, xml_id)
    env.invalidate_all()


def _keep(env, shipped, name, xml_id):
    template = env.ref(xml_id, raise_if_not_found=False)
    if not template:
        return
    if words(template.with_context(lang="en_US")[name]) == words(shipped):
        return
    # Written past the ORM: with the same text it sees nothing to write.
    env.cr.execute(
        f'UPDATE mail_template SET "{name}" = '
        f"""jsonb_build_object('{LANG}', "{name}"->'en_US') || "{name}" """
        f'WHERE id = %s AND "{name}" IS NOT NULL',
        [template.id],
    )
