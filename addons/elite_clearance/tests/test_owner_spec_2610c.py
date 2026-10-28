# -*- coding: utf-8 -*-
"""Owner 26/10/2026: the cash voucher is signed off in the system.

The person who collected the cash presses Sign Off Cash Received; the
sign-off is recorded, the voucher on the disbursement is printed again
with it, and the file may close for operations. Nobody else may sign
for it. The signed paper copy, uploaded, is still accepted. The row
sits in the collector's own My Tasks.
"""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCashSignoff(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        Account = env['account.account']
        cls.engaged = Account.create({
            'code': 'S4716', 'name': "Debours engages",
            'account_type': 'asset_current', 'reconcile': True})
        cls.payable = Account.create({
            'code': 'S401100', 'name': "Fournisseurs",
            'account_type': 'liability_payable', 'reconcile': True})
        cls.misc = env['account.journal'].create({
            'name': "JOD sign", 'type': 'general', 'code': 'SJOD'})
        cls.till = env['account.journal'].create({
            'name': "Caisse sign", 'type': 'cash', 'code': 'SCSH'})
        cls.bank = env['account.journal'].create({
            'name': "AFB sign", 'type': 'bank', 'code': 'SAFB'})
        company.write({'clearance_oop_account_id': cls.engaged.id,
                       'clearance_misc_journal_id': cls.misc.id})
        cls.client = env['res.partner'].create({
            'name': "Client Sign", 'is_company': True,
            'street': "BP 9 Douala", 'email': "sign@test.cm",
            'vat': "M000000000009A", 'company_registry': "RC/DLA/2026/B/0009",
            'clearance_invoice_name': "CLIENT SIGN SA"})
        cls.vendor = env['res.partner'].create({
            'name': "Port Sign", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.cat = env['logistics.expense.category'].create({
            'name': "Port sign", 'code': "S-PRT"})
        cls.service = env['logistics.service.type'].create({
            'name': "Import sign", 'code': "S-IM", 'commission_rate': 0.0})

        def user(name, group):
            return env['res.users'].create({
                'name': name, 'login': name.lower().replace(' ', '.') + "@sign.test",
                'group_ids': [(6, 0, [env.ref(
                    'elite_clearance.group_clearance_' + group).id])]})
        cls.requester = user("Ops Agent Sign", 'operations')
        cls.runner = user("Ops Runner Sign", 'operations')
        cls.colleague = user("Ops Colleague Sign", 'operations')
        cls.ops_head = user("Ops Head Sign", 'ops_manager')
        cls.cashier = user("Cashier Sign", 'cashier')
        cls.runner_employee = env['hr.employee'].create({
            'name': "Runner Sign", 'user_id': cls.runner.id})

    # ------------------------------------------------------------------
    def _file(self):
        file = self.env['logistics.file'].create({
            'partner_id': self.client.id, 'service_type_id': self.service.id,
            'customs_regime': 'im4', 'transport_by_company': 'no', 'bl_awb_ref': "BLSIGN",
            'client_reference': "REF-SIGN", 'supplier_name': "FOURNISSEUR",
            'goods_description': "Marchandises", 'cargo_value': 1000000.0,
            'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True})
        file.state = 'in_progress'
        return file

    def _paid_cash(self, file, amount=50000, collector=None):
        vals = {'file_id': file.id, 'category_id': self.cat.id,
                'description': "Manutention", 'amount': amount,
                'vendor_id': self.vendor.id, 'journal_id': self.till.id}
        if collector:
            vals['collector_id'] = collector.id
        exp = self.env['logistics.expense'].with_user(self.requester).create(vals)
        exp = self.env['logistics.expense'].browse(exp.id)
        exp.action_submit()
        exp.action_approve()
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        self.assertTrue(exp.cash_voucher_ids, "the voucher printed at pay")
        return exp

    def _voucher_text(self, exp):
        return exp.cash_voucher_ids.raw.decode('utf-8', 'ignore')

    # ------------------------------------------------------------------
    def test_01_the_collector_signs_off_and_the_file_closes(self):
        file = self._file()
        exp = self._paid_cash(file, collector=self.runner_employee)
        file.customs_fee_amount = 10000
        self.assertIn(exp, file.expense_ids._unsigned_cash_vouchers())
        with self.assertRaises(UserError) as caught:
            file.with_user(self.ops_head).action_close_operations()
        self.assertIn("Sign Off Cash Received", str(caught.exception))
        # nobody but the collector
        self.assertFalse(exp.with_user(self.colleague).can_sign_off_cash)
        self.assertFalse(exp.with_user(self.cashier).can_sign_off_cash)
        self.assertFalse(exp.with_user(self.requester).can_sign_off_cash,
                         "the requester named somebody else")
        with self.assertRaises(UserError):
            exp.with_user(self.colleague).action_sign_off_cash()
        self.assertTrue(exp.with_user(self.runner).can_sign_off_cash)
        # the collector's own queue
        Task = self.env['clearance.task']
        self.assertTrue(Task.with_user(self.runner).search(
            [('kind', '=', 'cash_signoff'), ('res_id', '=', exp.id)]))
        self.assertFalse(Task.with_user(self.colleague).search(
            [('kind', '=', 'cash_signoff'), ('res_id', '=', exp.id)]))
        before = self._voucher_text(exp)
        self.assertNotIn("acquitté dans le système", before)
        exp.with_user(self.runner).action_sign_off_cash()
        self.assertEqual(exp.cash_signoff_user_id, self.runner)
        self.assertTrue(exp.cash_signoff_date)
        self.assertFalse(exp.with_user(self.runner).can_sign_off_cash)
        with self.assertRaises(UserError):
            exp.with_user(self.runner).action_sign_off_cash()
        # the voucher kept on the disbursement carries the sign-off
        self.assertEqual(len(exp.cash_voucher_ids), 1, "replaced, not added")
        after = self._voucher_text(exp)
        self.assertIn("Runner Sign", after)
        self.assertIn("acquitté dans le système", after)
        self.assertFalse(exp.signed_voucher_ids, "nothing to upload")
        self.assertNotIn(exp, file.expense_ids._unsigned_cash_vouchers())
        self.assertFalse(Task.with_user(self.runner).search(
            [('kind', '=', 'cash_signoff'), ('res_id', '=', exp.id)]))
        file.with_user(self.ops_head).action_close_operations()
        self.assertEqual(file.state, 'ops_closed')

    def test_02_the_requester_signs_when_no_collector_is_named(self):
        file = self._file()
        exp = self._paid_cash(file)
        self.assertTrue(exp.with_user(self.requester).can_sign_off_cash)
        exp.with_user(self.requester).action_sign_off_cash()
        self.assertEqual(exp.cash_signoff_user_id, self.requester)

    def test_03_the_signed_paper_copy_is_no_longer_uploaded(self):
        """Owner 28/10/2026 (role audit, item 15): everyone signs for the
        cash in the system; the paper copy is refused."""
        file = self._file()
        exp = self._paid_cash(file, collector=self.runner_employee)
        signed = self.env['ir.attachment'].with_user(self.cashier).create({
            'name': "avance_frais_signee.pdf", 'res_model': exp._name,
            'res_id': 0, 'raw': b"%PDF-1.4 signed"})
        with self.assertRaises(UserError):
            exp.with_user(self.cashier).write({'signed_voucher_ids': [(4, signed.id)]})
        self.assertIn(exp, file.expense_ids._unsigned_cash_vouchers())
        exp.with_user(self.runner).action_sign_off_cash()
        file.with_user(self.ops_head).action_close_operations()
        self.assertEqual(file.state, 'ops_closed')

    def test_04_a_bank_payment_has_nothing_to_sign_for(self):
        file = self._file()
        exp = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': "Virement", 'amount': 80000,
            'vendor_id': self.vendor.id, 'journal_id': self.bank.id})
        self.assertFalse(exp.can_sign_off_cash)
        with self.assertRaises(UserError):
            exp.action_sign_off_cash()
