# -*- coding: utf-8 -*-
"""Owner spec 25/10/2026: cancelling a disbursement, and what holds the
débours result.

- Not yet paid: the requester withdraws it, nobody approves, what was
  recognised is reversed.
- Paid from the till: the Cashier cancels it with the cash back; the
  settlement entry is reversed; no approval.
- Paid by bank: the requester asks, with a reason (error / reassignment)
  and a note; Finance reverses the entry, or re-books the payment on the
  file it belongs to. Finance may decline, with a reason.
- A billed disbursement is never cancelled; a Teese record neither.
- A negative amount is refused: a return is a cancellation, not a
  negative disbursement.
- A submitted request, and a cancellation awaiting Finance, hold the
  file's débours result until decided.
"""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .holding import give_holding_account


@tagged('post_install', '-at_install')
class TestOwnerSpec2510(TransactionCase):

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
        cls.engaged = account('X4725', "Debours engages", 'asset_current', True)
        cls.legacy_oop = account('X471125', "Debours legacy", 'asset_current', True)
        cls.advances = account('X421125', "Personnel avances", 'asset_current', True)
        cls.payable = account('X401125', "Fournisseurs", 'liability_payable', True)
        cls.accrual = account('X4715', "Debours a engager", 'asset_current', True)
        cls.commission = account('X70626', "Commission", 'income')
        cls.gain = account('X75825', "Gain debours", 'income_other')
        cls.loss = account('X65825', "Perte debours", 'expense')
        cls.misc = env['account.journal'].create({
            'name': "JOD 2510", 'type': 'general', 'code': 'XJ25'})
        cls.sale_journal = env['account.journal'].create({
            'name': "Sales 2510", 'type': 'sale', 'code': 'XS25'})
        cls.cash = env['account.journal'].create({
            'name': "Cash 2510", 'type': 'cash', 'code': 'XC25'})
        cls.bank = env['account.journal'].create({
            'name': "Bank 2510", 'type': 'bank', 'code': 'XB25'})
        cls.holding = give_holding_account(cls.bank)
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_legacy_oop_account_id': cls.legacy_oop.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_oop_payable_account_id': cls.accrual.id,
            'clearance_fee_account_id': cls.commission.id,
            'clearance_commission_account_id': cls.commission.id,
            'clearance_service_fee_account_id': cls.commission.id,
            'clearance_oop_gain_account_id': cls.gain.id,
            'clearance_oop_loss_account_id': cls.loss.id,
            'clearance_sale_journal_id': cls.sale_journal.id,
            'clearance_misc_journal_id': cls.misc.id,
        })
        record = {
            'is_company': True, 'street': "BP 2510 Douala",
            'email': "client@2510.cm", 'vat': "M000000000025A",
            'company_registry': "RC/DLA/2026/B/0025",
            'clearance_invoice_name': "CLIENT 2510 SARL"}
        cls.client = env['res.partner'].create(dict(record, name="Client 2510"))
        cls.vendor = env['res.partner'].create({
            'name': "Terminal 2510", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.category = env['logistics.expense.category'].create({
            'name': "Port 2510", 'code': "T-P25"})
        cls.service = env['logistics.service.type'].create({
            'name': "Spec 2510", 'code': "T-S25", 'commission_rate': 0.0})

        def user(name, group):
            return env['res.users'].create({
                'name': name,
                'login': name.lower().replace(' ', '.') + "@2510.test",
                'group_ids': [(6, 0, [env.ref(
                    'elite_clearance.group_clearance_' + group).id])]})
        cls.requester = user("Ops Agent 2510", 'operations')
        cls.colleague = user("Ops Colleague 2510", 'operations')
        cls.ops_head = user("Ops Head 2510", 'ops_manager')
        cls.finance = user("Finance 2510", 'finance')
        cls.finance_head = user("Finance Head 2510", 'finance_manager')
        cls.cashier = user("Cashier 2510", 'cashier')
        cls.treasury = user("Treasury 2510", 'treasury')
        cls.employee = env['hr.employee'].create({
            'name': "Agent 2510", 'user_id': cls.requester.id})

    # ------------------------------------------------------------------
    def _file(self, start=True, **extra):
        vals = {
            'customs_regime': 'im4', 'transport_by_company': 'no', 'bl_awb_ref': "MEDU2510%d" % (
                self.env['logistics.file'].search_count([]) + 1),
            'client_reference': "PO-2510", 'supplier_name': "SUNMART",
            'goods_description': "Packing film", 'cargo_value': 1000000.0,
            'package_count': 10, 'weight_kg': 500.0,
            'container_count': 1, 'container_type': "40",
            'partner_id': self.client.id, 'service_type_id': self.service.id}
        vals.update(extra)
        file = self.env['logistics.file'].create(vals)
        if start:
            file.state = 'in_progress'
        return file

    def _keyed(self, file, amount, description="Handling", vendor=True):
        """Keyed by the requester, approved by their head."""
        vals = {'file_id': file.id, 'category_id': self.category.id,
                'description': description, 'amount': amount}
        if vendor:
            vals['vendor_id'] = self.vendor.id
        exp = self.env['logistics.expense'].with_user(self.requester).create(vals)
        self.env['ir.attachment'].with_user(self.requester).create({
            'name': "devis.pdf", 'res_model': 'logistics.expense',
            'res_id': exp.id, 'raw': b"quote"})
        exp.with_user(self.requester).action_submit()
        exp.with_user(self.ops_head).action_approve()
        # back in the test's own environment: sudo() keeps the user, and
        # the settlement checkpoints read the user's groups
        return self.env['logistics.expense'].browse(exp.id)

    def _paid(self, file, amount, journal, description="Handling"):
        exp = self._keyed(file, amount, description)
        exp.write({'payment_mode': 'cash' if journal.type == 'cash'
                   else 'electronic', 'journal_id': journal.id})
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        self.assertEqual(exp.state, 'settled')
        self.assertTrue(exp.settlement_move_id)
        return exp

    def _balance(self, account, file):
        lines = self.env['account.move.line'].search([
            ('account_id', '=', account.id),
            ('move_id.logistics_file_id', '=', file.id),
            ('move_id.state', '=', 'posted')])
        return sum(lines.mapped('debit')) - sum(lines.mapped('credit'))

    # ------------------------------------------------------------------
    # 1. not yet paid: the requester withdraws it
    # ------------------------------------------------------------------
    def test_01_the_requester_withdraws_an_unpaid_disbursement(self):
        file = self._file()
        exp = self._keyed(file, 50000)
        self.assertEqual(exp.state, 'approved')
        # Finance names the channel and sends it: the debt is recognised
        exp.write({'payment_mode': 'electronic', 'journal_id': self.bank.id})
        exp.action_submit_settlement()
        self.assertEqual(exp.state, 'settlement_submitted')
        self.assertTrue(exp.accrual_move_id, "recognised against the vendor")
        # on Débours à Engager until it is paid (owner 31/10/2026)
        self.assertEqual(self._balance(self.accrual, file), 50000)
        self.assertEqual(self._balance(self.engaged, file), 0)
        # a colleague may not
        self.assertFalse(exp.with_user(self.colleague).cancel_path)
        with self.assertRaises(UserError):
            exp.with_user(self.colleague).action_cancel_expense()
        # Finance may not either
        self.assertFalse(exp.with_user(self.finance).cancel_path)
        # the requester may, with no approval
        self.assertEqual(exp.with_user(self.requester).cancel_path, 'requester')
        exp.with_user(self.requester).action_open_cancel_wizard()
        self.assertEqual(exp.state, 'cancel')
        self.assertEqual(exp.cancelled_by_id, self.requester)
        self.assertEqual(self._balance(self.engaged, file), 0,
                         "the recognition is reversed")
        self.assertEqual(self._balance(self.accrual, file), 0)
        self.assertEqual(self._balance(self.payable, file), 0)
        self.assertEqual(file.oop_total, 0)

    def test_01b_a_draft_and_a_settlement_approved_one_are_withdrawn_too(self):
        file = self._file()
        draft = self.env['logistics.expense'].with_user(self.requester).create({
            'file_id': file.id, 'category_id': self.category.id,
            'description': "Draft", 'amount': 1000})
        self.assertEqual(draft.cancel_path, 'requester')
        draft.action_cancel_expense()
        self.assertEqual(draft.state, 'cancel')
        exp = self._keyed(file, 20000)
        exp.write({'payment_mode': 'electronic', 'journal_id': self.bank.id})
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        self.assertEqual(exp.state, 'settlement_approved')
        exp.with_user(self.requester).action_cancel_expense()
        self.assertEqual(exp.state, 'cancel')
        self.assertFalse(exp.settlement_move_id)

    # ------------------------------------------------------------------
    # 2. paid from the till: the Cashier, cash back, no approval
    # ------------------------------------------------------------------
    def test_02_the_cashier_cancels_a_till_payment_with_the_cash_back(self):
        file = self._file()
        exp = self._paid(file, 35000, self.cash)
        till = self.cash.default_account_id
        self.assertEqual(self._balance(till, file), -35000)
        self.assertEqual(self._balance(self.engaged, file), 35000)
        # the requester may not cancel a paid till disbursement, nor ask
        self.assertFalse(exp.with_user(self.requester).cancel_path)
        with self.assertRaises(UserError):
            exp.with_user(self.requester).action_request_cancellation(
                'error', "paid twice")
        # Finance is not the till
        self.assertFalse(exp.with_user(self.finance).cancel_path)
        with self.assertRaises(UserError):
            exp.with_user(self.finance).action_execute_cancellation()
        # the Cashier is
        self.assertEqual(exp.with_user(self.cashier).cancel_path, 'cashier')
        wizard = self.env['logistics.expense.cancel.wizard'].with_user(
            self.cashier).with_context(active_id=exp.id).create({
                'note': "Cash returned by the agent"})
        self.assertEqual(wizard.path, 'cashier')
        wizard.action_confirm()
        self.assertEqual(exp.state, 'cancel')
        self.assertEqual(exp.cancelled_by_id, self.cashier)
        self.assertEqual(exp.cancel_note, "Cash returned by the agent")
        self.assertTrue(exp.cancel_move_id)
        self.assertEqual(exp.cancel_move_id.state, 'posted')
        self.assertEqual(exp.cancel_move_id.journal_id, self.cash)
        self.assertEqual(self._balance(till, file), 0, "the money is back")
        self.assertEqual(self._balance(self.engaged, file), 0)
        self.assertEqual(self._balance(self.accrual, file), 0)
        self.assertEqual(self._balance(self.payable, file), 0)
        self.assertEqual(file.oop_total, 0)
        # the reversal carries the file's analytic tag like the original
        tags = set()
        for line in exp.cancel_move_id.line_ids:
            tags.update((line.analytic_distribution or {}).keys())
        self.assertEqual(tags, {str(file.analytic_account_id.id)})

    # ------------------------------------------------------------------
    # 3. paid by bank: a request, then Finance reverses it
    # ------------------------------------------------------------------
    def test_03_a_bank_payment_is_requested_then_reversed_by_finance(self):
        file = self._file()
        exp = self._paid(file, 80000, self.bank)
        self.assertEqual(self._balance(self.holding, file), -80000)
        # the Cashier has nothing to do with a bank payment
        self.assertFalse(exp.with_user(self.cashier).cancel_path)
        with self.assertRaises(UserError):
            exp.with_user(self.cashier).action_execute_cancellation()
        # a colleague may not ask
        self.assertFalse(exp.with_user(self.colleague).cancel_path)
        # the requester asks, reason and note required
        self.assertEqual(exp.with_user(self.requester).cancel_path, 'request')
        with self.assertRaises(UserError):
            exp.with_user(self.requester).action_request_cancellation('error', "")
        wizard = self.env['logistics.expense.cancel.wizard'].with_user(
            self.requester).with_context(active_id=exp.id).create({
                'reason': 'error', 'note': "Paid to the wrong terminal"})
        self.assertEqual(wizard.path, 'request')
        wizard.action_confirm()
        self.assertEqual(exp.state, 'cancel_requested')
        self.assertEqual(exp.cancel_reason, 'error')
        self.assertEqual(exp.cancel_requested_by_id, self.requester)
        self.assertEqual(exp.cancel_prior_state, 'settled')
        self.assertEqual(self._balance(self.holding, file), -80000,
                         "nothing moves until Finance acts")
        # the file says whose desk it is on
        self.assertEqual(file.stage_owner, "Finance")
        self.assertIn("cancellation", file.stage_detail)
        # it is in Finance's queue, not the requester's nor the till's
        Task = self.env['clearance.task']
        self.assertTrue(Task.with_user(self.finance).search(
            [('kind', '=', 'cancel_execute'), ('res_id', '=', exp.id)]))
        self.assertFalse(Task.with_user(self.requester).search(
            [('kind', '=', 'cancel_execute'), ('res_id', '=', exp.id)]))
        # the requester cannot execute their own request
        self.assertFalse(exp.with_user(self.requester).cancel_path)
        with self.assertRaises(UserError):
            exp.with_user(self.requester).action_execute_cancellation()
        # Finance does
        self.assertEqual(exp.with_user(self.finance).cancel_path, 'finance')
        wizard = self.env['logistics.expense.cancel.wizard'].with_user(
            self.finance).with_context(active_id=exp.id).create({})
        self.assertEqual(wizard.path, 'finance')
        self.assertEqual(wizard.request_reason, 'error')
        wizard.action_confirm()
        self.assertEqual(exp.state, 'cancel')
        self.assertEqual(exp.cancelled_by_id, self.finance)
        self.assertEqual(exp.cancel_move_id.journal_id, self.bank)
        self.assertEqual(self._balance(self.holding, file), 0)
        self.assertEqual(self._balance(self.engaged, file), 0)
        self.assertEqual(self._balance(self.accrual, file), 0)
        self.assertEqual(self._balance(self.payable, file), 0)
        self.assertFalse(Task.with_user(self.finance).search(
            [('kind', '=', 'cancel_execute'), ('res_id', '=', exp.id)]))

    def test_03b_finance_declines_a_request_with_a_reason(self):
        file = self._file()
        exp = self._paid(file, 80000, self.bank)
        exp.with_user(self.requester).action_request_cancellation(
            'error', "Paid to the wrong terminal")
        self.assertEqual(exp.state, 'cancel_requested')
        with self.assertRaises(UserError):
            exp.with_user(self.requester).action_decline_cancellation()
        exp.with_user(self.finance).with_context(
            clearance_rejection_reason="The terminal confirms receipt"
        ).action_decline_cancellation()
        self.assertEqual(exp.state, 'settled', "back where it was")
        self.assertFalse(exp.cancel_prior_state)
        self.assertEqual(self._balance(self.holding, file), -80000)
        body = exp.message_ids[0].body
        self.assertIn("declined", body)
        self.assertIn("The terminal confirms receipt", body)

    # ------------------------------------------------------------------
    # 4. reassignment: the payment re-booked on the file it belongs to
    # ------------------------------------------------------------------
    def test_04_a_bank_payment_is_reassigned_to_another_file(self):
        wrong = self._file()
        right = self._file()
        exp = self._paid(wrong, 120000, self.bank, "Scanner")
        attachment = self.env['ir.attachment'].create({
            'name': "transfer.pdf", 'raw': b"advice",
            'res_model': 'logistics.expense', 'res_id': exp.id,
            'clearance_kind': 'payment'})
        self.assertIn(attachment, exp.payment_evidence_ids)
        exp.with_user(self.requester).action_request_cancellation(
            'reassignment', "Belongs to file %s" % right.name)
        # Finance must name the file
        with self.assertRaises(UserError):
            exp.with_user(self.finance).action_execute_cancellation()
        with self.assertRaises(UserError):
            exp.with_user(self.finance).action_execute_cancellation(
                reassign_file=wrong)
        wizard = self.env['logistics.expense.cancel.wizard'].with_user(
            self.finance).with_context(active_id=exp.id).create({})
        self.assertEqual(wizard.request_reason, 'reassignment')
        with self.assertRaises(UserError):
            wizard.action_confirm()
        wizard.reassign_file_id = right
        wizard.action_confirm()
        # the wrong file: cancelled, reversed, nothing left
        self.assertEqual(exp.state, 'cancel')
        self.assertEqual(exp.cancel_reason, 'reassignment')
        self.assertEqual(exp.reassign_file_id, right)
        self.assertEqual(self._balance(self.holding, wrong), 0)
        self.assertEqual(self._balance(self.engaged, wrong), 0)
        self.assertEqual(self._balance(self.accrual, wrong), 0)
        self.assertEqual(wrong.oop_total, 0)
        # the right file: the same payment, already paid, its own tag
        new = exp.reassigned_to_id
        self.assertTrue(new)
        self.assertEqual(new.file_id, right)
        self.assertEqual(new.reassigned_from_id, exp)
        self.assertEqual(new.state, 'settled')
        self.assertEqual(new.amount, 120000)
        self.assertEqual(new.description, "Scanner")
        self.assertEqual(new.vendor_id, self.vendor)
        self.assertEqual(new.journal_id, self.bank)
        self.assertEqual(new.payment_mode, 'electronic')
        self.assertEqual(new.originating_team, 'operations')
        self.assertEqual(new.date_requested, exp.date_requested)
        self.assertTrue(new.settlement_move_id)
        self.assertEqual(self._balance(self.holding, right), -120000)
        self.assertEqual(self._balance(self.engaged, right), 120000)
        self.assertEqual(right.oop_total, 120000)
        tags = set()
        for line in new.settlement_move_id.line_ids:
            tags.update((line.analytic_distribution or {}).keys())
        self.assertEqual(tags, {str(right.analytic_account_id.id)})
        # the evidence followed
        self.assertEqual(len(new.payment_evidence_ids), 1)
        self.assertEqual(new.payment_evidence_ids.name, "transfer.pdf")
        self.assertIn(attachment, exp.payment_evidence_ids, "and stayed")
        # and it is billable on the right file, not the wrong one
        self.assertIn(new, right._billable_expenses())
        self.assertNotIn(exp, wrong._billable_expenses())

    def test_04b_a_reassignment_needs_an_open_file(self):
        wrong = self._file()
        closed = self._file(start=False)
        exp = self._paid(wrong, 10000, self.bank)
        exp.with_user(self.requester).action_request_cancellation(
            'reassignment', "wrong file")
        with self.assertRaises(UserError), self.env.cr.savepoint():
            exp.with_user(self.finance).action_execute_cancellation(
                reassign_file=closed)
        self.assertEqual(exp.state, 'cancel_requested', "nothing happened")
        self.assertEqual(self._balance(self.holding, wrong), -10000)

    # ------------------------------------------------------------------
    # 5. what is never cancelled
    # ------------------------------------------------------------------
    def test_05_a_billed_disbursement_and_a_teese_record_are_not_cancelled(self):
        file = self._file()
        exp = self._paid(file, 40000, self.cash)
        file.customs_fee_amount = 10000
        file.action_close_operations()
        self.env['logistics.billing.wizard'].with_context(
            active_id=file.id).create({}).action_create_invoice()
        self.assertTrue(exp.is_billed)
        self.assertFalse(exp.with_user(self.cashier).cancel_path)
        with self.assertRaises(UserError) as caught:
            exp.with_user(self.cashier).action_execute_cancellation()
        self.assertIn("Credit the invoice", str(caught.exception))
        legacy = self.env['logistics.expense'].with_context(
            legacy_import=True).create({
                'file_id': file.id, 'category_id': self.category.id,
                'description': "Teese", 'amount': 5000, 'is_legacy': True,
                'state': 'settled'})
        self.assertFalse(legacy.cancel_path)
        with self.assertRaises(UserError):
            legacy.action_cancel_expense()

    @mute_logger('odoo.sql_db')
    def test_05b_a_zero_amount_is_refused_and_a_negative_is_a_reversal(self):
        # owner 26/10/2026: a negative amount is a refund or a reversal
        # and goes through the workflow; only nothing is refused
        file = self._file()
        refund = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.category.id,
            'description': "Return", 'amount': -5000})
        self.assertTrue(refund.is_reversal)
        # the CHECK fires at flush, as a database error
        with self.assertRaises(Exception) as caught, self.env.cr.savepoint():
            self.env['logistics.expense'].create({
                'file_id': file.id, 'category_id': self.category.id,
                'description': "Nothing", 'amount': 0})
            self.env.flush_all()
        self.assertIn("amount_positive", str(caught.exception))

    # ------------------------------------------------------------------
    # 6. what holds the débours result
    # ------------------------------------------------------------------
    def _billed_legacy_file(self, incurred):
        """A file opened before the cutoff, one disbursement paid, one
        invoice posted for `incurred` of débours."""
        file = self._file(date_opened="2026-03-01")
        self.assertTrue(file.legacy_relief)
        self._paid(file, incurred, self.bank, "Paid")
        invoice = self.env['account.move'].with_context(
            clearance_unlock=True).create({
                'move_type': 'out_invoice', 'partner_id': self.client.id,
                'logistics_file_id': file.id,
                'journal_id': self.sale_journal.id,
                'invoice_line_ids': [(0, 0, {
                    'name': "Débours", 'quantity': 1,
                    'price_unit': incurred, 'tax_ids': [(5, 0, 0)],
                    'account_id': self.legacy_oop.id,
                    'clearance_category': 'debours'})]})
        invoice.with_context(clearance_unlock=True).action_post()
        return file

    def test_06_a_submitted_request_holds_the_result(self):
        file = self._billed_legacy_file(100000)
        self.assertEqual(file.result_status, 'posted', "nothing pending")
        # a new request, merely submitted, holds the next evaluation
        exp = self.env['logistics.expense'].with_user(self.requester).create({
            'file_id': file.id, 'category_id': self.category.id,
            'description': "Late cost", 'amount': 7000})
        self.env['ir.attachment'].with_user(self.requester).create({
            'name': "devis.pdf", 'res_model': 'logistics.expense',
            'res_id': exp.id, 'raw': b"quote"})
        exp.with_user(self.requester).action_submit()
        self.assertIn(exp.sudo(), file._unpaid_approved_expenses())
        file._evaluate_debours_result()
        self.assertEqual(file.result_status, 'pending')
        self.assertEqual(file.debours_incurred, 100000,
                         "a submitted request is not yet a cost")
        # refused: nothing to wait for
        exp.sudo().with_user(self.ops_head).action_refuse()
        file._evaluate_debours_result()
        self.assertEqual(file.result_status, 'posted')

    def test_07_a_pending_cancellation_holds_the_result(self):
        file = self._billed_legacy_file(100000)
        paid = file.expense_ids.filtered(lambda e: e.state == 'settled')
        self.assertEqual(len(paid), 1)
        paid.with_user(self.requester).action_request_cancellation(
            'error', "wrong file")
        self.assertEqual(file.result_status, 'pending')
        self.assertEqual(file.debours_incurred, 100000, "still out")
        paid.with_user(self.finance).action_execute_cancellation()
        self.assertEqual(paid.state, 'cancel')
        self.assertEqual(file.debours_incurred, 0)
        self.assertEqual(file.result_status, 'posted')
        self.assertEqual(file.debours_result, 100000,
                         "billed 100 000, nothing incurred: a gain")
