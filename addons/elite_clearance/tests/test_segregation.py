from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from .holding import give_holding_account


@tagged('post_install', '-at_install')
class TestSegregationOfDuties(TransactionCase):
    """Who may do what to an expense, and who may close a file.

    The spending team keys; a team manager approves; Finance decides how
    it is paid; the Head of Service Finance signs that; the Head of Service Operations
    closes the file. Every step is a different pair of hands.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        Account = env['account.account']
        cls.engaged = Account.create({
            'code': 'X4713', 'name': "Debours engages",
            'account_type': 'asset_current', 'reconcile': True})
        cls.advances = Account.create({
            'code': 'X421103', 'name': "Personnel debours avances",
            'account_type': 'asset_current', 'reconcile': True})
        cls.fee = Account.create({
            'code': 'X7063', 'name': "Fee income", 'account_type': 'income'})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_fee_account_id': cls.fee.id,
        })
        cls.journal = env['account.journal'].create({
            'name': "Cash desk", 'type': 'cash', 'code': 'XCSH3'})
        cls.client = env['res.partner'].create({
            'name': "Segregation Client", 'is_company': True, 'street': "BP 1234 Douala", 'email': "client@test.cm", 'vat': "M000000000001A", 'company_registry': "RC/DLA/2026/B/0001", 'clearance_invoice_name': "Full Legal Name SARL"})
        cls.vendor = env['res.partner'].create({
            'name': "Port authority", 'is_company': True, 'street': "BP 1234 Douala", 'email': "client@test.cm", 'vat': "M000000000001A", 'company_registry': "RC/DLA/2026/B/0001", 'clearance_invoice_name': "Full Legal Name SARL"})
        cls.category = env['logistics.expense.category'].create({
            'name': "Handling", 'code': "T-HDL3"})
        cls.service = env['logistics.service.type'].create({
            'name': "Segregation test", 'code': "T-SEG"})
        cls.file = env['logistics.file'].create({
            'customs_regime': 'im4', 'transport_by_company': 'no',
            'bl_awb_ref': "MEDUW000001", 'client_reference': "REF-TEST", 'supplier_name': "FOURNISSEUR TEST", 'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True,
            'goods_description': "Marchandises diverses",
            'cargo_value': 1000000.0,
            'partner_id': cls.client.id, 'service_type_id': cls.service.id})
        cls.file.state = 'in_progress'

        def user(name, *groups):
            return env['res.users'].create({
                'name': name, 'login': name.lower().replace(' ', '.') + "@seg.test",
                'group_ids': [(6, 0, [env.ref(g).id for g in groups])]})
        G = 'elite_clearance.group_clearance_'
        cls.plain = user("Plain Clearance", G + 'user')
        cls.ops = user("Ops Agent", G + 'operations')
        cls.cs_manager = user("CS Manager", G + 'customer_service_manager')
        cls.general_manager = user("General Manager", G + 'manager')
        cls.finance = user("Finance Clerk", G + 'finance')
        cls.finance_manager = user("Head of Service Finance", G + 'finance_manager')
        cls.ops_manager = user("Ops Manager", G + 'ops_manager')
        cls.cashier = user("Till Cashier", G + 'cashier')
        cls.treasury = user("Treasury Officer", G + 'treasury')

    def _vals(self, amount=100000):
        # What an originating team keys: the cost, and nothing about how it
        # will be paid.
        return {
            'file_id': self.file.id,
            'category_id': self.category.id,
            'description': "Handling at terminal",
            'amount': amount,
        }

    def _quote(self, exp):
        """A justifiable disbursement is requested with its document
        (owner 26/10/2026)."""
        self.env['ir.attachment'].with_user(self.ops).create({
            'name': "devis.pdf", 'res_model': 'logistics.expense',
            'res_id': exp.id, 'raw': b"quote"})
        return exp

    def _keyed_by_ops(self, amount=100000):
        return self._quote(self.env['logistics.expense'].with_user(
            self.ops).create(self._vals(amount)))

    # -- who keys ---------------------------------------------------------
    def test_01_finance_cannot_key_an_expense(self):
        with self.assertRaises(UserError):
            self.env['logistics.expense'].with_user(self.finance).create(
                self._vals())

    def test_02_plain_clearance_user_cannot_key_an_expense(self):
        """Being a clearance user is not being on a spending team."""
        with self.assertRaises(UserError):
            self.env['logistics.expense'].with_user(self.plain).create(
                self._vals())

    def test_02b_every_agent_can_open_the_file_form(self):
        """Form() loads the form view AS THE USER and reads the record with
        the view's own field spec - the browser's exact path. The first
        browser test found that an Operations agent could not open a file
        at all: the form embedded the invoice list, and reading it needs
        accounting rights the agent does not have."""
        from odoo.tests import Form
        for user in (self.plain, self.ops, self.finance, self.ops_manager):
            with Form(self.file.with_user(user)) as form:
                self.assertEqual(form.name, self.file.name, user.name)
            self.assertEqual(
                self.file.with_user(user).invoice_count, 0, user.name)

    def test_03_operations_keys_and_submits_without_settlement_details(self):
        exp = self._keyed_by_ops()
        self.assertFalse(exp.payment_mode, "No mode until Finance sets it.")
        self.assertFalse(exp.journal_id)
        exp.with_user(self.ops).action_submit()
        self.assertEqual(exp.state, 'submitted')

    def test_04_the_requester_keys_the_payment_and_loses_it_at_approval(self):
        """Owner 02/10/2026, reversing 19/09: the requester keys the
        channel and the counterparty while the expense is theirs; once
        the head has approved it they are Finance's, and Finance may
        overwrite every one of them."""
        vals = self._vals()
        vals['journal_id'] = self.journal.id
        vals['vendor_id'] = self.vendor.id
        exp = self._quote(self.env['logistics.expense'].with_user(self.ops).create(vals))
        self.assertEqual(exp.journal_id, self.journal)
        self.assertEqual(exp.vendor_id, self.vendor)
        self.assertEqual(exp.payment_mode, 'cash',
                         "a till is cash: the mode follows the channel")
        exp.with_user(self.ops).write({'vendor_id': False})
        exp.with_user(self.ops).action_submit()
        exp.with_user(self.ops).write({'vendor_id': self.vendor.id},)
        exp.with_user(self.ops_manager).action_approve()
        with self.assertRaises(UserError, msg="approved: Finance's now"):
            exp.with_user(self.ops).write({'journal_id': False})
        with self.assertRaises(UserError):
            exp.with_user(self.ops).write({'vendor_id': False})
        bank = self.env['account.journal'].create({
            'name': "Bank seg", 'type': 'bank', 'code': 'XBNK4'})
        give_holding_account(bank)
        exp.with_user(self.finance).write({'journal_id': bank.id})
        self.assertEqual(exp.journal_id, bank)
        self.assertEqual(exp.payment_mode, 'electronic',
                         "and the mode follows Finance's change too")
        exp.with_user(self.finance).write({'payment_mode': 'cash'})
        self.assertEqual(exp.payment_mode, 'cash',
                         "unless Finance sets the mode by hand")

    def test_04b_a_staff_member_collecting_the_money_is_an_advance(self):
        holder = self.env['hr.employee'].create({'name': "Collector S"})
        vals = self._vals()
        vals['employee_id'] = holder.id
        exp = self._quote(self.env['logistics.expense'].with_user(self.ops).create(vals))
        self.assertEqual(exp.payment_mode, 'advance')
        with self.assertRaises(ValidationError,
                               msg="a supplier OR a member of staff"):
            exp.with_user(self.ops).write({'vendor_id': self.vendor.id})
        self.assertEqual(exp._fields['vendor_id'].string, "Third Party",
                         "it is as often a member of staff as a supplier")
        self.assertEqual(exp._fields['journal_id'].string, "Payment Channel")

    def test_04c_finance_may_turn_a_vendor_expense_into_an_advance(self):
        """Finance named a third party and then decides the money goes
        out as a staff advance after all. The vendor and the holder grey
        each other out on the form, so choosing 'advance' must clear the
        vendor by itself - or Finance is locked between the two."""
        from odoo.tests import Form
        exp = self._quote(self.env['logistics.expense'].with_user(self.ops).create(
            self._vals()))
        exp.with_user(self.finance).write({'vendor_id': self.vendor.id})
        exp.with_user(self.ops).action_submit()
        exp.with_user(self.ops_manager).action_approve()
        holder = self.env['hr.employee'].create({'name': "Advance Holder S"})
        with Form(exp.with_user(self.finance)) as form:
            form.payment_mode = 'advance'
            self.assertFalse(form.vendor_id, "choosing an advance drops the vendor")
            form.employee_id = holder          # no longer greyed out
        self.assertEqual(exp.payment_mode, 'advance')
        self.assertEqual(exp.employee_id, holder)
        self.assertFalse(exp.vendor_id)
        # and back: a cash payment has a vendor, not a holder
        with Form(exp.with_user(self.finance)) as form:
            form.payment_mode = 'cash'
            self.assertFalse(form.employee_id)
            form.vendor_id = self.vendor
        self.assertEqual(exp.vendor_id, self.vendor)
        self.assertFalse(exp.employee_id)

    # -- who approves -----------------------------------------------------
    def test_05_the_head_of_the_keying_service_approves_and_nobody_else(self):
        """Owner spec 02/10/2026: the Head of Service Operations approves
        what an Operations agent keyed - not the general manager, not
        Finance, and not another service's head either."""
        exp = self._keyed_by_ops()
        self.assertEqual(exp.originating_team, 'operations')
        exp.with_user(self.ops).action_submit()
        with self.assertRaises(UserError):
            exp.with_user(self.general_manager).action_approve()
        with self.assertRaises(UserError):
            exp.with_user(self.finance_manager).action_approve()
        with self.assertRaises(UserError,
                               msg="another service's head is not its head"):
            exp.with_user(self.cs_manager).action_approve()
        exp.with_user(self.ops_manager).action_approve()
        self.assertEqual(exp.state, 'approved')

    # -- who pays ---------------------------------------------------------
    def test_06_finance_sets_the_settlement_and_the_finance_manager_signs(self):
        exp = self._keyed_by_ops()
        exp.with_user(self.ops).action_submit()
        exp.with_user(self.ops_manager).action_approve()
        # nothing can be settled on an unsigned settlement - even from the
        # superuser env, so it is the STATE that refuses, not the rights
        with self.assertRaises(UserError):
            exp.with_env(self.env).action_settle()
        # the Head of Service Finance cannot sign a blank settlement
        with self.assertRaises(UserError):
            exp.with_user(self.finance_manager).action_approve_settlement()
        exp.with_user(self.finance).write({
            'payment_mode': 'cash',
            'journal_id': self.journal.id,
            'vendor_id': self.vendor.id,
        })
        # the Head of Service Finance cannot sign what Finance has not sent on
        with self.assertRaises(UserError):
            exp.with_user(self.finance_manager).action_approve_settlement()
        exp.with_user(self.finance).action_submit_settlement()
        self.assertEqual(exp.state, 'settlement_submitted')
        # a Finance clerk proposes; only the Head of Service Finance signs
        with self.assertRaises(UserError):
            exp.with_user(self.finance).action_approve_settlement()
        exp.with_user(self.finance_manager).action_approve_settlement()
        self.assertEqual(exp.state, 'settlement_approved')
        # exp is still bound to the Ops agent env it was created under;
        # settle from the superuser env, as the other suites do
        exp = exp.with_env(self.env)
        exp.action_settle()
        self.assertEqual(exp.state, 'settled')
        # Named to a vendor, so the entry routes through that vendor's
        # payable: the engaged account is debited among four lines, not two.
        engaged = exp.accrual_move_id.line_ids.filtered(
            lambda l: l.account_id == self.engaged)
        self.assertEqual(engaged.debit, 100000)

    # -- who pays out -----------------------------------------------------
    def test_06b_cash_leaves_by_the_cashier_bank_by_treasury(self):
        """Money leaves through whoever holds it: the till by the Cashier,
        the bank by Treasury. A Finance clerk who is neither cannot pay."""
        bank = self.env['account.journal'].create({
            'name': "Bank", 'type': 'bank', 'code': 'XBNK3'})
        give_holding_account(bank)
        cash_exp, bank_exp = self._keyed_by_ops(70000), self._keyed_by_ops(80000)
        for exp, journal in ((cash_exp, self.journal), (bank_exp, bank)):
            exp.with_user(self.ops).action_submit()
            exp.with_user(self.ops_manager).action_approve()
            exp.with_user(self.finance).write({
                'payment_mode': 'cash' if journal.type == 'cash' else 'electronic',
                'journal_id': journal.id,
                'vendor_id': self.vendor.id})
            exp.with_user(self.finance).action_submit_settlement()
            exp.with_user(self.finance_manager).action_approve_settlement()
            self.assertEqual(exp.state, 'settlement_approved')
        # a Finance clerk holds neither the till nor the bank
        with self.assertRaises(UserError):
            cash_exp.with_user(self.finance).action_settle()
        # and neither may reach into the other's money
        with self.assertRaises(UserError):
            cash_exp.with_user(self.treasury).action_settle()
        with self.assertRaises(UserError):
            bank_exp.with_user(self.cashier).action_settle()
        # the right hands pass the check; the posting itself runs from the
        # superuser env, as every other suite does
        cash_exp.with_user(self.cashier)._check_disburser()
        bank_exp.with_user(self.treasury)._check_disburser()
        cash_exp.with_env(self.env).action_settle()
        bank_exp.with_env(self.env).action_settle()
        self.assertEqual(cash_exp.state, 'settled')
        self.assertEqual(bank_exp.state, 'settled')

    def test_06c_an_administrator_may_key_an_expense(self):
        """Admin sits in every group, Finance included, so the "Finance never
        keys" gate would lock the person configuring the system out of their
        own lab. Administrators configure; they do not operate."""
        admin = self.env.ref('base.user_admin')
        exp = self.env['logistics.expense'].with_user(admin).create(self._vals())
        self.assertEqual(exp.state, 'draft')

    # -- who closes -------------------------------------------------------
    def test_07_close_needs_an_operations_manager(self):
        """The customs fee is no longer a gate here.

        It is a billing parameter, set on the billing screen by the agent
        who bills it, so Operations is not asked to key a figure it does
        not own before it can hand the file on.
        """
        self.assertFalse(self.file.customs_fee_amount)
        with self.assertRaises(UserError):
            self.file.with_user(self.plain).action_close_operations()
        with self.assertRaises(UserError):
            self.file.with_user(self.general_manager).action_close_operations()
        self.file.with_user(self.ops_manager).action_close_operations()
        self.assertEqual(self.file.state, 'ops_closed')
