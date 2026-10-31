# -*- coding: utf-8 -*-
"""Owner brief 31/10/2026: payment channels, cash in transit and the
migration contras.

The Sept-Oct bank statements and cash register are imported on their
own, so a migrated payment credits an account in transit (the bank's
BIT, the till's 5711x1) that the import clears - never the till or the
bank itself. A payment made in Odoo credits the till or the bank's
holding account as before, with no transit. Paid on or before the
Sage cutoff: record only. A Migration Estimate: Dr 471100 / Cr the
suspense account, described "Migration Estimate".
"""
from datetime import date

from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from .holding import give_holding_account

MIG = {'clearance_migration': True}


@tagged('post_install', '-at_install')
class TestMigrationContra(TransactionCase):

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
        cls.legacy_oop = account('W471100', "Debours", 'asset_current', True)
        cls.advances = account('W421101', "Personnel avances", 'asset_current', True)
        cls.payable = account('W401100', "Fournisseurs", 'liability_payable', True)
        cls.fee = account('W706131', "HAD", 'income')
        cls.bit = account('W521101', "Afriland BIT", 'asset_current', True)
        cls.transit = account('W571101', "Caisse principale en transit",
                              'asset_current', True)
        cls.suspense = account('W471800', "Attente banque", 'asset_current', True)
        cls.misc = env['account.journal'].create({
            'name': "JOD contra", 'type': 'general', 'code': 'WJOD'})
        cls.sale = env['account.journal'].create({
            'name': "Ventes contra", 'type': 'sale', 'code': 'WVTE'})
        cls.till = env['account.journal'].create({
            'name': "Caisse principale contra", 'type': 'cash', 'code': 'WCSH'})
        cls.bank = env['account.journal'].create({
            'name': "Afriland contra", 'type': 'bank', 'code': 'WAFB'})
        cls.holding = give_holding_account(cls.bank)
        Channel = env['clearance.payment.channel']
        Channel.create({'name': "CAISSE SAGE W", 'journal_id': cls.till.id,
                        'contra_account_id': cls.transit.id})
        Channel.create({'name': "10005 AFRILAND W", 'journal_id': cls.bank.id,
                        'contra_account_id': cls.bit.id})
        cls.bare_till = env['account.journal'].create({
            'name': "Caisse secondaire contra", 'type': 'cash', 'code': 'WCS2'})
        Channel.create({'name': "CAISSE EXCEL W", 'journal_id': cls.bare_till.id})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_legacy_oop_account_id': cls.legacy_oop.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_commission_account_id': cls.fee.id,
            'clearance_service_fee_account_id': cls.fee.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_sale_journal_id': cls.sale.id,
            'clearance_migration_suspense_account_id': cls.suspense.id,
        })
        cls.client = env['res.partner'].create({
            'name': "Client Contra", 'is_company': True,
            'street': "BP 3110 Douala", 'email': "contra@test.cm",
            'vat': "M000000003110A", 'company_registry': "RC/DLA/2026/B/3110",
            'clearance_invoice_name': "CLIENT CONTRA SA"})
        cls.vendor = env['res.partner'].create({
            'name': "Transitaire Contra", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.cat = env['logistics.expense.category'].create({
            'name': "Surestaries contra", 'code': "W-SUR"})
        cls.service = env['logistics.service.type'].create({
            'name': "Import contra", 'code': "W-IM", 'commission_rate': 0.0})
        cls.port = env['logistics.port'].create({'name': "Douala contra"})

    # ------------------------------------------------------------------
    def _file(self, opened=None, name=None):
        vals = {'partner_id': self.client.id, 'service_type_id': self.service.id,
                'customs_regime': 'im4', 'transport_by_company': 'no',
                'bl_awb_ref': "BL3110%s" % (name or "X"),
                'client_reference': "REF-3110", 'supplier_name': "FOURNISSEUR",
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

    def _load(self, file, amount, ref, channel, paid_on="2026-09-20",
              target='settled', **extra):
        vals = {'file_id': file.id, 'category_id': self.cat.id,
                'description': "Surestaries", 'amount': amount,
                'teese_ref': ref, 'target_state': target,
                'date_requested': "2026-09-01",
                'date_submitted': "2026-09-01 08:00:00",
                'date_approved': "2026-09-02 08:00:00"}
        if channel:
            vals['teese_channel'] = channel
        if target in ('settled', 'justified'):
            vals['date_settled'] = paid_on + " 10:00:00"
        vals.update(extra)
        return self.env['logistics.expense'].with_context(**MIG).create(vals)

    def _balance(self, account, file=None):
        domain = [('account_id', '=', account.id), ('parent_state', '=', 'posted')]
        if file:
            domain.append(('move_id.logistics_file_id', '=', file.id))
        lines = self.env['account.move.line'].search(domain)
        return sum(lines.mapped('debit')) - sum(lines.mapped('credit'))

    # ------------------------------------------------------------------
    # 6.1 a post-cutoff bank expense -> Dr 471100 / Cr the BIT
    # ------------------------------------------------------------------
    def test_01_post_cutoff_bank_expense_credits_the_bit(self):
        file = self._file(opened="2026-03-02")
        exp = self._load(file, 250000, "FA3110A", "10005 AFRILAND W")
        self.assertEqual(exp.accounting, 'post', "paid after 31/08/2026")
        self.assertEqual(exp.migration_contra_account_id, self.bit)
        lines = exp.settlement_move_id.line_ids
        self.assertEqual(lines.filtered('debit').account_id, self.legacy_oop)
        self.assertEqual(lines.filtered('credit').account_id, self.bit)
        self.assertFalse(self._balance(self.holding, file),
                         "the live holding account is not touched")
        self.assertFalse(self._balance(self.bank.default_account_id, file))

    def test_01b_with_a_supplier_the_401_legs_net_to_the_same(self):
        file = self._file(opened="2026-03-02")
        exp = self._load(file, 250000, "FA3110B", "10005 AFRILAND W",
                         vendor_id=self.vendor.id)
        self.assertEqual(exp.settlement_move_id.line_ids.filtered(
            'credit').account_id, self.bit)
        self.assertEqual(self._balance(self.payable, file), 0)
        self.assertEqual(self._balance(self.legacy_oop, file), 250000)
        self.assertEqual(self._balance(self.bit, file), -250000)

    # ------------------------------------------------------------------
    # 6.2 and 6.3 a post-cutoff cash expense -> the till in transit,
    # cleared by the imported cash register
    # ------------------------------------------------------------------
    def test_02_post_cutoff_cash_expense_credits_the_transit(self):
        file = self._file(opened="2026-03-02")
        exp = self._load(file, 80000, "FA3110C", "CAISSE SAGE W")
        self.assertEqual(exp.journal_id, self.till)
        lines = exp.settlement_move_id.line_ids
        self.assertEqual(lines.filtered('debit').account_id, self.legacy_oop)
        self.assertEqual(lines.filtered('credit').account_id, self.transit)
        till_account = self.till.default_account_id
        self.assertFalse(self._balance(till_account), "the till has not moved")
        # the cash-register import: Dr transit / Cr the till, matched
        register = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.misc.id,
            'date': date(2026, 9, 20), 'ref': "Brouillard de caisse",
            'line_ids': [
                (0, 0, {'name': "Sortie caisse", 'account_id': self.transit.id,
                        'debit': 80000, 'credit': 0}),
                (0, 0, {'name': "Sortie caisse", 'account_id': till_account.id,
                        'debit': 0, 'credit': 80000})]})
        register.action_post()
        transit_lines = self.env['account.move.line'].search([
            ('account_id', '=', self.transit.id), ('parent_state', '=', 'posted')])
        transit_lines.reconcile()
        self.assertTrue(all(transit_lines.mapped('reconciled')))
        self.assertEqual(self._balance(self.transit), 0, "the transit nets to zero")
        self.assertEqual(self._balance(till_account), -80000,
                         "the till moved once, through the register")
        self.assertEqual(self._balance(self.legacy_oop, file), 80000,
                         "the expense counted once")

    def test_02b_a_migrated_till_payment_with_no_transit_is_refused(self):
        file = self._file(opened="2026-03-02")
        with self.assertRaises(UserError):
            self._load(file, 80000, "FA3110D", "CAISSE EXCEL W")

    def test_02c_a_contra_must_be_reconcilable_and_not_the_till(self):
        Channel = self.env['clearance.payment.channel']
        plain = self.env['account.account'].create({
            'code': 'W571999', 'name': "Pas lettrable",
            'account_type': 'asset_current'})
        with self.assertRaises(ValidationError):
            Channel.create({'name': "X1", 'journal_id': self.till.id,
                            'contra_account_id': plain.id})
        with self.assertRaises(ValidationError):
            Channel.create({'name': "X2", 'journal_id': self.till.id,
                            'contra_account_id': self.till.default_account_id.id})

    def test_02d_an_explicit_contra_on_the_row_wins(self):
        file = self._file(opened="2026-03-02")
        exp = self._load(file, 60000, "FA3110E", "10005 AFRILAND W",
                         migration_contra_account_id=self.transit.id)
        self.assertEqual(exp.settlement_move_id.line_ids.filtered(
            'credit').account_id, self.transit)

    # ------------------------------------------------------------------
    # 6.4 after go-live: the till itself, no transit
    # ------------------------------------------------------------------
    def _pay_live(self, exp):
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()

    def test_04_a_new_file_pays_cash_straight_from_the_till(self):
        file = self._file()
        self.assertFalse(file.legacy_relief, "a file opened after go-live")
        exp = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': "Manutention", 'amount': 45000,
            'vendor_id': self.vendor.id, 'journal_id': self.till.id})
        exp.action_submit()
        exp.action_approve()
        self._pay_live(exp)
        credit = exp.settlement_move_id.line_ids.filtered('credit')
        self.assertEqual(credit.account_id, self.till.default_account_id)
        self.assertFalse(self._balance(self.transit, file), "no transit")

    def test_04b_a_migrated_cost_paid_in_odoo_is_a_live_payment(self):
        file = self._file(opened="2026-03-02")
        exp = self._load(file, 30000, "FA3110F", "CAISSE SAGE W",
                         target='approved', vendor_id=self.vendor.id)
        self.assertEqual(exp.state, 'approved')
        self._pay_live(exp)
        credit = exp.settlement_move_id.line_ids.filtered('credit')
        self.assertEqual(credit.account_id, self.till.default_account_id,
                         "paid after go-live: the till, not the transit")

    # ------------------------------------------------------------------
    # 6.5 pre-cutoff: record only
    # ------------------------------------------------------------------
    def test_05_paid_on_or_before_the_cutoff_is_record_only(self):
        file = self._file(opened="2026-03-02")
        exp = self._load(file, 70000, "FA3110G", "10005 AFRILAND W",
                         paid_on="2026-08-31", vendor_id=self.vendor.id)
        self.assertEqual(exp.accounting, 'record_only')
        self.assertEqual(exp.state, 'settled')
        self.assertFalse(exp.accrual_move_id)
        self.assertFalse(exp.settlement_move_id)
        self.assertFalse(self.env['account.move'].search(
            [('logistics_file_id', '=', file.id)]))

    # ------------------------------------------------------------------
    # 6.6 a Migration Estimate
    # ------------------------------------------------------------------
    def test_06_a_migration_estimate_posts_against_the_suspense(self):
        file = self._file(opened="2026-03-02", name="2026IM0991")
        exp = self._load(file, 125000, "EST-01", None, paid_on="2026-08-15",
                         migration_estimate=True)
        self.assertEqual(exp.accounting, 'post', "an estimate was never in Sage")
        self.assertFalse(exp.accrual_move_id, "no supplier leg")
        move = exp.settlement_move_id
        self.assertEqual(move.journal_id, self.misc)
        self.assertEqual(move.date, date(2026, 8, 15))
        self.assertEqual(move.line_ids.filtered('debit').account_id, self.legacy_oop)
        self.assertEqual(move.line_ids.filtered('credit').account_id, self.suspense)
        for name in move.line_ids.mapped('name'):
            self.assertTrue(name.startswith("Migration Estimate"), name)
        self.assertTrue(move.ref.startswith("Migration Estimate"))

    def test_06b_the_estimate_is_matched_with_the_bank_statement(self):
        """The account is a payments in transit account (owner
        31/10/2026): the statement's payment, Dr transit / Cr bank, is
        matched against the estimate and the account nets to zero."""
        file = self._file(opened="2026-03-02", name="2026IM0992")
        exp = self._load(file, 60000, "EST-02", None, paid_on="2026-09-12",
                         migration_estimate=True)
        bank_account = self.bank.default_account_id
        statement = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.misc.id,
            'date': date(2026, 9, 14), 'ref': "Relevé AFB",
            'line_ids': [
                (0, 0, {'name': "Paiement", 'account_id': self.suspense.id,
                        'debit': 60000, 'credit': 0}),
                (0, 0, {'name': "Paiement", 'account_id': bank_account.id,
                        'debit': 0, 'credit': 60000})]})
        statement.action_post()
        lines = (exp.settlement_move_id.line_ids | statement.line_ids).filtered(
            lambda l: l.account_id == self.suspense)
        lines.reconcile()
        self.assertTrue(all(lines.mapped('reconciled')))
        self.assertEqual(self._balance(self.suspense), 0)

    def test_06c_the_estimates_account_must_be_a_transit_account(self):
        company = self.env.company
        loose = self.env['account.account'].create({
            'code': 'W471801', 'name': "Attente non lettrable",
            'account_type': 'asset_current', 'reconcile': False})
        with self.assertRaises(ValidationError):
            company.write({'clearance_migration_suspense_account_id': loose.id})
        with self.assertRaises(ValidationError):
            company.write({'clearance_migration_suspense_account_id':
                           self.till.default_account_id.id})

    # ------------------------------------------------------------------
    # the migration fields are the load's alone
    # ------------------------------------------------------------------
    def test_07_a_user_cannot_set_the_migration_fields(self):
        finance = self.env['res.users'].create({
            'name': "Finance contra", 'login': "finance.contra3110",
            'group_ids': [(6, 0, [
                self.env.ref('elite_clearance.group_clearance_finance').id])]})
        file = self._file(opened="2026-03-02")
        exp = self._load(file, 10000, "FA3110H", "10005 AFRILAND W",
                         target='approved')
        with self.assertRaises(UserError):
            exp.with_user(finance).write({'migration_estimate': True})
        with self.assertRaises(UserError):
            exp.with_user(finance).write(
                {'migration_contra_account_id': self.transit.id})
