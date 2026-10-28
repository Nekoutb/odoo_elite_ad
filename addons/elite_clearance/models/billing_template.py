# -*- coding: utf-8 -*-
"""Owner 26/10/2026: billing templates.

A template is a set of service lines the billing screen fills in one
click - the opening fee, the contractual HAD per container, the
commission rule - for the jobs that are always billed the same way
(the owner's example: a model invoice for an export client). The
disbursements are never in a template: they are what was actually paid
on the file. Billing -> Billing Templates.
"""
from odoo import api, fields, models

from .logistics_expense import BILL_SIDES

QUANTITY_MODES = [
    ('fixed', "Fixed quantity"),
    ('per_container', "Per container"),
    ('per_package', "Per package"),
]


class LogisticsBillingTemplate(models.Model):
    _name = 'logistics.billing.template'
    _description = "Billing Template"
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', default=lambda self: self.env.company)
    service_type_id = fields.Many2one(
        'logistics.service.type', string="Service",
        help="Offered for files of this service only; empty, for every file.")
    partner_id = fields.Many2one(
        'res.partner', string="Client",
        help="Offered for this client's files only; empty, for every client.")
    note = fields.Text(string="Notes")
    skip_commission = fields.Boolean(
        string="Do not bill the commission",
        help="Ticked: the template leaves the commission off the invoice.")
    commission_rate = fields.Float(
        string="Commission Rate (%)", digits=(6, 3),
        help="Zero: the file's own rate stays.")
    customs_fee_amount = fields.Monetary(
        string="Honoraires Agréés en Douane", currency_field='currency_id',
        help="Zero: the figure keyed on the file stays.")
    file_fee_amount = fields.Monetary(
        string="Frais de dossier", currency_field='currency_id',
        help="Zero: the figure keyed on the file stays.")
    currency_id = fields.Many2one(related='company_id.currency_id')
    line_ids = fields.One2many(
        'logistics.billing.template.line', 'template_id', string="Service lines",
        copy=True)

    def _apply_to_wizard(self, wizard):
        """Fill the billing screen from this template."""
        self.ensure_one()
        file = wizard.file_id
        if self.skip_commission:
            wizard.skip_commission = True
        if self.commission_rate:
            wizard.commission_rate = self.commission_rate
        if self.customs_fee_amount:
            wizard.customs_fee_amount = self.customs_fee_amount
        if self.file_fee_amount:
            wizard.file_fee_amount = self.file_fee_amount
        commands = [fields.Command.clear()]
        for line in self.line_ids:
            quantity = line._quantity_for(file)
            commands.append(fields.Command.create({
                'service_id': line.service_id.id,
                'name': line.name or line.service_id.name,
                'unit_label': line.unit_label or line.service_id.unit_label
                or "Par dossier",
                'account_id': line.service_id.account_id.id,
                'amount': wizard.currency_id.round(line.unit_price * quantity),
                'side': line.side or 'services',
            }))
        wizard.service_line_ids = commands


class LogisticsBillingTemplateLine(models.Model):
    _name = 'logistics.billing.template.line'
    _description = "Billing Template Line"
    _order = 'sequence, id'

    template_id = fields.Many2one(
        'logistics.billing.template', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    service_id = fields.Many2one(
        'logistics.billing.service', string="Billable Service", required=True,
        domain="[('state', '=', 'approved')]",
        help="Only a service the Head of Service Operations has approved.")
    name = fields.Char(
        string="Printed As",
        help="The wording on the invoice. Empty: the service's name.")
    unit_label = fields.Char(string="Unit")
    quantity_mode = fields.Selection(
        QUANTITY_MODES, default='fixed', required=True, string="Quantity From",
        help="Fixed, or read off the file: its (equivalent) containers, "
             "or its packages.")
    quantity = fields.Float(default=1.0, digits=(16, 2))
    unit_price = fields.Monetary(currency_field='currency_id')
    currency_id = fields.Many2one(related='template_id.currency_id')
    side = fields.Selection(
        BILL_SIDES, string="Invoice", default='services',
        help="Which invoice of a split bill the line goes on.")

    @api.onchange('service_id')
    def _onchange_service_id(self):
        for line in self:
            if line.service_id:
                line.name = line.service_id.name
                line.unit_label = line.service_id.unit_label
                if not line.unit_price:
                    line.unit_price = line.service_id.default_amount

    def _quantity_for(self, file):
        self.ensure_one()
        if self.quantity_mode == 'per_container':
            return float(file.equivalent_container_count
                         or file.container_count or 1)
        if self.quantity_mode == 'per_package':
            return float(file.package_count or 1)
        return self.quantity or 1.0
