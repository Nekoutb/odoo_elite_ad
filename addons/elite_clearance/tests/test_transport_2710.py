"""Owner 27/10/2026: transport is quoted before it is keyed.

The file says at creation whether Elimelec transports; if so the
logistics agents are handed the quotation as a task. The agent documents
one quotation per approved transporter - as many as the amount's tier
demands - retains one and submits; the Head of Service Operations, the
Head of Customer Service and the General Manager sign in turn, or refuse
with a reason; the General Manager's signature e-mails the purchase
order to the transporter and creates the disbursement(s) on the file,
already approved, for Finance.
"""

import base64
import re

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

OFFER = base64.b64encode(b"%PDF-1.4 offre")


@tagged('post_install', '-at_install')
class TestTransport2710(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        cls.engaged = env['account.account'].create({
            'code': 'T4716', 'name': "Debours engages",
            'account_type': 'asset_current', 'reconcile': True})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_transport_tier1_max': 150000.0,
            'clearance_transport_tier2_max': 500000.0,
            'clearance_transport_tier1_quotes': 1,
            'clearance_transport_tier2_quotes': 2,
            'clearance_transport_tier3_quotes': 3,
            'clearance_transport_ops_approver_ids': [(5, 0, 0)],
            'clearance_transport_cs_approver_ids': [(5, 0, 0)],
            'clearance_transport_gm_approver_ids': [(5, 0, 0)],
        })
        cls.client = env['res.partner'].create({
            'name': "Transport Client", 'is_company': True,
            'street': "BP 9 Douala", 'email': "tclient@test.cm",
            'vat': "M000000000061A",
            'company_registry': "RC/DLA/2026/B/0061",
            'clearance_invoice_name': "TRANSPORT CLIENT SARL"})
        cls.carrier_a = env['res.partner'].create({
            'name': "Transports Alpha", 'is_company': True, 'supplier_rank': 1,
            'phone': "+237 699 00 00 01", 'email': "alpha@transports.test"})
        cls.carrier_b = env['res.partner'].create({
            'name': "Transports Beta", 'is_company': True, 'supplier_rank': 1,
            'phone': "+237 699 00 00 02"})
        cls.carrier_c = env['res.partner'].create({
            'name': "Transports Gamma", 'is_company': True, 'supplier_rank': 1})
        cls.stranger = env['res.partner'].create({
            'name': "Camion Inconnu", 'is_company': True, 'supplier_rank': 1})
        company.clearance_transport_vendor_ids = [
            (6, 0, (cls.carrier_a | cls.carrier_b | cls.carrier_c).ids)]
        cls.transport = env['logistics.expense.category'].create({
            'name': "Transport livraison T", 'code': "T-TLV"})
        cls.port = env['logistics.expense.category'].create({
            'name': "Port T", 'code': "T-PRT"})
        cls.service = env['logistics.service.type'].create({
            'name': "Transport test", 'code': "T-TRS", 'commission_rate': 2.0})

        def user(name, *groups):
            return env['res.users'].create({
                'name': name,
                'login': name.lower().replace(' ', '.') + "@transport.test",
                'group_ids': [(6, 0, [env.ref(
                    'elite_clearance.group_clearance_' + g).id
                    for g in groups])]})
        cls.cs_agent = user("CS Agent T", 'customer_service')
        cls.cs_head = user("CS Head T", 'customer_service_manager')
        cls.ops_agent = user("Ops Agent T", 'operations')
        cls.ops_head = user("Ops Head T", 'ops_manager')
        cls.logistics_agent = user("Logistics Agent T", 'logistics')
        cls.logistics_head = user("Logistics Head T", 'logistics_manager')
        cls.gm = user("GM T", 'manager')
        cls.finance = user("Finance T", 'finance')
        for who in (cls.logistics_agent, cls.ops_agent):
            env['hr.employee'].create({'name': who.name, 'user_id': who.id})

    # ------------------------------------------------------------------
    def _file(self, transport='yes', start=True):
        file = self.env['logistics.file'].create({
            'customs_regime': 'im4', 'partner_id': self.client.id,
            'service_type_id': self.service.id,
            'bl_awb_ref': "MEDUT0000%s" % (self.env['logistics.file'].search_count([]) + 1),
            'client_reference': "REF-T", 'supplier_name': "FOURNISSEUR T",
            'goods_description': "Carreaux céramique",
            'cargo_value': 1000000.0, 'package_count': 12, 'weight_kg': 800.0,
            'container_count': 2, 'container_type': "40",
            'transport_by_company': transport,
        })
        if start:
            file.action_start_work()
        return file

    def _request(self, file, user=None, **vals):
        values = {'file_id': file.id, 'category_id': self.transport.id,
                  'object_description': "2 x 40 carreaux",
                  'delivery_location': "Entrepôt client, Bonabéri"}
        values.update(vals)
        req = self.env['logistics.transport.request'].with_user(
            user or self.logistics_agent).create(values)
        return self.env['logistics.transport.request'].browse(req.id)

    def _quote(self, req, vendor, amount, offer=True,
               user=None, **vals):
        user = user or self.logistics_agent
        values = {'request_id': req.id, 'vendor_id': vendor.id,
                  'transport_amount': amount}
        values.update(vals)
        quotation = self.env['logistics.transport.quotation'].with_user(
            user).create(values)
        if offer:
            self.env['ir.attachment'].with_user(user).create({
                'name': "offre.pdf", 'res_model': quotation._name,
                'res_id': quotation.id, 'datas': OFFER})
        return self.env['logistics.transport.quotation'].browse(quotation.id)

    def _tasks(self, user, kind):
        return self.env['clearance.task'].with_user(user).search(
            [('kind', '=', kind)])

    def _approved_request(self, amount=120000, advance=0.0):
        file = self._file()
        req = self._request(file)
        scheme = {'payment_scheme': 'advance', 'advance_percent': advance} \
            if advance else {}
        self._quote(req, self.carrier_a, amount,
                    payment_conditions="Solde à la livraison", **scheme)
        req.with_user(self.logistics_agent).action_submit()
        req.with_user(self.ops_head).action_approve_ops()
        req.with_user(self.cs_head).action_approve_cs()
        req.with_user(self.gm).action_approve_gm()
        return file, req

    # ==================================================================
    def test_01_the_file_says_whether_elimelec_transports(self):
        file = self.env['logistics.file'].with_user(self.cs_agent).create({
            'customs_regime': 'im4', 'partner_id': self.client.id,
            'service_type_id': self.service.id,
            'bl_awb_ref': "MEDUT0000ASK", 'client_reference': "REF-ASK",
            'supplier_name': "FOURNISSEUR T",
            'goods_description': "Carreaux", 'cargo_value': 10.0,
            'package_count': 1, 'weight_kg': 10.0, 'not_containerised': True,
        })
        with self.assertRaises(UserError) as caught:
            file.action_request_opening()
        self.assertIn("Transport by Elimelec", str(caught.exception))
        file.transport_by_company = 'no'
        file.action_request_opening()
        self.assertEqual(file.opening_state, 'requested')

    def test_02_yes_hands_the_quotation_to_the_logistics_agents(self):
        file = self._file('yes', start=False)
        self.assertFalse(self._tasks(self.logistics_agent, 'transport_quote'),
                         "nothing to quote before work starts")
        before = len(self.env.cr.precommit.data.get("bus.bus.values", []))
        file.action_start_work()
        sent = self.env.cr.precommit.data.get("bus.bus.values", [])[before:]
        self.assertTrue(sent, "the logistics agents are told")
        rows = self._tasks(self.logistics_agent, 'transport_quote')
        self.assertEqual(rows.mapped('res_id'), [file.id])
        self.assertIn("Carreaux", rows.detail)
        self.assertFalse(self._tasks(self.ops_agent, 'transport_quote'),
                         "Operations are not asked to quote")
        # the row opens a new request on the file, pre-filled from it
        action = rows.with_user(self.logistics_agent).action_open()
        self.assertEqual(action['res_model'], 'logistics.transport.request')
        self.assertEqual(action['context']['default_file_id'], file.id)
        self.assertIn("Carreaux", action['context']['default_object_description'])
        self.assertEqual(action['context']['default_category_id'], self.transport.id)
        # a file the client transports for is nobody's to quote
        other = self._file('no')
        self.assertNotIn(other.id, self._tasks(
            self.logistics_agent, 'transport_quote').mapped('res_id'))
        # once a request exists the task is done
        self._request(file)
        self.assertFalse(self._tasks(self.logistics_agent, 'transport_quote'))

    def test_03_the_tiers_set_how_many_quotations(self):
        file = self._file()
        req = self._request(file)
        self.assertEqual(req.required_quotation_count, 1)
        q = self._quote(req, self.carrier_a, 120000)
        self.assertEqual(req.quoted_amount, 120000, "nothing retained yet: the highest offer")
        self.assertEqual(req.required_quotation_count, 1)
        q.transport_amount = 150000
        self.assertEqual(req.required_quotation_count, 2, "150 000 is tier 2")
        q.transport_amount = 499999
        self.assertEqual(req.required_quotation_count, 2)
        q.transport_amount = 500000
        self.assertEqual(req.required_quotation_count, 3)
        # additional costs count in the amount
        q.transport_amount = 140000
        self.env['logistics.transport.quotation.line'].create({
            'quotation_id': q.id, 'name': "Attente", 'amount': 20000})
        self.assertEqual(q.amount_total, 160000)
        self.assertEqual(req.required_quotation_count, 2)
        with self.assertRaises(UserError) as caught:
            req.with_user(self.logistics_agent).action_submit()
        self.assertIn("2 quotation(s)", str(caught.exception))
        self._quote(req, self.carrier_b, 170000)
        req.with_user(self.logistics_agent).action_submit()
        self.assertEqual(req.state, 'submitted')

    def test_04_only_approved_transporters_and_a_retained_offer(self):
        file = self._file()
        req = self._request(file)
        with self.assertRaises(UserError, msg="no quotation at all"):
            req.with_user(self.logistics_agent).action_submit()
        self._quote(req, self.carrier_a, 50000)
        q = self._quote(req, self.stranger, 40000)
        with self.assertRaises(UserError) as caught:
            req.with_user(self.logistics_agent).action_submit()
        self.assertIn("Camion Inconnu", str(caught.exception))
        q.unlink()
        bare = self._quote(req, self.carrier_b, 45000, offer=False)
        with self.assertRaises(UserError) as caught:
            req.with_user(self.logistics_agent).action_submit()
        self.assertIn("Attach", str(caught.exception))
        self.env['ir.attachment'].with_user(self.logistics_agent).create({
            'name': "mail.eml", 'res_model': bare._name, 'res_id': bare.id,
            'datas': OFFER})
        req.with_user(self.logistics_agent).action_submit()
        self.assertEqual(req.state, 'submitted')
        self.assertFalse(req.vendor_id, "nothing retained until the first signature")
        # a keyed transport cost outside a quotation is refused
        exp = self.env['logistics.expense'].with_user(self.ops_agent).create({
            'file_id': file.id, 'category_id': self.transport.id,
            'description': "Camion", 'amount': 1000, 'vendor_id': self.carrier_a.id})
        self.env['ir.attachment'].with_user(self.ops_agent).create({
            'name': "devis.pdf", 'res_model': 'logistics.expense',
            'res_id': exp.id, 'datas': OFFER})
        with self.assertRaises(UserError) as caught:
            exp.with_user(self.ops_agent).action_submit()
        self.assertIn("quoted first", str(caught.exception))
        # the dialog sends the Logistics agent on to the quotations - and
        # nobody else (owner 28/10/2026, role audit item 21)
        wizard = self.env['logistics.expense.capture.wizard'].with_user(
            self.ops_agent).with_context(active_id=file.id).create({
                'category_id': self.transport.id, 'description': "Camion",
                'amount': 1000, 'vendor_id': self.carrier_a.id})
        self.assertTrue(wizard.is_transport)
        with self.assertRaises(UserError):
            wizard.action_submit_close()
        with self.assertRaises(UserError):
            wizard.action_open_transport()
        wizard = self.env['logistics.expense.capture.wizard'].with_user(
            self.logistics_agent).with_context(active_id=file.id).create({
                'category_id': self.transport.id, 'description': "Camion"})
        action = wizard.action_open_transport()
        self.assertEqual(action['res_model'], 'logistics.transport.request')
        request = self.env['logistics.transport.request'].browse(action['res_id'])
        self.assertEqual(request.object_description, "Camion")

    def test_05_three_signatures_in_order_then_the_order_and_the_cost(self):
        file = self._file()
        req = self._request(file)
        self._quote(req, self.carrier_a, 120000)
        req.with_user(self.logistics_agent).action_submit()
        self.assertEqual(self._tasks(self.ops_head, 'transport_ops').mapped('res_id'), [req.id])
        with self.assertRaises(UserError, msg="the CS head waits for Operations"):
            req.with_user(self.cs_head).action_approve_ops()
        with self.assertRaises(UserError):
            req.with_user(self.gm).action_approve_gm()
        req.with_user(self.ops_head).action_approve_ops()
        self.assertEqual(req.state, 'ops_approved')
        self.assertEqual(req.ops_approved_by_id, self.ops_head)
        self.assertEqual(self._tasks(self.cs_head, 'transport_cs').mapped('res_id'), [req.id])
        self.assertFalse(self._tasks(self.ops_head, 'transport_ops'))
        req.with_user(self.cs_head).action_approve_cs()
        self.assertEqual(self._tasks(self.gm, 'transport_gm').mapped('res_id'), [req.id])
        with self.assertRaises(UserError, msg="an agent does not sign for the GM"):
            req.with_user(self.logistics_agent).action_approve_gm()
        req.with_user(self.gm).action_approve_gm()
        self.assertEqual(req.state, 'approved')
        self.assertTrue(req.order_name.startswith("BC/"))
        self.assertTrue(req.order_sent, "Alpha has an e-mail address")
        sent = req.message_ids.filtered(lambda m: self.carrier_a in m.partner_ids)
        self.assertTrue(sent, "the transporter received the order")
        self.assertTrue(any("Bon de commande" in (a.name or "")
                            for a in sent.attachment_ids))
        # the disbursement: on the file, approved, with Finance
        self.assertEqual(len(req.expense_ids), 1)
        exp = req.expense_ids
        self.assertEqual(exp.file_id, file)
        self.assertEqual(exp.state, 'approved')
        self.assertEqual(exp.amount, 120000)
        self.assertEqual(exp.vendor_id, self.carrier_a)
        self.assertEqual(exp.category_id, self.transport)
        self.assertEqual(exp.originating_team, 'logistics')
        self.assertEqual(exp.create_uid, self.logistics_agent)
        self.assertEqual(exp.approved_by_id, self.gm)
        self.assertTrue(exp.request_document_ids, "the offer follows the cost")
        self.assertIn(exp.id, self._tasks(self.finance, 'settlement_key').mapped('res_id'))
        self.assertFalse(self._tasks(self.logistics_agent, 'transport_quote'))

    def test_06_an_advance_splits_the_cost_in_two(self):
        # 100 000 sits in tier 1: one quotation is enough
        file, req = self._approved_request(amount=100000, advance=30.0)
        self.assertEqual(len(req.expense_ids), 2)
        amounts = sorted(req.expense_ids.mapped('amount'))
        self.assertEqual(amounts, [30000, 70000])
        self.assertTrue(all(e.state == 'approved' for e in req.expense_ids))
        balance = req.expense_ids.filtered(lambda e: e.amount == 70000)
        self.assertIn("Solde à la livraison", balance.description)

    def test_07_a_refusal_goes_back_to_the_requester_with_the_reason(self):
        file = self._file()
        req = self._request(file)
        self._quote(req, self.carrier_a, 90000)
        req.with_user(self.logistics_agent).action_submit()
        with self.assertRaises(UserError, msg="not the CS head's turn"):
            req.with_user(self.cs_head).action_refuse()
        req.with_user(self.ops_head).with_context(
            clearance_rejection_reason="Trop cher, demander Beta.").action_refuse()
        self.assertEqual(req.state, 'rejected')
        self.assertEqual(req.rejection_reason, "Trop cher, demander Beta.")
        self.assertEqual(req.rejected_by_id, self.ops_head)
        mine = self._tasks(self.logistics_agent, 'transport_amend')
        self.assertEqual(mine.mapped('res_id'), [req.id])
        self.assertFalse(self._tasks(self.ops_agent, 'transport_amend'),
                         "the refusal is the requester's alone")
        with self.assertRaises(UserError, msg="amend first"):
            req.with_user(self.logistics_agent).action_approve_ops()
        req.with_user(self.logistics_agent).action_amend()
        self.assertEqual(req.state, 'draft')
        beta = self._quote(req, self.carrier_b, 80000)
        req.with_user(self.logistics_agent).action_submit()
        self.assertEqual(req.state, 'submitted')
        self.assertFalse(req.rejection_reason)
        req.with_user(self.ops_head)._retain_and_approve(beta)
        self.assertEqual(req.vendor_id, self.carrier_b)

    def test_08_no_email_means_print_and_hand_over(self):
        file = self._file()
        req = self._request(file)
        self._quote(req, self.carrier_c, 70000)
        req.with_user(self.logistics_agent).action_submit()
        req.with_user(self.ops_head).action_approve_ops()
        req.with_user(self.cs_head).action_approve_cs()
        req.with_user(self.gm).action_approve_gm()
        self.assertTrue(req.order_name)
        self.assertFalse(req.order_sent)
        self.assertTrue(any("no e-mail" in (m.body or "") for m in req.message_ids))
        self.assertEqual(len(req.expense_ids), 1)

    def test_09_the_documents_read_like_the_invoice(self):
        file, req = self._approved_request(amount=120000, advance=40.0)
        q = req.selected_quotation_id
        Report = self.env['ir.actions.report']

        def flat(raw):
            return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', raw.decode()))
        html = flat(Report._render_qweb_html(
            'elite_clearance.report_transport_quotation', q.ids)[0])
        for text in ("Cotation transport N°", q.name, "Transports Alpha",
                     "+237 699 00 00 01", "2 x 40 carreaux", "Bonabéri",
                     "120 000", "AVANCE 40 %", "48 000", "SOLDE 60 %", "72 000",
                     "Coûts additionnels", "CENT VINGT MILLE"):
            self.assertIn(text, html, text)
        html = flat(Report._render_qweb_html(
            'elite_clearance.report_transport_order', req.ids)[0])
        for text in ("Bon de commande transport N°", req.order_name,
                     "Transports Alpha", "Bon pour accord", "GM T"):
            self.assertIn(text, html, text)

    def test_10_the_form_offers_each_signatory_their_button(self):
        view = self.env.ref('elite_clearance.logistics_transport_request_view_form')

        def arch(user):
            return self.env['logistics.transport.request'].with_user(
                user).get_view(view.id)['arch']
        agent = arch(self.logistics_agent)
        self.assertIn('action_submit', agent)
        self.assertNotIn('action_approve_ops', agent)
        self.assertNotIn('action_approve_gm', agent)
        self.assertIn('action_approve_ops', arch(self.ops_head))
        self.assertNotIn('action_approve_cs', arch(self.ops_head))
        self.assertIn('action_approve_cs', arch(self.cs_head))
        self.assertIn('action_approve_gm', arch(self.gm))
        self.assertIn('action_open_rejection', arch(self.gm))

    def test_11_the_approvers_retain_the_quotation(self):
        """Owner 28/10/2026: the agent quotes as many offers as they see
        fit and retains none; the Head of Service Operations retains one
        as they sign, the other two confirm it."""
        file = self._file()
        req = self._request(file)
        with self.assertRaises(UserError):
            self.env['logistics.transport.quotation'].with_user(
                self.logistics_agent).create({
                    'request_id': req.id, 'vendor_id': self.carrier_a.id,
                    'transport_amount': 90000, 'is_selected': True})
        alpha = self._quote(req, self.carrier_a, 90000)
        beta = self._quote(req, self.carrier_b, 85000)
        again = self._quote(req, self.carrier_a, 88000)
        with self.assertRaises(UserError):
            alpha.with_user(self.logistics_agent).write({'is_selected': True})
        req.with_user(self.logistics_agent).action_submit()
        self.assertFalse(req.selected_quotation_id)
        # several offers: the signature opens the choice
        action = req.with_user(self.ops_head).action_approve_ops()
        self.assertEqual(action['res_model'], 'logistics.transport.retain.wizard')
        self.assertEqual(req.state, 'submitted')
        self.assertEqual(action['context']['default_quotation_id'], beta.id,
                         "the cheapest is proposed")
        with self.assertRaises(UserError):
            req.with_user(self.logistics_agent).action_approve_ops()
        wizard = self.env['logistics.transport.retain.wizard'].with_user(
            self.ops_head).with_context(action['context']).create({'quotation_id': again.id})
        wizard.action_confirm()
        self.assertEqual(req.state, 'ops_approved')
        self.assertEqual(req.selected_quotation_id, again)
        self.assertEqual(req.amount_total, 88000)
        # refused: back to Logistics, nothing retained any more
        req.with_user(self.cs_head).with_context(
            clearance_rejection_reason="Prendre Beta.").action_refuse()
        self.assertFalse(req.selected_quotation_id)
        req.with_user(self.logistics_agent).action_amend()
        req.with_user(self.logistics_agent).action_submit()
        req.with_user(self.ops_head)._retain_and_approve(beta)
        req.with_user(self.cs_head).action_approve_cs()
        req.with_user(self.gm).action_approve_gm()
        self.assertEqual(req.vendor_id, self.carrier_b)
        self.assertEqual(req.expense_ids.vendor_id, self.carrier_b)
