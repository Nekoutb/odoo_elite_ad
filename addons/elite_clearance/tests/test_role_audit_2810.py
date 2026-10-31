"""The owner's answers to the role audit of 28/10/2026, one test each.

The walk-through (test_role_walkthrough) proves every role can still do
its own work after these changes; this proves each hole is closed. The
people and the configuration are the walk-through's, invented.
"""

import importlib.util
import os

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from . import test_role_walkthrough as walk

# AccessError and ValidationError are UserErrors: one class catches all
REFUSED = UserError


@tagged('post_install', '-at_install')
class TestRoleAudit2810(walk.TestRoleWalkthrough):

    # the walk itself runs in its own class
    test_01_one_file_start_to_finish = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.urgent_cat = cls.env['logistics.expense.category'].create({
            'name': "Debours urgent W", 'code': "W-URG",
            'justification': 'justifiable', 'is_urgent': True})
        cls.both_heads = cls.env['res.users'].create({
            'name': "Walk Two Heads", 'login': "two.heads@walk.test",
            'group_ids': [(6, 0, [
                cls.env.ref('elite_clearance.group_clearance_ops_manager').id,
                cls.env.ref('elite_clearance.group_clearance_customer_service_manager').id])]})

    # ------------------------------------------------------------ helpers
    def _file(self, state='in_progress', **extra):
        vals = {
            'partner_id': self.client.id, 'service_type_id': self.service.id,
            'customs_regime': 'im4', 'transport_by_company': 'no',
            'bl_awb_ref': "AUDITBL0001", 'goods_description': "CARREAUX",
            'cargo_value': 1000000.0,
            'cargo_value_currency_id': self.env.company.currency_id.id,
            'shipment_type': 'container', 'importer_name': "WALK IMPORTS",
            'incoterm_id': self.incoterm.id, 'port_id': self.port.id,
            'container_count': 1, 'container_type': "40",
            'package_count': 10, 'weight_kg': 1000.0}
        vals.update(extra)
        file = self.env['logistics.file'].create(vals)
        if state != 'draft':
            file.document_ids.write({'received': True})
            file.action_request_opening()
            file.action_approve_opening()
        return file

    def _expense(self, file, user=None, **vals):
        base = {'file_id': file.id, 'category_id': self.port_cat.id,
                'description': "Manutention", 'amount': 50000,
                'vendor_id': self.terminal.id, 'journal_id': self.bank.id}
        base.update(vals)
        Expense = self.env['logistics.expense']
        if user:
            Expense = Expense.with_user(user)
        exp = Expense.create(base)
        if user:
            # a justifiable cost is requested with its document
            self.attach(exp, user, "devis.pdf")
        return self.env['logistics.expense'].browse(exp.id)

    # ------------------------------------------------------------ item 1
    def test_item01_transport_answer(self):
        file = self._file()
        file.transport_by_company = False
        # an in-progress file with no answer still saves - its buttons work
        Form(file.with_user(self.csm)).save()
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            'migrations', '19.0.67.0.0', 'post-migrate.py')
        spec = importlib.util.spec_from_file_location('audit_migration', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.env.flush_all()
        module.migrate(self.env.cr, '19.0.66.0.0')
        file.invalidate_recordset()
        self.assertEqual(file.transport_by_company, 'no')

    # ------------------------------------------------------------ item 2
    def test_item02_urgent_converted_by_requester(self):
        file = self._file()
        exp = self._expense(file, self.ops, category_id=self.urgent_cat.id)
        exp.with_user(self.ops).action_submit()
        exp.with_user(self.opsm).action_approve()
        self.assertTrue(exp.with_user(self.ops).can_convert_urgent)
        self.assertFalse(exp.with_user(self.tr).can_convert_urgent)
        with self.assertRaises(REFUSED):
            exp.with_user(self.tr).write({'category_id': self.port_cat.id})
        self.attach(exp, self.ops, "facture.pdf", clearance_kind='request')
        f = Form(exp.with_user(self.ops))
        f.category_id = self.port_cat
        f.save()
        self.assertEqual(exp.category_id, self.port_cat)

    # ------------------------------------------------------------ item 3
    def test_item03_gm_refuses_undercharge(self):
        file = self._file()
        file.write({'recharge_state': 'ops_approved'})
        with self.assertRaises(UserError):
            file.with_user(self.opsm).action_refuse_recharge()
        file.with_user(self.gm).action_refuse_recharge()
        self.assertEqual(file.recharge_state, 'refused')

    # ------------------------------------------------------------ item 6
    def test_item06_menus(self):
        Menu = self.env['ir.ui.menu']

        def sees(user, xmlid):
            menu = self.env.ref('elite_clearance.' + xmlid)
            return menu.id in Menu.with_user(user)._visible_menu_ids()
        self.assertTrue(sees(self.cs, 'menu_clearance_customers'))
        self.assertTrue(sees(self.cs, 'menu_clearance_cargo_currencies'))
        self.assertFalse(sees(self.cs, 'menu_clearance_service_type'))
        self.assertFalse(sees(self.cs, 'menu_clearance_settings'))
        self.assertTrue(sees(self.fin, 'menu_clearance_invoices'))
        self.assertFalse(sees(self.fin, 'menu_clearance_billing_templates'))
        self.assertFalse(sees(self.gm, 'menu_clearance_billing_templates'))
        self.assertTrue(sees(self.bill, 'menu_clearance_billing_templates'))

    # ------------------------------------------------------------ item 7
    def test_item07_no_close_with_transport_in_flight(self):
        file = self._file(transport_by_company='yes')
        req = self.env['logistics.transport.request'].create({
            'file_id': file.id, 'category_id': self.transport_cat.id,
            'object_description': "1 x 40", 'delivery_location': "Bonaberi"})
        with self.assertRaisesRegex(UserError, req.name):
            file.with_user(self.opsm).action_close_operations()
        req.action_cancel()
        file.with_user(self.opsm).action_close_operations()
        self.assertEqual(file.state, 'ops_closed')

    # ------------------------------------------------------------ item 9
    def test_item09_files_list_unfiltered(self):
        action = self.env.ref('elite_clearance.action_logistics_file')
        self.assertNotIn('my_files', action.context or "")

    # ------------------------------------------------------------ item 10
    def test_item10_workflow_fields_not_written_directly(self):
        file = self._file()
        exp = self._expense(file, self.ops)
        exp.with_user(self.ops).action_submit()
        with self.assertRaises(UserError):
            file.with_user(self.opsm).write({'state': 'ops_closed'})
        with self.assertRaises(UserError):
            exp.with_user(self.ops).write({'state': 'approved'})
        with self.assertRaises(UserError):
            exp.with_user(self.opsm).write({'approved_by_id': self.opsm.id})
        with self.assertRaises(UserError):
            self.env['logistics.expense'].with_user(self.ops).create({
                'file_id': file.id, 'category_id': self.port_cat.id,
                'description': "x", 'amount': 1, 'vendor_id': self.terminal.id,
                'state': 'settled'})
        # the button still does it
        exp.with_user(self.opsm).action_approve()
        self.assertEqual(exp.state, 'approved')
        with self.assertRaises(UserError):
            exp.with_user(self.opsm).write({'amount': 1})

    # ------------------------------------------------------------ item 11
    def test_item11_context_switches_for_the_system_only(self):
        file = self._file()
        exp = self._expense(file, state='settlement_approved',
                            payment_mode='electronic')
        self.attach(exp, self.env.user, "preuve.pdf", clearance_kind='payment')
        with self.assertRaises(UserError):
            exp.with_user(self.fin).with_context(clearance_reassign=True).action_settle()
        with self.assertRaises(UserError):
            file.with_user(self.fin).action_migration_finalize()

    # ------------------------------------------------------------ item 13
    def test_item13_checklist_and_opening_parameters(self):
        file = self._file()
        line = file.document_ids[:1]
        with self.assertRaises(UserError):
            line.with_user(self.cs).unlink()
        with self.assertRaises(UserError):
            line.with_user(self.cs).write({'is_mandatory': not line.is_mandatory})
        with self.assertRaises(UserError):
            file.with_user(self.ops).write({'cargo_value': 1.0})
        with self.assertRaises(UserError):
            file.with_user(self.gm).write({'partner_id': self.terminal.id})
        self.assertFalse(file.with_user(self.ops).can_edit_opening)
        file.with_user(self.cs).write({'cargo_value': 2000000.0})
        file.with_user(self.bill).write({'goods_description': "CARREAUX 60x60"})
        self.assertTrue(file.with_user(self.bill).can_edit_opening)
        # Operations still saves the file's own fields on the form
        f = Form(file.with_user(self.ops))
        f.customs_declaration_ref = "L-0001"
        f.save()

    # ------------------------------------------------------------ item 14
    def test_item14_quotations_frozen_and_never_empty(self):
        file = self._file(transport_by_company='yes')
        Req = self.env['logistics.transport.request'].with_user(self.lg)
        req = Req.create({'file_id': file.id, 'category_id': self.transport_cat.id,
                          'object_description': "1 x 40",
                          'delivery_location': "Bonaberi"})
        Quote = self.env['logistics.transport.quotation'].with_user(self.lg)
        good = Quote.create({'request_id': req.id, 'vendor_id': self.carrier_a.id,
                             'transport_amount': 100000})
        empty = Quote.create({'request_id': req.id, 'vendor_id': self.carrier_b.id,
                              'transport_amount': 0})
        for q in good | empty:
            self.attach(q, self.lg, "offre.pdf")
        with self.assertRaisesRegex(UserError, "nothing"):
            req.with_user(self.lg).action_submit()
        empty.with_user(self.lg).unlink()
        req.with_user(self.lg).action_submit()
        with self.assertRaises(UserError):
            good.with_user(self.lg).write({'transport_amount': 90000})
        with self.assertRaises(UserError):
            Quote.create({'request_id': req.id, 'vendor_id': self.carrier_b.id,
                          'transport_amount': 80000})
        with self.assertRaises(UserError):
            good.attachment_ids.with_user(self.lg).unlink()

    # ------------------------------------------------------------ item 15
    def test_item15_no_paper_voucher_documents_stay(self):
        file = self._file()
        exp = self._expense(file, state='settled', payment_mode='electronic',
                            date_settled=fields.Datetime.now())
        evidence = self.attach(exp, self.env.user, "preuve.pdf", clearance_kind='payment')
        with self.assertRaises(UserError):
            self.attach(exp, self.cashier, "bon signe.pdf", clearance_kind='signed')
        with self.assertRaises(UserError):
            evidence.with_user(self.tres).unlink()
        with self.assertRaises(UserError):
            evidence.with_user(self.tres).write({'datas': walk.PDF})

    # ------------------------------------------------------------ item 16
    def test_item16_payee_frozen_once_signed(self):
        file = self._file()
        exp = self._expense(file, state='approved')
        exp.with_user(self.fin).write({'vendor_id': self.carrier_a.id})
        exp.write({'state': 'settlement_approved'})
        with self.assertRaises(UserError):
            exp.with_user(self.fin).write({'vendor_id': self.terminal.id})
        exp.write({'state': 'settled'})
        with self.assertRaises(UserError):
            exp.with_user(self.fin).write({'journal_id': self.cash.id})

    # ------------------------------------------------------------ item 17
    def test_item17_cancelled_stays_cancelled(self):
        file = self._file()
        exp = self._expense(file, self.ops)
        exp.with_user(self.ops).action_submit()
        exp.with_user(self.opsm).action_refuse()
        self.assertEqual(exp.state, 'cancel')
        with self.assertRaises(UserError):
            exp.with_user(self.ops).action_reset_to_draft()
        with self.assertRaises(UserError):
            exp.with_user(self.ops).unlink()
        with self.assertRaises(UserError):
            exp.unlink()
        # a submitted one is taken back by its requester only
        other = self._expense(file, self.ops)
        other.with_user(self.ops).action_submit()
        with self.assertRaises(UserError):
            other.with_user(self.cs).action_reset_to_draft()
        other.with_user(self.ops).action_reset_to_draft()
        self.assertEqual(other.state, 'draft')

    # ------------------------------------------------------------ item 18
    def test_item18_nobody_approves_their_own(self):
        file = self._file()
        exp = self._expense(file, self.opsm)
        self.assertTrue(exp.head_keyed, "keyed by the Head of Ops for Operations")
        exp.with_user(self.opsm).action_submit()
        with self.assertRaises(UserError):
            exp.with_user(self.opsm).action_approve()
        self.assertTrue(self.queued(self.gm, 'expense_approve', exp))
        self.assertFalse(self.queued(self.opsm, 'expense_approve', exp))
        exp.with_user(self.gm).action_approve()
        self.assertEqual(exp.state, 'approved')
        # the Head of Finance never signs their own preparation
        exp.with_user(self.finm).action_submit_settlement()
        with self.assertRaises(UserError):
            exp.with_user(self.finm).action_approve_settlement()
        # one person, two transport signatures: refused
        tfile = self._file(transport_by_company='yes')
        req = self.env['logistics.transport.request'].with_user(self.lg).create({
            'file_id': tfile.id, 'category_id': self.transport_cat.id,
            'object_description': "1 x 40", 'delivery_location': "Bonaberi"})
        q = self.env['logistics.transport.quotation'].with_user(self.lg).create({
            'request_id': req.id, 'vendor_id': self.carrier_a.id,
            'transport_amount': 100000})
        self.attach(q, self.lg, "offre.pdf")
        req.with_user(self.lg).action_submit()
        req.with_user(self.both_heads).action_approve_ops()
        with self.assertRaises(UserError):
            req.with_user(self.both_heads).action_approve_cs()
        # nor the opening one asked for
        draft = self._file(state='draft')
        draft.document_ids.write({'received': True})
        draft.with_user(self.csm).action_request_opening()
        with self.assertRaises(UserError):
            draft.with_user(self.csm).action_approve_opening()

    # ------------------------------------------------------------ item 19
    def test_item19_no_vendor_bill_no_payment(self):
        for user in (self.bill, self.fin):
            with self.assertRaises(UserError):
                self.env['account.move'].with_user(user).create({
                    'move_type': 'in_invoice', 'partner_id': self.terminal.id,
                    'invoice_date': fields.Date.today()})
            with self.assertRaises(UserError):
                self.env['account.payment'].with_user(user).create({
                    'payment_type': 'outbound', 'partner_type': 'supplier',
                    'partner_id': self.terminal.id, 'amount': 1000,
                    'journal_id': self.bank.id})

    # ------------------------------------------------------------ item 20
    def test_item20_drafts_are_customer_services(self):
        draft = self._file(state='draft')
        File = self.env['logistics.file']
        for user in (self.ops, self.tr, self.lg, self.fin, self.bill, self.gm):
            self.assertFalse(File.with_user(user).search([('id', '=', draft.id)]),
                             "%s sees a draft" % user.name)
        self.assertTrue(File.with_user(self.cs).search([('id', '=', draft.id)]))
        self.assertTrue(File.with_user(self.csm).search([('id', '=', draft.id)]))
        with self.assertRaises(REFUSED):
            draft.with_user(self.ops).action_request_opening()
        started = self._file()
        self.assertTrue(File.with_user(self.ops).search([('id', '=', started.id)]))

    # ------------------------------------------------------------ item 21
    def test_item21_transport_is_logistics(self):
        file = self._file(transport_by_company='yes')
        for user in (self.fin, self.bill, self.gm, self.ops):
            with self.assertRaises(REFUSED):
                self.env['logistics.transport.request'].with_user(user).create({
                    'file_id': file.id, 'category_id': self.transport_cat.id,
                    'object_description': "1 x 40", 'delivery_location': "Bonaberi"})
        self.env['logistics.transport.request'].with_user(self.lgm).create({
            'file_id': file.id, 'category_id': self.transport_cat.id,
            'object_description': "1 x 40", 'delivery_location': "Bonaberi"})

    # ------------------------------------------------------------ item 24
    def test_item24_dialog_carries_documents_to_transport(self):
        file = self._file(transport_by_company='yes')
        ctx = file.with_user(self.lg).action_add_expense()['context']
        f = Form(self.env['logistics.expense.capture.wizard'].with_user(self.lg)
                 .with_context(**ctx))
        f.category_id = self.transport_cat
        wizard = f.save()
        doc = self.attach(wizard, self.lg, "devis transport.pdf")
        action = wizard.action_open_transport()
        req = self.env['logistics.transport.request'].browse(action['res_id'])
        self.assertEqual(req.file_id, file)
        self.assertEqual(req.category_id, self.transport_cat)
        self.assertEqual(req.originating_team, 'logistics')
        self.assertIn(doc, req.attachment_ids)

    # ------------------------------------------------------------ item 25
    def test_item25_payment_proof_is_not_a_receipt(self):
        file = self._file()
        exp = self._expense(file, state='settled', payment_mode='advance',
                            vendor_id=False, employee_id=self.tr.employee_id.id,
                            category_id=self.transit_cat.id, journal_id=self.cash.id,
                            date_settled=fields.Datetime.now())
        self.attach(exp, self.env.user, "virement.pdf", clearance_kind='payment')
        with self.assertRaises(UserError):
            exp.with_user(self.tr).action_submit_justification()
        self.attach(exp, self.tr, "recu.pdf")
        exp.with_user(self.tr).action_submit_justification()
        self.assertEqual(exp.state, 'justification_submitted')

    # ------------------------------------------------------------ item 22
    def test_item22_named_approver_gets_task_and_button(self):
        company = self.env.company
        named_group = self.env.ref('elite_clearance.group_clearance_named_approver')
        company.clearance_ops_close_approver_ids = [(6, 0, self.tr.ids)]
        self.assertIn(self.tr, named_group.user_ids)
        file = self._file()
        # the task and the button go to the person named, not to the group
        # the list replaces
        self.assertTrue(self.queued(self.tr, 'ops_close', file))
        self.assertFalse(self.queued(self.opsm, 'ops_close', file))
        self.assertIn(',ops_close,', file.with_user(self.tr).clearance_approvals)
        self.assertNotIn(',ops_close,', file.with_user(self.opsm).clearance_approvals)
        self.assertIn('action_close_operations',
                      file.with_user(self.tr).get_view(view_type='form')['arch'])
        file.with_user(self.tr).action_close_operations()
        self.assertEqual(file.state, 'ops_closed')
        # off the list, off the marker
        company.clearance_ops_close_approver_ids = [(5, 0, 0)]
        self.assertNotIn(self.tr, named_group.user_ids)

    def test_item18b_the_clearance_administrator_signs_their_own(self):
        """Owner 28/10/2026, evening: the Clearance Administrator validates
        everything, their own requests included - nobody else does."""
        admin = self.env['res.users'].create({
            'name': "Walk Clearance Admin", 'login': "walk.admin@walk.test",
            'group_ids': [(6, 0, self.env.ref('elite_clearance.group_clearance_admin').ids)]})
        draft = self._file(state='draft')
        draft.document_ids.write({'received': True})
        draft.with_user(admin).action_request_opening()
        draft.with_user(admin).action_approve_opening()
        self.assertEqual(draft.state, 'in_progress')
        exp = self._expense(draft, admin)
        exp.with_user(admin).action_submit()
        self.assertIn(',expense,', exp.with_user(admin).clearance_approvals)
        exp.with_user(admin).action_approve()
        exp.with_user(admin).action_submit_settlement()
        exp.with_user(admin).action_approve_settlement()
        self.assertEqual(exp.state, 'settlement_approved')
        req = self.env['logistics.transport.request'].with_user(admin).create({
            'file_id': draft.id, 'category_id': self.transport_cat.id,
            'object_description': "1 x 40", 'delivery_location': "Bonaberi"})
        q = self.env['logistics.transport.quotation'].with_user(admin).create({
            'request_id': req.id, 'vendor_id': self.carrier_a.id, 'transport_amount': 100000})
        self.attach(q, admin, "offre.pdf")
        req.with_user(admin).action_submit()
        self.assertIn(',transport_ops,', req.with_user(admin).clearance_approvals)
        req.with_user(admin).action_approve_ops()
        req.with_user(admin).action_approve_cs()
        req.with_user(admin).action_approve_gm()
        self.assertEqual(req.state, 'approved')

