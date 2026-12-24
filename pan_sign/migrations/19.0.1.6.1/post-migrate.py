def migrate(cr, version):
    """The last mail to each signer of an open request, found by the link in it, so an
    invitation that failed before this version shows as well."""
    cr.execute(
        """
        UPDATE sign_oca_request_signer signer
           SET pan_last_mail_id = last.message_id
          FROM (
                SELECT s.id, max(m.id) AS message_id
                  FROM sign_oca_request_signer s
                  JOIN sign_oca_request r ON r.id = s.request_id
                  JOIN mail_message_res_partner_rel rel
                    ON rel.res_partner_id = s.partner_id
                  JOIN mail_message m
                    ON m.id = rel.mail_message_id
                   AND m.message_type = 'user_notification'
                   AND m.body ~ ('/pan_sign/open/' || s.id || '([^0-9]|$)')
                 WHERE r.state = '0_sent'
                   AND s.signed_on IS NULL
                   AND s.pan_last_mail_id IS NULL
                 GROUP BY s.id
               ) last
         WHERE last.id = signer.id
        """
    )
