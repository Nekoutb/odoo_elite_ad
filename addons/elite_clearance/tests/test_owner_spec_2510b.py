# -*- coding: utf-8 -*-
"""Owner brief 25/10/2026: vendor accounting on clearance expenses - the
401 two-leg posting.

1. Approval posts Dr débours (partner = the file's customer) / Cr 401
   (partner = the vendor): the disbursement is in the vendor's ledger
   and the aged payables while unpaid.
2. Paying posts Dr 401 / Cr the journal's holding account (or the
   till) and matches the two 401 legs in the same action.
3. Every entry and line reads "<file> — <description> (TEESE <ref>)".
4. Staff advances are unchanged; cash register payments to vendors
   follow the same pattern with the cash journal.
5. The migration replay posts both legs for a post-cutoff payment
   (accounting = post), dated as loaded; record_only posts nothing;
   a Sage-confirmed payment reverses a recognition posted here.
"""
from datetime import date

from odoo.tests import TransactionCase, tagged

from .holding import give_holding_account

MIG = {'clearance_migration': True}


@tagged('post_install', '-at_install')
class TestVendor401(TransactionCase):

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
        cls.engaged = account('V4716', "Debours engages", 'asset_current', True)
        cls.legacy_oop = account('V471100', "Debours legacy", 'asset_current', True)
        cls.advances = account('V421101', "Personnel avances", 'asset_current', True)
        cls.payable = account('V401100', "Fournisseurs", 'liability_payable', True)
        cls.fee = account('V706131', "HAD", 'income')
        cls.gain = account('V758801', "Gain debours", 'income_other')
        cls.loss = account('V658801', "Perte debours", 'expense')
        cls.misc = env['account.journal'].create({
            'name': "JOD 401", 'type': 'general', 'code': 'VJOD'})
        cls.sale = env['account.journal'].create({
            'name': "Ventes 401", 'type': 'sale', 'code': 'VVTE'})
        cls.till = env['account.journal'].create({
            'name': "Caisse 401", 'type': 'cash', 'code': 'VCSH'})
        cls.bank = env['account.journal'].create({
            'name': "AFB 401", 'type': 'bank', 'code': 'VAFB'})
        cls.holding = give_holding_account(cls.bank)
        env['clearance.payment.channel'].create({
            'name': "AFB 401 CHANNEL", 'journal_id': cls.bank.id})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_legacy_oop_account_id': cls.legacy_oop.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_commission_account_id': cls.fee.id,
            'clearance_service_fee_account_id': cls.fee.id,
            'clearance_oop_gain_account_id': cls.gain.id,
            'clearance_oop_loss_account_id': cls.loss.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_sale_journal_id': cls.sale.id,
            'clearance_sage_confirm_approver_ids': [(5, 0, 0)],
        })
        cls.client = env['res.partner'].create({
            'name': "Client 401", 'is_company': True,
            'street': "BP 401 Douala", 'email': "c401@test.cm",
            'vat': "M000000000401A", 'company_registry': "RC/DLA/2026/B/0401",
            'clearance_invoice_name': "CLIENT 401 SA"})
        cls.vendor = env['res.partner'].create({
            'name': "KCT 401", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.cat = env['logistics.expense.category'].create({
            'name': "Surestaries 401", 'code': "V-SUR"})
        cls.service = env['logistics.service.type'].create({
            'name': "Import 401", 'code': "V-IM", 'commission_rate': 0.0})
        cls.port = env['logistics.port'].create({'name': "Douala 401"})
        cls.employee = env['hr.employee'].create({'name': "Agent 401"})

    # ------------------------------------------------------------------
    def _file(self, opened=None, name=None):
        vals = {'partner_id': self.client.id, 'service_type_id': self.service.id,
                'customs_regime': 'im4', 'transport_by_company': 'no', 'bl_awb_ref': "BL401%s" % (name or "X"),
                'client_reference': "REF-401", 'supplier_name': "FOURNISSEUR",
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

    def _lines(self, account, partner=None, file=None):
        domain = [('account_id', '=', account.id), ('parent_state', '=', 'posted')]
        if partner:
            domain.append(('partner_id', '=', partner.id))
        if file:
            domain.append(('move_id.logistics_file_id', '=', file.id))
        return self.env['account.move.line'].search(domain)

    def _balance(self, account, partner=None, file=None):
        lines = self._lines(account, partner, file)
        return sum(lines.mapped('debit')) - sum(lines.mapped('credit'))

    def _approved(self, file, amount, description="Surestaries", journal=None):
        exp = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': description, 'amount': amount,
            'vendor_id': self.vendor.id,
            'journal_id': (journal or self.bank).id})
        exp.action_submit()
        exp.action_approve()
        return exp

    def _paid(self, file, amount, description="Surestaries", journal=None):
        exp = self._approved(file, amount, description, journal)
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        return exp

    # ------------------------------------------------------------------
    # 1 and 2: the two legs, matched
    # ------------------------------------------------------------------
    def test_01_approval_puts_the_debt_on_the_vendor(self):
        file = self._file()
        exp = self._approved(file, 726600)
        move = exp.accrual_move_id
        self.assertTrue(move and move.state == 'posted')
        self.assertEqual(move.journal_id, self.misc)
        owed = move.line_ids.filtered(lambda l: l.debit)
        due = move.line_ids.filtered(lambda l: l.credit)
        self.assertEqual(owed.account_id, self.engaged)
        self.assertEqual(owed.partner_id, self.client, "partner = the file's customer")
        self.assertEqual(due.account_id, self.payable)
        self.assertEqual(due.partner_id, self.vendor, "partner = the vendor")
        self.assertEqual(self._balance(self.payable, self.vendor), -726600,
                         "in the vendor's ledger while unpaid")
        self.assertFalse(due.reconciled, "an open item in the aged payables")
        self.assertFalse(exp.settlement_move_id)

    def test_02_paying_by_bank_matches_the_two_legs_and_credits_bit(self):
        file = self._file()
        exp = self._paid(file, 726600)
        move = exp.settlement_move_id
        self.assertEqual(len(move.line_ids), 2)
        paid = move.line_ids.filtered(lambda l: l.debit)
        out = move.line_ids.filtered(lambda l: l.credit)
        self.assertEqual(paid.account_id, self.payable)
        self.assertEqual(paid.partner_id, self.vendor)
        self.assertEqual(out.account_id, self.holding,
                         "the BIT account, cleared later by the statement")
        self.assertFalse(self._lines(self.bank.default_account_id, file=file),
                         "never the main bank account")
        legs = self._lines(self.payable, self.vendor, file)
        self.assertEqual(len(legs), 2)
        self.assertTrue(all(legs.mapped('reconciled')),
                        "matched when the user clicked pay, nothing by hand")
        self.assertEqual(len(legs.mapped('full_reconcile_id')), 1)
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        self.assertEqual(self._balance(self.engaged, file=file), 726600,
                         "the débours stays where approval put it")
        self.assertEqual(self._balance(self.holding, file=file), -726600)

    def test_02b_a_till_payment_follows_the_same_pattern(self):
        file = self._file()
        exp = self._paid(file, 50000, journal=self.till)
        move = exp.settlement_move_id
        self.assertEqual(len(move.line_ids), 2)
        self.assertEqual(move.line_ids.filtered(lambda l: l.debit).account_id, self.payable)
        self.assertEqual(move.line_ids.filtered(lambda l: l.credit).account_id,
                         self.till.default_account_id)
        legs = self._lines(self.payable, self.vendor, file)
        self.assertTrue(all(legs.mapped('reconciled')))
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        self.assertTrue(exp.cash_voucher_ids, "the voucher still prints")

    def test_03_every_entry_reads_the_file_and_the_description(self):
        file = self._file(name="2026IM0436")
        exp = self._paid(file, 726600, "Surestaries")
        label = "2026IM0436 — Surestaries"
        for move in (exp.accrual_move_id, exp.settlement_move_id):
            self.assertEqual(set(move.line_ids.mapped('name')), {label})
            self.assertIn(label, move.ref)
            self.assertIn(exp.name, move.ref, "the entry still names the expense")
        # a migrated line adds its TEESE reference
        exp.sudo().with_context(clearance_unlock=True).write({'teese_ref': "FA2610379"})
        self.assertEqual(exp._ledger_label(),
                         "2026IM0436 — Surestaries (TEESE FA2610379)")

    def test_04_a_staff_advance_never_touches_the_vendor(self):
        file = self._file()
        exp = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': "Avance", 'amount': 90000,
            'payment_mode': 'advance', 'journal_id': self.till.id,
            'employee_id': self.employee.id})
        exp.action_submit()
        exp.action_approve()
        self.assertFalse(exp.accrual_move_id)
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        self.assertFalse(exp.accrual_move_id)
        self.assertFalse(self._lines(self.payable, file=file))
        self.assertEqual(self._balance(self.advances, file=file), 90000)

    def test_05_a_refusal_and_a_cancellation_leave_the_vendor_clean(self):
        file = self._file()
        exp = self._approved(file, 30000)
        exp.write({'payment_mode': 'electronic', 'journal_id': self.bank.id})
        exp.action_submit_settlement()
        exp.action_return_settlement()
        exp.action_refuse()
        legs = self._lines(self.payable, self.vendor, file)
        self.assertEqual(len(legs), 2)
        self.assertTrue(all(legs.mapped('reconciled')))
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        self.assertEqual(self._balance(self.engaged, file=file), 0)
        # a paid one cancelled by Finance: four more 401 legs, all matched
        paid = self._paid(file, 40000, "Paid then cancelled")
        paid.action_request_cancellation('error', "wrong file")
        paid.action_execute_cancellation()
        self.assertEqual(paid.state, 'cancel')
        legs = self._lines(self.payable, self.vendor, file)
        self.assertEqual(len(legs), 6, "two for the refusal, four for the cancellation")
        self.assertTrue(all(legs.mapped('reconciled')))
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        self.assertEqual(self._balance(self.holding, file=file), 0)
        self.assertEqual(self._balance(self.engaged, file=file), 0)

    # ------------------------------------------------------------------
    # 5: the migration replay
    # ------------------------------------------------------------------
    def _load(self, file, amount, target, teese_ref, accounting='post',
              paid_on="2026-09-10", channel="AFB 401 CHANNEL", **extra):
        vals = {'file_id': file.id, 'category_id': self.cat.id,
                'description': "Surestaries", 'amount': amount,
                'teese_ref': teese_ref, 'target_state': target,
                'accounting': accounting, 'vendor_id': self.vendor.id,
                'date_requested': "2026-09-01",
                'date_submitted': "2026-09-01 08:00:00",
                'date_approved': "2026-09-02 08:00:00",
                'teese_channel': channel}
        if target in ('settled', 'justified'):
            vals['date_settled'] = paid_on + " 10:00:00"
        vals.update(extra)
        return self.env['logistics.expense'].with_context(**MIG).create(vals)

    def test_06_a_post_cutoff_payment_loads_both_legs_matched(self):
        file = self._file(opened="2026-03-02", name="2026IM0437")
        exp = self._load(file, 4124791, 'settled', "FA2610379", paid_on="2026-09-20")
        self.assertEqual(exp.state, 'settled')
        recognised = exp.accrual_move_id
        self.assertTrue(recognised and recognised.state == 'posted')
        self.assertEqual(recognised.date, date(2026, 9, 2), "the approval date")
        owed = recognised.line_ids.filtered(lambda l: l.debit)
        self.assertEqual(owed.account_id, self.legacy_oop, "471100 on a legacy file")
        self.assertEqual(owed.partner_id, self.client)
        due = recognised.line_ids.filtered(lambda l: l.credit)
        self.assertEqual(due.account_id, self.payable)
        self.assertEqual(due.partner_id, self.vendor)
        paid = exp.settlement_move_id
        self.assertEqual(paid.date, date(2026, 9, 20))
        self.assertEqual(paid.line_ids.filtered(lambda l: l.debit).account_id, self.payable)
        self.assertEqual(paid.line_ids.filtered(lambda l: l.credit).account_id, self.holding,
                         "BIT, never the main bank account")
        legs = self._lines(self.payable, self.vendor, file)
        self.assertEqual(len(legs), 2)
        self.assertTrue(all(legs.mapped('reconciled')))
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        self.assertEqual(self._balance(self.legacy_oop, file=file), 4124791)
        label = "2026IM0437 — Surestaries (TEESE FA2610379)"
        for move in (recognised, paid):
            self.assertEqual(set(move.line_ids.mapped('name')), {label})
            self.assertIn(label, move.ref)

    def test_07_record_only_loads_nothing(self):
        file = self._file(opened="2026-03-02")
        exp = self._load(file, 1001209, 'settled', "FA2608001",
                         accounting='record_only', paid_on="2026-08-01")
        self.assertEqual(exp.state, 'settled')
        self.assertFalse(exp.accrual_move_id)
        self.assertFalse(exp.settlement_move_id)
        self.assertFalse(self._lines(self.payable, file=file))

    def test_08_an_approved_line_is_owed_until_sage_or_the_bank_pays_it(self):
        file = self._file(opened="2026-02-20")
        exp = self._load(file, 4124791, 'approved', "FA2608811", channel=None,
                         sage_match="AFD-1827 27/08/2026 proposed")
        self.assertEqual(exp.state, 'approved')
        self.assertTrue(exp.accrual_move_id, "owed, in the aged payables")
        self.assertEqual(self._balance(self.payable, self.vendor), -4124791)
        # the accountant finds it paid in Sage before the cutoff: nothing
        # may stay recognised here
        exp.action_confirm_sage_payment("AFD-1827", date(2026, 8, 27))
        self.assertEqual(exp.state, 'settled')
        self.assertEqual(exp.accounting, 'record_only')
        self.assertFalse(exp.settlement_move_id)
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        self.assertEqual(self._balance(self.legacy_oop, file=file), 0)
        legs = self._lines(self.payable, self.vendor, file)
        self.assertEqual(len(legs), 2)
        self.assertTrue(all(legs.mapped('reconciled')))

    def test_09_a_cancelled_approval_unrecognises_the_debt(self):
        file = self._file(opened="2026-02-20")
        exp = self._load(file, 50000, 'approved', "FA2608812", channel=None)
        self.assertEqual(self._balance(self.payable, self.vendor), -50000)
        # the accountant's click carries no migration context
        exp.with_context(clearance_migration=False,
                         clearance_rejection_reason="never needed"
                         ).action_cancel_approval()
        self.assertEqual(exp.state, 'cancel')
        self.assertEqual(self._balance(self.payable, self.vendor), 0)
        self.assertEqual(self._balance(self.legacy_oop, file=file), 0)
