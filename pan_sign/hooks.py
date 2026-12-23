from .models.signing_links import without_links


def post_init_hook(env):
    """Sign Pro on a database that already sends requests.

    Nobody is mailed about what went out before: reminding is up to its sender.
    """
    env.cr.execute(
        "UPDATE sign_oca_request SET pan_reminder_days = 0 WHERE state != '1_draft'"
    )
    clean_messages(env)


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
