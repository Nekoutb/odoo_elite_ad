from odoo import api, fields, models
from odoo.exceptions import UserError


class IrAttachment(models.Model):
    """Uploading a supporting document is what dates its arrival.

    The justification of a staff advance needs a document, and the owner
    wants the date that document appeared - not the date somebody later
    remembered to type. The upload itself stamps the expense, once, on the
    first document.
    """

    _inherit = 'ir.attachment'

    # What a document on a disbursement IS (owner, 01/10/2026): the
    # receipt or quote that supported the REQUEST, or the EVIDENCE that
    # the money left. Empty means request - every document before this
    # field existed was one.
    clearance_kind = fields.Selection(
        [('request', "Supporting document (request)"),
         ('payment', "Payment evidence"),
         # the petty-cash voucher (owner 10/10/2026): the one the system
         # prints at Disburse / Pay, and the signed copy the cashier
         # brings back
         ('voucher', "Cash voucher (generated)"),
         ('signed', "Cash voucher (signed)")],
        string="Clearance Document Kind", index=True)

    # The kinds that are about the PAYMENT, not the request: none of them
    # dates the arrival of supporting documents.
    PAYMENT_KINDS = ('payment', 'voucher', 'signed')

    # The signed paper copy of a cash voucher is gone (owner 28/10/2026,
    # role audit item 15): the person who collected the cash signs for it
    # in the system. Copies already uploaded stay on record.
    def _clearance_guard_signed(self, vals_list):
        if any(vals.get('clearance_kind') == 'signed' for vals in vals_list) \
                and not self.env.su and not self.env.user._is_system():
            raise UserError(self.env._(
                "Cash is signed for in the system: the person who collected "
                "it presses Sign Off Cash Received on the disbursement. A "
                "signed paper voucher is no longer uploaded."))

    def _clearance_guard_records(self):
        """Documents on record stay on record: a disbursement's, a
        transport quotation's once submitted."""
        mine = self.filtered(lambda a: not a.res_field and a.res_id)
        expense_docs = mine.filtered(lambda a: a.res_model == 'logistics.expense')
        if expense_docs:
            self.env['logistics.expense']._clearance_guard_documents(expense_docs)
        for model in ('logistics.transport.request', 'logistics.transport.quotation'):
            docs = mine.filtered(lambda a, m=model: a.res_model == m)
            if docs:
                self.env[model]._clearance_guard_documents(docs)

    @api.model_create_multi
    def create(self, vals_list):
        self._clearance_guard_signed(vals_list)
        attachments = super().create(vals_list)
        # payment evidence dates the payment, not the justification
        ids = {
            att.res_id for att in attachments
            if att.res_model == 'logistics.expense' and att.res_id
            and att.clearance_kind not in self.PAYMENT_KINDS
        }
        if ids:
            self.env['logistics.expense'].browse(
                sorted(ids))._stamp_documents_received()
        return attachments

    def write(self, vals):
        self._clearance_guard_signed([vals])
        if {'res_model', 'res_id', 'datas', 'raw', 'db_datas'} & set(vals):
            self._clearance_guard_records()
        return super().write(vals)

    def unlink(self):
        self._clearance_guard_records()
        return super().unlink()
