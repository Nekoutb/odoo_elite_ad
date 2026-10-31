# -*- coding: utf-8 -*-
"""Owner spec 25/10/2026: cancelling a disbursement.

Three cases, by where the money is:

- NOT YET PAID (draft to settlement approved): the requester cancels it
  themselves, no approval. Whatever was recognised when it was approved
  (the accrual against the third party) is reversed.
- PAID FROM A TILL: the Cashier who takes the cash back cancels it, no
  approval from anybody. The settlement entry is reversed - the money is
  back in the till - and the disbursement is cancelled on the file.
- PAID BY BANK OR MOBILE MONEY: the requester asks for the cancellation,
  saying why - an error, or a reassignment to another file - with a
  note. Finance executes it: the entry is reversed; for a reassignment
  Finance names the new file and the payment is booked there again as a
  disbursement already paid, carrying that file's analytic tag.

A disbursement already on a client's invoice is never cancelled: the
invoice is credited first. A Teese record is never cancelled: it is
history.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from .clearance_guard import trusted_flag
from .logistics_expense import ADMIN_GROUP, FINANCE_GROUP, LogisticsExpense

CASHIER_GROUP = 'elite_clearance.group_clearance_cashier'
# before the money leaves: the requester's to withdraw
UNPAID_STATES = ('draft', 'submitted', 'approved',
                 'settlement_submitted', 'settlement_approved')
# after it has left: the till takes it back, or Finance reverses it
PAID_STATES = ('settled', 'justification_submitted',
               'justification_ops_approved', 'justified')
CANCEL_REASONS = [('error', "Error"),
                  ('reassignment', "Reassignment to another file")]


class LogisticsExpenseCancel(models.Model):
    _inherit = 'logistics.expense'

    NOTIFY_KIND = dict(LogisticsExpense.NOTIFY_KIND,
                       cancel_requested='cancel_execute')

    state = fields.Selection(
        selection_add=[('cancel_requested', "Cancellation Requested"),
                       ('cancel',)],
        ondelete={'cancel_requested': 'set default'})
    cancel_path = fields.Selection(
        [('requester', "The requester cancels it"),
         ('cashier', "The Cashier cancels it, cash returned"),
         ('request', "The requester asks for the cancellation"),
         ('finance', "Finance executes the cancellation")],
        compute='_compute_cancel_path',
        help="How the current user may cancel this disbursement in its "
             "present state, if at all.")
    cancel_reason = fields.Selection(
        CANCEL_REASONS, string="Cancellation Reason", copy=False,
        readonly=True, tracking=True)
    cancel_note = fields.Text(
        string="Cancellation Note", copy=False, readonly=True,
        help="Why it is cancelled - and, for a reassignment, which file "
             "the payment belongs to.")
    cancel_requested_by_id = fields.Many2one(
        'res.users', string="Cancellation Requested By", copy=False,
        readonly=True)
    date_cancel_requested = fields.Datetime(
        string="Cancellation Requested On", copy=False, readonly=True)
    cancel_prior_state = fields.Char(copy=False, readonly=True)
    cancelled_by_id = fields.Many2one(
        'res.users', string="Cancelled By", copy=False, readonly=True)
    date_cancelled = fields.Datetime(
        string="Cancelled On", copy=False, readonly=True)
    cancel_move_id = fields.Many2one(
        'account.move', string="Reversal Entry", copy=False, readonly=True,
        help="The settlement entry reversed: the money back in the till "
             "or the bank.")
    reassign_file_id = fields.Many2one(
        'logistics.file', string="Reassigned To File", copy=False,
        readonly=True)
    reassigned_to_id = fields.Many2one(
        'logistics.expense', string="Reassigned As", copy=False,
        readonly=True,
        help="The disbursement booked on the other file in its place.")
    reassigned_from_id = fields.Many2one(
        'logistics.expense', string="Reassigned From", copy=False,
        readonly=True,
        help="The cancelled disbursement whose payment this one carries.")

    # ------------------------------------------------------------------
    # who may do what
    # ------------------------------------------------------------------
    def _is_requester(self):
        self.ensure_one()
        user = self.env.user
        if self.env.su or user == self.create_uid:
            return True
        return (user.has_group('base.group_system')
                or user.has_group(ADMIN_GROUP))

    @api.depends('state', 'settlement_move_id', 'journal_id', 'is_billed',
                 'is_legacy', 'create_uid')
    @api.depends_context('uid')
    def _compute_cancel_path(self):
        user = self.env.user
        cashier = self.env.su or user.has_group(CASHIER_GROUP)
        finance = self.env.su or user.has_group(FINANCE_GROUP)
        for exp in self:
            path = False
            if exp.is_legacy or exp.is_billed or exp.state == 'cancel':
                path = False
            elif exp.state in UNPAID_STATES:
                path = 'requester' if exp._is_requester() else False
            elif exp.state in PAID_STATES:
                if exp.journal_id.type == 'cash':
                    path = 'cashier' if cashier else False
                else:
                    path = 'request' if exp._is_requester() else False
            elif exp.state == 'cancel_requested':
                path = 'finance' if finance else False
            exp.cancel_path = path

    def _check_cancellable(self):
        for exp in self:
            if exp.is_legacy:
                raise UserError(self.env._(
                    "%s is a Teese record: it is history, not cancelled.",
                    exp.name))
            if exp.is_billed:
                invoice = exp.sudo().billed_invoice_id
                raise UserError(self.env._(
                    "%(exp)s is on invoice %(inv)s. Credit the invoice "
                    "line first; the disbursement can be cancelled after.",
                    exp=exp.name, inv=invoice.name or invoice.id))
            if exp.state == 'cancel':
                raise UserError(self.env._(
                    "%s is already cancelled.", exp.name))

    def _check_disburser(self):
        # a reassignment re-books a payment Treasury already made: the
        # Finance agent executing it is not asked to be the disburser
        if trusted_flag(self.env, 'clearance_reassign'):
            return
        return super()._check_disburser()

    # ------------------------------------------------------------------
    # the entries
    # ------------------------------------------------------------------
    def _reverse_entry(self, source, why):
        """The same entry, the other way round, dated today, on the same
        file: the accounts and the analytic tag of the original."""
        self.ensure_one()
        source = source.sudo() if source else source
        if not source or source.state != 'posted':
            return self.env['account.move']
        move = self.env['account.move'].sudo().create({
            'move_type': 'entry',
            'journal_id': source.journal_id.id,
            'logistics_file_id': self.file_id.id,
            'date': fields.Date.context_today(self),
            'ref': self.env._("Reversal of %(entry)s - %(why)s",
                              entry=source.name, why=why),
            'line_ids': [
                fields.Command.create({
                    'name': line.name,
                    'account_id': line.account_id.id,
                    'partner_id': line.partner_id.id or False,
                    'debit': line.credit, 'credit': line.debit,
                    'analytic_distribution': line.analytic_distribution,
                })
                for line in source.line_ids
            ],
        })
        move.action_post()
        return move

    def _reverse_payment(self, why):
        """Undo what the payment put on the books, latest entry first:
        the justification (an advance reclassified), the settlement (the
        money out), the recognition (the debt against the vendor). The
        two reversals' 401 legs are matched together, as the originals
        were (owner brief 25/10/2026)."""
        self.ensure_one()
        self._reverse_entry(self.justification_move_id, why)
        reversal = self._reverse_entry(self.settlement_move_id, why)
        unrecognised = self._reverse_accrual(why)
        self._reconcile_payable_legs(reversal, unrecognised)
        return reversal
    def action_cancel_expense(self):
        for exp in self:
            exp._check_cancellable()
            if exp.state not in UNPAID_STATES:
                raise UserError(self.env._(
                    "%s has been paid. A paid disbursement is cancelled "
                    "by the Cashier who takes the cash back, or through a "
                    "cancellation request for a bank payment.", exp.name))
            if not exp._is_requester():
                raise UserError(self.env._(
                    "%(exp)s was keyed by %(who)s; only they may withdraw "
                    "it.", exp=exp.name, who=exp.create_uid.name))
            exp._reverse_accrual(self.env._("the disbursement was withdrawn"))
            exp.sudo().with_context(clearance_unlock=True).write({
                'state': 'cancel',
                'cancelled_by_id': self.env.user.id,
                'date_cancelled': fields.Datetime.now()})
            exp.message_post(body=self.env._(
                "Disbursement withdrawn by %s before payment.",
                self.env.user.name))
            exp.file_id.sudo()._evaluate_debours_result()
        return True

    # ------------------------------------------------------------------
    # paid by bank: a request, then Finance
    # ------------------------------------------------------------------
    def action_request_cancellation(self, reason, note):
        for exp in self:
            exp._check_cancellable()
            if exp.state not in PAID_STATES:
                raise UserError(self.env._(
                    "%s is not a paid disbursement.", exp.name))
            if exp.journal_id.type == 'cash':
                raise UserError(self.env._(
                    "%s was paid from the till: the Cashier cancels it "
                    "when the cash is returned.", exp.name))
            if not exp._is_requester():
                raise UserError(self.env._(
                    "%(exp)s was keyed by %(who)s; only they may ask for "
                    "its cancellation.", exp=exp.name,
                    who=exp.create_uid.name))
            if reason not in dict(CANCEL_REASONS):
                raise UserError(self.env._("Say why: an error, or a "
                                           "reassignment to another file."))
            if not (note or "").strip():
                raise UserError(self.env._(
                    "Explain the cancellation of %s in a note.", exp.name))
            exp.sudo().with_context(clearance_unlock=True).write({
                'state': 'cancel_requested',
                'cancel_prior_state': exp.state,
                'cancel_reason': reason,
                'cancel_note': note.strip(),
                'cancel_requested_by_id': self.env.user.id,
                'date_cancel_requested': fields.Datetime.now()})
            labels = dict(CANCEL_REASONS)
            exp.message_post(body=self.env._(
                "Cancellation requested by %(who)s: %(reason)s. %(note)s",
                who=self.env.user.name, reason=labels[reason],
                note=note.strip()))
            exp.file_id.sudo()._evaluate_debours_result()
        return True

    def action_decline_cancellation(self):
        reason = self._clearance_rejection_reason()
        for exp in self:
            if exp.state != 'cancel_requested':
                raise UserError(self.env._(
                    "%s has no cancellation pending.", exp.name))
            if not (self.env.su or self.env.user.has_group(FINANCE_GROUP)):
                raise UserError(self.env._(
                    "A cancellation request is answered by Finance."))
            exp.sudo().with_context(clearance_unlock=True).write({
                'state': exp.cancel_prior_state or 'settled',
                'cancel_prior_state': False})
            exp._clearance_post_rejection(
                self.env._("Cancellation declined by %s.",
                           self.env.user.name),
                requesters=exp.cancel_requested_by_id, reason=reason)
            exp.file_id.sudo()._evaluate_debours_result()
        return True

    # ------------------------------------------------------------------
    # paid: the entry reversed, the disbursement cancelled - or re-booked
    # ------------------------------------------------------------------
    def action_execute_cancellation(self, reassign_file=None, note=None):
        """The Cashier on a till payment, Finance on a requested one."""
        for exp in self:
            exp._check_cancellable()
            labels = dict(CANCEL_REASONS)
            if exp.state == 'cancel_requested':
                if not (self.env.su
                        or self.env.user.has_group(FINANCE_GROUP)):
                    raise UserError(self.env._(
                        "A requested cancellation is executed by Finance."))
                reason = exp.cancel_reason
                why = labels.get(reason) or self.env._("cancelled")
            elif exp.state in PAID_STATES:
                if exp.journal_id.type != 'cash':
                    raise UserError(self.env._(
                        "%s was paid by bank: its cancellation is "
                        "requested by the requester and executed by "
                        "Finance.", exp.name))
                if not (self.env.su
                        or self.env.user.has_group(CASHIER_GROUP)):
                    raise UserError(self.env._(
                        "A till payment is cancelled by the Cashier who "
                        "takes the cash back."))
                reason = 'reassignment' if reassign_file else 'error'
                why = self.env._("cash returned to the till")
            else:
                raise UserError(self.env._(
                    "%s is not a paid disbursement.", exp.name))
            if reason == 'reassignment':
                if not reassign_file:
                    raise UserError(self.env._(
                        "Name the file the payment of %s is reassigned "
                        "to.", exp.name))
                if reassign_file == exp.file_id:
                    raise UserError(self.env._(
                        "%s is already on that file.", exp.name))
                if reassign_file.state != 'in_progress':
                    raise UserError(self.env._(
                        "File %s is not in progress: a payment is only "
                        "reassigned to a file that takes disbursements.",
                        reassign_file.name))
            reversal = exp._reverse_payment(why).sudo()
            vals = {
                'state': 'cancel',
                'cancel_reason': reason,
                'cancelled_by_id': self.env.user.id,
                'date_cancelled': fields.Datetime.now(),
                'cancel_move_id': reversal.id or False,
                'cancel_prior_state': False,
            }
            if note and (note or "").strip():
                vals['cancel_note'] = note.strip()
            replacement = self.env['logistics.expense']
            if reason == 'reassignment':
                replacement = exp._reassign_to(reassign_file)
                vals['reassign_file_id'] = reassign_file.id
                vals['reassigned_to_id'] = replacement.id
            exp.sudo().with_context(clearance_unlock=True).write(vals)
            requester = (exp.cancel_requested_by_id or exp.create_uid)
            partners = requester.filtered(
                lambda u: u.active and u != self.env.user).partner_id
            if replacement:
                body = self.env._(
                    "Cancelled by %(who)s: the payment of %(amount)s is "
                    "reassigned to file %(file)s as %(new)s. Entry "
                    "%(entry)s reversed.",
                    who=self.env.user.name, amount=exp.amount,
                    file=reassign_file.name, new=replacement.name,
                    entry=reversal.name or self.env._("(none)"))
            else:
                body = self.env._(
                    "Cancelled by %(who)s (%(why)s). Entry %(entry)s "
                    "reversed: %(amount)s back in %(journal)s.",
                    who=self.env.user.name, why=why,
                    entry=reversal.name or self.env._("(none)"),
                    amount=exp.amount, journal=exp.journal_id.name)
            exp.message_post(body=body, partner_ids=partners.ids,
                             subtype_xmlid='mail.mt_comment')
            exp.file_id.sudo()._evaluate_debours_result()
            if replacement:
                replacement.file_id.sudo()._evaluate_debours_result()
        return True

    def _reassign_to(self, target):
        """The same payment, booked on the other file: a disbursement
        already paid, through the same journal, settled on the spot with
        the target's analytic tag. The payment evidence follows it."""
        self.ensure_one()
        stamps = {
            'date_requested': self.date_requested,
            'date_submitted': self.date_submitted,
            'date_approved': self.date_approved,
            'approved_by_id': self.approved_by_id.id,
            'date_settlement_submitted': self.date_settlement_submitted,
            'settlement_submitted_by_id': self.settlement_submitted_by_id.id,
            'date_settlement_approved': self.date_settlement_approved,
            'settlement_approved_by_id': self.settlement_approved_by_id.id,
        }
        vals = dict(stamps, **{
            'file_id': target.id,
            'category_id': self.category_id.id,
            'description': self.description,
            'amount': self.amount,
            'vendor_id': self.vendor_id.id,
            'employee_id': self.employee_id.id,
            'collector_id': self.collector_id.id,
            'payment_mode': self.payment_mode,
            'journal_id': self.journal_id.id,
            'originating_team': self.originating_team,
            'reassigned_from_id': self.id,
            'state': 'settlement_approved',
        })
        vals = {k: v for k, v in vals.items() if v is not False}
        Expense = self.env['logistics.expense'].sudo().with_context(
            clearance_unlock=True, clearance_no_notify=True,
            clearance_reassign=True)
        new = Expense.create(vals)
        for attachment in self.payment_evidence_ids:
            attachment.sudo().copy({'res_model': 'logistics.expense',
                                    'res_id': new.id})
        new.action_settle()
        new.message_post(body=self.env._(
            "Payment of %(amount)s reassigned from file %(file)s "
            "(%(old)s) by %(who)s: %(note)s",
            amount=self.amount, file=self.file_id.name, old=self.name,
            who=self.env.user.name, note=self.cancel_note or ""))
        return new

    # ------------------------------------------------------------------
    # the dialog
    # ------------------------------------------------------------------
    def action_open_cancel_wizard(self):
        self.ensure_one()
        path = self.cancel_path
        if not path:
            raise UserError(self.env._(
                "%s cannot be cancelled by you in its present state.",
                self.name))
        if path == 'requester':
            return self.action_cancel_expense()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Cancel the Disbursement"),
            'res_model': 'logistics.expense.cancel.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_expense_id': self.id,
                        'default_path': path},
        }
