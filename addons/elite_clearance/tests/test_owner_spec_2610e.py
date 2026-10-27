# -*- coding: utf-8 -*-
"""Owner 26/10/2026, billing batch.

1. The invoice prints the category (or its display name) alone; the
   HAD line reads its label alone.
2. A justifiable disbursement is requested with its supporting
   document; a Débours urgent without, and is converted to its proper
   category - document attached - before the file can be billed.
3. The commission, the HAD and the file fee may go on both invoices of
   a split bill.
4. An issued, unconfirmed invoice can be previewed and amended on the
   billing screen under its number, the controls still running.
5. The commission may be keyed by hand.
6. A billing template fills the service lines.
"""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBilling2610(TransactionCase):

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
        cls.engaged = account('W4716', "Debours engages", 'asset_current', True)
        cls.payable = account('W401100', "Fournisseurs", 'liability_payable', True)
        cls.fee = account('W706131', "HAD", 'income')
        cls.commission = account('W706101', "Commission", 'income')
        cls.file_fee = account('W706121', "Ouverture", 'income')
        cls.under = account('W658821', "Under", 'expense')
        cls.over = account('W758821', "Over", 'income')
        cls.misc = env['account.journal'].create({
            'name': "JOD bill", 'type': 'general', 'code': 'WJOD'})
        cls.sale = env['account.journal'].create({
            'name': "Ventes bill", 'type': 'sale', 'code': 'WVTE'})
        cls.cash = env['account.journal'].create({
            'name': "Caisse bill", 'type': 'cash', 'code': 'WCSH'})
        cls.tax = env['account.tax'].create({
            'name': "TVA 19.25 bill", 'amount': 19.25, 'type_tax_use': 'sale'})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_commission_account_id': cls.commission.id,
            'clearance_service_fee_account_id': cls.fee.id,
            'clearance_file_fee_account_id': cls.file_fee.id,
            'clearance_oop_undercharge_account_id': cls.under.id,
            'clearance_oop_overcharge_account_id': cls.over.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_sale_journal_id': cls.sale.id,
            'clearance_service_tax_ids': [(6, 0, [cls.tax.id])],
        })
        record = {'is_company': True, 'street': "BP 26 Douala",
                  'email': "bill@test.cm", 'vat': "M000000000026A",
                  'company_registry': "RC/DLA/2026/B/0026",
                  'clearance_invoice_name': "CLIENT BILL SA"}
        cls.client = env['res.partner'].create(dict(record, name="Client Bill"))
        cls.other = env['res.partner'].create(dict(
            record, name="Other Bill", clearance_invoice_name="OTHER BILL SA"))
        cls.vendor = env['res.partner'].create({
            'name': "Port Bill", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        Cat = env['logistics.expense.category']
        cls.cat = Cat.create({'name': "Frais de fret", 'code': "W-FRT"})
        cls.cat_free = Cat.create({'name': "Frais divers", 'code': "W-DIV",
                                   'justification': 'non_justifiable'})
        cls.urgent = Cat.search([('code', '=', 'DURG')], limit=1)
        assert cls.urgent and cls.urgent.is_urgent, "seeded by the hook"
        cls.service = env['logistics.service.type'].create({
            'name': "Import bill", 'code': "W-IM", 'commission_rate': 2.0})
        cls.handling = env['logistics.billing.service'].search(
            [('is_handling', '=', True)], limit=1)
        cls.extra = env['logistics.billing.service'].create({
            'name': "HAD Contractuel", 'default_amount': 100000,
            'unit_label': "Par conteneur", 'account_id': cls.fee.id,
            'state': 'approved'})
        cls.opening = env['logistics.billing.service'].create({
            'name': "Frais d'ouverture de dossier", 'default_amount': 35000,
            'unit_label': "Par dossier", 'account_id': cls.file_fee.id,
            'state': 'approved'})

        def user(name, group):
            return env['res.users'].create({
                'name': name, 'login': name.lower().replace(' ', '.') + "@bill.test",
                'group_ids': [(6, 0, [env.ref(
                    'elite_clearance.group_clearance_' + group).id])]})
        cls.requester = user("Ops Bill", 'operations')
        cls.ops_head = user("Ops Head Bill", 'ops_manager')
        cls.biller = user("Biller Bill", 'billing')

    # ------------------------------------------------------------------
    def _file(self, containers=2):
        file = self.env['logistics.file'].create({
            'partner_id': self.client.id, 'service_type_id': self.service.id,
            'customs_regime': 'im4', 'transport_by_company': 'no', 'bl_awb_ref': "BLBILL%d" % containers,
            'client_reference': "REF-BILL", 'supplier_name': "FOURNISSEUR",
            'goods_description': "Marchandises", 'cargo_value': 1000000.0,
            'package_count': 10, 'weight_kg': 500.0,
            'container_count': containers, 'container_type': "40"})
        file.state = 'in_progress'
        return file

    def _attach(self, exp, user=None):
        return self.env['ir.attachment'].with_user(user or self.requester).create({
            'name': "devis.pdf", 'res_model': 'logistics.expense',
            'res_id': exp.id, 'raw': b"quote"})

    def _keyed(self, file, amount, description="47769400L", category=None,
               document=True):
        exp = self.env['logistics.expense'].with_user(self.requester).create({
            'file_id': file.id, 'category_id': (category or self.cat).id,
            'description': description, 'amount': amount,
            'vendor_id': self.vendor.id, 'journal_id': self.cash.id})
        if document:
            self._attach(exp)
        return self.env['logistics.expense'].browse(exp.id)

    def _paid(self, file, amount, description="47769400L", category=None):
        exp = self._keyed(file, amount, description, category)
        exp.with_user(self.requester).action_submit()
        exp.with_user(self.ops_head).action_approve()
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        return exp

    def _wizard(self, file, **ctx):
        return self.env['logistics.billing.wizard'].with_context(
            active_id=file.id, **ctx).create({})

    def _ready(self, file=None, cost=100000, fee=30000):
        file = file or self._file()
        self._paid(file, cost)
        file.customs_fee_amount = fee
        file.action_close_operations()
        return file

    # ------------------------------------------------------------------
    # 1. the designation
    # ------------------------------------------------------------------
    def test_01_the_invoice_prints_the_category_alone(self):
        file = self._ready()
        wizard = self._wizard(file)
        line = wizard.debours_line_ids
        self.assertEqual(line.name, "Frais de fret — 47769400L",
                         "the ledger keeps the description")
        self.assertEqual(line.print_name, "Frais de fret",
                         "the client reads the category alone")
        wizard.action_create_invoice()
        invoice = file.invoice_id
        debours = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_category == 'debours')
        self.assertEqual(debours.clearance_print_name, "Frais de fret")
        self.assertEqual(invoice._clearance_designation(debours), "Frais de fret")
        self.assertEqual(debours.name, "Frais de fret — 47769400L")
        had = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'customs_fee')
        self.assertEqual(had.name, "Honoraires Agréés en Douane",
                         "no declaration reference on the line")
        self.assertEqual(invoice._clearance_designation(had),
                         "Honoraires Agréés en Douane")

    # ------------------------------------------------------------------
    # 2. the document at request; Débours urgent
    # ------------------------------------------------------------------
    def test_02_a_justifiable_disbursement_is_requested_with_its_document(self):
        file = self._file()
        bare = self._keyed(file, 10000, document=False)
        with self.assertRaises(UserError) as caught:
            bare.with_user(self.requester).action_submit()
        self.assertIn("supporting document", str(caught.exception))
        self._attach(bare)
        bare.with_user(self.requester).action_submit()
        self.assertEqual(bare.state, 'submitted')
        # a non-justifiable category needs none
        free = self._keyed(file, 5000, category=self.cat_free, document=False)
        free.with_user(self.requester).action_submit()
        self.assertEqual(free.state, 'submitted')
        # a Débours urgent needs none either
        urgent = self._keyed(file, 7000, category=self.urgent, document=False)
        self.assertTrue(urgent.category_is_urgent)
        urgent.with_user(self.requester).action_submit()
        self.assertEqual(urgent.state, 'submitted')

    def test_03_a_debours_urgent_is_converted_before_billing(self):
        file = self._file()
        self._paid(file, 100000)
        urgent = self._keyed(file, 40000, "Taxe port", category=self.urgent,
                             document=False)
        urgent.with_user(self.requester).action_submit()
        urgent.with_user(self.ops_head).action_approve()
        urgent.action_submit_settlement()
        urgent.action_approve_settlement()
        urgent.action_settle()
        file.customs_fee_amount = 30000
        file.action_close_operations()
        with self.assertRaises(UserError) as caught:
            self._wizard(file).action_create_invoice()
        self.assertIn("Débours urgent", str(caught.exception))
        self.assertIn(urgent.name, str(caught.exception))
        # converted without the document: refused
        with self.assertRaises(UserError):
            urgent.with_user(self.requester).write({'category_id': self.cat.id})
        self._attach(urgent)
        urgent.with_user(self.requester).write({'category_id': self.cat.id})
        self.assertEqual(urgent.category_id, self.cat)
        self.assertFalse(urgent.category_is_urgent)
        # an ordinary approved disbursement's category is fixed
        with self.assertRaises(UserError):
            urgent.with_user(self.requester).write({'category_id': self.cat_free.id})
        self._wizard(file).action_create_invoice()
        self.assertTrue(file.invoice_id)
        self.assertEqual(len(file.invoice_id.invoice_line_ids.filtered(
            lambda l: l.clearance_category == 'debours')), 2)

    # ------------------------------------------------------------------
    # 3. both invoices
    # ------------------------------------------------------------------
    def test_04_the_parameters_may_go_on_both_invoices(self):
        file = self._file()
        self._paid(file, 100000, "A")
        self._paid(file, 300000, "B")
        file.customs_fee_amount = 30000
        file.file_fee_amount = 35000
        file.action_close_operations()
        wizard = self._wizard(file)
        wizard.write({'split_invoices': True, 'second_partner_id': self.other.id,
                      'commission_side': 'both', 'customs_fee_side': 'both',
                      'file_fee_side': 'both'})
        lines = wizard.debours_line_ids.sorted('amount_engaged')
        lines[0].side = 'services'   # 100 000 on A
        lines[1].side = 'debours'    # 300 000 on B
        shares = wizard._parameter_shares()
        self.assertEqual(shares['commission'], {'services': 2000, 'debours': 6000},
                         "2% of each invoice's disbursements")
        self.assertEqual(shares['customs_fee'], {'services': 15000, 'debours': 15000})
        self.assertEqual(shares['file_fee'], {'services': 17500, 'debours': 17500})
        wizard.action_create_invoice()
        a, b = file.invoice_id, file.debours_invoice_id
        self.assertEqual(b.partner_id, self.other)

        def amount(move, kind):
            return sum(move.invoice_line_ids.filtered(
                lambda l: l.clearance_service_kind == kind).mapped('price_subtotal'))
        self.assertEqual(amount(a, 'commission'), 2000)
        self.assertEqual(amount(b, 'commission'), 6000)
        self.assertEqual(amount(a, 'customs_fee'), 15000)
        self.assertEqual(amount(b, 'customs_fee'), 15000)
        self.assertEqual(amount(a, 'file_fee'), 17500)
        self.assertEqual(amount(b, 'file_fee'), 17500)
        self.assertEqual(file.billing_commission_side, 'both')

    # ------------------------------------------------------------------
    # 4. preview and amend an issued invoice
    # ------------------------------------------------------------------
    def test_05_an_issued_invoice_is_previewed_and_amended_under_its_number(self):
        file = self._ready()
        self._wizard(file).action_create_invoice()
        invoice = file.invoice_id
        number = invoice.name
        self.assertEqual(invoice.state, 'draft')
        self.assertTrue(file.invoice_issued_draft)
        action = invoice.with_user(self.biller).action_clearance_print()
        self.assertEqual(action['type'], 'ir.actions.report')
        self.assertEqual(action['report_name'], 'elite_clearance.report_clearance_invoice')
        # amend: the HAD changes, the number does not
        action = file.with_user(self.biller).action_amend_issued_invoice()
        self.assertTrue(action['context']['default_amend'])
        wizard = self._wizard(file, default_amend=True)
        self.assertTrue(wizard.amend)
        self.assertEqual(wizard.amend_invoice_ids, invoice)
        self.assertEqual(wizard.debours_line_ids.mapped('amount_recharged'), [100000])
        self.assertEqual(wizard.customs_fee_amount, 30000, "as issued")
        wizard.customs_fee_amount = 40000
        wizard.action_create_invoice()
        self.assertEqual(file.invoice_id, invoice, "the same invoice")
        self.assertEqual(invoice.name, number, "the same number")
        self.assertEqual(invoice.state, 'draft')
        had = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'customs_fee')
        self.assertEqual(had.price_subtotal, 40000)
        exp = file.expense_ids
        self.assertTrue(exp.is_billed)
        self.assertEqual(exp.billed_line_id.move_id, invoice)
        self.assertEqual(len(file._client_invoices()), 1)
        # the controls still run: a recharge below cost needs its review
        wizard = self._wizard(file, default_amend=True)
        wizard.debours_line_ids.amount_recharged = 90000
        self.assertTrue(wizard.needs_review)
        with self.assertRaises(UserError):
            wizard.action_create_invoice()
        # and once confirmed there is nothing to amend
        invoice.action_post()
        self.assertFalse(file.invoice_issued_draft)
        with self.assertRaises(UserError):
            file.with_user(self.biller).action_amend_issued_invoice()

    # ------------------------------------------------------------------
    # 5. the commission keyed by hand
    # ------------------------------------------------------------------
    def test_06_the_commission_may_be_keyed_by_hand(self):
        file = self._ready()
        wizard = self._wizard(file)
        self.assertEqual(wizard.commission_amount, 2000, "2% of 100 000")
        wizard.write({'commission_manual': True, 'commission_manual_amount': 12345})
        self.assertEqual(wizard.commission_amount, 12345)
        wizard.action_create_invoice()
        commission = file.invoice_id.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'commission')
        self.assertEqual(commission.price_subtotal, 12345)
        self.assertTrue(file.billing_commission_manual)
        self.assertEqual(file.billing_commission_manual_amount, 12345)
        again = self._wizard(file, default_amend=True)
        self.assertTrue(again.commission_manual)
        self.assertEqual(again.commission_amount, 12345, "kept with the file")

    # ------------------------------------------------------------------
    # 6. a billing template
    # ------------------------------------------------------------------
    def test_07_a_template_fills_the_service_lines(self):
        template = self.env['logistics.billing.template'].create({
            'name': "Export placage", 'skip_commission': True,
            'file_fee_amount': 35000,
            'line_ids': [
                (0, 0, {'service_id': self.extra.id, 'quantity_mode': 'per_container',
                        'unit_price': 100000, 'unit_label': "Par conteneur"}),
                (0, 0, {'service_id': self.opening.id, 'quantity_mode': 'fixed',
                        'quantity': 1, 'unit_price': 35000}),
            ]})
        file = self._ready()   # two containers
        wizard = self._wizard(file)
        wizard.template_id = template
        wizard._onchange_template_id()
        self.assertTrue(wizard.skip_commission)
        self.assertEqual(wizard.file_fee_amount, 35000)
        self.assertEqual(sorted(wizard.service_line_ids.mapped('amount')), [35000, 200000],
                         "100 000 per container for two containers, 35 000 once")
        self.assertEqual(wizard.commission_amount, 0.0)
        wizard.action_create_invoice()
        invoice = file.invoice_id
        names = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'other').mapped('name')
        self.assertEqual(sorted(names), ["Frais d'ouverture de dossier", "HAD Contractuel"])
        self.assertFalse(invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'commission'))
