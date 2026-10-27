"""Owner 27/10/2026: one route for a cost and for its justification.

The Head of Service Transit could not accept the receipts of their own
agent's advance - the justification was the Head of Service Operations'
for every service. Now the head who approved the cost is the head who
accepts its justification, for Operations, Customer Service, Transit and
the new fourth service, Logistics. And the dialog that keys a cost names
who is asking and for which service, because the service is what decides
who approves.
"""

import base64
import json

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

RECEIPT = base64.b64encode(b"%PDF-1.4 recu")


@tagged('post_install', '-at_install')
class TestExpenseRouting2710(TransactionCase):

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
        cls.advances = Account.create({
            'code': 'Q421101', 'name': "Personnel debours avances",
            'account_type': 'asset_current', 'reconcile': True})
        cls.fee = Account.create({
            'code': 'Q7061', 'name': "Fees", 'account_type': 'income'})
        cls.misc = env['account.journal'].search(
            [('type', '=', 'general'), ('company_id', '=', company.id)],
            limit=1)
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_fee_account_id': cls.fee.id,
            'clearance_misc_journal_id': cls.misc.id,
            'clearance_expense_approver_ids': [(5, 0, 0)],
            'clearance_justification_approver_ids': [(5, 0, 0)],
        })
        cls.cash = env['account.journal'].create({
            'name': "Cash routing", 'type': 'cash', 'code': 'QCSH'})
        cls.client = env['res.partner'].create({
            'name': "Routing Client", 'is_company': True,
            'street': "BP 9 Douala", 'email': "routing@test.cm",
            'vat': "M000000000051A",
            'company_registry': "RC/DLA/2026/B/0051",
            'clearance_invoice_name': "ROUTING CLIENT SARL"})
        cls.vendor = env['res.partner'].create({
            'name': "Terminal Routing", 'is_company': True, 'supplier_rank': 1})
        cls.category = env['logistics.expense.category'].create({
            'name': "Port routing", 'code': "Q-PRT"})
        cls.service = env['logistics.service.type'].create({
            'name': "Routing test", 'code': "Q-ROU", 'commission_rate': 2.0})

        def user(name, *groups):
            return env['res.users'].create({
                'name': name,
                'login': name.lower().replace(' ', '.') + "@routing.test",
                'group_ids': [(6, 0, [env.ref(
                    'elite_clearance.group_clearance_' + g).id
                    for g in groups])]})
        cls.cs_agent = user("CS Agent Q", 'customer_service')
        cls.cs_head = user("CS Head Q", 'customer_service_manager')
        cls.ops_agent = user("Ops Agent Q", 'operations')
        cls.ops_head = user("Ops Head Q", 'ops_manager')
        cls.transit_agent = user("Transit Agent Q", 'transit')
        cls.transit_head = user("Transit Head Q", 'transit_manager')
        cls.logistics_agent = user("Logistics Agent Q", 'logistics')
        cls.logistics_head = user("Logistics Head Q", 'logistics_manager')
        cls.two_hats = user("Two Hats Q", 'customer_service', 'transit')
        cls.fin_head = user("Fin Head Q", 'finance_manager')
        for who in (cls.cs_agent, cls.ops_agent, cls.transit_agent,
                    cls.logistics_agent, cls.two_hats):
            env['hr.employee'].create({'name': who.name, 'user_id': who.id})
        cls.file = env['logistics.file'].create({
            'customs_regime': 'im4', 'transport_by_company': 'no', 'partner_id': cls.client.id,
            'service_type_id': cls.service.id,
            'bl_awb_ref': "MEDUQ000077", 'client_reference': "REF-Q",
            'supplier_name': "FOURNISSEUR Q",
            'goods_description': "Marchandises diverses",
            'cargo_value': 1000000.0,
            'package_count': 12, 'weight_kg': 800.0,
            'not_containerised': True,
        })
        cls.file.action_start_work()

    # ------------------------------------------------------------------
    def _advance(self, user):
        """An advance keyed by this agent, against themselves."""
        exp = self.env['logistics.expense'].with_user(user).create({
            'file_id': self.file.id, 'category_id': self.category.id,
            'description': "Handling", 'amount': 40000,
            'journal_id': self.cash.id,
            'employee_id': user.employee_id.id})
        self._receipt(exp, user, "devis.pdf")
        return self.env['logistics.expense'].browse(exp.id)

    def _receipt(self, record, user, name="receipt.pdf"):
        return self.env['ir.attachment'].with_user(user).create({
            'name': name, 'res_model': record._name, 'res_id': record.id,
            'datas': RECEIPT})

    def _settled(self, user, head):
        """Keyed by the agent, approved by their head, paid out."""
        exp = self._advance(user)
        exp.with_user(user).action_submit()
        exp.with_user(head).action_approve()
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        self.assertEqual(exp.state, 'settled')
        self.assertEqual(exp.payment_mode, 'advance')
        self._receipt(exp, user)
        exp.with_user(user).action_submit_justification()
        self.assertEqual(exp.state, 'justification_submitted')
        return exp

    def _tasks(self, user, kind):
        return self.env['clearance.task'].with_user(user).search(
            [('kind', '=', kind)])

    def _bus(self):
        queued = self.env.cr.precommit.data.get("bus.bus.values", [])
        return [row for row in queued
                if json.loads(row["message"])["type"] == 'elite_clearance.task']

    # ==================================================================
    def test_01_the_transit_head_accepts_their_own_agents_justification(self):
        exp = self._settled(self.transit_agent, self.transit_head)

        # the queue shows it to the Head of Service Transit and to no
        # other head
        self.assertEqual(self._tasks(self.transit_head, 'justification_approve')
                         .mapped('res_id'), [exp.id])
        self.assertFalse(self._tasks(self.ops_head, 'justification_approve'),
                         "no longer the Head of Service Operations' to accept")
        self.assertFalse(self._tasks(self.cs_head, 'justification_approve'))

        with self.assertRaises(UserError) as caught:
            exp.with_user(self.ops_head).action_justify()
        self.assertIn("Service Transit", str(caught.exception))
        with self.assertRaises(UserError):
            exp.with_user(self.cs_head).action_justify()
        with self.assertRaises(UserError):
            exp.with_user(self.logistics_head).action_justify()
        with self.assertRaises(UserError, msg="the second signature waits"):
            exp.with_user(self.fin_head).action_justify_finance()

        exp.with_user(self.transit_head).action_justify()
        self.assertEqual(exp.state, 'justification_ops_approved')
        self.assertFalse(exp.justification_move_id,
                         "the head accepts; Finance signs the entry")
        exp.with_user(self.fin_head).action_justify_finance()
        self.assertEqual(exp.state, 'justified')

    def test_02_every_service_follows_the_same_route(self):
        pairs = [(self.ops_agent, self.ops_head),
                 (self.cs_agent, self.cs_head),
                 (self.logistics_agent, self.logistics_head)]
        for agent, head in pairs:
            exp = self._settled(agent, head)
            others = {self.ops_head, self.cs_head, self.transit_head,
                      self.logistics_head} - {head}
            for other in others:
                with self.assertRaises(UserError):
                    exp.with_user(other).action_justify()
                self.assertFalse(
                    self._tasks(other, 'justification_approve')
                    .filtered(lambda t: t.res_id == exp.id))
            self.assertIn(exp.id, self._tasks(head, 'justification_approve')
                          .mapped('res_id'))
            exp.with_user(head).action_justify()
            self.assertEqual(exp.state, 'justification_ops_approved')

    def test_03_the_logistics_head_approves_what_logistics_keyed(self):
        exp = self._advance(self.logistics_agent)
        self.assertEqual(exp.originating_team, 'logistics')
        exp.with_user(self.logistics_agent).action_submit()
        self.assertEqual(self._tasks(self.logistics_head, 'expense_approve')
                         .mapped('res_id'), [exp.id])
        self.assertFalse(self._tasks(self.transit_head, 'expense_approve'))
        with self.assertRaises(UserError) as caught:
            exp.with_user(self.cs_head).action_approve()
        self.assertIn("Service Logistics", str(caught.exception))
        exp.with_user(self.logistics_head).action_approve()
        self.assertEqual(exp.state, 'approved')
        self.assertEqual(exp.approved_by_id, self.logistics_head)

    def test_04_a_refusal_of_the_receipts_is_the_same_heads(self):
        exp = self._settled(self.cs_agent, self.cs_head)
        with self.assertRaises(UserError):
            exp.with_user(self.ops_head).action_refuse_justification()
        exp.with_user(self.cs_head).action_refuse_justification()
        self.assertEqual(exp.state, 'settled')

    def test_05_the_bell_rings_for_the_keying_head_only(self):
        exp = self._advance(self.transit_agent)
        exp.with_user(self.transit_agent).action_submit()
        exp.with_user(self.transit_head).action_approve()
        exp.action_submit_settlement()
        exp.action_approve_settlement()
        exp.action_settle()
        self._receipt(exp, self.transit_agent)
        before = len(self._bus())
        exp.with_user(self.transit_agent).action_submit_justification()
        sent = self._bus()[before:]
        transit_heads = self.env['res.users'].search([
            ('all_group_ids', 'in', self.env.ref(
                'elite_clearance.group_clearance_transit_manager').ids),
            ('share', '=', False)])
        self.assertTrue(sent, "the Head of Service Transit is told")
        self.assertEqual(len(sent), len(transit_heads - self.transit_agent),
                         "one message per Transit head, and nobody else")
        # the file's banner names the same head while it waits
        self.assertEqual(self.file.stage_owner, "Head of Service Transit")

    def test_06_the_dialog_names_the_requester_and_the_service(self):
        Wizard = self.env['logistics.expense.capture.wizard']

        def dialog(user, **vals):
            vals.setdefault('category_id', self.category.id)
            vals.setdefault('description', "Frais")
            vals.setdefault('amount', 10000)
            vals.setdefault('journal_id', self.cash.id)
            vals.setdefault('vendor_id', self.vendor.id)
            wiz = Wizard.with_user(user).with_context(
                active_id=self.file.id).create(vals)
            self._receipt(wiz, user, "devis.pdf")
            return wiz

        # an agent of one service: named, and the service is theirs
        wiz = dialog(self.cs_agent)
        self.assertEqual(wiz.requester_id, self.cs_agent)
        self.assertEqual(wiz.originating_team, 'customer_service')
        self.assertTrue(wiz.team_is_fixed)
        self.assertEqual(wiz.requester_role, "Customer Service Agent")
        wiz.action_submit_close()
        exp = self.env['logistics.expense'].search(
            [('file_id', '=', self.file.id)], order='id desc', limit=1)
        self.assertEqual(exp.originating_team, 'customer_service')
        self.assertEqual(exp.create_uid, self.cs_agent)

        # a head keying a cost is named as the head
        wiz = dialog(self.transit_head)
        self.assertEqual(wiz.requester_role, "Head of Service Transit")
        self.assertEqual(wiz.originating_team, 'transit')

        # somebody of two services chooses, among theirs only
        wiz = dialog(self.two_hats)
        self.assertFalse(wiz.team_is_fixed)
        self.assertEqual(wiz.originating_team, 'customer_service',
                         "defaulted to the first of theirs")
        wiz.originating_team = 'logistics'
        with self.assertRaises(UserError):
            wiz.action_submit_close()
        wiz.originating_team = 'transit'
        self.assertEqual(wiz.requester_role, "Transit Agent")
        wiz.action_submit_close()
        exp = self.env['logistics.expense'].search(
            [('file_id', '=', self.file.id)], order='id desc', limit=1)
        self.assertEqual(exp.originating_team, 'transit')
        self.assertEqual(self._tasks(self.transit_head, 'expense_approve')
                         .mapped('res_id'), [exp.id])
        self.assertFalse(self._tasks(self.cs_head, 'expense_approve')
                         .filtered(lambda t: t.res_id == exp.id))

        # an administrator belongs to no service and chooses one; the
        # cost is then that service's head's alone
        wiz = dialog(self.env.user, originating_team='operations')
        self.assertFalse(wiz.team_is_fixed)
        self.assertIn("Administrator", wiz.requester_role)
        wiz.action_submit_close()
        exp = self.env['logistics.expense'].search(
            [('file_id', '=', self.file.id)], order='id desc', limit=1)
        self.assertEqual(exp.originating_team, 'operations')
        with self.assertRaises(UserError):
            exp.with_user(self.transit_head).action_approve()
        exp.with_user(self.ops_head).action_approve()

    def test_07_a_cost_keyed_by_hand_cannot_claim_another_service(self):
        exp = self.env['logistics.expense'].with_user(self.cs_agent).create({
            'file_id': self.file.id, 'category_id': self.category.id,
            'description': "Handling", 'amount': 1000,
            'originating_team': 'transit'})
        self.assertEqual(exp.originating_team, 'customer_service',
                         "a Customer Service agent keys for Customer Service")

    def test_08_the_form_offers_the_button_to_every_head(self):
        view = self.env.ref('elite_clearance.logistics_expense_view_form')

        def arch(user):
            return self.env['logistics.expense'].with_user(user).get_view(
                view.id)['arch']
        for head in (self.ops_head, self.cs_head, self.transit_head,
                     self.logistics_head):
            self.assertIn('action_justify', arch(head))
            self.assertIn('action_approve', arch(head))
        self.assertNotIn('name="action_justify"', arch(self.transit_agent))
