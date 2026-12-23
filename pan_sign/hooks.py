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
    open_to_administrators(env)


def open_to_administrators(env):
    """Sign for who sets up this Odoo, as long as nobody has it: without this the app
    is in nobody's menu after installing it."""
    users = env["res.users"].search([("share", "=", False)])
    if not any(u.has_group("sign_oca.sign_oca_group_user") for u in users):
        administrators = users.filtered(lambda u: u.has_group("base.group_system"))
        administrators.write(
            {"group_ids": [(4, env.ref("sign_oca.sign_oca_group_admin").id)]}
        )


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
    for request in env["sign.oca.request"].browse(is_open):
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
