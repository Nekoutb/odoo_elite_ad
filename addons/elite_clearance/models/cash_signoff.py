# -*- coding: utf-8 -*-
"""Owner 26/10/2026: the cash voucher is signed off in the system.

Until now the voucher printed at Disburse / Pay had to be signed on
paper by whoever collected the cash and the signed copy scanned and
uploaded by the Cashier before the file could be closed for
operations. Now the person who collected the cash presses "Sign Off
Cash Received" on the disbursement; a prompt tells them that by
signing off they acknowledge receipt of the cash from the Cashier; the
sign-off (who, when) is recorded and the voucher kept on the
disbursement is regenerated with it. No scanning, no paper signature.
The gate is unchanged in what it protects: a cash payment still blocks
the closing for operations - and so the billing - until it is signed
off in the system or, as before, the signed copy is uploaded.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from .logistics_expense import ADMIN_GROUP, LogisticsExpense

SIGNABLE_STATES = ('settled', 'justification_submitted',
                   'justification_ops_approved', 'justified')


class LogisticsExpenseCashSignoff(models.Model):
    _inherit = 'logistics.expense'

    cash_signoff_user_id = fields.Many2one(
        'res.users', string="Cash Received By", readonly=True, copy=False,
        help="Who acknowledged, in the system, receiving the cash from "
             "the Cashier.")
    cash_signoff_date = fields.Datetime(
        string="Cash Received On", readonly=True, copy=False)
    can_sign_off_cash = fields.Boolean(
        compute='_compute_can_sign_off_cash',
        help="Whether the current user is the one who collected this "
             "cash and has not yet signed for it.")

    def _cash_signoff_user(self):
        """The user who collected the cash: the collector's, failing that
        the requester's."""
        self.ensure_one()
        return self.collector_id.user_id or self.create_uid

    @api.depends('state', 'journal_id', 'collector_id', 'cash_signoff_date',
                 'settlement_move_id', 'is_legacy')
    @api.depends_context('uid')
    def _compute_can_sign_off_cash(self):
        user = self.env.user
        admin = self.env.su or user.has_group('base.group_system') \
            or user.has_group(ADMIN_GROUP)
        for exp in self:
            exp.can_sign_off_cash = bool(
                exp.state in SIGNABLE_STATES
                and exp.journal_id.type == 'cash'
                and not exp.is_legacy
                and not exp.cash_signoff_date
                and (admin or user == exp._cash_signoff_user()))

    def action_sign_off_cash(self):
        """The person who collected the cash acknowledges it."""
        for exp in self:
            if exp.state not in SIGNABLE_STATES or exp.journal_id.type != 'cash':
                raise UserError(self.env._(
                    "%s is not cash paid out from a till.", exp.name))
            if exp.cash_signoff_date:
                raise UserError(self.env._(
                    "%(exp)s was already signed for by %(who)s on %(when)s.",
                    exp=exp.name, who=exp.cash_signoff_user_id.name,
                    when=exp._voucher_stamp(exp.cash_signoff_date)))
            if not exp.can_sign_off_cash:
                raise UserError(self.env._(
                    "%(exp)s is signed for by the person who collected the "
                    "cash, %(who)s.", exp=exp.name,
                    who=exp._cash_signoff_user().name))
            exp.sudo().write({
                'cash_signoff_user_id': self.env.user.id,
                'cash_signoff_date': fields.Datetime.now()})
            exp._reissue_cash_voucher()
            exp.message_post(body=self.env._(
                "%(who)s acknowledged receipt of %(amount)s in cash from "
                "the Cashier (signed off in the system).",
                who=self.env.user.name, amount=exp.amount))
        return True

    def _reissue_cash_voucher(self):
        """The voucher kept on the disbursement, printed again with the
        sign-off on it, in place of the one printed at Disburse / Pay."""
        for exp in self:
            old = exp.sudo().cash_voucher_ids
            if old:
                old.unlink()
                exp.invalidate_recordset(['cash_voucher_ids'])
            exp.sudo()._issue_cash_voucher()

    def _unsigned_cash_vouchers(self):
        """The cash payments nobody has signed for: neither in the system
        nor on paper (the signed copy uploaded, still accepted)."""
        return super()._unsigned_cash_vouchers().filtered(
            lambda e: not e.cash_signoff_date)

    def _voucher_signoff_text(self):
        """What the voucher prints where the collector would sign."""
        self.ensure_one()
        if not self.cash_signoff_date:
            return ""
        return self.env._(
            "Received by %(who)s on %(when)s - signed off in the system",
            who=self.cash_signoff_user_id.name,
            when=self._voucher_stamp(self.cash_signoff_date))

    def _notify_landed(self):
        res = super()._notify_landed()
        if (self.state == 'settled' and self.journal_id.type == 'cash'
                and not self.is_legacy and not self.cash_signoff_date):
            # the cash is in somebody's hands: theirs to sign for
            user = self._cash_signoff_user()
            if user:
                self.env['clearance.task']._notify_assignment(
                    'cash_signoff', self, users=user, detail=self.description)
        return res
