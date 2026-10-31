# -*- coding: utf-8 -*-
"""Owner 26/10/2026: negative disbursements - refunds and reversals.

- The migration loads a never-approved TEESE reversal as a Submitted
  expense with its negative amount; a live user may key one too; only
  nothing at all is refused.
- Submit -> Approve -> Pay processes it: recognised with the vendor
  owing the refund (Dr 401 / Cr débours), paid with the money coming
  back (Dr the holding account or the till / Cr 401), 401 matched.
- The billing screen shows refunds and cancelled disbursements greyed
  under "Not charged" and the invoice ignores them.
- The file's débours result sums them algebraically.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from .holding import give_holding_account

MIG = {'clearance_migration': True}


@tagged('post_install', '-at_install')
class TestOwnerSpec2610(TransactionCase):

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
        cls.engaged = account('N4716', "Debours engages", 'asset_current', True)
        cls.legacy_oop = account('N471100', "Debours legacy", 'asset_current', True)
        cls.advances = account('N421101', "Personnel avances", 'asset_current', True)
        cls.payable = account('N401100', "Fournisseurs", 'liability_payable', True)
        cls.fee = account('N706131', "HAD", 'income')
        cls.commission = account('N706101', "Commission", 'income')
        cls.gain = account('N758801', "Gain debours", 'income_other')
        cls.loss = account('N658801', "Perte debours", 'expense')
        cls.under = account('N658821', "Undercharge", 'expense')
        cls.over = account('N758821', "Overcharge", 'income')
        cls.misc = env['account.journal'].create({
            'name': "JOD neg", 'type': 'general', 'code': 'NJOD'})
        cls.sale = env['account.journal'].create({
            'name': "Ventes neg", 'type': 'sale', 'code': 'NVTE'})
        cls.till = env['account.journal'].create({
            'name': "Caisse neg", 'type': 'cash', 'code': 'NCSH'})
        cls.bank = env['account.journal'].create({
            'name': "AFB neg", 'type': 'bank', 'code': 'NAFB'})
        cls.holding = give_holding_account(cls.bank)
        env['clearance.payment.channel'].create({
            'name': "AFB NEG CHANNEL", 'journal_id': cls.bank.id})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_legacy_oop_account_id': cls.legacy_oop.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_commission_account_id': cls.commission.id,
            'clearance_service_fee_account_id': cls.fee.id,
            'clearance_oop_gain_account_id': cls.gain.id,
            'clearance_oop_loss_account_id': cls.loss.id,
            'clearance_oop_undercharge_account_id': cls.under.id,
            'clearance_oop_overcharge_account_id': cls.over.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_sale_journal_id': cls.sale.id,
        })
        cls.client = env['res.partner'].create({
            'name': "Client Neg", 'is_company': True,
            'street': "BP 26 Douala", 'email': "neg@test.cm",
            'vat': "M000000000261A", 'company_registry': "RC/DLA/2026/B/0261",
            'clearance_invoice_name': "CLIENT NEG SA"})
        cls.vendor = env['res.partner'].create({
            'name': "RTC Neg", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.cat = env['logistics.expense.category'].create({
            'name': "Surestaries neg", 'code': "N-SUR"})
        cls.service = env['logistics.service.type'].create({
            'name': "Import neg", 'code': "N-IM", 'commission_rate': 0.0})
        cls.port = env['logistics.port'].create({'name': "Douala neg"})

    # ------------------------------------------------------------------
    def _file(self, opened=None, name=None):
        vals = {'partner_id': self.client.id, 'service_type_id': self.service.id,
                'customs_regime': 'im4', 'transport_by_company': 'no', 'bl_awb_ref': "BLNEG%s" % (name or "X"),
                'client_reference': "REF-NEG", 'supplier_name': "FOURNISSEUR",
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

    def _balance(self, account, partner=None, file=None):
        domain = [('account_id', '=', account.id), ('parent_state', '=', 'posted')]
        if partner:
            domain.append(('partner_id', '=', partner.id))
        if file:
            domain.append(('move_id.logistics_file_id', '=', file.id))
        lines = self.env['account.move.line'].search(domain)
        return sum(lines.mapped('debit')) - sum(lines.mapped('credit'))

    def _expense(self, file, amount, description="Surestaries", journal=None):
        return self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': description, 'amount': amount,
            'vendor_id': self.vendor.id,
            'journal_id': (journal or self.bank).id})

    def _paid(self, file, amount, description="Surestaries", journal=None):
        exp = self._expense(file, amount, description, journal)
        exp.action_submit()
        exp.action_approve()
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        return exp

    # ------------------------------------------------------------------
    def test_01_the_migration_loads_a_submitted_reversal(self):
        file = self._file(opened="2026-02-20", name="2026AI0078")
        exp = self.env['logistics.expense'].with_context(**MIG).create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': "Remboursement surestaries", 'amount': -726600,
            'teese_ref': "FA2609001", 'target_state': 'submitted',
            'vendor_id': self.vendor.id, 'date_requested': "2026-09-01",
            'date_submitted': "2026-09-01 08:00:00"})
        self.assertEqual(exp.state, 'submitted')
        self.assertEqual(exp.amount, -726600)
        self.assertTrue(exp.is_reversal)
        self.assertFalse(exp.accrual_move_id, "nothing until it is approved")
        # a live user may key one too; nothing at all is refused
        live = self._expense(file, -5000, "Trop-perçu")
        self.assertTrue(live.is_reversal)
        with self.assertRaises(Exception) as caught, self.env.cr.savepoint():
            self._expense(file, 0, "Rien")
            self.env.flush_all()
        self.assertIn("amount_positive", str(caught.exception))
        with self.assertRaises(UserError):
            self.env['logistics.expense.capture.wizard'].with_context(
                active_id=file.id).create({
                    'category_id': self.cat.id, 'description': "Rien",
                    'amount': 0, 'vendor_id': self.vendor.id,
                    'journal_id': self.bank.id}).action_submit_close()

    def test_02_a_reversal_is_approved_and_paid_on_the_other_side(self):
        file = self._file(name="2026AI0079")
        exp = self._expense(file, -726600, "Remboursement surestaries")
        exp.action_submit()
        exp.action_approve()
        owed = exp.accrual_move_id
        self.assertTrue(owed and owed.state == 'posted')
        vendor_leg = owed.line_ids.filtered(lambda l: l.account_id == self.payable)
        debours_leg = owed.line_ids.filtered(lambda l: l.account_id == self.engaged)
        self.assertEqual(vendor_leg.debit, 726600, "the vendor owes the refund")
        self.assertEqual(vendor_leg.partner_id, self.vendor)
        self.assertEqual(debours_leg.credit, 726600, "the débours come down")
        self.assertEqual(debours_leg.partner_id, self.client)
        self.assertEqual(self._balance(self.payable, self.vendor), 726600)
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        paid = exp.settlement_move_id
        money = paid.line_ids.filtered(lambda l: l.account_id == self.holding)
        self.assertEqual(money.debit, 726600, "the money comes back")
        self.assertEqual(paid.line_ids.filtered(
            lambda l: l.account_id == self.payable).credit, 726600)
        legs = (owed + paid).line_ids.filtered(lambda l: l.account_id == self.payable)
        self.assertTrue(all(legs.mapped('reconciled')), "401 matched")
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        self.assertEqual(self._balance(self.engaged, file=file), -726600)
        self.assertEqual(self._balance(self.holding, file=file), 726600)
        self.assertEqual(exp.state, 'settled')
        self.assertEqual(file.oop_total, -726600, "algebraic")
        label = "2026AI0079 — Remboursement surestaries"
        self.assertEqual(set((owed + paid).line_ids.mapped('name')), {label})

    def test_03_the_billing_screen_shows_them_greyed_and_charges_nothing(self):
        file = self._file()
        cost = self._paid(file, 100000, "Surestaries")
        refund = self._paid(file, -30000, "Remboursement surestaries")
        cancelled = self._expense(file, 5000, "Annulé")
        cancelled.action_submit()
        cancelled.action_cancel_expense()
        self.assertEqual(cancelled.state, 'cancel')
        file.customs_fee_amount = 10000
        file.action_close_operations()
        self.assertIn(cost, file._billable_expenses())
        self.assertNotIn(refund, file._billable_expenses())
        wizard = self.env['logistics.billing.wizard'].with_context(
            active_id=file.id).create({})
        self.assertEqual(wizard.debours_line_ids.mapped('expense_id'), cost)
        excluded = wizard.excluded_line_ids
        self.assertEqual(set(excluded.mapped('expense_id').ids),
                         {refund.id, cancelled.id})
        notes = dict(zip(excluded.mapped('expense_id').ids, excluded.mapped('note')))
        self.assertIn("not charged", notes[refund.id])
        self.assertEqual(notes[cancelled.id], "Cancelled")
        self.assertFalse(wizard.billed_line_ids)
        wizard.action_create_invoice()
        invoice = file.invoice_id
        debours = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_category == 'debours')
        self.assertEqual(sum(debours.mapped('price_subtotal')), 100000,
                         "the refund and the cancelled cost are not on it")
        self.assertFalse(refund.is_billed)
        self.assertTrue(cost.is_billed)
        # the screen still lists them after billing
        wizard = self.env['logistics.billing.wizard'].with_context(
            active_id=file.id).create({})
        self.assertEqual(set(wizard.excluded_line_ids.mapped('expense_id').ids),
                         {refund.id, cancelled.id})

    def test_04_the_debours_result_sums_them_algebraically(self):
        file = self._file(opened="2026-03-01", name="2026AI0080")
        self.assertTrue(file.legacy_relief)
        self._paid(file, 100000, "Surestaries")
        refund = self._paid(file, -30000, "Remboursement surestaries")
        self.assertEqual(self._balance(self.legacy_oop, file=file), 70000,
                         "471100 carries the net débours")
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        invoice = self.env['account.move'].with_context(
            clearance_unlock=True).create({
                'move_type': 'out_invoice', 'partner_id': self.client.id,
                'logistics_file_id': file.id, 'journal_id': self.sale.id,
                'invoice_line_ids': [(0, 0, {
                    'name': "Débours", 'quantity': 1, 'price_unit': 100000,
                    'tax_ids': [(5, 0, 0)], 'account_id': self.legacy_oop.id,
                    'clearance_category': 'debours'})]})
        invoice.with_context(clearance_unlock=True).action_post()
        self.assertEqual(file.debours_incurred, 70000, "100 000 - 30 000")
        self.assertEqual(file.debours_billed, 100000)
        self.assertEqual(file.debours_result, 30000, "a gain of the refund")
        self.assertEqual(file.result_status, 'posted')
        self.assertEqual(file._result_already_posted(), 30000)
        self.assertEqual(self._balance(self.legacy_oop, file=file), 0,
                         "the invoice's 100 000 and the gain's 30 000 clear "
                         "the net 70 000 off 471100")
        self.assertEqual(refund.state, 'settled')
