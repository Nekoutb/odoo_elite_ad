# -*- coding: utf-8 -*-
"""Owner brief 26/10/2026: document reference series continuing TEESE.

One row per series under Configuration -> Reference Series; the last
reference used in TEESE typed there; the next document numbered last +
1 with the series' padding; a last reference below the highest already
in Odoo refused; the year in the prefix rolling over by itself.
"""
from datetime import date

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged

SERVICES = [('IM', "Import"), ('EX', "Export"), ('AI', "Import aerien"),
            ('ET', "Transit"), ('EXT', "Export transit"), ('TP', "Transport"),
            ('IA', "Import autre")]


@tagged('post_install', '-at_install')
class TestReferenceSeries(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        Account = env['account.account']
        cls.engaged = Account.create({
            'code': 'Q4716', 'name': "Debours engages",
            'account_type': 'asset_current', 'reconcile': True})
        cls.payable = Account.create({
            'code': 'Q401100', 'name': "Fournisseurs",
            'account_type': 'liability_payable', 'reconcile': True})
        cls.fee = Account.create({'code': 'Q706131', 'name': "HAD", 'account_type': 'income'})
        cls.under = Account.create({'code': 'Q658821', 'name': "Under", 'account_type': 'expense'})
        cls.over = Account.create({'code': 'Q758821', 'name': "Over", 'account_type': 'income'})
        cls.misc = env['account.journal'].create({
            'name': "JOD seq", 'type': 'general', 'code': 'QJOD'})
        cls.sale = env['account.journal'].create({
            'name': "Ventes seq", 'type': 'sale', 'code': 'QVTE'})
        cls.cash = env['account.journal'].create({
            'name': "Caisse seq", 'type': 'cash', 'code': 'QCSH'})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_commission_account_id': cls.fee.id,
            'clearance_service_fee_account_id': cls.fee.id,
            'clearance_oop_undercharge_account_id': cls.under.id,
            'clearance_oop_overcharge_account_id': cls.over.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_sale_journal_id': cls.sale.id,
        })
        cls.client = env['res.partner'].create({
            'name': "Client Seq", 'is_company': True,
            'street': "BP 7 Douala", 'email': "seq@test.cm",
            'vat': "M000000000007A", 'company_registry': "RC/DLA/2026/B/0007",
            'clearance_invoice_name': "CLIENT SEQ SA"})
        cls.vendor = env['res.partner'].create({
            'name': "Port Seq", 'is_company': True, 'supplier_rank': 1,
            'property_account_payable_id': cls.payable.id})
        cls.cat = env['logistics.expense.category'].create({
            'name': "Port seq", 'code': "Q-PRT"})
        Service = env['logistics.service.type']
        cls.services = {}
        for code, name in SERVICES:
            service = Service.search([('code', '=ilike', code)], limit=1)
            if not service:
                service = Service.create({'name': "%s seq" % name, 'code': code,
                                          'commission_rate': 0.0})
            cls.services[code] = service
        cls.gm = env['res.users'].create({
            'name': "GM Seq", 'login': "gm.seq@seq.test",
            'group_ids': [(6, 0, [env.ref(
                'elite_clearance.group_clearance_manager').id])]})
        cls.agent = env['res.users'].create({
            'name': "Ops Seq", 'login': "ops.seq@seq.test",
            'group_ids': [(6, 0, [env.ref(
                'elite_clearance.group_clearance_operations').id])]})
        cls.Series = env['clearance.reference.series']
        cls.Series.action_generate_missing()
        cls.year = date.today().year
        cls.yy = "%02d" % (cls.year % 100)

    # ------------------------------------------------------------------
    def _series(self, kind, code):
        row = self.Series.search([('kind', '=', kind), ('declarable', '=', True),
                                  ('service_type_id', '=', self.services[code].id),
                                  ('company_id', '=', self.env.company.id)])
        self.assertEqual(len(row), 1, "%s %s" % (kind, code))
        # the sequence moves outside the ORM's cache: read it afresh
        row.invalidate_recordset(['current_highest', 'next_reference'])
        return row

    def _file(self, code):
        file = self.env['logistics.file'].create({
            'partner_id': self.client.id,
            'service_type_id': self.services[code].id,
            'customs_regime': 'im4', 'transport_by_company': 'no', 'bl_awb_ref': "BLSEQ%s" % code,
            'client_reference': "REF-SEQ", 'supplier_name': "FOURNISSEUR",
            'goods_description': "Marchandises", 'cargo_value': 1000000.0,
            'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True})
        file.state = 'in_progress'
        return file

    def _billed(self, file):
        exp = self.env['logistics.expense'].create({
            'file_id': file.id, 'category_id': self.cat.id,
            'description': "Manutention", 'amount': 100000,
            'vendor_id': self.vendor.id, 'journal_id': self.cash.id})
        exp.action_submit()
        exp.action_approve()
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        file.customs_fee_amount = 30000
        file.action_close_operations()
        self.env['logistics.billing.wizard'].with_context(
            active_id=file.id).create({}).action_create_invoice()
        return file.invoice_id

    # ------------------------------------------------------------------
    def test_01_every_series_has_a_row_with_its_prefix_and_padding(self):
        for code, _name in SERVICES:
            for kind in ('file', 'billing', 'debit', 'credit'):
                row = self._series(kind, code)
                self.assertEqual(row.prefix, {
                    'file': "%d%s" % (self.year, code),
                    'billing': "EL%s%s" % (self.yy, code),
                    'debit': "EL%sND%s" % (self.yy, code),
                    'credit': "AV%s%s" % (self.yy, code)}[kind])
                self.assertEqual(row.padding, 4 if kind == 'file' else 3)
                self.assertTrue(row.sequence_id.use_date_range,
                                "a range per year: the counter restarts on 1 January")
        # generating again adds nothing
        count = self.Series.search_count([])
        self.Series.action_generate_missing()
        self.assertEqual(self.Series.search_count([]), count)

    def test_02_the_files_continue_from_the_last_teese_reference(self):
        rehearsal = {'IM': 639, 'EX': 146, 'AI': 82, 'ET': 60, 'EXT': 40, 'TP': 7}
        for code, last in rehearsal.items():
            row = self._series('file', code)
            row.last_reference = "%d%s%04d" % (self.year, code, last)
            self.assertEqual(row.next_reference, "%d%s%04d" % (self.year, code, last + 1))
        for code, last in rehearsal.items():
            file = self._file(code)
            self.assertEqual(file.name, "%d%s%04d" % (self.year, code, last + 1))
            self.assertEqual(self._series('file', code).current_highest, file.name)

    def test_03_invoices_credit_and_debit_notes_continue_with_their_padding(self):
        inv = self._series('billing', 'IM')
        inv.last_reference = "EL%sIM993" % self.yy
        self.assertEqual(inv.next_reference, "EL%sIM994" % self.yy)
        credit = self._series('credit', 'IM')
        credit.last_reference = "AV%sIM015" % self.yy
        self.assertEqual(credit.next_reference, "AV%sIM016" % self.yy)
        debit = self._series('debit', 'IM')
        debit.last_reference = "EL%sNDIM194" % self.yy
        self.assertEqual(debit.next_reference, "EL%sNDIM195" % self.yy)
        ia = self._series('credit', 'IA')
        ia.padding = 2
        ia.last_reference = "AV%sIA07" % self.yy
        self.assertEqual(ia.next_reference, "AV%sIA08" % self.yy)
        # the documents themselves
        file = self._file('IM')
        invoice = self._billed(file)
        self.assertEqual(invoice.name, "EL%sIM994" % self.yy, "3 digits, no leading zero group")
        invoice.action_post()
        had = invoice.invoice_line_ids.filtered(
            lambda l: l.clearance_service_kind == 'customs_fee')
        note = invoice._clearance_raise_credit_note(had, "test")
        self.assertEqual(note.name, "AV%sIM016" % self.yy)
        debit_note = self.env['account.move'].create({
            'move_type': 'out_invoice', 'document_type': 'debit_note',
            'journal_id': self.sale.id, 'partner_id': self.client.id,
            'logistics_file_id': file.id,
            'invoice_line_ids': [(0, 0, {'name': "Supplement", 'quantity': 1,
                                         'price_unit': 1000, 'tax_ids': [(5, 0, 0)]})]})
        self.assertEqual(debit_note.name, "EL%sNDIM195" % self.yy)
        self.assertEqual(self._series('billing', 'IM').current_highest, "EL%sIM994" % self.yy)
        self.assertEqual(self._series('credit', 'IM').current_highest, "AV%sIM016" % self.yy)
        self.assertEqual(self._series('debit', 'IM').current_highest, "EL%sNDIM195" % self.yy)
        # a lower-case TEESE reference still counts as the highest
        self.env['account.move'].with_context(clearance_migration=True).create({
            'move_type': 'out_invoice', 'journal_id': self.sale.id,
            'partner_id': self.client.id, 'logistics_file_id': file.id,
            'name': "EL%sim998" % self.yy, 'teese_ref': "EL%sim998" % self.yy,
            'invoice_date': date.today(), 'invoice_date_due': date.today(),
            'invoice_line_ids': [(0, 0, {'name': "Teese", 'quantity': 1,
                                         'price_unit': 10, 'tax_ids': [(5, 0, 0)],
                                         'clearance_category': 'debours'})]})
        self.assertEqual(self._series('billing', 'IM').current_highest, "EL%sIM998" % self.yy)

    def test_04_a_last_reference_below_the_highest_is_refused(self):
        row = self._series('file', 'EX')
        row.last_reference = "%dEX0146" % self.year
        file = self._file('EX')
        self.assertEqual(file.name, "%dEX0147" % self.year)
        with self.assertRaises(ValidationError):
            row.last_reference = "%dEX0100" % self.year
        with self.assertRaises(UserError):
            row.last_reference = "EL%sEX100" % self.yy
        row.last_reference = "%dEX0147" % self.year
        self.assertEqual(row.next_reference, "%dEX0148" % self.year)
        row.last_reference = "%dEX0200" % self.year
        self.assertEqual(self._file('EX').name, "%dEX0201" % self.year)

    def test_05_the_year_rolls_over_by_itself(self):
        File = self.env['logistics.file']
        self._series('file', 'TP').last_reference = "%dTP0007" % self.year
        self._series('billing', 'TP').last_reference = "EL%sTP011" % self.yy
        next_year = self.year + 1
        when = date(next_year, 1, 5)
        tp = self.services['TP']
        self.assertEqual(
            File.with_context(ir_sequence_date=when)._next_reference(
                'file', tp, self.env.company),
            "%dTP0001" % next_year)
        self.assertEqual(
            File.with_context(ir_sequence_date=when)._next_reference(
                'billing', tp, self.env.company),
            "EL%02dTP001" % (next_year % 100))
        # and this year's counter is where it was
        self.assertEqual(self._series('file', 'TP').next_reference,
                         "%dTP0008" % self.year)

    def test_07_a_loaded_reference_is_skipped_without_anybody_setting_the_series(self):
        """Staging, 26/10/2026: the TEESE load took 2026IM0001-0639 and the
        first new file was refused as a duplicate. The series now skips
        past what exists."""
        loaded = self.env['logistics.file'].with_context(
            clearance_migration=True, skip_checklist=True).create({
                'name': "%dET0005" % self.year, 'teese_ref': "%dET0005" % self.year,
                'partner_id': self.client.id,
                'service_type_id': self.services['ET'].id,
                'date_opened': "%d-03-01" % self.year})
        self.assertEqual(loaded.name, "%dET0005" % self.year)
        self.assertEqual(self._series('file', 'ET').next_reference,
                         "%dET0001" % self.year, "nobody set the series")
        first = self._file('ET')
        self.assertEqual(first.name, "%dET0006" % self.year,
                         "past the loaded one, no duplicate")
        self.assertEqual(self._file('ET').name, "%dET0007" % self.year)
        # the same for an invoice loaded under its TEESE number
        self.env['account.move'].with_context(clearance_migration=True).create({
            'move_type': 'out_invoice', 'journal_id': self.sale.id,
            'partner_id': self.client.id, 'logistics_file_id': loaded.id,
            'name': "EL%sET003" % self.yy, 'teese_ref': "EL%sET003" % self.yy,
            'invoice_date': date.today(), 'invoice_date_due': date.today(),
            'invoice_line_ids': [(0, 0, {'name': "Teese", 'quantity': 1,
                                         'price_unit': 10, 'tax_ids': [(5, 0, 0)],
                                         'clearance_category': 'debours'})]})
        invoice = self._billed(first)
        self.assertEqual(invoice.name, "EL%sET004" % self.yy)

    def test_06_the_general_manager_sets_the_series_an_agent_does_not(self):
        row = self._series('file', 'AI')
        row.with_user(self.gm).write({'last_reference': "%dAI0082" % self.year})
        self.assertEqual(row.next_reference, "%dAI0083" % self.year)
        with self.assertRaises(AccessError):
            row.with_user(self.agent).write({'last_reference': "%dAI0090" % self.year})
        with self.assertRaises(AccessError):
            self.Series.with_user(self.agent).search([])
