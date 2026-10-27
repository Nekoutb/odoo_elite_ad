# -*- coding: utf-8 -*-
"""Owner 26/10/2026: three receivable accounts on the clearance invoice.

The client is debited by nature - débours, HAD, other services - on
three accounts set in Settings, every line on the customer's account.
Empty settings keep the single receivable. A credit note splits the
same way and is matched per account; a migrated invoice shares its
VAT line pro rata and keeps the Handling on the account its own line
is credited to.
"""
from odoo.tests import TransactionCase, tagged

MIG = {'clearance_migration': True}


@tagged('post_install', '-at_install')
class TestReceivableSplit(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        Account = env['account.account']

        def account(code, name, kind, reconcile=False):
            return Account.create({'code': code, 'name': name,
                                   'account_type': kind, 'reconcile': reconcile})
        cls.engaged = account('R4716', "Debours engages", 'asset_current', True)
        cls.legacy_oop = account('R471100', "Debours legacy", 'asset_current', True)
        cls.payable = account('R401100', "Fournisseurs", 'liability_payable', True)
        cls.rec_debours = account('R411100', "Clients - debours", 'asset_receivable', True)
        cls.rec_had = account('R411200', "Clients - HAD", 'asset_receivable', True)
        cls.rec_services = account('R411300', "Clients - prestations", 'asset_receivable', True)
        cls.fee = account('R706131', "HAD", 'income')
        cls.commission = account('R706101', "Commission", 'income')
        cls.under = account('R658821', "Undercharge", 'expense')
        cls.over = account('R758821', "Overcharge", 'income')
        cls.vat = account('R443100', "TVA collectee", 'liability_current')
        cls.misc = env['account.journal'].create({
            'name': "JOD rec", 'type': 'general', 'code': 'RJOD'})
        cls.sale = env['account.journal'].create({
            'name': "Ventes rec", 'type': 'sale', 'code': 'RVTE'})
        cls.cash = env['account.journal'].create({
            'name': "Caisse rec", 'type': 'cash', 'code': 'RCSH'})
        cls.tax = env['account.tax'].create({
            'name': "TVA 19.25 rec", 'amount': 19.25, 'type_tax_use': 'sale'})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_legacy_oop_account_id': cls.legacy_oop.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_commission_account_id': cls.commission.id,
            'clearance_service_fee_account_id': cls.fee.id,
            'clearance_oop_undercharge_account_id': cls.under.id,
            'clearance_oop_overcharge_account_id': cls.over.id,
            'clearance_vat_account_id': cls.vat.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_sale_journal_id': cls.sale.id,
            'clearance_service_tax_ids': [(6, 0, [cls.tax.id])],
            'clearance_receivable_debours_account_id': False,
            'clearance_receivable_had_account_id': False,
            'clearance_receivable_services_account_id': False,
        })
        cls.client = env['res.partner'].create({
            'name': "Client Rec", 'is_company': True,
            'street': "BP 411 Douala", 'email': "rec@test.cm",
            'vat': "M000000000411A", 'company_registry': "RC/DLA/2026/B/0411",
            'clearance_invoice_name': "CLIENT REC SA"})
        cls.vendor = env['res.partner'].create({
            'name': "Terminal Rec", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.cat = env['logistics.expense.category'].create({
            'name': "Port rec", 'code': "R-PRT"})
        cls.service = env['logistics.service.type'].create({
            'name': "Import rec", 'code': "R-IM", 'commission_rate': 2.0})
        cls.port = env['logistics.port'].create({'name': "Douala rec"})
        cls.gm = env['res.users'].create({
            'name': "GM Rec", 'login': "gm.rec@411.test",
            'group_ids': [(6, 0, [env.ref(
                'elite_clearance.group_clearance_manager').id])]})

    # ------------------------------------------------------------------
    def _configure(self):
        self.env.company.write({
            'clearance_receivable_debours_account_id': self.rec_debours.id,
            'clearance_receivable_had_account_id': self.rec_had.id,
            'clearance_receivable_services_account_id': self.rec_services.id,
        })

    def _file(self, opened=None, name=None):
        vals = {'partner_id': self.client.id, 'service_type_id': self.service.id,
                'customs_regime': 'im4', 'transport_by_company': 'no', 'bl_awb_ref': "BLREC%s" % (name or "X"),
                'client_reference': "REF-REC", 'supplier_name': "FOURNISSEUR",
                'goods_description': "Marchandises", 'cargo_value': 1000000.0,
                'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True,
                'port_id': self.port.id}
        if opened:
            vals['date_opened'] = opened
        if name:
            vals['name'] = name
        file = self.env['logistics.file'].create(vals)
        file.state = 'in_progress'
        return file

    def _billed(self, file, cost=100000, fee=30000):
        exp = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': "Manutention", 'amount': cost,
            'vendor_id': self.vendor.id, 'journal_id': self.cash.id})
        exp.action_submit()
        exp.action_approve()
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        file.customs_fee_amount = fee
        file.action_close_operations()
        self.env['logistics.billing.wizard'].with_context(
            active_id=file.id).create({}).action_create_invoice()
        return file.invoice_id

    def _terms(self, move):
        return move.line_ids.filtered(lambda l: l.display_type == 'payment_term')

    # ------------------------------------------------------------------
    def test_01_without_the_accounts_the_invoice_keeps_one_receivable(self):
        invoice = self._billed(self._file())
        terms = self._terms(invoice)
        self.assertEqual(len(terms), 1)
        self.assertEqual(terms.account_id,
                         self.client.property_account_receivable_id)
        self.assertFalse(terms.clearance_receivable_kind)

    def test_02_the_client_is_debited_by_nature_on_three_accounts(self):
        self._configure()
        invoice = self._billed(self._file())
        lines = invoice.invoice_line_ids
        debours = lines.filtered(lambda l: l.clearance_category == 'debours')
        had = lines.filtered(lambda l: l.clearance_service_kind == 'customs_fee')
        services = lines.filtered(
            lambda l: l.clearance_category == 'prestation'
            and l.clearance_service_kind != 'customs_fee')
        self.assertEqual(sum(debours.mapped('price_total')), 100000)
        self.assertEqual(sum(had.mapped('price_total')), 35775, "30 000 + 19.25%")
        self.assertEqual(sum(services.mapped('price_total')), 2385,
                         "commission 2% of 100 000, + 19.25%")
        terms = self._terms(invoice)
        self.assertEqual(len(terms), 3)
        by_kind = {t.clearance_receivable_kind: t for t in terms}
        self.assertEqual(set(by_kind), {'debours', 'had', 'services'})
        self.assertEqual(by_kind['debours'].account_id, self.rec_debours)
        self.assertEqual(by_kind['debours'].debit, 100000)
        self.assertEqual(by_kind['had'].account_id, self.rec_had)
        self.assertEqual(by_kind['had'].debit, 35775)
        self.assertEqual(by_kind['services'].account_id, self.rec_services)
        self.assertEqual(by_kind['services'].debit, 2385)
        self.assertEqual(sum(terms.mapped('debit')), invoice.amount_total)
        self.assertEqual(terms.mapped('partner_id'), self.client,
                         "every line on the customer's account")
        self.assertEqual(terms.mapped('date_maturity'),
                         [invoice.invoice_date_due] * 3)
        invoice.action_post()
        self.assertEqual(invoice.state, 'posted')
        self.assertEqual(invoice.amount_residual, invoice.amount_total)
        self.assertEqual(sum(invoice.line_ids.mapped('debit')),
                         sum(invoice.line_ids.mapped('credit')))
        # the file's balance due deducts the HAD advance the client made
        # (30 000 + VAT), as it always did
        self.assertEqual(invoice.logistics_file_id.invoice_balance_due,
                         invoice.amount_total - 35775)

    def test_03_a_credit_note_splits_the_same_way_and_is_matched_per_account(self):
        self._configure()
        invoice = self._billed(self._file())
        invoice.action_post()
        had = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'customs_fee')
        credit = invoice._clearance_raise_credit_note(had, "HAD billed twice")
        self.assertEqual(credit.state, 'posted')
        terms = self._terms(credit)
        self.assertEqual(terms.mapped('clearance_receivable_kind'), ['had'])
        self.assertEqual(terms.account_id, self.rec_had)
        self.assertEqual(terms.credit, 35775)
        self.assertTrue(terms.reconciled, "matched with the invoice's HAD line")
        self.assertEqual(invoice.amount_residual, invoice.amount_total - 35775)
        open_lines = self._terms(invoice).filtered(lambda l: not l.reconciled)
        self.assertEqual(set(open_lines.mapped('clearance_receivable_kind')),
                         {'debours', 'services'})

    def test_04_a_migrated_invoice_shares_its_vat_and_keeps_the_handling(self):
        self._configure()
        file = self._file(opened="2026-03-02", name="2026IM0952")
        self.assertTrue(file.legacy_relief)
        lines = [
            (0, 0, {'name': "KCT", 'quantity': 1, 'price_unit': 3500000,
                    'clearance_category': 'debours', 'tax_ids': [(5, 0, 0)]}),
            (0, 0, {'name': "Scanner", 'quantity': 1, 'price_unit': 1500000,
                    'clearance_category': 'debours', 'tax_ids': [(5, 0, 0)]}),
            (0, 0, {'name': "Handling", 'quantity': 1, 'price_unit': 300000,
                    'clearance_category': 'debours', 'is_handling': True,
                    'tax_ids': [(5, 0, 0)]}),
            (0, 0, {'name': "HAD", 'quantity': 1, 'price_unit': 450000,
                    'clearance_category': 'prestation',
                    'clearance_service_kind': 'customs_fee', 'tax_ids': [(5, 0, 0)]}),
            (0, 0, {'name': "Frais de dossier", 'quantity': 1, 'price_unit': 50000,
                    'clearance_category': 'prestation',
                    'clearance_service_kind': 'file_fee', 'tax_ids': [(5, 0, 0)]}),
            (0, 0, {'name': "TVA", 'quantity': 1, 'price_unit': 96250,
                    'clearance_category': 'vat', 'tax_ids': [(5, 0, 0)]}),
        ]
        invoice = self.env['account.move'].with_context(**MIG).create({
            'move_type': 'out_invoice', 'journal_id': self.sale.id,
            'partner_id': self.client.id, 'name': "EL26IM0952",
            'invoice_date': "2026-09-15", 'invoice_date_due': "2026-09-15",
            'logistics_file_id': file.id, 'teese_ref': "EL26IM0952",
            'invoice_line_ids': lines})
        self.assertEqual(invoice.amount_total, 5896250)
        terms = self._terms(invoice)
        by_kind = {t.clearance_receivable_kind: t for t in terms}
        self.assertEqual(set(by_kind), {'debours', 'had', 'services', 'handling'})
        self.assertEqual(by_kind['debours'].debit, 5000000)
        self.assertEqual(by_kind['debours'].account_id, self.rec_debours)
        # the VAT of 96 250 is 19.25% of 500 000: 450 000 HAD, 50 000 fee
        self.assertEqual(by_kind['had'].debit, 450000 + 86625)
        self.assertEqual(by_kind['had'].account_id, self.rec_had)
        self.assertEqual(by_kind['services'].debit, 50000 + 9625)
        self.assertEqual(by_kind['services'].account_id, self.rec_services)
        handling_line = invoice.invoice_line_ids.filtered('is_handling')
        self.assertEqual(by_kind['handling'].debit, 300000)
        # finalize sets every migrated line's account: the Handling goes
        # to the customer's receivable, where its receivable line already is
        invoice.invoice_line_ids._clearance_migration_accounts()
        self.assertEqual(handling_line.account_id.account_type, 'asset_receivable')
        self.assertEqual(by_kind['handling'].account_id, handling_line.account_id,
                         "the Handling keeps the account its line is credited to")
        self.assertEqual(sum(terms.mapped('debit')), 5896250)
        invoice.with_context(**MIG).action_post()
        self.assertTrue(by_kind['handling'].reconciled, "matched inside the entry")
        self.assertEqual(invoice.amount_residual, 5896250 - 300000)

    def test_05_the_general_manager_sets_the_accounts(self):
        wizard = self.env['clearance.settings.wizard'].with_user(self.gm).create({
            'clearance_receivable_debours_account_id': self.rec_debours.id,
            'clearance_receivable_had_account_id': self.rec_had.id,
            'clearance_receivable_services_account_id': self.rec_services.id})
        self.assertTrue(wizard)
        company = self.env.company
        self.assertEqual(company.clearance_receivable_debours_account_id, self.rec_debours)
        self.assertEqual(company.clearance_receivable_had_account_id, self.rec_had)
        self.assertEqual(company.clearance_receivable_services_account_id, self.rec_services)
        self.assertEqual(set(company._clearance_receivable_accounts()),
                         {'debours', 'had', 'services'})
