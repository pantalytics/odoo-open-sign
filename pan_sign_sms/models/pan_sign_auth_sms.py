import secrets
from datetime import timedelta

from odoo import fields, models
from odoo.tools import consteq, hmac

DIGITS = 6
MINUTES = 10
TRIES = 5
# An SMS costs money and rings a phone, and every code is five more guesses.
CODES_AN_HOUR = 5
CODES_A_DAY = 10
DOTS = "\N{BULLET}" * 6


def masked(number):
    """Enough to recognise your own number, not enough to learn somebody else's."""
    return f"{number[:3]} {DOTS} {number[-2:]}" if number else ""


class PanSignAuthSms(models.AbstractModel):
    _name = "pan.sign.auth.sms"
    _inherit = "pan.sign.auth"
    _description = "Code by SMS before signing"

    def _number(self, signer):
        company = signer.request_id.company_id
        return signer.partner_id.with_company(company)._phone_format()

    def _pan_problem(self, signer):
        if self._number(signer):
            return False
        return self.env._(
            "%(signer)s gets a code by SMS, but has no phone number that works. Fill it in on the contact.",
            signer=signer.partner_id.display_name,
        )

    def _pan_prepare(self, signer):
        """The number the sender knows. Who changes the contact later, such as the
        signer in the portal, does not send the code somewhere else."""
        signer.pan_sms_number = self._number(signer)

    # -- the code ------------------------------------------------------------

    def _hash(self, signer, code):
        """With the secret of the database: a million codes are tried in a second."""
        message = (signer.id, signer.pan_sms_number, code)
        return hmac(self.env(su=True), "pan_sign_sms-code", message)

    def _is_live(self, signer):
        sent = signer.pan_sms_sent_on
        return bool(
            signer.pan_sms_code_hash
            and sent
            and sent + timedelta(minutes=MINUTES) > fields.Datetime.now()
            and signer.pan_sms_tries < TRIES
        )

    def _pan_step(self, signer, answer):
        _ = signer.env._
        signer = signer.sudo()
        again = answer.get("again") is True
        code = answer.get("code")
        if code and not again:
            if not self._is_live(signer):
                return self._ask(
                    signer, _("This code does not work any more. Send a new one."), True
                )
            typed = "".join(str(code)[:20].split())
            if consteq(
                self._hash(signer, typed).encode(), signer.pan_sms_code_hash.encode()
            ):
                self._confirm(signer)
                return True
            signer.pan_sms_tries += 1
            if self._is_live(signer):
                return self._ask(signer, _("This is not the code."))
            return self._ask(
                signer, _("This is not the code. Send a new one to try again."), True
            )
        if self._is_live(signer) and not again:
            return self._ask(signer)
        return self._send(signer)

    def _ask(self, signer, error=False, new=False):
        """``new``: there is no code to type now, only a new one to ask for."""
        return {
            "number": masked(signer.pan_sms_number),
            "error": error,
            "new": new,
        }

    def _confirm(self, signer):
        now = fields.Datetime.now()
        words = signer.request_id._pan_for_everyone().env
        signer.write(
            {
                "pan_sms_code_hash": False,
                "pan_identified_by": words._(
                    "code by SMS to %(number)s, sent %(sent)s UTC, confirmed %(confirmed)s UTC",
                    number=masked(signer.pan_sms_number),
                    sent=fields.Datetime.to_string(signer.pan_sms_sent_on),
                    confirmed=fields.Datetime.to_string(now),
                ),
            }
        )
        signer._set_action_log("pan_sms_confirmed", pan_note=signer.pan_sms_number)

    def _events(self, signer, action, hours):
        since = fields.Datetime.now() - timedelta(hours=hours)
        return signer.env["sign.oca.request.log"].search_count(
            [
                ("signer_id", "=", signer.id),
                ("action", "=", action),
                ("date", ">", since),
            ]
        )

    def _send(self, signer):
        _ = signer.env._
        if self._events(signer, "pan_sms_sent", 24) >= CODES_A_DAY:
            return self._ask(
                signer, _("You asked for too many codes. Try again tomorrow."), True
            )
        if self._events(signer, "pan_sms_sent", 1) >= CODES_AN_HOUR:
            return self._ask(
                signer, _("You asked for too many codes. Try again in an hour."), True
            )
        code = f"{secrets.randbelow(10**DIGITS):0{DIGITS}d}"
        # Two at once: the second waits here, and starts over once the first is done.
        signer.write(
            {
                "pan_sms_code_hash": self._hash(signer, code),
                "pan_sms_sent_on": fields.Datetime.now(),
                "pan_sms_tries": 0,
            }
        )
        signer.flush_recordset()
        request = signer.request_id
        text = _(
            "%(code)s is your code to sign %(document)s for %(company)s. It works for %(minutes)s minutes. Do not give it to anyone.",
            code=code,
            document=request.name[:40],
            company=request.company_id.name,
            minutes=MINUTES,
        )
        if problem := self._deliver(signer, text):
            signer.pan_sms_code_hash = False
            self._not_sent(signer, problem)
            return self._ask(
                signer,
                _(
                    "The code could not be sent, so you cannot sign yet. %(sender)s has been told.",
                    sender=request.user_id.name,
                ),
                True,
            )
        signer._set_action_log("pan_sms_sent", pan_note=signer.pan_sms_number)
        return self._ask(signer)

    def _deliver(self, signer, text):
        """Send it now. Why that failed, or False. The code is in the text, so nothing
        of it stays here and no cron sends it later."""
        company = signer.request_id.company_id
        Sms = signer.env["sms.sms"].with_company(company).sudo()
        sms = Sms.create({"number": signer.pan_sms_number, "body": text})
        sms.send(unlink_failed=False, unlink_sent=False, raise_exception=False)
        failed = sms.state not in ("process", "pending", "sent")
        problem = failed and (sms.failure_type or "unknown")
        sms.unlink()
        return problem

    def _not_sent(self, signer, failure_type):
        """The signer waits, and whoever sent the document hears it, once an hour."""
        told = self._events(signer, "pan_sms_failed", 1)
        request = signer.request_id._pan_for_sender()
        _ = request.env._
        kinds = request.env["sms.sms"]._fields["failure_type"]
        reason = dict(kinds._description_selection(request.env)).get(
            failure_type, failure_type
        )
        signer._set_action_log("pan_sms_failed", pan_note=reason)
        if told:
            return
        request._pan_tell_sender(
            _("Code by SMS not sent: %s", request.name),
            _(
                "%(signer)s wants to sign %(document)s and has to wait: the code by SMS could not be sent. Once that is solved they can try again with the same link.",
                signer=signer.partner_id.name,
                document=request.name,
            ),
            reason,
        )
