# -*- coding: utf-8 -*-
"""Owner spec 24/10/2026, nine changes.

1. Cargo currencies: EUR offered, Customer Service adds more, a EUR
   value keeps its cents.
2. The unjustified-advance refusal lists each advance with its holder
   and amount.
3. Every box of the invoice's shipment block is mandatory before a bill
   is issued.
4. Line variances that add up to zero need no approval.
5. A split bill is composed freely, and invoice B may go to another
   client.
6. The Reference is free text on the file, printed under Reference.
7. The HAD advance and its VAT may be changed on the billing screen.
8. An issued invoice carries its number, is frozen until confirmed,
   and keeps the number when confirmed.
9. The Billing Agent closes the file once the bill is issued.
"""
from datetime import date

from odoo.exceptions import AccessError, RedirectWarning, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOwnerSpec2410(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        Account = env['account.account']
        cls.engaged = Account.create({
            'code': 'X4724', 'name': "Debours engages",
            'account_type': 'asset_current', 'reconcile': True})
        cls.advances = Account.create({
            'code': 'X421124', 'name': "Personnel debours avances",
            'account_type': 'asset_current', 'reconcile': True})
        cls.commission = Account.create({
            'code': 'X70624', 'name': "Commission", 'account_type': 'income'})
        cls.service_fee = Account.create({
            'code': 'X70625', 'name': "HAD", 'account_type': 'income'})
        cls.undercharge = Account.create({
            'code': 'X65824', 'name': "Undercharge", 'account_type': 'expense'})
        cls.overcharge = Account.create({
            'code': 'X75824', 'name': "Overcharge", 'account_type': 'income'})
        cls.sale_journal = env['account.journal'].create({
            'name': "Sales 2410", 'type': 'sale', 'code': 'XS24'})
        cls.misc = env['account.journal'].search(
            [('type', '=', 'general'), ('company_id', '=', company.id)], limit=1)
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_fee_account_id': cls.commission.id,
            'clearance_commission_account_id': cls.commission.id,
            'clearance_service_fee_account_id': cls.service_fee.id,
            'clearance_oop_undercharge_account_id': cls.undercharge.id,
            'clearance_oop_overcharge_account_id': cls.overcharge.id,
            'clearance_sale_journal_id': cls.sale_journal.id,
            'clearance_misc_journal_id': cls.misc.id,
        })
        cls.cash = env['account.journal'].create({
            'name': "Cash 2410", 'type': 'cash', 'code': 'XC24'})
        record = {
            'is_company': True, 'street': "BP 1234 Douala",
            'email': "client@test.cm", 'vat': "M000000000001A",
            'company_registry': "RC/DLA/2026/B/0001",
            'clearance_invoice_name': "Full Legal Name SARL"}
        cls.client = env['res.partner'].create(dict(record, name="Client 2410"))
        cls.other_client = env['res.partner'].create(dict(
            record, name="Other Client 2410",
            clearance_invoice_name="OTHER CLIENT SARL"))
        cls.bare_client = env['res.partner'].create({
            'name': "Bare Client 2410", 'is_company': True})
        cls.vendor = env['res.partner'].create(dict(
            record, name="Terminal 2410", supplier_rank=1))
        cls.category = env['logistics.expense.category'].create({
            'name': "Port", 'code': "T-P24"})
        cls.service = env['logistics.service.type'].create({
            'name': "Spec 2410", 'code': "T-S24", 'commission_rate': 2.0})
        cls.employee = env['hr.employee'].create({'name': "Declarant Ndoh 24"})

        def user(name, group):
            return env['res.users'].create({
                'name': name,
                'login': name.lower().replace(' ', '.') + "@2410.test",
                'group_ids': [(6, 0, [env.ref(
                    'elite_clearance.group_clearance_' + group).id])]})
        cls.biller = user("Biller 2410", 'billing')
        cls.cs_agent = user("CS Agent 2410", 'customer_service')
        cls.ops_agent = user("Ops Agent 2410", 'operations')

    # ------------------------------------------------------------------
    def _file(self, **extra):
        vals = {
            'customs_regime': 'im4', 'transport_by_company': 'no', 'bl_awb_ref': "MEDUW2410",
            'client_reference': "PO-2410", 'supplier_name': "SUNMART",
            'goods_description': "Packing film", 'cargo_value': 21894.54,
            'package_count': 204, 'weight_kg': 9292.0,
            'container_count': 1, 'container_type': "40",
            'partner_id': self.client.id, 'service_type_id': self.service.id}
        vals.update(extra)
        file = self.env['logistics.file'].create(vals)
        file.state = 'in_progress'
        return file

    def _paid(self, file, amount, description="Handling"):
        exp = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.category.id,
            'description': description, 'amount': amount})
        exp.action_submit()
        exp.action_approve()
        exp.write({'payment_mode': 'cash', 'journal_id': self.cash.id,
                   'vendor_id': self.vendor.id})
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        return exp

    def _ready(self, fee=30000):
        file = self._file()
        self._paid(file, 60000, "Handling 60000")
        self._paid(file, 40000, "Handling 40000")
        file.customs_fee_amount = fee
        file.action_close_operations()
        return file

    def _wizard(self, file, user=None):
        Wizard = self.env['logistics.billing.wizard']
        if user:
            Wizard = Wizard.with_user(user)
        return Wizard.with_context(active_id=file.id).create({})

    # ------------------------------------------------------------------
    # 1. cargo currencies
    # ------------------------------------------------------------------
    def test_01_eur_is_offered_and_customer_service_adds_a_currency(self):
        Currency = self.env['res.currency'].with_context(active_test=False)
        eur = Currency.search([('name', '=', 'EUR')])
        self.assertIn(eur, self.env.company.clearance_cargo_currency_ids,
                      "seeded at install")
        file = self._file()
        self.assertIn(eur, file.cargo_currency_ids)
        self.assertIn(self.env.company.currency_id, file.cargo_currency_ids)
        # a EUR value keeps its cents: the company currency has none
        file.write({'cargo_value_currency_id': eur.id, 'cargo_value': 21894.54})
        self.assertAlmostEqual(file.cargo_value, 21894.54, places=2)
        self.assertEqual(file.cargo_display_currency_id, eur)
        # Customer Service adds one, active in Accounting or not
        cny = Currency.search([('name', '=', 'CNY')])
        self.assertTrue(cny)
        cny.active = False  # as on production, where only XAF is active
        self.assertNotIn(cny, file.cargo_currency_ids)
        wizard = self.env['clearance.cargo.currency.wizard'].with_user(
            self.cs_agent).create({})
        self.assertIn(eur, wizard.currency_ids)
        wizard.currency_ids = [(4, cny.id)]
        wizard.action_apply()
        self.assertIn(cny, self.env.company.clearance_cargo_currency_ids)
        file.invalidate_recordset(['cargo_currency_ids'])
        self.assertIn(cny, file.cargo_currency_ids)
        # an operations agent may not
        with self.assertRaises(AccessError):
            self.env['clearance.cargo.currency.wizard'].with_user(
                self.ops_agent).create({'currency_ids': [(4, eur.id)]}
                                       ).action_apply()

    # ------------------------------------------------------------------
    # 2. the unjustified advances, listed
    # ------------------------------------------------------------------
    def test_02_the_refusal_names_each_unjustified_advance(self):
        file = self._file()
        self._paid(file, 10000, "Paid cost")
        advances = []
        for amount in (80000, 25000):
            adv = self.env['logistics.expense'].create({
                'file_id': file.id, 'category_id': self.category.id,
                'description': "Advance %d" % amount, 'amount': amount,
                'payment_mode': 'advance', 'journal_id': self.cash.id,
                'employee_id': self.employee.id})
            adv.action_submit()
            adv.action_approve()
            adv.action_submit_settlement()
            adv.action_approve_settlement()
            adv.action_settle()
            advances.append(adv)
        self.assertEqual(file.unjustified_advance_total, 105000)
        summary = file.unjustified_advance_summary
        for adv in advances:
            self.assertIn(adv.name, summary)
        self.assertIn("Declarant Ndoh 24", summary)
        self.assertIn("80 000", summary)
        self.assertIn("25 000", summary)
        with self.assertRaises(UserError) as caught:
            file.action_close_operations()
        message = str(caught.exception)
        for adv in advances:
            self.assertIn(adv.name, message)
        self.assertIn("Declarant Ndoh 24", message)
        self.assertIn("25 000", message)

    # ------------------------------------------------------------------
    # 3. the whole shipment block before billing, and 6. the Reference
    # ------------------------------------------------------------------
    def test_03_every_box_of_the_shipment_block_is_demanded_at_billing(self):
        file = self._ready()
        self.assertEqual(
            self.env['logistics.file']._fields['client_reference'].string,
            "Reference")
        file.with_context(clearance_unlock=True).write({
            'supplier_name': False, 'client_reference': False,
            'package_count': 0})
        wizard = self._wizard(file)
        self.assertTrue(wizard.shipment_details_missing)
        with self.assertRaises(UserError) as caught:
            wizard.action_create_invoice()
        message = str(caught.exception)
        self.assertIn("Fournisseur", message)
        self.assertIn("Reference", message)
        self.assertIn("colis", message)
        self.assertNotIn("Poids", message, "the weight is there")
        wizard.write({'shipment_supplier': "SUNMART TRADING",
                      'shipment_reference': "92835",
                      'shipment_package_count': 204})
        self.assertFalse(wizard.shipment_details_missing)
        wizard.action_create_invoice()
        self.assertEqual(file.supplier_name, "SUNMART TRADING")
        self.assertEqual(file.client_reference, "92835")
        html = self.env['ir.actions.report']._render_qweb_html(
            'elite_clearance.report_clearance_invoice',
            file.invoice_id.ids)[0]
        html = html.decode() if isinstance(html, bytes) else html
        self.assertIn("92835", html, "printed under Reference")
        self.assertIn("SUNMART TRADING", html)
        # the customer record is still demanded, for the file's client
        bare = self._ready()
        bare.with_context(clearance_unlock=True).write(
            {'partner_id': self.bare_client.id})
        with self.assertRaises(RedirectWarning):
            self._wizard(bare).action_create_invoice()

    # ------------------------------------------------------------------
    # 4. variances that net to zero
    # ------------------------------------------------------------------
    def test_04_variances_adding_up_to_zero_need_no_approval(self):
        file = self._ready()
        wizard = self._wizard(file)
        sixty = wizard.debours_line_ids.filtered(lambda l: l.amount_engaged == 60000)
        forty = wizard.debours_line_ids - sixty
        sixty.amount_recharged = 50000
        self.assertTrue(wizard.needs_review, "10 000 short: a review")
        forty.amount_recharged = 50000
        self.assertEqual(wizard.debours_variance, 0)
        self.assertFalse(wizard.needs_review,
                         "moved from one item to the other: no review")
        wizard.action_create_invoice()
        self.assertEqual(file.recharge_state, 'none')
        invoice = file.invoice_id
        lines = invoice.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product')
        self.assertFalse(lines.filtered(
            lambda l: l.clearance_category == 'adjustment'),
            "nothing to book: the client pays what was disbursed")
        debours = lines.filtered(lambda l: l.clearance_category == 'debours')
        self.assertEqual(sum(debours.mapped('price_subtotal')), 100000)
        self.assertEqual(sorted(debours.mapped('clearance_adjustment')),
                         [-10000, 10000])
        self.assertEqual(sorted(
            l.price_subtotal + l.clearance_adjustment for l in debours),
            [50000, 50000], "printed at what the client is charged")
        # the persisted figures read as approved-free on a resume too
        self.assertEqual(
            sorted(file.expense_ids.mapped('recharge_amount')), [50000, 50000])
        self.assertFalse(file._recharge_needs_approval())

    # ------------------------------------------------------------------
    # 5. the free split, and invoice B to another client
    # ------------------------------------------------------------------
    def test_05_the_split_is_composed_freely_and_b_may_go_to_another_client(self):
        file = self._ready()
        wizard = self._wizard(file)
        wizard.split_invoices = True
        self.assertEqual(wizard.second_partner_id, self.client,
                         "the file's client unless changed")
        self.assertEqual(set(wizard.debours_line_ids.mapped('side')),
                         {'debours'}, "the disbursements on B by default")
        self.assertEqual(wizard.customs_fee_side, 'services')
        forty = wizard.debours_line_ids.filtered(
            lambda l: l.amount_engaged == 40000)
        forty.side = 'services'                 # one disbursement on A
        wizard.customs_fee_side = 'debours'     # the HAD on B
        wizard.second_partner_id = self.other_client
        rate = self.env.company.account_sale_tax_id.amount / 100.0
        self.assertAlmostEqual(
            wizard.split_services_total, 40000 + 2000 * (1 + rate), places=2)
        self.assertAlmostEqual(
            wizard.split_debours_total, 60000 + 30000 * (1 + rate), places=2)
        wizard.action_create_invoice()
        a, b = file.invoice_id, file.debours_invoice_id
        self.assertEqual((a.clearance_invoice_kind, b.clearance_invoice_kind),
                         ('services', 'debours'))
        self.assertEqual(a.partner_id, self.client)
        self.assertEqual(b.partner_id, self.other_client,
                         "invoice B is addressed to the other client")
        self.assertEqual(file.billing_second_partner_id, self.other_client)
        self.assertNotEqual(a.name, b.name)
        self.assertTrue(a.name.startswith("EL") and b.name.startswith("EL"),
                        "a new invoice in the same series")

        def products(move, category=None, kind=None):
            return move.invoice_line_ids.filtered(
                lambda l: l.display_type == 'product'
                and (not category or l.clearance_category == category)
                and (not kind or l.clearance_service_kind == kind))
        self.assertEqual(products(a, 'debours').mapped('price_subtotal'), [40000])
        self.assertEqual(products(b, 'debours').mapped('price_subtotal'), [60000])
        self.assertEqual(products(a, kind='commission').price_subtotal, 2000)
        self.assertEqual(products(b, kind='customs_fee').price_subtotal, 30000)
        self.assertTrue(products(b, kind='customs_fee').tax_ids,
                        "VAT on the fee, whichever document carries it")
        self.assertFalse(products(b, 'debours').tax_ids)
        # each disbursement points at the line that recharged it, on its
        # own document
        sixty_exp = file.expense_ids.filtered(lambda e: e.amount == 60000)
        forty_exp = file.expense_ids.filtered(lambda e: e.amount == 40000)
        self.assertEqual(sixty_exp.billed_line_id.move_id, b)
        self.assertEqual(forty_exp.billed_line_id.move_id, a)
        # the printed rows follow what each document carries: the HAD
        # rows with the fee (B), the other advances with the file's own
        # client (A), the VAT row wherever a service is
        self.assertEqual(b._clearance_advances()[:2],
                         (file.advance_had_amount, file.advance_had_vat_amount))
        self.assertIsNone(b._clearance_advances()[2],
                          "not the file's client's money")
        self.assertIsNone(a._clearance_advances()[0])
        self.assertEqual(a._clearance_advances()[2], file.advance_other_amount)
        self.assertTrue(a._clearance_prints_vat() and b._clearance_prints_vat())
        self.assertTrue(file.bill_stands)
        self.assertFalse(file.has_billable)
        # the sides survive a reopening of the screen
        again = self.env['logistics.billing.wizard'].with_context(
            active_id=file.id).default_get(
                ['second_partner_id', 'customs_fee_side', 'split_invoices'])
        self.assertEqual(again['second_partner_id'], self.other_client.id)
        self.assertEqual(again['customs_fee_side'], 'debours')
        self.assertTrue(again['split_invoices'])

    def test_05b_invoice_b_needs_a_complete_client_record_too(self):
        file = self._ready()
        wizard = self._wizard(file)
        wizard.split_invoices = True
        wizard.second_partner_id = self.bare_client
        self.assertTrue(wizard.second_client_details_missing)
        with self.assertRaises(RedirectWarning) as caught:
            wizard.action_create_invoice()
        self.assertIn("Bare Client 2410", str(caught.exception))
        self.assertFalse(file.invoice_id)

    def test_05c_a_document_with_only_disbursements_prints_no_vat_row(self):
        file = self._ready()
        wizard = self._wizard(file)
        wizard.split_invoices = True
        wizard.action_create_invoice()
        self.assertFalse(file.debours_invoice_id._clearance_prints_vat())
        self.assertTrue(file.invoice_id._clearance_prints_vat())
        self.assertEqual(file.invoice_id._clearance_advances()[2], None)
        self.assertEqual(file.debours_invoice_id._clearance_advances()[2],
                         file.advance_other_amount)

    # ------------------------------------------------------------------
    # 7. the HAD advance and its VAT, changeable
    # ------------------------------------------------------------------
    def test_07_the_had_advance_and_its_vat_may_be_changed(self):
        file = self._ready(fee=30000)
        wizard = self._wizard(file)
        rate = self.env.company.account_sale_tax_id.amount / 100.0
        self.assertEqual(wizard.advance_had_amount, 30000, "proposed")
        self.assertAlmostEqual(wizard.advance_had_vat_amount, 30000 * rate,
                               places=0)
        wizard.advance_had_amount = 20000
        self.assertAlmostEqual(wizard.advance_had_vat_amount, 20000 * rate,
                               places=0, msg="recomputed at the rate")
        wizard.advance_had_vat_amount = 3700
        self.assertEqual(wizard.advance_had_vat_amount, 3700, "overridable")
        wizard.customs_fee_amount = 35000
        self.assertEqual(wizard.advance_had_amount, 35000,
                         "the proposal follows the fee again")
        wizard.advance_had_amount = 20000
        wizard.advance_had_vat_amount = 3700
        wizard.action_create_invoice()
        self.assertEqual(file.advance_had_amount, 20000)
        self.assertEqual(file.advance_had_vat_amount, 3700)
        self.assertEqual(file.invoice_id._clearance_advances()[:2],
                         (20000, 3700), "printed as keyed")

    # ------------------------------------------------------------------
    # 8. issued, frozen, confirmed under the same number
    # ------------------------------------------------------------------
    def test_08_an_issued_invoice_is_frozen_and_keeps_its_number(self):
        file = self._ready()
        self._wizard(file).action_create_invoice()
        invoice = file.invoice_id
        self.assertEqual(invoice.state, 'draft')
        number = invoice.name
        self.assertTrue(number.startswith("EL"), number)
        line = invoice.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product')[0]
        with self.assertRaises(UserError):
            invoice.write({'partner_id': self.other_client.id})
        with self.assertRaises(UserError):
            line.write({'price_unit': 1.0})
        with self.assertRaises(UserError):
            invoice.write({'invoice_line_ids': [(2, line.id)]})
        # the date is the confirmation's, not frozen - and a date in
        # another year does not cost the invoice its number
        invoice.invoice_date = date(2027, 1, 15)
        invoice.action_post()
        self.assertEqual(invoice.state, 'posted')
        self.assertEqual(invoice.name, number, "confirmed under its number")
        # a cancelled issue spends its number: the next bill takes the
        # one after
        other = self._ready()
        self._wizard(other).action_create_invoice()
        first = other.invoice_id
        first.button_cancel()
        self.assertFalse(other.bill_stands)
        self._wizard(other).action_create_invoice()
        self.assertNotEqual(other.invoice_id.name, first.name)
        self.assertGreater(other.invoice_id.name, first.name)

    # ------------------------------------------------------------------
    # 9. the Billing Agent closes the file once the bill is issued
    # ------------------------------------------------------------------
    def test_09_billing_closes_the_file_once_the_bill_is_issued(self):
        file = self._ready()
        with self.assertRaises(UserError, msg="not before it is billed"):
            file.with_user(self.biller).action_mark_complete()
        self._wizard(file, self.biller).action_create_invoice()
        self.assertEqual(file.invoice_id.state, 'draft', "issued, not confirmed")
        file.with_user(self.biller).action_mark_complete()
        self.assertEqual(file.state, 'done')
        self.assertEqual(file.stage_owner, "Nobody")
        # confirming happens on the closed file; withdrawing does not
        file.invoice_id.with_user(self.biller).action_post()
        self.assertEqual(file.invoice_id.state, 'posted')
        with self.assertRaises(UserError):
            self.env['logistics.invoice.cancel.wizard'].with_context(
                active_id=file.invoice_id.id).create({
                    'invoice_id': file.invoice_id.id,
                    'reason': "Contested."}).action_cancel_invoice()
        # a split bill with a half cancelled is not closed
        split = self._ready()
        wizard = self._wizard(split, self.biller)
        wizard.split_invoices = True
        wizard.action_create_invoice()
        split.debours_invoice_id.button_cancel()
        with self.assertRaises(UserError):
            split.with_user(self.biller).action_mark_complete()
