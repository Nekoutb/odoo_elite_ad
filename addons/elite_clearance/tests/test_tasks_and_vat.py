from odoo.tests import TransactionCase, tagged
from .holding import give_holding_account


@tagged('post_install', '-at_install')
class TestTasksAndVat(TransactionCase):
    """One task queue per role, and VAT that lands only on the fees."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        Account = env['account.account']
        cls.engaged = Account.create({
            'code': 'Z4716', 'name': "Debours engages",
            'account_type': 'asset_current', 'reconcile': True})
        cls.commission = Account.create({
            'code': 'Z70621', 'name': "Commission", 'account_type': 'income'})
        cls.service_fee = Account.create({
            'code': 'Z70622', 'name': "HAD", 'account_type': 'income'})
        cls.sale_journal = env['account.journal'].create({
            'name': "Sales", 'type': 'sale', 'code': 'ZSAL'})
        cls.vat = env['account.tax'].create({
            'name': "TVA 19.25%", 'amount': 19.25, 'amount_type': 'percent',
            'type_tax_use': 'sale',
        })
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_fee_account_id': cls.commission.id,
            'clearance_commission_account_id': cls.commission.id,
            'clearance_service_fee_account_id': cls.service_fee.id,
            'clearance_sale_journal_id': cls.sale_journal.id,
            'clearance_service_tax_ids': [(6, 0, cls.vat.ids)],
        })
        cls.cash = env['account.journal'].create({
            'name': "Cash", 'type': 'cash', 'code': 'ZCSH'})
        cls.client = env['res.partner'].create({
            'name': "VAT Client", 'is_company': True, 'street': "BP 1234 Douala", 'email': "client@test.cm", 'vat': "M000000000001A", 'company_registry': "RC/DLA/2026/B/0001", 'clearance_invoice_name': "Full Legal Name SARL"})
        cls.vendor = env['res.partner'].create({
            'name': "Terminal", 'is_company': True, 'street': "BP 1234 Douala", 'email': "client@test.cm", 'vat': "M000000000001A", 'company_registry': "RC/DLA/2026/B/0001", 'clearance_invoice_name': "Full Legal Name SARL", 'supplier_rank': 1})
        cls.category = env['logistics.expense.category'].create({
            'name': "Port", 'code': "Z-PRT"})
        cls.service = env['logistics.service.type'].create({
            'name': "VAT test", 'code': "Z-VAT", 'commission_rate': 2.0})
        cls.file = env['logistics.file'].create({
            'customs_regime': 'im4',
            'bl_awb_ref': "MEDUW000001", 'client_reference': "REF-TEST", 'supplier_name': "FOURNISSEUR TEST", 'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True,
            'goods_description': "Marchandises diverses",
            'cargo_value': 1000000.0,
            'partner_id': cls.client.id, 'service_type_id': cls.service.id})
        cls.file.state = 'in_progress'
        cls.file.customs_fee_amount = 30000

        expense = env['logistics.expense'].create({
            'file_id': cls.file.id, 'category_id': cls.category.id,
            'description': "Handling", 'amount': 100000})
        expense.action_submit()
        expense.action_approve()
        expense.write({'payment_mode': 'cash', 'journal_id': cls.cash.id,
                       'vendor_id': cls.vendor.id})
        expense.action_submit_settlement()
        expense.action_approve_settlement()
        expense.action_settle()
        cls.expense = expense

    def _user(self, name, group):
        return self.env['res.users'].create({
            'name': name, 'login': name.lower().replace(' ', '.') + "@tq.test",
            'group_ids': [(6, 0, [self.env.ref(
                'elite_clearance.' + group).id])]})

    # --- VAT ----------------------------------------------------------
    def test_01_vat_lands_on_the_services_and_not_the_debours(self):
        self.file.action_close_operations()
        self.file.action_create_invoice()
        invoice = self.file.invoice_id
        debours = invoice.invoice_line_ids.filtered(
            lambda l: l.account_id == self.engaged)
        self.assertTrue(debours)
        self.assertFalse(debours.tax_ids,
                         "a disbursement is the client's own liability")
        fees = invoice.invoice_line_ids.filtered(
            lambda l: l.account_id in (self.commission, self.service_fee))
        self.assertTrue(fees)
        for line in fees:
            self.assertEqual(line.tax_ids, self.vat,
                             "%s should carry the configured VAT" % line.name)

    def test_02_the_invoice_totals_carry_the_tax(self):
        self.file.action_close_operations()
        self.file.action_create_invoice()
        invoice = self.file.invoice_id
        # commission 2% of 100,000 plus the 30,000 customs fee
        self.assertEqual(invoice.amount_untaxed, 100000 + 2000 + 30000)
        self.assertAlmostEqual(invoice.amount_tax, 32000 * 0.1925, places=2)

    def test_03_no_vat_configured_means_the_default_sales_tax_or_a_refusal(self):
        """Owner 10/10/2026: VAT is billed unless the customer is exempt.
        With no Clearance tax the Accounting default applies; with neither,
        billing a non-exempt customer is refused rather than issued bare."""
        company = self.env.company
        company.clearance_service_tax_ids = [(5, 0, 0)]
        self.file.action_close_operations()
        default = company.account_sale_tax_id
        self.assertTrue(default, "generic_coa sets a default sales tax")
        self.file.action_create_invoice()
        invoice = self.file.invoice_id
        self.assertEqual(invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_category == 'prestation').tax_ids, default)
        self.assertTrue(invoice.amount_tax)

    def test_03b_nothing_configured_refuses_unless_the_customer_is_exempt(self):
        from odoo.exceptions import UserError
        company = self.env.company
        company.clearance_service_tax_ids = [(5, 0, 0)]
        company.account_sale_tax_id = False
        self.file.action_close_operations()
        with self.assertRaisesRegex(UserError, "No VAT is configured"):
            self.file.action_create_invoice()
        self.file.partner_id.clearance_vat_exempt = True
        self.file.action_create_invoice()
        self.assertEqual(self.file.invoice_id.amount_tax, 0)

    def test_04_the_billing_screen_shows_the_tax_it_will_charge(self):
        self.file.action_close_operations()
        wizard = self.env['logistics.billing.wizard'].with_context(
            active_id=self.file.id).create({})
        self.assertEqual(wizard.service_total, 32000)
        self.assertAlmostEqual(wizard.service_tax_total, 32000 * 0.1925,
                               places=2)
        self.assertAlmostEqual(
            wizard.invoice_total, 100000 + 32000 + 32000 * 0.1925, places=2)

    # --- the task queue ------------------------------------------------
    def test_05_a_task_appears_for_the_role_that_can_act(self):
        """The file is in progress, so it is the Ops Manager's to close."""
        ops = self._user("Ops Q", 'group_clearance_ops_manager')
        tasks = self.env['clearance.task'].with_user(ops).search([])
        closing = tasks.filtered(lambda t: t.kind == 'ops_close')
        self.assertTrue(closing, "the Ops Manager should see a file to close")
        self.assertEqual(closing.res_model, 'logistics.file')
        self.assertEqual(closing.res_id, self.file.id)
        self.assertEqual(closing.partner_id, self.client)

    def test_06_a_role_never_sees_a_queue_it_cannot_act_on(self):
        """The whole point of one screen: it is a different screen each."""
        ops = self._user("Ops R", 'group_clearance_ops_manager')
        cashier = self._user("Cash R", 'group_clearance_cashier')
        ops_kinds = set(self.env['clearance.task'].with_user(ops)
                        .search([]).mapped('kind'))
        cashier_kinds = set(self.env['clearance.task'].with_user(cashier)
                            .search([]).mapped('kind'))
        self.assertIn('ops_close', ops_kinds)
        self.assertNotIn('ops_close', cashier_kinds,
                         "a cashier does not close files for operations")
        self.assertNotIn('disburse_cash', ops_kinds,
                         "and an Ops Manager does not pay out cash")

    def test_07_the_queue_follows_the_record_through_its_states(self):
        finance = self._user("Bill S", 'group_clearance_billing')
        Task = self.env['clearance.task']

        def kinds_for(user):
            return set(Task.with_user(user).search([]).mapped('kind'))

        self.assertNotIn('billing', kinds_for(finance),
                         "nothing to bill while the file is in progress")
        self.file.action_close_operations()
        self.assertIn('billing', kinds_for(finance),
                      "closing for operations puts it in Billing's queue")
        self.file.action_create_invoice()
        self.assertNotIn('billing', kinds_for(finance),
                         "and billing it takes it back out")

    def test_08_a_queue_of_one_opens_the_record_itself(self):
        """Nothing to walk, so no list to click through first."""
        ops = self._user("Ops T", 'group_clearance_ops_manager')
        task = self.env['clearance.task'].with_user(ops).search(
            [('kind', '=', 'ops_close')], limit=1)
        action = task.action_open()
        self.assertEqual(action['res_model'], 'logistics.file')
        self.assertEqual(action['res_id'], self.file.id)
        self.assertEqual(action['view_mode'], 'form')

    def test_08b_a_queue_of_several_opens_the_queue(self):
        """Odoo takes a form's pager from the LIST that selected the
        record, so a task that jumps straight to a record leaves the
        arrows reading 1 / 1. Opening the queue instead means one click
        in and then the arrows walk the rest of it (owner, 11/09/2026).
        """
        second = self.env['logistics.expense'].create({
            'file_id': self.file.id, 'category_id': self.category.id,
            'description': "Crane hire", 'amount': 45000})
        second.action_submit()
        third = self.env['logistics.expense'].create({
            'file_id': self.file.id, 'category_id': self.category.id,
            'description': "Forklift", 'amount': 12000})
        third.action_submit()
        ops = self._user("Ops T8b", 'group_clearance_ops_manager')
        Task = self.env['clearance.task'].with_user(ops)
        waiting = Task.search([('kind', '=', 'expense_approve')])
        self.assertGreaterEqual(len(waiting), 2)
        action = waiting[0].action_open()
        self.assertEqual(action['res_model'], 'logistics.expense')
        self.assertEqual(action['view_mode'], 'list,form')
        self.assertNotIn('res_id', action,
                         "the queue is the landing page, not one record")
        self.assertEqual(action['domain'], [('id', 'in', waiting.mapped('res_id'))])
        self.assertIn(second.id, action['domain'][0][2])
        self.assertIn(third.id, action['domain'][0][2])
        self.assertEqual(action['name'], "Approve expense")
        # and a different queue is a different list
        other = Task.search([('kind', '=', 'ops_close')], limit=1)
        self.assertEqual(other.action_open()['res_model'], 'logistics.file')

    def test_08c_the_queue_never_reaches_past_what_the_user_may_act_on(self):
        """The siblings are re-read through the model's own _search, so a
        queue can never hand somebody a record their role does not own."""
        finance = self._user("Fin T8c", 'group_clearance_finance')
        Task = self.env['clearance.task'].with_user(finance)
        self.assertFalse(Task.search([('kind', '=', 'expense_approve')]),
                         "approving is not Finance's queue")

    def test_09_an_expense_task_carries_its_own_detail(self):
        """A second expense, left waiting, shows up with its description."""
        expense = self.env['logistics.expense'].create({
            'file_id': self.file.id, 'category_id': self.category.id,
            'description': "Crane hire", 'amount': 45000})
        expense.action_submit()
        ops = self._user("Ops U", 'group_clearance_ops_manager')
        task = self.env['clearance.task'].with_user(ops).search(
            [('kind', '=', 'expense_approve'),
             ('res_id', '=', expense.id)], limit=1)
        self.assertTrue(task)
        self.assertEqual(task.detail, "Crane hire")
        self.assertEqual(task.amount, 45000)
        self.assertEqual(task.file_id, self.file)

    def test_10_cash_and_bank_disbursements_are_different_queues(self):
        bank = self.env['account.journal'].create({
            'name': "Bank", 'type': 'bank', 'code': 'ZBNK'})
        give_holding_account(bank)
        by_cash = self.env['logistics.expense'].create({
            'file_id': self.file.id, 'category_id': self.category.id,
            'description': "Petty", 'amount': 5000})
        by_bank = self.env['logistics.expense'].create({
            'file_id': self.file.id, 'category_id': self.category.id,
            'description': "Transfer", 'amount': 7000})
        for expense, journal in ((by_cash, self.cash), (by_bank, bank)):
            expense.action_submit()
            expense.action_approve()
            expense.write({'payment_mode': 'cash' if journal == self.cash
                           else 'electronic',
                           'journal_id': journal.id,
                           'vendor_id': self.vendor.id})
            expense.action_submit_settlement()
            expense.action_approve_settlement()

        cashier = self._user("Cash V", 'group_clearance_cashier')
        treasury = self._user("Treas V", 'group_clearance_treasury')
        Task = self.env['clearance.task']
        cash_ids = Task.with_user(cashier).search(
            [('kind', '=', 'disburse_cash')]).mapped('res_id')
        bank_ids = Task.with_user(treasury).search(
            [('kind', '=', 'disburse_bank')]).mapped('res_id')
        self.assertIn(by_cash.id, cash_ids)
        self.assertNotIn(by_bank.id, cash_ids,
                         "the cashier does not pay a bank transfer")
        self.assertIn(by_bank.id, bank_ids)
        self.assertNotIn(by_cash.id, bank_ids)
