from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.expense_cancel import CANCEL_REASONS


class LogisticsExpenseCancelWizard(models.TransientModel):
    """Cancel a disbursement - the dialog (owner spec 25/10/2026).

    One dialog, three uses, chosen by `path`: the Cashier cancelling a
    till payment with the cash back in hand; the requester asking for a
    bank payment to be cancelled, with the reason and a note; Finance
    executing that request, naming the new file when it is a
    reassignment. A disbursement not yet paid never gets here: the
    requester's button withdraws it on the spot.
    """

    _name = 'logistics.expense.cancel.wizard'
    _description = "Cancel a Disbursement"

    expense_id = fields.Many2one(
        'logistics.expense', string="Disbursement", required=True,
        readonly=True)
    path = fields.Selection(
        [('cashier', "Cashier"), ('request', "Request"),
         ('finance', "Finance")], required=True, readonly=True)
    file_id = fields.Many2one(related='expense_id.file_id')
    currency_id = fields.Many2one(related='expense_id.currency_id')
    amount = fields.Monetary(related='expense_id.amount')
    journal_id = fields.Many2one(related='expense_id.journal_id')
    vendor_id = fields.Many2one(related='expense_id.vendor_id')
    employee_id = fields.Many2one(related='expense_id.employee_id')
    request_reason = fields.Selection(related='expense_id.cancel_reason')
    request_note = fields.Text(related='expense_id.cancel_note')
    cancel_requested_by_id = fields.Many2one(
        related='expense_id.cancel_requested_by_id')
    reason = fields.Selection(CANCEL_REASONS, string="Reason")
    note = fields.Text(
        string="Note",
        help="Why it is cancelled. For a reassignment, say which file "
             "the payment belongs to and why it landed here.")
    reassign_file_id = fields.Many2one(
        'logistics.file', string="Reassign the Payment To",
        domain="[('state', '=', 'in_progress'), ('id', '!=', file_id)]",
        help="The file the payment is booked on again, as a "
             "disbursement already paid.")

    @api.model
    def default_get(self, field_names):
        vals = super().default_get(field_names)
        expense = self.env['logistics.expense'].browse(
            vals.get('expense_id') or self.env.context.get('active_id'))
        if expense:
            vals['expense_id'] = expense.id
            vals.setdefault('path', expense.cancel_path)
        return vals

    def action_confirm(self):
        self.ensure_one()
        expense = self.expense_id
        if self.path == 'request':
            if not self.reason:
                raise UserError(self.env._(
                    "Say why: an error, or a reassignment to another file."))
            expense.action_request_cancellation(self.reason, self.note)
        elif self.path == 'finance':
            if (expense.cancel_reason == 'reassignment'
                    and not self.reassign_file_id):
                raise UserError(self.env._(
                    "Name the file the payment is reassigned to."))
            expense.action_execute_cancellation(
                reassign_file=self.reassign_file_id, note=self.note)
        elif self.path == 'cashier':
            expense.action_execute_cancellation(note=self.note)
        else:
            raise UserError(self.env._("Nothing to do."))
        return {'type': 'ir.actions.act_window_close'}
