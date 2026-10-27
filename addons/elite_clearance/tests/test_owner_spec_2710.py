# -*- coding: utf-8 -*-
"""Owner 27/10/2026: non-declarable customers and journals.

- A customer ticked Non Declarable: every line of every entry linked
  to them (invoice, VAT, receivable, credit note, payment, the
  disbursement recognition and settlement of their file) carries the
  Non Declarable tick in the journal items.
- A journal chosen in Settings: every line of every entry in it is
  ticked, whoever the partner, clearance or not.
- Their files and invoices keep the same structure of number on their
  own series from 0001, without disturbing the ordinary count.
"""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from .holding import give_holding_account


@tagged('post_install', '-at_install')
class TestNonDeclarable(TransactionCase):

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
        cls.engaged = account('Y4716', "Debours engages", 'asset_current', True)
        cls.payable = account('Y401100', "Fournisseurs", 'liability_payable', True)
        cls.fee = account('Y706131', "HAD", 'income')
        cls.under = account('Y658821', "Under", 'expense')
        cls.over = account('Y758821', "Over", 'income')
        cls.misc = env['account.journal'].create({
            'name': "JOD nd", 'type': 'general', 'code': 'YJOD'})
        cls.sale = env['account.journal'].create({
            'name': "Ventes nd", 'type': 'sale', 'code': 'YVTE'})
        cls.cash = env['account.journal'].create({
            'name': "Caisse principale nd", 'type': 'cash', 'code': 'YCSH'})
        cls.cash2 = env['account.journal'].create({
            'name': "Caisse secondaire nd", 'type': 'cash', 'code': 'YCS2'})
        cls.bank = env['account.journal'].create({
            'name': "Banque nd", 'type': 'bank', 'code': 'YBNK'})
        give_holding_account(cls.bank)
        cls.tax = env['account.tax'].create({
            'name': "TVA 19.25 nd", 'amount': 19.25, 'type_tax_use': 'sale'})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_commission_account_id': cls.fee.id,
            'clearance_service_fee_account_id': cls.fee.id,
            'clearance_oop_undercharge_account_id': cls.under.id,
            'clearance_oop_overcharge_account_id': cls.over.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_sale_journal_id': cls.sale.id,
            'clearance_service_tax_ids': [(6, 0, [cls.tax.id])],
            'clearance_non_declarable_journal_ids': [(6, 0, [cls.cash2.id])],
        })
        record = {'is_company': True, 'street': "BP 27 Douala",
                  'email': "nd@test.cm", 'vat': "M000000000027A",
                  'company_registry': "RC/DLA/2026/B/0027",
                  'clearance_invoice_name': "CLIENT ND SA"}
        cls.plain = env['res.partner'].create(dict(record, name="Client Plain ND"))
        cls.hidden = env['res.partner'].create(dict(
            record, name="Client Hidden ND", clearance_non_declarable=True,
            clearance_invoice_name="CLIENT HIDDEN SA"))
        cls.vendor = env['res.partner'].create({
            'name': "Port ND", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.cat = env['logistics.expense.category'].create({
            'name': "Port nd", 'code': "Y-PRT", 'justification': 'non_justifiable'})
        cls.service = env['logistics.service.type'].create({
            'name': "Import nd", 'code': "YIM", 'commission_rate': 2.0})
        cls.year = date.today().year
        cls.yy = "%02d" % (cls.year % 100)

    # ------------------------------------------------------------------
    def _file(self, partner):
        file = self.env['logistics.file'].create({
            'partner_id': partner.id, 'service_type_id': self.service.id,
            'customs_regime': 'im4', 'bl_awb_ref': "BLND%d" % partner.id,
            'client_reference': "REF-ND", 'supplier_name': "FOURNISSEUR",
            'goods_description': "Marchandises", 'cargo_value': 1000000.0,
            'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True})
        file.state = 'in_progress'
        return file

    def _paid(self, file, amount, journal=None):
        exp = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': "Manutention", 'amount': amount,
            'vendor_id': self.vendor.id, 'journal_id': (journal or self.cash).id})
        exp.action_submit()
        exp.action_approve()
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        return exp

    def _billed(self, file):
        self._paid(file, 100000)
        file.customs_fee_amount = 30000
        file.action_close_operations()
        self.env['logistics.billing.wizard'].with_context(
            active_id=file.id).create({}).action_create_invoice()
        invoice = file.invoice_id
        invoice.action_post()
        return invoice

    # ------------------------------------------------------------------
    def test_01_a_non_declarable_customers_entries_are_all_ticked(self):
        file = self._file(self.hidden)
        exp = self._paid(file, 100000)
        for move in (exp.accrual_move_id, exp.settlement_move_id):
            self.assertTrue(move.non_declarable, move.ref)
            self.assertTrue(all(move.line_ids.mapped('non_declarable')),
                            "every line of the entry, the vendor's leg too")
        invoice = self._billed(file)
        self.assertTrue(invoice.non_declarable)
        lines = invoice.line_ids
        self.assertTrue(lines.filtered(lambda l: l.tax_line_id), "there is VAT")
        self.assertTrue(all(lines.mapped('non_declarable')),
                        "invoice lines, VAT lines, receivable lines")
        # the payment
        payment = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer',
            'partner_id': self.hidden.id, 'amount': 50000,
            'journal_id': self.bank.id})
        payment.action_post()
        self.assertTrue(all(payment.move_id.line_ids.mapped('non_declarable')))
        # the credit note
        had = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'customs_fee')
        credit = invoice._clearance_raise_credit_note(had, "test")
        self.assertTrue(credit.non_declarable)
        self.assertTrue(all(credit.line_ids.mapped('non_declarable')))
        # the general ledger reads them apart
        Line = self.env['account.move.line']
        nd = Line.search([('non_declarable', '=', True), ('company_id', '=', self.env.company.id)])
        self.assertIn(invoice.line_ids[0], nd)

    def test_02_a_declarable_customer_is_not_ticked_unless_the_journal_is(self):
        file = self._file(self.plain)
        exp = self._paid(file, 100000)
        self.assertFalse(exp.settlement_move_id.non_declarable)
        self.assertFalse(any(exp.settlement_move_id.line_ids.mapped('non_declarable')))
        invoice = self._billed(file)
        self.assertFalse(invoice.non_declarable)
        self.assertFalse(any(invoice.line_ids.mapped('non_declarable')))
        # the same customer paid from the secondary till: ticked, because
        # the journal is - clearance or not
        second = self._file(self.plain)
        exp2 = self._paid(second, 20000, journal=self.cash2)
        self.assertTrue(exp2.settlement_move_id.non_declarable)
        self.assertTrue(all(exp2.settlement_move_id.line_ids.mapped('non_declarable')))
        entry = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.cash2.id,
            'line_ids': [
                (0, 0, {'account_id': self.cash2.default_account_id.id,
                        'partner_id': self.plain.id, 'debit': 1000, 'credit': 0}),
                (0, 0, {'account_id': self.fee.id, 'partner_id': self.plain.id,
                        'debit': 0, 'credit': 1000})]})
        entry.action_post()
        self.assertTrue(entry.non_declarable, "any entry in that journal")
        self.assertTrue(all(entry.line_ids.mapped('non_declarable')))
        # untick the journal: the entries follow
        self.env.company.clearance_non_declarable_journal_ids = [(5, 0, 0)]
        self.assertFalse(entry.non_declarable)
        self.assertFalse(any(entry.line_ids.mapped('non_declarable')))

    def test_03_ticking_a_customer_later_ticks_their_entries(self):
        file = self._file(self.plain)
        invoice = self._billed(file)
        self.assertFalse(invoice.non_declarable)
        self.plain.clearance_non_declarable = True
        self.assertTrue(invoice.non_declarable)
        self.assertTrue(all(invoice.line_ids.mapped('non_declarable')))
        self.plain.clearance_non_declarable = False
        self.assertFalse(invoice.non_declarable)

    def test_04_their_numbers_keep_the_structure_on_their_own_count(self):
        first = self._file(self.plain)
        hidden = self._file(self.hidden)
        second = self._file(self.plain)
        code = self.service.code
        self.assertTrue(first.name.startswith("%d%s" % (self.year, code)), first.name)
        self.assertEqual(hidden.name, "%dN%s0001" % (self.year, code),
                         "same structure, the N after the year, its own count")
        self.assertEqual(int(second.name[-4:]), int(first.name[-4:]) + 1,
                         "the ordinary count is not disturbed")
        self.assertEqual(hidden.partner_disclosure, 'undisclosed')
        invoice = self._billed(hidden)
        self.assertEqual(invoice.name, "EL%sN%s001" % (self.yy, code))
        had = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'customs_fee')
        credit = invoice._clearance_raise_credit_note(had, "test")
        self.assertEqual(credit.name, "AV%sN%s001" % (self.yy, code))
        # the series screen shows the non-declarable rows
        Series = self.env['clearance.reference.series']
        rows = Series.search([('service_type_id', '=', self.service.id),
                              ('declarable', '=', False)])
        self.assertEqual(set(rows.mapped('kind')), {'file', 'billing', 'credit'})
        self.assertIn("non-declarable", rows[0].display_name)
        self.assertEqual(self._file(self.hidden).name, "%dN%s0002" % (self.year, code))

    def test_05_an_administrator_brings_the_document_like_anybody(self):
        """Owner 27/10/2026: a Frais de BL was submitted without its
        document - by the administrator, whom the gate exempted."""
        justifiable = self.env['logistics.expense.category'].create({
            'name': "Frais de BL nd", 'code': "Y-BL", 'justification': 'justifiable'})
        file = self._file(self.plain)
        admin = self.env.ref('base.user_admin')
        exp = self.env['logistics.expense'].with_user(admin).create({
            'file_id': file.id, 'category_id': justifiable.id,
            'description': "BL", 'amount': 25000, 'vendor_id': self.vendor.id})
        with self.assertRaises(UserError):
            exp.action_submit()
        self.env['ir.attachment'].with_user(admin).create({
            'name': "devis.pdf", 'res_model': 'logistics.expense',
            'res_id': exp.id, 'raw': b"quote"})
        exp.invalidate_recordset()
        exp.action_submit()
        self.assertEqual(exp.state, 'submitted')

    # ------------------------------------------------------------------
    def _user(self, name, group):
        return self.env['res.users'].create({
            'name': name, 'login': name.lower().replace(' ', '.') + "@nd.test",
            'group_ids': [(6, 0, [self.env.ref(
                'elite_clearance.group_clearance_' + group).id])]})

    def test_06_a_debours_urgent_is_its_requesters_task_until_converted(self):
        """Owner 27/10/2026: converting a Débours urgent to its proper
        category is a blocking point for the billing, so it sits under
        My Tasks - the requester's, who brings the document."""
        urgent = self.env['logistics.expense.category'].create({
            'name': "Débours urgent nd", 'code': "Y-URG",
            'justification': 'justifiable', 'is_urgent': True})
        proper = self.env['logistics.expense.category'].create({
            'name': "Frais de BL nd2", 'code': "Y-BL2",
            'justification': 'justifiable'})
        requester = self._user("Ops Agent ND", 'operations')
        colleague = self._user("Ops Colleague ND", 'operations')
        file = self._file(self.plain)
        exp = self.env['logistics.expense'].with_user(requester).create({
            'file_id': file.id, 'category_id': urgent.id,
            'description': "BL urgent", 'amount': 25000,
            'vendor_id': self.vendor.id})
        exp.with_user(requester).action_submit()   # no document asked yet
        Task = self.env['clearance.task']
        row = [('kind', '=', 'urgent_convert'), ('res_id', '=', exp.id)]
        task = Task.with_user(requester).search(row)
        self.assertTrue(task, "the requester's task")
        self.assertEqual(task.kind_label, "Convert a Débours urgent")
        self.assertEqual(task.file_id, file)
        self.assertFalse(Task.with_user(colleague).search(row),
                         "one person's, not the department's")
        with self.assertRaises(UserError, msg="no document, no conversion"):
            exp.with_user(requester).write({'category_id': proper.id})
        self.env['ir.attachment'].with_user(requester).create({
            'name': "devis.pdf", 'res_model': 'logistics.expense',
            'res_id': exp.id, 'raw': b"quote"})
        exp.invalidate_recordset()
        exp.with_user(requester).write({'category_id': proper.id})
        self.assertFalse(Task.with_user(requester).search(row),
                         "converted: the task is done")

    def test_07_an_issued_invoice_is_the_billing_agents_to_confirm(self):
        """Owner 27/10/2026: the invoices pending confirmation sit under
        the Billing Agent's My Tasks as "Confirm invoices"."""
        biller = self._user("Billing Agent ND", 'billing')
        ops = self._user("Ops Agent ND2", 'operations')
        file = self._file(self.plain)
        self._paid(file, 100000)
        file.customs_fee_amount = 30000
        file.action_close_operations()
        self.env['logistics.billing.wizard'].with_context(
            active_id=file.id).create({}).action_create_invoice()
        invoice = file.invoice_id
        self.assertEqual(invoice.state, 'draft', "issued, not confirmed")
        Task = self.env['clearance.task']
        row = [('kind', '=', 'invoice_confirm'), ('res_id', '=', invoice.id)]
        task = Task.with_user(biller).search(row)
        self.assertTrue(task, "in the Billing Agent's tasks")
        self.assertEqual(task.kind_label, "Confirm invoices")
        self.assertEqual(task.name, invoice.name)
        self.assertEqual(task.file_id, file)
        self.assertEqual(task.amount, invoice.amount_total)
        action = task.action_open()
        self.assertEqual((action['res_model'], action['res_id']),
                         ('account.move', invoice.id))
        self.assertFalse(Task.with_user(ops).search(row),
                         "not Operations' task")
        invoice.action_post()
        self.assertFalse(Task.with_user(biller).search(row),
                         "confirmed: the task is done")
