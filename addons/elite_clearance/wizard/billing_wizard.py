from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.logistics_expense import BILL_SIDES, PARAM_SIDES

# The two service lines Elimelec bills on nearly every file. They are
# proposed, not imposed: the biller edits them, deletes them, or adds
# whatever else the job carried.
SERVICE_HAD = "Honoraires Agréés en Douane"
SERVICE_COMMISSION = "Commission sur débours"


class LogisticsBillingWizard(models.TransientModel):
    """The billing screen for a file that is OK for billing.

    Shows what was disbursed and what will be charged for it, side by side,
    and lets the biller change the recharge line by line. Changing it is not
    something the biller can simply do: any difference from cost has to be
    approved before an invoice exists, so when there is one the only way
    forward is Submit for Review.
    """

    _name = 'logistics.billing.wizard'
    _description = "Bill a Clearance File"

    file_id = fields.Many2one(
        'logistics.file', string="Clearance File", required=True, readonly=True)
    partner_id = fields.Many2one(related='file_id.partner_id', string="Client")
    currency_id = fields.Many2one(related='file_id.currency_id')
    debours_line_ids = fields.One2many(
        'logistics.billing.wizard.debours', 'wizard_id',
        string="Out-of-pocket expenses")
    # Shown and not billable (owner 13/09/2026). Leaving them out would be
    # tidier and wrong: the biller needs to see that the file's costs are
    # accounted for, and which invoice took them, before deciding that
    # what is left is all that is left.
    billed_line_ids = fields.One2many(
        'logistics.billing.wizard.billed', 'wizard_id', domain=[('kind', '=', 'billed')],
        string="Already billed")
    # cancelled, and refunds / reversals: shown, never charged (owner
    # 26/10/2026)
    excluded_line_ids = fields.One2many(
        'logistics.billing.wizard.billed', 'wizard_id',
        domain=[('kind', '=', 'excluded')], string="Not Charged")
    service_line_ids = fields.One2many(
        'logistics.billing.wizard.service', 'wizard_id',
        string="Additional services")

    # The two structured parameters. They are only settable here, on a file
    # that is already OK for billing: nothing about what the client is
    # charged is adjustable while operations are still running.
    commission_rate = fields.Float(
        string="Commission Rate (%)", digits=(6, 3),
        help="Charged on what the disbursements are recharged at. Proposed "
             "from the service type; the billing agent may change it for "
             "this file.")
    commission_amount = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="Commission sur débours")
    # Owner 16/10/2026: the one revenue line the biller may leave off.
    # Ticked, the commission is neither printed nor booked - nothing is
    # billed for it. The customs fee and the file fee are keyed figures,
    # left at zero when they are not charged, so they need no tick.
    # Owner 26/10/2026: the commission keyed by hand, in place of the
    # rate on the recharged disbursements.
    commission_manual = fields.Boolean(
        string="Enter the commission by hand",
        help="Ticked: the commission is the figure keyed below, not the "
             "rate on the disbursements. Kept with the file.")
    commission_manual_amount = fields.Monetary(
        string="Commission (keyed)", currency_field='currency_id')
    # Owner 26/10/2026: a template fills the service lines in one click.
    template_id = fields.Many2one(
        'logistics.billing.template', string="Billing template",
        domain="['|', ('service_type_id', '=', False), "
               "('service_type_id', '=', file_service_type_id), "
               "'|', ('partner_id', '=', False), ('partner_id', '=', partner_id)]",
        help="Fill the service lines from a template; the disbursements "
             "stay what was paid on the file.")
    file_service_type_id = fields.Many2one(related='file_id.service_type_id')
    # Owner 26/10/2026: the screen reopened on an issued, unconfirmed
    # invoice - its lines replaced, its number kept.
    amend = fields.Boolean(string="Amending an issued invoice")
    amend_invoice_ids = fields.Many2many(
        'account.move', compute='_compute_amend_invoices',
        string="Issued invoices being amended")
    skip_commission = fields.Boolean(
        string="Do not bill the commission",
        help="Ticked: no 'Commission sur débours' line on this invoice, "
             "and nothing is booked for it. Kept with the file across a "
             "recharge review.")
    customs_fee_amount = fields.Monetary(
        string="Honoraires Agréés en Douane", currency_field='currency_id',
        help="Read from the customs declaration. Keyed here, at billing, "
             "by the agent who bills it. On a further bill it is what is "
             "LEFT to charge: whatever an earlier invoice already took is "
             "shown beside it and is not proposed again.")
    file_fee_amount = fields.Monetary(
        string="Frais de dossier", currency_field='currency_id',
        help="The file-opening fee, keyed freely and credited to its own "
             "revenue account. On a further bill it is what is LEFT to "
             "charge, as the customs fee is.")
    customs_fee_billed = fields.Monetary(
        compute='_compute_already_billed', currency_field='currency_id',
        string="Customs fee already billed")
    file_fee_billed = fields.Monetary(
        compute='_compute_already_billed', currency_field='currency_id',
        string="Frais de dossier already billed")
    commission_billed = fields.Monetary(
        compute='_compute_already_billed', currency_field='currency_id',
        string="Commission already billed")
    billed_before = fields.Boolean(
        compute='_compute_already_billed',
        help="The file has been billed before and is being billed again "
             "for what has been incurred since.")

    debours_engaged_total = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="Disbursed")
    debours_recharged_total = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="Recharged")
    debours_variance = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="Variance")
    service_total = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="Services")
    service_tax_total = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="VAT on services",
        help="VAT on Service Fees from Clearance Settings, or else the "
             "Default Sales Tax of the Accounting settings; none for a "
             "client ticked Exempt from VAT. Charged on the service lines "
             "only - disbursements are recharged without VAT.")
    invoice_total = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="Invoice Total")
    needs_review = fields.Boolean(
        compute='_compute_totals',
        help="True while the recharge differs from what was disbursed and "
             "that difference has not been approved. No invoice can be "
             "raised until it is.")
    # The client's own details, read off the customer record and shown
    # so the biller sees what the invoice will print. They are Customer
    # Service's to maintain (owner 14/10/2026), not Billing's: a file is
    # no longer opened until the record is complete, so these are filled
    # before the first cost is keyed, and the billing screen only reads.
    client_name = fields.Char(
        related='partner_id.clearance_invoice_name', string="Full Name")
    client_street = fields.Char(
        related='partner_id.street', string="Address")
    client_email = fields.Char(
        related='partner_id.email', string="E-mail")
    client_vat = fields.Char(
        related='partner_id.vat', string="Tax ID (NIU)")
    client_registry = fields.Char(
        related='partner_id.company_registry', string="Company ID (RC)")
    client_details_missing = fields.Boolean(
        compute='_compute_client_details_missing',
        help="True while the invoice would print a blank client block.")
    # The shipment details the invoice prints. A file opened since
    # 06/09/2026 cannot exist without them; one opened earlier, or reopened
    # from Teese, may reach billing blank, and this is the last moment to
    # complete it. Plain fields written back in _persist(), NOT related
    # ones: a related field is inversed one at a time, and the file's
    # constraint wants all three together - the first write would be
    # refused for the two not yet written.
    shipment_bl_awb_ref = fields.Char(string="N° BL / N° LTA")
    shipment_reference = fields.Char(string="Reference")
    shipment_supplier = fields.Char(string="Fournisseur")
    shipment_goods = fields.Char(string="Produits")
    # a Float, as on the file: a Monetary would round a EUR value to
    # the franc (owner's Teese invoice, 24/10/2026)
    shipment_cargo_value = fields.Float(string="Valeur RVC", digits=(16, 2))
    shipment_cargo_currency_id = fields.Many2one(
        'res.currency', string="RVC Currency", context={'active_test': False})
    cargo_currency_ids = fields.Many2many(
        related='file_id.cargo_currency_ids', context={'active_test': False})
    shipment_package_count = fields.Integer(string="Nombre de colis")
    shipment_weight_kg = fields.Float(string="Poids (kg)", digits=(16, 3))
    shipment_not_containerised = fields.Boolean(string="Not Containerised")
    shipment_container_count = fields.Integer(string="Nombre de TC")
    shipment_container_type = fields.Char(string="Type de TC")
    shipment_details_missing = fields.Boolean(
        compute='_compute_shipment_details_missing',
        help="True while the invoice would print a blank shipment box.")

    # The HAD advance and its VAT FOLLOW the customs fee being billed
    # (owner spec 19/09/2026), because the client pays that fee up front
    # and the invoice shows it charged and then deducted - and since
    # 24/10/2026 the biller may overwrite both: the proposal stands until
    # it is changed, the VAT recomputed from the HAD at the applicable
    # rate whenever the HAD is. "Other advances" is read out of the
    # ledger, where Accounting recorded it, and is not typed.
    advance_had_amount = fields.Monetary(
        compute='_compute_advance_had', store=True, readonly=False,
        currency_field='currency_id', string="Advance HAD/DAU",
        help="Proposed from the Honoraires Agréés en Douane above - the "
             "client advances that fee, so the invoice charges it and "
             "deducts it - and changeable here.")
    advance_had_vat_amount = fields.Monetary(
        compute='_compute_advance_had_vat', store=True, readonly=False,
        currency_field='currency_id', string="Advance VAT on HAD/DAU",
        help="The VAT on the HAD advance, at the rate configured in "
             "Settings. Recomputed when the HAD advance changes; "
             "changeable here.")
    advance_other_amount = fields.Monetary(
        compute='_compute_advances', currency_field='currency_id',
        string="Other Advances",
        help="Every posting that credits this client's account carrying "
             "this file's analytic - which is how Accounting records an "
             "advance. Nothing to type: record it there and it appears "
             "here.")

    @api.depends('customs_fee_amount')
    def _compute_advance_had(self):
        for wizard in self:
            wizard.advance_had_amount = wizard.customs_fee_amount

    @api.depends('advance_had_amount', 'file_id')
    def _compute_advance_had_vat(self):
        for wizard in self:
            fee = wizard.advance_had_amount
            taxes = wizard.file_id.company_id._clearance_service_taxes(
                wizard.file_id.partner_id)
            vat = 0.0
            if taxes and fee:
                vat = sum(step['amount'] for step in taxes.compute_all(
                    fee, currency=wizard.currency_id)['taxes'])
            wizard.advance_had_vat_amount = vat

    @api.depends('file_id')
    def _compute_advances(self):
        for wizard in self:
            wizard.advance_other_amount = (
                wizard.file_id.sudo()._client_advances_in_the_ledger()
                if wizard.file_id else 0.0)

    # The bill in two (owner 07/09/2026): the disbursements on one invoice,
    # without VAT, the commission and fees on another, with it. A choice
    # made at billing time, not a setting: the same client may want one
    # document on one file and two on the next.
    split_invoices = fields.Boolean(
        string="Split the bill",
        help="Two invoices instead of one. Each line says which invoice "
             "it goes on (owner 24/10/2026); by default the disbursements "
             "go on invoice B and the fees on invoice A. Invoice B may be "
             "addressed to another client. Both print as the usual "
             "document; a document carrying only disbursements shows no "
             "VAT row.")
    # Invoice B of a split bill may be billed to ANOTHER client (owner
    # 24/10/2026): some components of the file are charged to somebody
    # else, as a new invoice in the same series.
    second_partner_id = fields.Many2one(
        'res.partner', string="Invoice B billed to",
        domain="[('is_company', '=', True)]",
        help="The client invoice B is addressed to. The file's own client "
             "unless changed. Their customer record must be complete, as "
             "the file's client's must.")
    commission_side = fields.Selection(
        PARAM_SIDES, string="Commission on", default='services')
    customs_fee_side = fields.Selection(
        PARAM_SIDES, string="Customs fee on", default='services')
    file_fee_side = fields.Selection(
        PARAM_SIDES, string="File fee on", default='services')
    # When one half of a split bill was cancelled and the other stands,
    # the screen issues only the missing half and says so.
    standing_invoice_id = fields.Many2one(
        'account.move', compute='_compute_reissue', string="Standing invoice")
    reissue_kind = fields.Selection(
        BILL_SIDES, compute='_compute_reissue',
        help="The half of a split bill that is issued again, when the other "
             "half stands. Everything still unbilled goes on it.")
    split_debours_total = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="Invoice B (incl. VAT)")
    split_services_total = fields.Monetary(
        compute='_compute_totals', currency_field='currency_id',
        string="Invoice A (incl. VAT)")

    review_reason = fields.Text(
        string="Overall note on the recharge",
        help="Optional. Each line that differs from cost carries its own "
             "comment; this is for anything that applies to the whole "
             "adjustment. Left empty, the line comments are the record.")
    # The screen opened by an approver (owner 10/10/2026): everything is
    # read-only and the footer offers Approve and Refuse instead of
    # Create Invoice.
    review_mode = fields.Boolean(
        default=lambda self: bool(
            self.env.context.get('clearance_billing_review')))

    # ------------------------------------------------------------------
    @api.model
    def default_get(self, field_names):
        vals = super().default_get(field_names)
        file = self.env['logistics.file'].browse(
            vals.get('file_id') or self.env.context.get('active_id'))
        if not file:
            return vals
        vals['file_id'] = file.id
        vals['review_reason'] = file.recharge_reason or False
        vals['debours_line_ids'] = [
            fields.Command.create({
                'expense_id': expense.id,
                'name': "%s — %s" % (expense.category_id.name, expense.description),
                'alternative_name_id': expense.billing_name_id.id,
                'unit_label': expense.unit_label or "Par dossier",
                'amount_recharged': (
                    expense.recharge_amount or expense.amount),
                'comment': expense.recharge_comment or False,
                'side': expense.billing_side or 'debours',
            })
            for expense in file._billable_expenses()
        ]
        # The commission and the customs fee are parameters now, not rows:
        # the agent sets a rate and a figure and watches the total move.
        # The list below is for anything else the job carried.
        vals['billed_line_ids'] = [
            fields.Command.create({
                'expense_id': expense.id,
                'name': "%s — %s" % (expense.category_id.name,
                                     expense.description),
                'amount': expense.amount,
                'invoice_id': expense.billed_invoice_id.id,
            })
            for expense in file.expense_ids.filtered('is_billed')
        ]
        # cancelled disbursements and refunds / reversals: on the screen
        # so the biller sees the file's whole story, greyed and charged
        # nowhere (owner 26/10/2026)
        excluded = file.expense_ids.filtered(
            lambda e: not e.is_legacy and not e.is_billed
            and (e.state == 'cancel' or e.amount < 0))
        vals['excluded_line_ids'] = [
            fields.Command.create({
                'kind': 'excluded',
                'expense_id': expense.id,
                'name': "%s — %s" % (expense.category_id.name,
                                     expense.description),
                'amount': expense.amount,
                'note': (self.env._("Cancelled") if expense.state == 'cancel'
                         else self.env._("Refund / reversal — not charged")),
            })
            for expense in excluded
        ]
        vals['commission_rate'] = (
            file.billing_commission_rate or file.commission_rate)
        vals['skip_commission'] = file.billing_commission_skipped
        vals['commission_manual'] = file.billing_commission_manual
        vals['commission_manual_amount'] = file.billing_commission_manual_amount
        # What an earlier bill already took is not offered again: the box
        # opens on the balance of the declaration's fee, which is zero
        # once it has been charged in full.
        charged = sum(file.sudo()._billed_service_lines('customs_fee').mapped(
            'price_subtotal'))
        vals['customs_fee_amount'] = max(file.customs_fee_amount - charged, 0.0)
        charged = sum(file.sudo()._billed_service_lines('file_fee').mapped(
            'price_subtotal'))
        vals['file_fee_amount'] = max(file.file_fee_amount - charged, 0.0)
        vals['shipment_bl_awb_ref'] = file.bl_awb_ref
        vals['shipment_reference'] = file.client_reference
        vals['shipment_supplier'] = file.supplier_name
        vals['shipment_goods'] = file.goods_description
        vals['shipment_cargo_value'] = file.cargo_value
        vals['shipment_cargo_currency_id'] = file.cargo_value_currency_id.id
        vals['shipment_package_count'] = file.package_count
        vals['shipment_weight_kg'] = file.weight_kg
        vals['shipment_not_containerised'] = file.not_containerised
        vals['shipment_container_count'] = file.container_count
        vals['shipment_container_type'] = file.container_type
        # the split choice survives a recharge review, and is forced while
        # one half of a split bill stands; so do the sides and the second
        # client (owner 24/10/2026)
        vals['split_invoices'] = bool(
            file.billing_split or file.sudo()._standing_half())
        vals['second_partner_id'] = (
            file.billing_second_partner_id or file.partner_id).id
        vals['commission_side'] = file.billing_commission_side or 'services'
        vals['customs_fee_side'] = file.billing_customs_fee_side or 'services'
        vals['file_fee_side'] = file.billing_file_fee_side or 'services'
        vals['service_line_ids'] = []
        if vals.get('amend') or self.env.context.get('default_amend'):
            vals['amend'] = True
            self._amend_defaults(vals, file)
        return vals

    @api.model
    def _amend_defaults(self, vals, file):
        """The screen as the issued invoice carries it (owner
        26/10/2026): its disbursements back on the list, its other
        services as rows, the parameters net of what CONFIRMED
        invoices already took."""
        drafts = file.sudo()._client_invoices().filtered(
            lambda m: m.move_type == 'out_invoice')._clearance_issued()
        if not drafts:
            raise UserError(self.env._(
                "%s has no issued invoice to amend.", file.name))
        on_drafts = file.expense_ids.filtered(
            lambda e: e.billed_line_id and e.billed_line_id.move_id in drafts)
        rows = file._billable_expenses() | on_drafts
        vals['debours_line_ids'] = [
            fields.Command.create({
                'expense_id': expense.id,
                'name': "%s — %s" % (expense.category_id.name, expense.description),
                'alternative_name_id': expense.billing_name_id.id,
                'unit_label': expense.unit_label or "Par dossier",
                'amount_recharged': (
                    expense.recharge_amount or expense.amount),
                'comment': expense.recharge_comment or False,
                'side': expense.billing_side or 'debours',
            })
            for expense in rows
        ]
        vals['billed_line_ids'] = [
            fields.Command.create({
                'expense_id': expense.id,
                'name': "%s — %s" % (expense.category_id.name,
                                     expense.description),
                'amount': expense.amount,
                'invoice_id': expense.billed_invoice_id.id,
            })
            for expense in file.expense_ids.filtered('is_billed')
            if expense not in on_drafts
        ]

        def charged(kind):
            return sum(file.sudo()._billed_service_lines(kind).filtered(
                lambda l: l.move_id not in drafts).mapped('price_subtotal'))
        vals['customs_fee_amount'] = max(
            file.customs_fee_amount - charged('customs_fee'), 0.0)
        vals['file_fee_amount'] = max(
            file.file_fee_amount - charged('file_fee'), 0.0)
        handling_service = self.env['logistics.billing.service'].search(
            [('is_handling', '=', True), ('state', '=', 'approved')], limit=1)
        services = []
        for move in drafts:
            side = 'debours' if move.clearance_invoice_kind == 'debours' else 'services'
            for line in move.invoice_line_ids:
                if (line.clearance_category != 'prestation'
                        or line.clearance_service_kind not in ('other', 'handling')):
                    continue
                services.append(fields.Command.create({
                    'service_id': (handling_service.id
                                   if line.is_handling and handling_service
                                   else False),
                    'name': line.clearance_print_name or line.name,
                    'amount': line.price_subtotal,
                    'unit_label': line.clearance_unit or "Par dossier",
                    'account_id': False if line.is_handling else line.account_id.id,
                    'side': side,
                }))
        vals['service_line_ids'] = services

    @api.depends('file_id', 'amend')
    def _compute_amend_invoices(self):
        for wizard in self:
            wizard.amend_invoice_ids = (
                wizard.file_id.sudo()._client_invoices().filtered(
                    lambda m: m.move_type == 'out_invoice')._clearance_issued()
                if wizard.amend and wizard.file_id
                else self.env['account.move'])

    @api.onchange('template_id')
    def _onchange_template_id(self):
        if self.template_id:
            self.template_id._apply_to_wizard(self)

    @api.depends('file_id', 'file_id.invoice_ids.state')
    def _compute_already_billed(self):
        for wizard in self:
            file = wizard.file_id.sudo()
            if not file:
                wizard.customs_fee_billed = 0.0
                wizard.commission_billed = 0.0
                wizard.file_fee_billed = 0.0
                wizard.billed_before = False
                continue
            fee = file._billed_service_lines('customs_fee')
            commission = file._billed_service_lines('commission')
            opening = file._billed_service_lines('file_fee')
            if wizard.amend:
                # what the invoice being amended carries is on the screen
                drafts = wizard.amend_invoice_ids
                fee = fee.filtered(lambda l: l.move_id not in drafts)
                commission = commission.filtered(lambda l: l.move_id not in drafts)
                opening = opening.filtered(lambda l: l.move_id not in drafts)
            wizard.customs_fee_billed = sum(fee.mapped('price_subtotal'))
            wizard.commission_billed = sum(commission.mapped('price_subtotal'))
            wizard.file_fee_billed = sum(opening.mapped('price_subtotal'))
            wizard.billed_before = bool(
                file._client_invoices().filtered(
                    lambda move: move.move_type == 'out_invoice'))

    @api.depends('file_id', 'amend')
    def _compute_reissue(self):
        for wizard in self:
            standing = (wizard.file_id.sudo()._standing_half() if wizard.file_id
                        else self.env['account.move'])
            if wizard.amend and wizard.file_id:
                # amending one half of a split bill whose other half is
                # confirmed: that half stands, this one is issued again
                standing = (wizard.file_id.sudo()._client_invoices().filtered(
                    lambda m: m.move_type == 'out_invoice'
                    and m.state == 'posted') - wizard.amend_invoice_ids)[:1]
            wizard.standing_invoice_id = standing
            wizard.reissue_kind = False
            if standing:
                wizard.reissue_kind = (
                    'services' if standing.clearance_invoice_kind == 'debours'
                    else 'debours')

    def _service_lines_for_invoice(self):
        """What the invoice's service section will contain."""
        self.ensure_one()
        company = self.file_id.company_id
        fallback = company.clearance_fee_account_id
        services = []
        shares = self._parameter_shares()
        labels = {
            'commission': (SERVICE_COMMISSION, company.clearance_commission_account_id),
            # the label alone (owner 26/10/2026): no declaration reference
            'customs_fee': (SERVICE_HAD, company.clearance_service_fee_account_id),
            'file_fee': (self.env._("Frais de dossier"), company.clearance_file_fee_account_id),
        }
        for kind in ('commission', 'customs_fee', 'file_fee'):
            name, account = labels[kind]
            for side, amount in shares[kind].items():
                if self.currency_id.is_zero(amount):
                    continue
                services.append({
                    # no percentage on the client's document (owner 10/10/2026)
                    'name': name,
                    'amount': amount,
                    'unit': "Par dossier",
                    'account_id': (account or fallback).id,
                    'kind': kind,
                    'side': side,
                })
        for line in self.service_line_ids:
            if self.currency_id.is_zero(line.amount):
                continue
            services.append({
                'name': line.name,
                'amount': line.amount,
                'unit': line.unit_label or "Par dossier",
                'account_id': (line.account_id or fallback).id,
                'kind': 'handling' if line.is_handling else 'other',
                # due back to the customer: the invoice builder credits
                # the receivable, not the income account above
                'is_handling': bool(line.is_handling),
                'side': line.side or 'services',
            })
        return services

    second_client_details_missing = fields.Boolean(
        compute='_compute_client_details_missing',
        help="True while invoice B's client record would print blank.")

    @api.depends('client_name', 'client_street', 'client_vat',
                 'client_registry', 'second_partner_id', 'split_invoices')
    def _compute_client_details_missing(self):
        # the e-mail is shown, never demanded (owner, 21/10/2026)
        for wizard in self:
            wizard.client_details_missing = not all(
                (wizard.client_name, wizard.client_street,
                 wizard.client_vat, wizard.client_registry))
            other = wizard.second_partner_id
            wizard.second_client_details_missing = bool(
                wizard.split_invoices and other and wizard.file_id
                and other != wizard.file_id.partner_id
                and wizard.file_id.sudo()._client_missing_details(other))

    def action_open_customer_record(self):
        """The customer record, one click from the warning."""
        self.ensure_one()
        return self.file_id.sudo()._customer_record_action()

    def action_open_second_customer_record(self):
        """Invoice B's client record, one click from its warning."""
        self.ensure_one()
        return self.file_id.sudo()._customer_record_action(
            self.second_partner_id)

    @api.depends('shipment_bl_awb_ref', 'shipment_goods',
                 'shipment_cargo_value', 'shipment_reference',
                 'shipment_supplier', 'shipment_package_count',
                 'shipment_weight_kg', 'shipment_not_containerised',
                 'shipment_container_count', 'shipment_container_type')
    def _compute_shipment_details_missing(self):
        for wizard in self:
            wizard.shipment_details_missing = not all((
                wizard.shipment_bl_awb_ref, wizard.shipment_goods,
                wizard.shipment_cargo_value, wizard.shipment_reference,
                wizard.shipment_supplier, wizard.shipment_package_count,
                wizard.shipment_weight_kg,
                wizard.shipment_not_containerised or (
                    wizard.shipment_container_count
                    and wizard.shipment_container_type)))

    @api.depends('debours_line_ids.amount_engaged',
                 'debours_line_ids.amount_recharged',
                 'debours_line_ids.side', 'service_line_ids.side',
                 'service_line_ids.amount', 'commission_rate',
                 'skip_commission', 'commission_side', 'customs_fee_side',
                 'file_fee_side', 'split_invoices',
                 'customs_fee_amount', 'file_fee_amount',
                 'reissue_kind', 'standing_invoice_id', 'commission_billed',
                 'commission_manual', 'commission_manual_amount',
                 'file_id.recharge_state', 'file_id.recharge_amount')
    def _compute_totals(self):
        for wizard in self:
            engaged = sum(wizard.debours_line_ids.mapped('amount_engaged'))
            recharged = sum(wizard.debours_line_ids.mapped('amount_recharged'))
            wizard.debours_engaged_total = engaged
            wizard.debours_recharged_total = recharged
            wizard.debours_variance = recharged - engaged
            # The commission is charged on what this bill recharges.
            # When one half of a split bill already stands and the other
            # is being issued, the disbursements it carries are billed
            # and off the screen, so the base includes them - unless the
            # standing half carried the commission itself.
            base = recharged
            charge_commission = not wizard.skip_commission
            if wizard.standing_invoice_id and wizard.file_id:
                if wizard.commission_billed:
                    # the standing half charged the commission on the
                    # disbursements being issued again: not twice
                    charge_commission = False
                else:
                    base += wizard.file_id.sudo()._standing_debours_charged()
            if not charge_commission or not wizard.currency_id:
                wizard.commission_amount = 0.0
            elif wizard.commission_manual:
                # keyed by hand (owner 26/10/2026)
                wizard.commission_amount = wizard.currency_id.round(
                    wizard.commission_manual_amount)
            else:
                wizard.commission_amount = wizard.currency_id.round(
                    base * wizard.commission_rate / 100.0)
            wizard.service_total = (
                wizard.commission_amount + wizard.customs_fee_amount
                + wizard.file_fee_amount
                + sum(wizard.service_line_ids.mapped('amount')))
            # VAT rides on the services and never on the disbursements, so
            # the biller sees the same split the invoice will carry.
            taxes = wizard.file_id.company_id._clearance_service_taxes(
                wizard.file_id.partner_id)
            tax = 0.0
            if taxes and wizard.service_total:
                tax = sum(
                    step['amount'] for step in taxes.compute_all(
                        wizard.service_total,
                        currency=wizard.currency_id,
                    )['taxes'])
            wizard.service_tax_total = tax
            wizard.invoice_total = recharged + wizard.service_total + tax
            # what each document of a split bill would total, from the
            # side each line is on (owner 24/10/2026)
            side_total = {'services': 0.0, 'debours': 0.0}
            for line in wizard.debours_line_ids:
                side_total[line.side or 'debours'] += line.amount_recharged
            side_services = {'services': 0.0, 'debours': 0.0}
            # the three parameters, each on A, on B or shared (26/10/2026)
            for amounts in wizard._parameter_shares().values():
                for side, amount in amounts.items():
                    side_total[side] += amount
                    side_services[side] += amount
            for line in wizard.service_line_ids:
                side_total[line.side or 'services'] += line.amount
                side_services[line.side or 'services'] += (
                    0.0 if line.is_handling else line.amount)
            for side in side_total:
                if taxes and side_services[side]:
                    side_total[side] += sum(
                        step['amount'] for step in taxes.compute_all(
                            side_services[side],
                            currency=wizard.currency_id)['taxes'])
            wizard.split_debours_total = side_total['debours']
            wizard.split_services_total = side_total['services']
            file = wizard.file_id
            cur = file.currency_id
            # Line by line, never on the total (owner 10/10/2026): an
            # overcharge here and an undercharge there add up to cost and
            # went through with nobody asked - EXCEPT when the differences
            # cancel out exactly (owner 24/10/2026): an amount moved from
            # one item to another charges the client what was disbursed.
            off_cost = wizard.debours_line_ids.filtered(
                lambda l: cur.compare_amounts(l.amount_recharged, l.amount_engaged))
            nets_to_zero = cur.is_zero(recharged - engaged)
            # Approved means approved for THESE figures: the total the file
            # carries, and each line as it was persisted when the review
            # was sent.
            settled = (
                file.recharge_state == 'approved'
                and not cur.compare_amounts(file.recharge_amount, recharged)
                and all(
                    not cur.compare_amounts(
                        l.amount_recharged,
                        l.expense_id.recharge_amount or l.amount_engaged)
                    for l in off_cost if l.expense_id))
            wizard.needs_review = bool(off_cost and not settled
                                       and not nets_to_zero)

    def _parameter_shares(self):
        """{parameter: {side: amount}} for the commission, the HAD and the
        file fee. A parameter put on BOTH invoices of a split bill
        (owner 26/10/2026) is shared: the commission in proportion to
        the disbursements each invoice carries, the two fees half each,
        the odd franc on invoice A. Outside a split, or when one half is
        issued again, everything is on the one document."""
        self.ensure_one()
        cur = self.currency_id
        recharged = {'services': 0.0, 'debours': 0.0}
        for line in self.debours_line_ids:
            recharged[line.side or 'debours'] += line.amount_recharged

        def share(side, amount, by_debours=False):
            side = side or 'services'
            if side != 'both':
                return {side: amount}
            if not self.split_invoices or self.reissue_kind:
                return {'services': amount}
            total = recharged['services'] + recharged['debours']
            if by_debours and total:
                on_b = cur.round(amount * recharged['debours'] / total)
            else:
                on_b = cur.round(amount / 2.0)
            return {'services': amount - on_b, 'debours': on_b}

        commission = 0.0 if self.skip_commission else self.commission_amount
        return {
            'commission': share(self.commission_side, commission, by_debours=True),
            'customs_fee': share(self.customs_fee_side, self.customs_fee_amount),
            'file_fee': share(self.file_fee_side, self.file_fee_amount),
        }

    # ------------------------------------------------------------------
    def _persist(self):
        """Record the biller's intent on the file and its expenses.

        Per-line figures are kept even though the invoice recharges at cost
        and books the difference separately: which disbursement was
        discounted, and by how much, is worth knowing later.
        """
        self.ensure_one()
        # What a standing half carries is billed and off the screen, so
        # everything on the screen is the biller's to record.
        lines_moved = False
        cur = self.file_id.currency_id
        for line in self.debours_line_ids:
            if line.expense_id:
                before = line.expense_id.recharge_amount or line.amount_engaged
                if cur.compare_amounts(before, line.amount_recharged):
                    lines_moved = True
                # the module's own write
                line.expense_id.sudo().with_context(clearance_unlock=True).write({
                    'recharge_amount': line.amount_recharged,
                    'recharge_comment': (line.comment or "").strip() or False,
                    'billing_name_id': line.alternative_name_id.id,
                    'billing_side': line.side or 'debours',
                })
        recharged = self.debours_recharged_total
        # At cost means EVERY line at cost: a total that happens to equal
        # the cost while the lines differ is a recharge all the same -
        # unless the differences cancel out (owner 24/10/2026), which
        # the file's own sync reads off the lines.
        at_cost = not any(
            cur.compare_amounts(line.amount_recharged, line.amount_engaged)
            for line in self.debours_line_ids)
        vals = {
            'advance_had_amount': self.advance_had_amount,
            'advance_had_vat_amount': self.advance_had_vat_amount,
            'advance_other_amount': self.advance_other_amount,
            'billing_split': self.split_invoices,
            'billing_second_partner_id': (
                self.second_partner_id.id
                if self.split_invoices and self.second_partner_id
                and self.second_partner_id != self.file_id.partner_id
                else False),
            'billing_commission_side': self.commission_side or 'services',
            'billing_customs_fee_side': self.customs_fee_side or 'services',
            'billing_file_fee_side': self.file_fee_side or 'services',
            'recharge_amount': 0.0 if at_cost else recharged,
            'recharge_reason': self.review_reason or False,
            'billing_commission_rate': self.commission_rate,
            'billing_commission_skipped': self.skip_commission,
            'billing_commission_manual': self.commission_manual,
            'billing_commission_manual_amount': (
                self.commission_manual_amount if self.commission_manual else 0.0),
        }
        # The file's figure is the fee on the DECLARATION. On a second
        # bill this box holds what is left of it to charge, so writing
        # it back would rewrite the declaration.
        if not self.customs_fee_billed:
            vals['customs_fee_amount'] = self.customs_fee_amount
        if not self.file_fee_billed:
            vals['file_fee_amount'] = self.file_fee_amount
        # The shipment details go back in the same write, and only those
        # that changed: the file's constraint wants the essentials
        # together, and a set left blank must not stop a review from
        # being sent - _check_shipment_billable refuses the invoice for
        # that, in words.
        shipment = {
            'bl_awb_ref': self.shipment_bl_awb_ref,
            'client_reference': self.shipment_reference,
            'supplier_name': self.shipment_supplier,
            'goods_description': self.shipment_goods,
            'cargo_value': self.shipment_cargo_value,
            'cargo_value_currency_id': self.shipment_cargo_currency_id.id,
            'package_count': self.shipment_package_count,
            'weight_kg': self.shipment_weight_kg,
            'not_containerised': self.shipment_not_containerised,
            'container_count': self.shipment_container_count,
            'container_type': self.shipment_container_type,
        }
        current = {
            'cargo_value_currency_id': self.file_id.cargo_value_currency_id.id}
        vals.update({
            name: value for name, value in shipment.items()
            if (value or False) != (current.get(name, self.file_id[name]) or False)})
        file = self.file_id
        total_moves = 'recharge_amount' in vals and file.currency_id.compare_amounts(
            file.recharge_amount, vals['recharge_amount'] or 0.0)
        # the module's own write: the billing figures may be persisted on
        # a billed file (a half re-issued, a cancelled bill re-raised)
        file.sudo().with_context(clearance_unlock=True).write(vals)
        if lines_moved and not total_moves:
            # the write hook syncs only when the total moves; the lines did
            file._sync_recharge_state()

    def action_submit_for_review(self):
        self.ensure_one()
        if not self.needs_review:
            raise UserError(self.env._(
                "%s recharges exactly what was disbursed - there is nothing "
                "to review.", self.file_id.name))
        # A line charged at other than cost says why on the line itself,
        # or the overall note says it for all of them (owner 10/10/2026:
        # the column is there to be seen and acted on, not to be filled
        # twice). With no overall note, the line comments become the
        # file's recharge reason, which is what the approver and the
        # chatter read.
        silent = self.debours_line_ids.filtered(
            lambda l: not self.currency_id.is_zero(l.variance)
            and not (l.comment or "").strip())
        if silent and not (self.review_reason or "").strip():
            raise UserError(self.env._(
                "Say why each of these is charged at other than cost, in "
                "its own Why column (or in the overall note below): %s",
                ", ".join(silent.mapped('name'))))
        if not (self.review_reason or "").strip():
            self.review_reason = "; ".join(
                "%s: %s" % (l.name, l.comment.strip())
                for l in self.debours_line_ids
                if not self.currency_id.is_zero(l.variance))
        self._persist()
        return {'type': 'ir.actions.act_window_close'}

    def action_approve_review(self):
        """The approver signs from the billing screen."""
        self.ensure_one()
        file = self.file_id
        if file.recharge_state == 'requested':
            file.action_approve_recharge_ops()
        elif file.recharge_state == 'ops_approved':
            file.action_approve_recharge_gm()
        else:
            raise UserError(self.env._(
                "No recharge adjustment is awaiting approval on %s.",
                file.name))
        return {'type': 'ir.actions.act_window_close'}

    def action_refuse_review(self):
        self.ensure_one()
        return self.file_id.with_context(
            rejection_method='action_refuse_recharge').action_open_rejection()

    def action_create_invoice(self):
        self.ensure_one()
        if self.needs_review:
            raise UserError(self.env._(
                "The recharge on %s differs from what was disbursed and has "
                "not been approved. Send it for review first.",
                self.file_id.name))
        services = self._service_lines_for_invoice()
        if not self.debours_line_ids and not services:
            raise UserError(self.env._("There is nothing to bill on %s.",
                                       self.file_id.name))
        self._persist()
        invoices = self.file_id._create_client_invoice(
            [{'name': line.name, 'print_name': line.print_name,
              'amount': line.amount_engaged,
              'charged': line.amount_recharged,   # the difference is derived
              'unit': line.unit_label or "Par dossier",
              'expense_id': line.expense_id.id,
              'side': line.side or 'debours'}
             for line in self.debours_line_ids],
            services,
            split=self.split_invoices,
            second_partner=(self.second_partner_id
                            if self.split_invoices else None),
            amend=self.amend_invoice_ids if self.amend else None,
        )
        return self.file_id._invoices_action(invoices)


class LogisticsBillingWizardDebours(models.TransientModel):
    _name = 'logistics.billing.wizard.debours'
    _description = "Billing Wizard — Disbursement Line"
    _order = 'id'

    wizard_id = fields.Many2one(
        'logistics.billing.wizard', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    # What was disbursed is a FACT about the expense, so it is read from
    # the expense rather than copied onto the line. A plain readonly field
    # here was silently dropped by the web client on save - the documented
    # one2many readonly trap - and the whole column arrived as zero, which
    # then read as a variance and demanded an approval nobody had asked
    # for. A related field cannot be dropped: there is nothing to send.
    expense_id = fields.Many2one(
        'logistics.expense', required=True, ondelete='cascade')
    name = fields.Char(string="Description", required=True)
    # What the client reads: one of the category's alternative names,
    # chosen from a list (owner 16/10/2026), or the category itself.
    # The ledger keeps `name`.
    category_id = fields.Many2one(
        related='expense_id.category_id', string="Category")
    alternative_name_id = fields.Many2one(
        'logistics.expense.category.name', string="Printed As",
        domain="[('category_id', '=', category_id)]",
        help="An alternative wording of the category for the client's "
             "invoice, set up under Configuration -> Expense Categories. "
             "Empty prints the category name. The ledger keeps the "
             "description.")
    print_name = fields.Char(
        compute='_compute_print_name', string="On the Invoice",
        help="What the client's invoice will print for this line.")
    unit_label = fields.Char(string="Unit", default="Par dossier")

    @api.depends('alternative_name_id', 'expense_id')
    def _compute_print_name(self):
        for line in self:
            line.print_name = line.expense_id._billing_print_name(
                line.alternative_name_id or False
            ) if line.expense_id else False
    amount_engaged = fields.Monetary(
        string="Disbursed", related='expense_id.amount', readonly=True,
        currency_field='currency_id')
    amount_recharged = fields.Monetary(
        string="To Recharge", currency_field='currency_id',
        help="What the client is charged for this disbursement. Any "
             "difference from what was disbursed needs approving.")
    comment = fields.Char(
        string="Why",
        help="Why this disbursement is charged at other than cost. The "
             "approver reads it on the line. A line that differs needs one, "
             "unless the overall note covers it.")
    variance = fields.Monetary(
        compute='_compute_variance', currency_field='currency_id',
        string="Variance")
    # which invoice of a split bill this line goes on (owner 24/10/2026)
    side = fields.Selection(BILL_SIDES, string="Invoice", default='debours')

    @api.depends('amount_engaged', 'amount_recharged')
    def _compute_variance(self):
        for line in self:
            line.variance = line.amount_recharged - line.amount_engaged


class LogisticsBillingWizardBilled(models.TransientModel):
    """A disbursement an earlier invoice already recharged.

    Shown greyed on the billing screen and billable nowhere: it is there
    so the biller can see that the file's costs are accounted for, and on
    which invoice, without being able to charge one of them twice.
    """

    _name = 'logistics.billing.wizard.billed'
    _description = "Billing Wizard — Already Billed"
    _order = 'id'

    wizard_id = fields.Many2one(
        'logistics.billing.wizard', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    expense_id = fields.Many2one('logistics.expense', readonly=True)
    name = fields.Char(string="Description", readonly=True)
    amount = fields.Monetary(
        string="Disbursed", currency_field='currency_id', readonly=True)
    invoice_id = fields.Many2one(
        'account.move', string="Billed On", readonly=True)
    kind = fields.Selection(
        [('billed', "Already billed"), ('excluded', "Not charged")],
        default='billed', required=True, readonly=True)
    note = fields.Char(string="Why", readonly=True)


class LogisticsBillingWizardService(models.TransientModel):
    _name = 'logistics.billing.wizard.service'
    _description = "Billing Wizard — Service Line"
    _order = 'id'

    wizard_id = fields.Many2one(
        'logistics.billing.wizard', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    unit_label = fields.Char(string="Unit", default="Par dossier")
    service_id = fields.Many2one(
        'logistics.billing.service', string="Billable Service",
        domain="[('state', '=', 'approved')]",
        help="Only services an Head of Service Operations has approved can be "
             "billed. Propose a new one from Billing > Billable Services.")
    name = fields.Char(string="Service", required=True)
    amount = fields.Monetary(string="Amount", currency_field='currency_id')
    account_id = fields.Many2one(
        'account.account', string="Income Account",
        domain="[('account_type', 'in', ('income', 'income_other'))]",
        help="Where this fee is credited. Left empty it falls back to the "
             "company's clearance fee income account.")
    # Handling (owner's brief, 20/10/2026): due back to the customer, so
    # the invoice builder credits the receivable and not the account above
    is_handling = fields.Boolean(
        related='service_id.is_handling', string="Handling")
    # which invoice of a split bill this line goes on (owner 24/10/2026)
    side = fields.Selection(BILL_SIDES, string="Invoice", default='services')

    @api.onchange('service_id')
    def _onchange_service_id(self):
        for line in self:
            if line.service_id:
                line.name = line.service_id.name
                line.amount = line.service_id.default_amount
                line.account_id = line.service_id.account_id
                line.unit_label = line.service_id.unit_label
