import base64
import hashlib
from collections import Counter

from .models.sign_oca_request import one_by_one
from .models.signing_links import without_links


def post_init_hook(env):
    """Sign Pro on a database that already sends requests.

    Nobody is mailed about what went out before: reminding is up to its sender.
    """
    env.cr.execute(
        "UPDATE sign_oca_request SET pan_reminder_days = 0 WHERE state != '1_draft'"
    )
    decide_where_to_post(env)
    clean_messages(env)
    remember_what_was_kept(env)
    remember_open_documents(env)
    remember_fields(env)
    tell_prints_apart(env)
    open_to_administrators(env)
    speak_own_language(env)


def open_to_administrators(env):
    """Sign for who sets up this Odoo, as long as nobody has it: without this the app
    is in nobody's menu after installing it."""
    users = env["res.users"].search([("share", "=", False)])
    if not any(u.has_group("sign_oca.sign_oca_group_user") for u in users):
        administrators = users.filtered(lambda u: u.has_group("base.group_system"))
        administrators.write(
            {"group_ids": [(4, env.ref("sign_oca.sign_oca_group_admin").id)]}
        )


def names(env):
    """Roles and fields as they come. They have one name for everybody."""
    _ = env._
    return {
        "pan_sign.sign_field_date": _("Date"),
        "sign_oca.sign_field_name": _("Name"),
        "sign_oca.sign_field_email": _("Email"),
        "sign_oca.sign_field_phone": _("Phone"),
        "sign_oca.sign_field_text": _("Text"),
        "sign_oca.sign_field_signature": _("Signature"),
        "sign_oca.sign_field_check": _("Checkbox"),
        "pan_sign.sign_field_textarea": _("Multiline Text"),
        "pan_sign.sign_field_selection": _("Selection"),
        "pan_sign.sign_field_radio": _("Radio Buttons"),
        "pan_sign.sign_field_initial": _("Initials"),
        "pan_sign.sign_field_strikethrough": _("Strikethrough"),
        "pan_sign.sign_field_stamp": _("Stamp"),
        "sign_oca.sign_role_customer": _("Customer"),
        "sign_oca.sign_role_employee": _("Employee"),
        **{
            f"pan_sign.sign_role_signer_{number}": _("Signer %s", number)
            for number in range(1, 5)
        },
    }


NEW_FIELDS = (
    "textarea",
    "selection",
    "radio",
    "initial",
    "strikethrough",
    "stamp",
)


def add_field_types(env):
    """The types that came with 19.0.1.7.0, on a database that is older. Only then: who
    deletes one afterwards does not get it back."""
    english = names(env(context={**env.context, "lang": "en_US"}))
    made = []
    for kind in NEW_FIELDS:
        xml_id = f"pan_sign.sign_field_{kind}"
        if env.ref(xml_id, raise_if_not_found=False):
            continue
        field = env["sign.oca.field"].create(
            {"name": english[xml_id], "field_type": f"pan_{kind}"}
        )
        env["ir.model.data"].create(
            {
                "module": "pan_sign",
                "name": f"sign_field_{kind}",
                "model": field._name,
                "res_id": field.id,
                "noupdate": True,
            }
        )
        made.append(xml_id)
    if made:
        speak_own_language(env, made)


def speak_own_language(env, only=None):
    """Give them the name in the language most colleagues use. What somebody changed is
    theirs, and an upgrade does not take this name away again."""
    colleagues = env["res.users"].search([("share", "=", False)])
    langs = Counter(user.lang or "en_US" for user in colleagues)
    lang = langs.most_common(1)[0][0] if langs else "en_US"
    english = names(env(context={**env.context, "lang": "en_US"}))
    own = names(env(context={**env.context, "lang": lang}))
    for xml_id, shipped in english.items():
        if only is not None and xml_id not in only:
            continue
        record = env.ref(xml_id, raise_if_not_found=False)
        # sign_oca calls its box Check.
        shipped = "Check" if shipped == "Checkbox" else shipped
        if record and record.name == shipped and own[xml_id] != english[xml_id]:
            record.name = own[xml_id]
            env["ir.model.data"].search(
                [("model", "=", record._name), ("res_id", "=", record.id)]
            ).noupdate = True


def decide_where_to_post(env):
    """For what was sent before a request kept this: while it is open the rights of its
    sender count, and what is closed is as it was."""
    env.cr.execute(
        "UPDATE sign_oca_request SET pan_posts_on_record = (state != '0_sent') "
        "WHERE state != '1_draft' AND record_ref IS NOT NULL "
        "RETURNING id, state, split_part(record_ref, ',', 1)"
    )
    is_open = [
        r for r, state, model in env.cr.fetchall() if state == "0_sent" and model in env
    ]
    env.invalidate_all()
    for request in one_by_one(env["sign.oca.request"].browse(is_open)):
        record = request._pan_source_record()
        if record and request._pan_may_post(record.with_user(request.user_id)):
            request.pan_posts_on_record = True


def clean_messages(env):
    """Take the signing links out of the messages that are here."""
    env.cr.execute(
        "SELECT m.id, m.body FROM mail_message m WHERE m.body ILIKE '%%sign%%' AND "
        "m.body ~* '[0-9a-f]{8}' AND m.date >= "
        "(SELECT min(create_date) - interval '1 day' FROM sign_oca_request)"
    )
    for message_id, body in env.cr.fetchall():
        clean = without_links(env, body)
        if clean != body:
            env.cr.execute(
                "UPDATE mail_message SET body = %s WHERE id = %s", (clean, message_id)
            )
    env.invalidate_all()


def remember_what_was_kept(env):
    """For what was sent and signed before a request kept this: whether it has the
    document as it was sent, and which contact signed."""
    env.cr.execute(
        "UPDATE sign_oca_request r SET pan_original_kept = true FROM ir_attachment a "
        "WHERE a.res_model = 'sign.oca.request' AND a.res_id = r.id "
        "AND a.res_field = 'pan_original_pdf' AND r.pan_original_kept IS NOT true"
    )
    env.cr.execute(
        "UPDATE sign_oca_request_signer SET pan_signed_partner = partner_id "
        "WHERE inalterable_hash IS NOT NULL AND coalesce(pan_signed_partner, 0) = 0 "
        "RETURNING id"
    )
    ids = [row[0] for row in env.cr.fetchall()]
    env.invalidate_all()
    for signer in one_by_one(env["sign.oca.request.signer"].browse(ids)):
        if signer.altered_hash and (partner := _merged_contact(signer)):
            signer.pan_signed_partner = partner


def remember_open_documents(env):
    """The hash of the document of every open request. It has to be the document that
    was sent, or that the last signer left: sign_oca keeps the SHA-1 of that one. When
    it is another one, that hash is kept, so that it shows."""
    requests = env["sign.oca.request"].with_context(active_test=False, bin_size=False)
    todo = requests.search([("state", "=", "0_sent"), ("pan_data_hash", "=", False)])
    for request in one_by_one(todo):
        document = base64.b64decode(request.data or b"")
        found = hashlib.sha256(document).hexdigest()
        if any(request.signer_ids.mapped("signed_on")):
            left = request.current_hash
            if left and left != hashlib.sha1(document).hexdigest():
                found = left
        elif request.pan_original_hash:
            found = request.pan_original_hash
        request.pan_data_hash = found


def remember_fields(env):
    """The hash of the fields of every open request. The fields stay as they are."""
    requests = env["sign.oca.request"].with_context(active_test=False)
    todo = requests.search(
        [
            ("state", "=", "0_sent"),
            ("pan_fields_hash", "=", False),
            ("pan_imported", "=", False),
        ]
    )
    for request in one_by_one(todo):
        request.pan_fields_hash = request._pan_fields_digest()


def tell_prints_apart(env):
    """Whether a request that went out before this was kept is a print of its record:
    those have the name of the record."""
    env.flush_all()
    env.cr.execute(
        "UPDATE sign_oca_request SET pan_printed = 'no' WHERE pan_printed IS NULL "
        "AND (record_ref IS NULL OR template_id IS NOT NULL)"
    )
    env.invalidate_all()
    requests = env["sign.oca.request"].with_context(active_test=False)
    for request in one_by_one(requests.search([("pan_printed", "=", False)])):
        record = request._pan_source_record()
        printed = bool(record) and record.display_name == request.name
        request.pan_printed = "yes" if printed else "no"


def _merged_contact(signer):
    """The contact that signed and was merged into another one since. Only its own
    number, of a contact that is gone, gives the hash of the signature back."""
    before = signer.search(
        [
            ("sequence_id", "=", signer.sequence_id.id),
            ("secure_sequence_number", "=", signer.secure_sequence_number - 1),
            ("secure_sequence_number", "!=", 0),
        ],
        limit=1,
    )
    mark = '"partner_id":"'
    head, _mark, tail = signer._string_to_hash().rpartition(mark)
    tail = tail.partition('"')[2]
    start = hashlib.sha256(((before.inalterable_hash or "") + head + mark).encode())
    signer.env.cr.execute(
        "SELECT n FROM generate_series(1, (SELECT last_value FROM res_partner_id_seq)) n "
        "WHERE NOT EXISTS (SELECT 1 FROM res_partner p WHERE p.id = n)"
    )
    for (number,) in signer.env.cr.fetchall():
        attempt = start.copy()
        attempt.update(f'{number}"{tail}'.encode())
        if attempt.hexdigest() == signer.inalterable_hash:
            return number
    return False
