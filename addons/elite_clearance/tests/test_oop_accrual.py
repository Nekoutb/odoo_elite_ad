"""A disbursement is owed before it is paid - and it flows through the
vendor.

Owner spec 01/10/2026, revised by the brief of 25/10/2026. Approving a
disbursement whose vendor is named recognises the debt: Dr Débours
engagés (partner = the file's customer) / Cr 401 (partner = the
vendor). Paying it is Dr 401 / Cr the till or the bank's holding
account, and the two 401 legs are matched in the same action. Billing
then recharges from Débours engagés, as it always did. There is no
intermediate "à engager" account any more: the setting of 01/10/2026
was retired then, and restored by the owner on 31/10/2026: the second
class proves approval debits it and payment moves it to Débours engagés.
"""

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


class AccrualCase(TransactionCase):
    """Fixture shared by the two classes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        Account = env['account.account']
        cls.engaged = Account.create({
            'code': 'A47120', 'name': "Debours engages",
            'account_type': 'asset_current', 'reconcile': True})
        cls.to_engage = Account.create({
            'code': 'A47110', 'name': "Debours a engager",
            'account_type': 'asset_current', 'reconcile': True})
        cls.payable = Account.create({
            'code': 'A40110', 'name': "Fournisseurs",
            'account_type': 'liability_payable', 'reconcile': True})
        cls.fee = Account.create({
            'code': 'A70621', 'name': "Fees", 'account_type': 'income'})
        cls.under = Account.create({
            'code': 'A65821', 'name': "Undercharge", 'account_type': 'expense'})
        cls.over = Account.create({
            'code': 'A75821', 'name': "Overcharge", 'account_type': 'income'})
        cls.sale_journal = env['account.journal'].create({
            'name': "Sales acc", 'type': 'sale', 'code': 'ASALA'})
        cls.misc = env['account.journal'].create({
            'name': "Misc acc", 'type': 'general', 'code': 'AMISA'})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_commission_account_id': cls.fee.id,
            'clearance_service_fee_account_id': cls.fee.id,
            'clearance_oop_undercharge_account_id': cls.under.id,
            'clearance_oop_overcharge_account_id': cls.over.id,
            'clearance_sale_journal_id': cls.sale_journal.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_oop_payable_account_id': False,
        })
        cls.cash = env['account.journal'].create({
            'name': "Cash acc", 'type': 'cash', 'code': 'ACSHA'})
        cls.client = env['res.partner'].create({
            'name': "Accrual Client", 'is_company': True,
            'street': "BP 1 Douala", 'email': "acc@test.cm",
            'vat': "M000000000061A",
            'company_registry': "RC/DLA/2026/B/0061",
            'clearance_invoice_name': "ACCRUAL CLIENT SARL"})
        cls.vendor = env['res.partner'].create({
            'name': "Terminal Accrual", 'is_company': True,
            'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.other_vendor = env['res.partner'].create({
            'name': "Other Terminal Accrual", 'is_company': True,
            'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.category = env['logistics.expense.category'].create({
            'name': "Port accrual", 'code': "A-PRT"})
        cls.service = env['logistics.service.type'].create({
            'name': "Accrual test", 'code': "A-ACC", 'commission_rate': 2.0})
        cls.employee = env['hr.employee'].create({'name': "Agent Accrual"})

    def setUp(self):
        super().setUp()
        self.file = self.env['logistics.file'].create({
            'customs_regime': 'im4', 'transport_by_company': 'no',
            'bl_awb_ref': "MEDUA000001", 'client_reference': "REF-TEST", 'supplier_name': "FOURNISSEUR TEST", 'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True,
            'goods_description': "Marchandises diverses",
            'cargo_value': 1000000.0,
            'partner_id': self.client.id,
            'service_type_id': self.service.id})
        self.file.state = 'in_progress'
        self.file.customs_fee_amount = 30000

    def _expense(self, amount=100000, vendor=True):
        vals = {'file_id': self.file.id, 'category_id': self.category.id,
                'description': "Handling", 'amount': amount}
        if vendor:
            vals['vendor_id'] = self.vendor.id
        return self.env['logistics.expense'].create(vals)

    def _approved(self, amount=100000, vendor=True):
        exp = self._expense(amount, vendor)
        exp.action_submit()
        exp.action_approve()
        return exp

    def _upto_settlement_submitted(self, amount=100000):
        exp = self._approved(amount)
        exp.write({'payment_mode': 'cash', 'journal_id': self.cash.id,
                   'vendor_id': self.vendor.id})
        exp.action_submit_settlement()
        return exp

    def _balance(self, account, partner=None):
        """What the account carries across every posted entry."""
        domain = [('account_id', '=', account.id),
                  ('parent_state', '=', 'posted')]
        if partner:
            domain.append(('partner_id', '=', partner.id))
        lines = self.env['account.move.line'].search(domain)
        return sum(lines.mapped('debit')) - sum(lines.mapped('credit'))


@tagged('post_install', '-at_install')
class TestOopAccrual(AccrualCase):
    """The two-leg treatment through the vendor."""

    def test_01_approving_it_recognises_what_is_owed(self):
        exp = self._approved()
        move = exp.accrual_move_id
        self.assertTrue(move, "the debt is recognised when it is approved")
        self.assertEqual(move.state, 'posted')
        self.assertEqual(move.journal_id, self.misc,
                         "no money has moved, so not the till's journal")
        self.assertEqual(move.logistics_file_id, self.file)
        self.assertEqual(move.clearance_entry_type, 'accrual')

        debit = move.line_ids.filtered(lambda l: l.debit > 0)
        credit = move.line_ids.filtered(lambda l: l.credit > 0)
        self.assertEqual(debit.account_id, self.engaged,
                         "the débours account itself, no account in between")
        self.assertEqual(debit.debit, 100000)
        self.assertEqual(debit.partner_id, self.client,
                         "the débours carries the file's customer")
        self.assertEqual(credit.account_id, self.payable, "credit the vendor")
        self.assertEqual(credit.credit, 100000)
        self.assertEqual(credit.partner_id, self.vendor,
                         "the vendor carries it in their own ledger")
        self.assertFalse(credit.reconciled, "open until it is paid")
        analytic = str(self.file.analytic_account_id.id)
        for line in move.line_ids:
            self.assertIn(analytic, line.analytic_distribution or {})
        # the label and the reference read the file and what is owed
        label = "%s — Handling" % self.file.name
        self.assertEqual(set(move.line_ids.mapped('name')), {label})
        self.assertIn(label, move.ref)
        self.assertIn(exp.name, move.ref)

        self.assertEqual(self._balance(self.engaged), 100000)
        self.assertEqual(self._balance(self.payable, self.vendor), -100000,
                         "in the vendor's ledger and the aged payables")
        self.assertEqual(self._balance(self.to_engage), 0,
                         "the retired account is never touched")

    def test_01b_a_vendor_named_later_by_finance_is_recognised_then(self):
        exp = self._approved(vendor=False)
        self.assertFalse(exp.accrual_move_id, "nobody to credit yet")
        exp.write({'payment_mode': 'cash', 'journal_id': self.cash.id,
                   'vendor_id': self.vendor.id})
        exp.action_submit_settlement()
        self.assertTrue(exp.accrual_move_id, "recognised when the vendor is named")
        self.assertEqual(self._balance(self.payable, self.vendor), -100000)

    def test_01c_finance_correcting_the_vendor_moves_the_recognition(self):
        exp = self._approved()
        first = exp.accrual_move_id
        self.assertEqual(self._balance(self.payable, self.vendor), -100000)
        exp.write({'vendor_id': self.other_vendor.id})
        self.assertNotEqual(exp.accrual_move_id, first)
        self.assertEqual(self._balance(self.payable, self.vendor), 0,
                         "the first vendor owes nothing, matched")
        self.assertTrue(all(first.line_ids.filtered(
            lambda l: l.account_id == self.payable).mapped('reconciled')))
        self.assertEqual(self._balance(self.payable, self.other_vendor), -100000)
        # turned into an advance: nobody is owed
        exp.write({'payment_mode': 'advance', 'vendor_id': False,
                   'employee_id': self.employee.id})
        self.assertFalse(exp.accrual_move_id)
        self.assertEqual(self._balance(self.payable), 0)
        self.assertEqual(self._balance(self.engaged), 0)

    def test_02_paying_it_clears_the_vendor_and_matches_the_legs(self):
        exp = self._upto_settlement_submitted()
        exp.action_approve_settlement()
        exp.action_settle()

        move = exp.settlement_move_id
        self.assertTrue(move and move.state == 'posted')
        self.assertEqual(len(move.line_ids), 2, "Dr 401 / Cr the till")
        self.assertEqual(move.clearance_entry_type, 'payment')
        debit = move.line_ids.filtered(lambda l: l.debit > 0)
        self.assertEqual(debit.account_id, self.payable)
        self.assertEqual(debit.partner_id, self.vendor)
        credit = move.line_ids.filtered(lambda l: l.credit > 0)
        self.assertEqual(credit.account_id, self.cash.default_account_id)
        self.assertEqual(set(move.line_ids.mapped('name')),
                         {"%s — Handling" % self.file.name})

        self.assertEqual(self._balance(self.payable, self.vendor), 0,
                         "the vendor is paid and owed nothing")
        legs = (exp.accrual_move_id + move).line_ids.filtered(
            lambda l: l.account_id == self.payable)
        self.assertEqual(len(legs), 2)
        self.assertTrue(all(legs.mapped('reconciled')),
                        "matched in the same action, nothing to do by hand")
        self.assertEqual(legs[0].full_reconcile_id, legs[1].full_reconcile_id)
        self.assertEqual(self._balance(self.to_engage), 0)
        self.assertEqual(self._balance(self.engaged), 100000,
                         "it is engaged, and the client has not been billed")
        self.assertEqual(self._balance(self.cash.default_account_id), -100000,
                         "the money left the till")

    def test_03_billing_clears_what_was_engaged(self):
        exp = self._upto_settlement_submitted()
        exp.action_approve_settlement()
        exp.action_settle()
        self.file.action_close_operations()
        self.env['logistics.billing.wizard'].with_context(
            active_id=self.file.id).create({}).action_create_invoice()
        self.file.invoice_id.action_post()

        self.assertEqual(self._balance(self.engaged), 0,
                         "billed: 47xx clears in full")
        self.assertEqual(self._balance(self.to_engage), 0)
        self.assertEqual(self._balance(self.payable), 0)

    def test_04_the_three_stages_leave_only_the_client_owing(self):
        """End to end: the only thing left standing is the receivable."""
        exp = self._upto_settlement_submitted()
        exp.action_approve_settlement()
        exp.action_settle()
        self.file.action_close_operations()
        self.env['logistics.billing.wizard'].with_context(
            active_id=self.file.id).create({}).action_create_invoice()
        invoice = self.file.invoice_id
        invoice.action_post()
        receivable = invoice.line_ids.filtered(
            lambda l: l.display_type == 'payment_term')
        self.assertGreater(receivable.debit, 0)
        for account in (self.to_engage, self.engaged, self.payable):
            self.assertEqual(self._balance(account), 0, account.name)

    def test_05_refusing_it_unrecognises_the_debt(self):
        exp = self._upto_settlement_submitted()
        self.assertEqual(self._balance(self.engaged), 100000)
        exp.action_return_settlement()
        exp.action_refuse()
        self.assertEqual(exp.state, 'cancel')
        self.assertEqual(self._balance(self.engaged), 0,
                         "a refused disbursement owes nobody anything")
        self.assertEqual(self._balance(self.payable), 0)
        legs = self.env['account.move.line'].search([
            ('account_id', '=', self.payable.id),
            ('move_id.logistics_file_id', '=', self.file.id)])
        self.assertEqual(len(legs), 2)
        self.assertTrue(all(legs.mapped('reconciled')),
                        "the vendor's open items are clean")

    def test_06_a_recognised_disbursement_does_not_go_back_to_draft(self):
        exp = self._upto_settlement_submitted()
        exp.action_return_settlement()
        with self.assertRaises(UserError):
            exp.action_reset_to_draft()

    def test_07_a_staff_advance_is_untouched(self):
        """An advance has no third party and is owed to nobody: it keeps
        its own two-step treatment through 421101."""
        advance = self.env['account.account'].create({
            'code': 'A42110', 'name': "Personnel debours avances",
            'account_type': 'asset_receivable', 'reconcile': True})
        self.env.company.clearance_advance_account_id = advance.id
        exp = self._expense(40000, vendor=False)
        exp.write({'payment_mode': 'advance', 'journal_id': self.cash.id,
                   'employee_id': self.employee.id})
        exp.action_submit()
        exp.action_approve()
        self.assertFalse(exp.accrual_move_id,
                         "nothing is owed to a third party")
        exp.action_submit_settlement()
        self.assertFalse(exp.accrual_move_id)
        self.assertEqual(self._balance(self.payable), 0)
        exp.action_approve_settlement()
        exp.action_settle()
        self.assertEqual(self._balance(advance), 40000,
                         "it stands against the holder, as it always did")
        self.assertEqual(self._balance(self.payable), 0)


@tagged('post_install', '-at_install')
class TestOopToEngage(AccrualCase):
    """Débours à Engager, restored by the owner on 31/10/2026: approval
    debits it, paying moves the debit across to Débours engagés in the
    payment entry, and both of its legs are matched."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.clearance_oop_payable_account_id = cls.to_engage.id

    def test_01_approval_debits_debours_a_engager(self):
        exp = self._approved()
        debit = exp.accrual_move_id.line_ids.filtered(lambda l: l.debit > 0)
        self.assertEqual(debit.account_id, self.to_engage)
        self.assertEqual(debit.partner_id, self.client)
        self.assertEqual(self._balance(self.to_engage), 100000)
        self.assertEqual(self._balance(self.engaged), 0, "nothing engaged yet")
        self.assertEqual(self._balance(self.payable, self.vendor), -100000)

    def test_02_paying_it_moves_the_debit_to_debours_engages(self):
        exp = self._upto_settlement_submitted()
        exp.action_approve_settlement()
        exp.action_settle()
        move = exp.settlement_move_id
        self.assertEqual(move.journal_id, self.cash, "one payment entry")
        self.assertEqual(self._balance(self.engaged), 100000,
                         "what billing recharges")
        self.assertEqual(self._balance(self.to_engage), 0)
        self.assertEqual(self._balance(self.payable), 0)
        self.assertEqual(self._balance(self.cash.default_account_id), -100000)
        legs = (exp.accrual_move_id | move).line_ids.filtered(
            lambda l: l.account_id == self.to_engage)
        self.assertEqual(len(legs), 2)
        self.assertTrue(all(legs.mapped('reconciled')), "matched, as 401 is")

    def test_03_an_expense_approved_before_the_setting_is_paid_as_it_was(self):
        self.env.company.clearance_oop_payable_account_id = False
        exp = self._upto_settlement_submitted()
        self.env.company.clearance_oop_payable_account_id = self.to_engage
        exp.action_approve_settlement()
        exp.action_settle()
        self.assertFalse(self.to_engage in exp.settlement_move_id.line_ids.account_id)
        self.assertEqual(self._balance(self.engaged), 100000)
        self.assertEqual(self._balance(self.to_engage), 0)

    def test_04_refusing_an_approved_one_clears_debours_a_engager(self):
        exp = self._approved()
        exp._reverse_accrual("test")
        self.assertEqual(self._balance(self.to_engage), 0)
        self.assertEqual(self._balance(self.payable), 0)
