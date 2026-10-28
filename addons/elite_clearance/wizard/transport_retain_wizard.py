from odoo import fields, models


class LogisticsTransportRetainWizard(models.TransientModel):
    """The Head of Service Operations retains one of the quotations as
    they give the first signature (owner 28/10/2026)."""

    _name = 'logistics.transport.retain.wizard'
    _description = "Retain a Transport Quotation"

    request_id = fields.Many2one(
        'logistics.transport.request', required=True, readonly=True)
    quotation_ids = fields.One2many(related='request_id.quotation_ids')
    quotation_id = fields.Many2one(
        'logistics.transport.quotation', string="Retained Quotation",
        required=True, domain="[('request_id', '=', request_id)]",
        help="The offer the purchase order will go to, once the Head of "
             "Customer Service and the General Manager confirm it.")

    def action_confirm(self):
        self.ensure_one()
        self.request_id._retain_and_approve(self.quotation_id)
        return {'type': 'ir.actions.act_window_close'}
