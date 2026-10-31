# -*- coding: utf-8 -*-
"""Owner 26/10/2026: three receivable accounts on the clearance invoice.

The client is debited on three general-ledger accounts by the nature of
what is billed - the débours (a reimbursement of out-of-pocket money,
working capital), the HAD (Honoraires Agréés en Douane) and the other
services (commission on débours, file fee, anything else: the company's
own revenue) - every line still carried on the customer's account as
the partner. Set in Clearance -> Configuration -> Settings; with the
accounts empty the invoice debits the customer's default receivable as
before.

How: Odoo builds the receivable line(s) of an invoice from
`needed_terms` (one per due date) and keeps them in step through
`_sync_dynamic_line`, which creates a line from `{**key, **values}` and
matches existing lines on their `term_key`. The split adds a
`clearance_receivable_kind` to the key - so one due date gives up to
four lines, one per kind - mirrors it in `term_key`, and gives each
line its account in `_compute_account_id`. The Handling due back to
the customer keeps the account its own line is credited to, so it is
still matched inside the entry (Handling brief, 20/10/2026). A
migrated invoice's explicit VAT line is shared between the HAD and the
other services pro rata of their bases.
"""
from odoo import api, fields, models
from odoo.tools import frozendict

RECEIVABLE_KINDS = [
    ('debours', "Débours"),
    ('had', "HAD"),
    ('services', "Other services"),
    ('handling', "Handling"),
]
KIND_ORDER = ('debours', 'had', 'services', 'handling')


class ResCompany(models.Model):
    _inherit = 'res.company'

    clearance_receivable_debours_account_id = fields.Many2one(
        'account.account', string="Receivable — Débours (411x)",
        domain="[('account_type', '=', 'asset_receivable')]",
        help="The customer account the débours recharged on a clearance "
             "invoice are debited to: a reimbursement of out-of-pocket "
             "money, working capital. Empty: the customer's default "
             "receivable.")
    clearance_receivable_had_account_id = fields.Many2one(
        'account.account', string="Receivable — HAD (411x)",
        domain="[('account_type', '=', 'asset_receivable')]",
        help="The customer account the Honoraires Agréés en Douane and "
             "their VAT are debited to. Empty: the customer's default "
             "receivable.")
    clearance_receivable_services_account_id = fields.Many2one(
        'account.account', string="Receivable — Other Services (411x)",
        domain="[('account_type', '=', 'asset_receivable')]",
        help="The customer account the other services - commission on "
             "débours, file fee, any other service - and their VAT are "
             "debited to: the company's own revenue to collect. Empty: "
             "the customer's default receivable.")

    def _clearance_receivable_accounts(self):
        """{kind: account} for the kinds the company has set."""
        self.ensure_one()
        pairs = (('debours', self.clearance_receivable_debours_account_id),
                 ('had', self.clearance_receivable_had_account_id),
                 ('services', self.clearance_receivable_services_account_id))
        return {kind: account for kind, account in pairs if account}


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _clearance_splits_receivable(self):
        self.ensure_one()
        return bool(
            self.logistics_file_id
            and self.move_type in ('out_invoice', 'out_refund')
            and self.company_id._clearance_receivable_accounts())

    def _clearance_receivable_buckets(self):
        """What the client owes by nature, in the invoice currency:
        débours (the recharge adjustment with them), HAD, the other
        services, the Handling - VAT included, per line. A migrated
        invoice's own VAT line goes to the HAD and the other services
        pro rata of their bases."""
        self.ensure_one()
        currency = self.currency_id
        buckets = dict.fromkeys(KIND_ORDER, 0.0)
        bases = {'had': 0.0, 'services': 0.0}
        vat = 0.0
        for line in self.invoice_line_ids:
            if line.display_type != 'product':
                continue
            category = line.clearance_category
            if line.is_handling:
                buckets['handling'] += line.price_total
            elif category == 'vat':
                vat += line.price_total
            elif category in ('debours', 'adjustment'):
                buckets['debours'] += line.price_total
            elif (category == 'prestation'
                    and line.clearance_service_kind == 'customs_fee'):
                buckets['had'] += line.price_total
                bases['had'] += line.price_subtotal
            else:
                buckets['services'] += line.price_total
                bases['services'] += line.price_subtotal
        if not currency.is_zero(vat):
            base = bases['had'] + bases['services']
            had_share = currency.round(vat * bases['had'] / base) if base else 0.0
            buckets['had'] += had_share
            buckets['services'] += vat - had_share
        return {kind: buckets[kind] for kind in KIND_ORDER
                if not currency.is_zero(buckets[kind])}

    @api.depends('invoice_line_ids.price_total',
                 'invoice_line_ids.price_subtotal',
                 'invoice_line_ids.clearance_category',
                 'invoice_line_ids.clearance_service_kind',
                 'invoice_line_ids.is_handling',
                 'logistics_file_id', 'company_id')
    def _compute_needed_terms(self):
        super()._compute_needed_terms()
        for invoice in self:
            terms = invoice.needed_terms
            if not terms or len(terms) != 1:
                # several due dates: the installments stay as Odoo
                # builds them
                continue
            if not invoice._clearance_splits_receivable():
                continue
            (key, values), = terms.items()
            if values.get('discount_balance') or values.get(
                    'discount_amount_currency'):
                continue
            buckets = invoice._clearance_receivable_buckets()
            total = sum(buckets.values())
            if not buckets or invoice.currency_id.is_zero(total):
                continue
            split = {}
            kinds = list(buckets)
            balance_left = values['balance']
            currency_left = values['amount_currency']
            for index, kind in enumerate(kinds):
                if index == len(kinds) - 1:
                    balance, amount_currency = balance_left, currency_left
                else:
                    share = buckets[kind] / total
                    balance = invoice.company_currency_id.round(
                        values['balance'] * share)
                    amount_currency = invoice.currency_id.round(
                        values['amount_currency'] * share)
                    balance_left -= balance
                    currency_left -= amount_currency
                split[frozendict({**key, 'clearance_receivable_kind': kind})] = dict(
                    values, balance=balance, amount_currency=amount_currency)
            invoice.needed_terms = split


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    clearance_receivable_kind = fields.Selection(
        RECEIVABLE_KINDS, string="Receivable Kind", copy=False, index=True,
        help="On a clearance invoice's receivable line: what the client "
             "is debited for on this line - the débours, the HAD, the "
             "other services or the Handling - each on its own account "
             "(owner 26/10/2026).")

    @api.depends('clearance_receivable_kind')
    def _compute_term_key(self):
        super()._compute_term_key()
        for line in self:
            if line.term_key and line.clearance_receivable_kind:
                line.term_key = frozendict({
                    **line.term_key,
                    'clearance_receivable_kind': line.clearance_receivable_kind})

    @api.depends('clearance_receivable_kind')
    def _compute_account_id(self):
        super()._compute_account_id()
        for line in self:
            if (line.display_type != 'payment_term'
                    or not line.clearance_receivable_kind):
                continue
            account = line._clearance_receivable_account()
            if account:
                line.account_id = account

    def _clearance_receivable_account(self):
        self.ensure_one()
        move = self.move_id
        kind = self.clearance_receivable_kind
        if kind == 'handling':
            # the account the Handling line is credited to - once the
            # load has set it; before that (the receivable lines are
            # built inside create), the account that load will choose
            handling = move.line_ids.filtered(
                lambda l: l.is_handling and l.display_type == 'product')
            account = handling[:1].account_id
            if account and account.account_type == 'asset_receivable':
                return account
            return move.company_id._clearance_handling_account(move.partner_id)
        return (move.company_id._clearance_receivable_accounts().get(kind)
                or self.env['account.account'])
