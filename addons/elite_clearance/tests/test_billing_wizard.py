from odoo.exceptions import AccessError, RedirectWarning, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBillingWizard(TransactionCase):
    """The billing screen: what it proposes, and what it refuses."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env.company
        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        Account = env['account.account']
        cls.engaged = Account.create({
            'code': 'X4716', 'name': "Debours engages",
            'account_type': 'asset_current', 'reconcile': True})
        cls.commission = Account.create({
            'code': 'X70621', 'name': "Commission", 'account_type': 'income'})
        cls.service_fee = Account.create({
            'code': 'X70622', 'name': "HAD", 'account_type': 'income'})
        cls.undercharge = Account.create({
            'code': 'X65821', 'name': "Undercharge", 'account_type': 'expense'})
        cls.overcharge = Account.create({
            'code': 'X75821', 'name': "Overcharge", 'account_type': 'income'})
        cls.other_income = Account.create({
            'code': 'X70699', 'name': "Other clearance income",
            'account_type': 'income'})
        cls.sale_journal = env['account.journal'].create({
            'name': "Sales", 'type': 'sale', 'code': 'XSAL6'})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_fee_account_id': cls.commission.id,
            'clearance_commission_account_id': cls.commission.id,
            'clearance_service_fee_account_id': cls.service_fee.id,
            'clearance_oop_undercharge_account_id': cls.undercharge.id,
            'clearance_oop_overcharge_account_id': cls.overcharge.id,
            'clearance_sale_journal_id': cls.sale_journal.id,
        })
        cls.cash = env['account.journal'].create({
            'name': "Cash", 'type': 'cash', 'code': 'XCSH6'})
        cls.client = env['res.partner'].create({
            'name': "Wizard Client", 'is_company': True, 'street': "BP 1234 Douala", 'email': "client@test.cm", 'vat': "M000000000001A", 'company_registry': "RC/DLA/2026/B/0001", 'clearance_invoice_name': "Full Legal Name SARL"})
        cls.vendor = env['res.partner'].create({
            'name': "Terminal SA", 'is_company': True, 'street': "BP 1234 Douala", 'email': "client@test.cm", 'vat': "M000000000001A", 'company_registry': "RC/DLA/2026/B/0001", 'clearance_invoice_name': "Full Legal Name SARL", 'supplier_rank': 1})
        cls.category = env['logistics.expense.category'].create({
            'name': "Port", 'code': "T-PRT6"})
        cls.service = env['logistics.service.type'].create({
            'name': "Wizard test", 'code': "T-WIZ", 'commission_rate': 2.0})
        cls.file = env['logistics.file'].create({
            'customs_regime': 'im4', 'transport_by_company': 'no',
            'bl_awb_ref': "MEDUW000001", 'client_reference': "REF-TEST", 'supplier_name': "FOURNISSEUR TEST", 'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True,
            'goods_description': "Marchandises diverses",
            'cargo_value': 1000000.0,
            'partner_id': cls.client.id, 'service_type_id': cls.service.id})
        cls.file.state = 'in_progress'
        cls.file.customs_fee_amount = 30000

        def user(name, group):
            return env['res.users'].create({
                'name': name, 'login': name.lower().replace(' ', '.') + "@wiz.test",
                'group_ids': [(6, 0, [env.ref(
                    'elite_clearance.group_clearance_' + group).id])]})
        cls.ops_manager = user("Ops Mgr W", 'ops_manager')
        cls.general_manager = user("Gen Mgr W", 'manager')

        for amount in (60000, 40000):
            exp = env['logistics.expense'].create({
                'file_id': cls.file.id, 'category_id': cls.category.id,
                'description': "Handling %d" % amount, 'amount': amount})
            exp.action_submit()
            exp.action_approve()
            exp.write({'payment_mode': 'cash', 'journal_id': cls.cash.id,
                       'vendor_id': cls.vendor.id})
            exp.action_submit_settlement()
            exp.action_approve_settlement()
            exp.action_settle()
        cls.file.action_close_operations()

    def _wizard(self):
        return self.env['logistics.billing.wizard'].with_context(
            active_id=self.file.id).create({})

    # ------------------------------------------------------------------
    def test_01_the_file_reads_ok_for_billing(self):
        self.assertEqual(self.file.state, 'ops_closed')
        label = dict(self.file._fields['state'].selection)['ops_closed']
        self.assertEqual(label, "OK for Billing")

    def test_02_the_screen_proposes_what_was_disbursed_and_the_two_services(self):
        wizard = self._wizard()
        self.assertEqual(len(wizard.debours_line_ids), 2)
        self.assertEqual(wizard.debours_engaged_total, 100000)
        self.assertEqual(wizard.debours_recharged_total, 100000,
                         "proposed at cost until somebody changes it")
        self.assertEqual(wizard.debours_variance, 0)
        self.assertFalse(wizard.needs_review)
        # the commission and the customs fee are parameters, not rows:
        # the agent sets a rate and a figure and watches the total move
        self.assertFalse(wizard.service_line_ids,
                         "the list is for ADDITIONAL services only")
        self.assertEqual(wizard.commission_rate, 2.0)
        self.assertEqual(wizard.commission_amount, 2000)
        self.assertEqual(wizard.customs_fee_amount, 30000)
        names = [line['name']
                 for line in wizard._service_lines_for_invoice()]
        self.assertTrue(any("Commission sur débours" in n for n in names), names)
        self.assertTrue(any("Honoraires Agréés en Douane" in n for n in names), names)
        self.assertEqual(wizard.service_total, 2000 + 30000)
        # VAT on the services is the company's default sales tax when
        # Clearance names none (owner 10/10/2026)
        rate = self.env.company.account_sale_tax_id.amount / 100.0
        self.assertAlmostEqual(wizard.service_tax_total, 32000 * rate, places=2)
        self.assertAlmostEqual(wizard.invoice_total,
                               132000 + wizard.service_tax_total, places=2)

    def test_03_billing_at_cost_needs_no_approval(self):
        wizard = self._wizard()
        wizard.action_create_invoice()
        invoice = self.file.invoice_id
        self.assertTrue(invoice)
        debours = invoice.invoice_line_ids.filtered(
            lambda l: l.account_id == self.engaged)
        self.assertEqual(sum(debours.mapped('price_subtotal')), 100000)
        self.assertFalse(invoice.invoice_line_ids.filtered(
            lambda l: l.account_id in (self.undercharge, self.overcharge)))

    def test_04_the_biller_may_add_a_service_line(self):
        wizard = self._wizard()
        wizard.service_line_ids = [(0, 0, {
            'name': "Frais de dossier", 'amount': 5000,
            'account_id': self.other_income.id})]
        self.assertEqual(wizard.service_total, 2000 + 30000 + 5000)
        wizard.action_create_invoice()
        extra = self.file.invoice_id.invoice_line_ids.filtered(
            lambda l: l.account_id == self.other_income)
        self.assertEqual(extra.price_subtotal, 5000)
        self.assertEqual(extra.name, "Frais de dossier")

    def test_05_lowering_a_recharge_forces_a_review(self):
        """The biller may change the figure, but not decide it alone."""
        wizard = self._wizard()
        wizard.debours_line_ids[0].amount_recharged = 45000   # was 60,000
        self.assertEqual(wizard.debours_variance, -15000)
        self.assertTrue(wizard.needs_review)
        self.assertEqual(wizard.debours_line_ids[0].variance, -15000)
        with self.assertRaises(UserError):
            wizard.action_create_invoice()
        with self.assertRaises(UserError):
            wizard.action_submit_for_review()          # no reason yet
        wizard.review_reason = "Client disputed the terminal charge."
        wizard.action_submit_for_review()
        self.assertEqual(self.file.recharge_amount, 85000)
        self.assertEqual(self.file.recharge_state, 'requested')
        self.assertFalse(self.file.invoice_id, "no invoice from a review")
        # and the intent is recorded on the disbursement itself
        self.assertEqual(
            self.file._billable_expenses().filtered(
                lambda e: e.amount == 60000).recharge_amount, 45000)

    def test_06_after_both_approvals_the_screen_bills_the_shortfall(self):
        wizard = self._wizard()
        wizard.debours_line_ids[0].amount_recharged = 45000
        wizard.review_reason = "Client disputed the terminal charge."
        wizard.action_submit_for_review()
        self.env['ir.attachment'].create({
            'name': "agreement.pdf", 'res_model': 'logistics.file',
            'res_id': self.file.id, 'raw': b"dummy"})
        self.file.with_user(self.ops_manager).action_approve_recharge_ops()
        self.file.with_user(self.general_manager).action_approve_recharge_gm()
        self.assertEqual(self.file.recharge_state, 'approved')

        again = self._wizard()
        self.assertEqual(again.debours_recharged_total, 85000,
                         "the screen reopens on the approved figures")
        self.assertFalse(again.needs_review, "the approval stands")
        again.action_create_invoice()
        lines = self.file.invoice_id.invoice_line_ids
        self.assertEqual(
            sum(lines.filtered(lambda l: l.account_id == self.engaged)
                .mapped('price_subtotal')), 100000,
            "47xx still clears at cost")
        under = lines.filtered(lambda l: l.account_id == self.undercharge)
        self.assertEqual(under.price_subtotal, -15000)
        # The commission follows what the client is CHARGED, not what was
        # disbursed: 2% of 85,000, not of 100,000. The billing screen shows
        # the rate beside the recharged total and recomputes as either
        # moves, so the biller sees the figure they are agreeing to.
        # (Owner: confirm. Basing it on cost instead is a one-line change.)
        self.assertEqual(
            sum(lines.filtered(lambda l: l.display_type == 'product')
                .mapped('price_subtotal')),
            85000 + 1700 + 30000)

    def test_07_raising_a_recharge_also_goes_for_review(self):
        wizard = self._wizard()
        wizard.debours_line_ids[0].amount_recharged = 70000
        self.assertEqual(wizard.debours_variance, 10000)
        self.assertTrue(wizard.needs_review)
        wizard.review_reason = "Agreed uplift on the terminal charge."
        wizard.action_submit_for_review()
        self.assertEqual(self.file.recharge_state, 'requested')
        # above cost, Operations alone releases it
        self.file.with_user(self.ops_manager).action_approve_recharge_ops()
        self.assertEqual(self.file.recharge_state, 'approved')
        self._wizard().action_create_invoice()
        over = self.file.invoice_id.invoice_line_ids.filtered(
            lambda l: l.account_id == self.overcharge)
        self.assertEqual(over.price_subtotal, 10000)

    # ------------------------------------------------------------------
    # Who is offered the screen, and who can use it. The button, the
    # action, the wizard's access rule and the task queue must all name
    # the same department. On 06/09/2026 the buttons still said Finance
    # while everything else said Billing: the dialog was gone for the
    # people meant to use it and refused the people who could see it.
    # Unit tests run as admin, who is in every group, so only a look at
    # the form as the restricted user catches that.
    def _form_arch(self, user):
        view = self.env.ref('elite_clearance.logistics_file_view_form')
        return self.env['logistics.file'].with_user(user).get_view(
            view.id)['arch']

    def _user(self, name, group):
        return self.env['res.users'].create({
            'name': name, 'login': name.lower().replace(' ', '.') + "@wiz.test",
            'group_ids': [(6, 0, [self.env.ref(
                'elite_clearance.group_clearance_' + group).id])]})

    def test_20_a_billing_agent_is_offered_the_screen_and_can_bill(self):
        biller = self._user("Bill Agent W", 'billing')
        arch = self._form_arch(biller)
        self.assertIn('action_open_billing', arch,
                      "the Billing button is stripped from the form")
        self.assertIn('action_request_reopen_imported', arch)
        self.assertIn('action_mark_complete', arch,
                      "the biller closes the file once billed (24/10/2026)")
        self.assertIn('bill_stands', arch)
        head = self._user("CS Head W", 'customer_service_manager')
        head_arch = self._form_arch(head)
        self.assertIn('action_mark_complete', head_arch)
        self.assertIn('invoices_posted', head_arch,
                      "Close waits for every invoice of the bill")
        action = self.file.with_user(biller).action_open_billing()
        self.assertEqual(action['res_model'], 'logistics.billing.wizard')
        # and the screen works end to end AS THAT USER. The client block
        # is read off the customer record and is Customer Service's to
        # change (owner 14/10/2026): the biller sees it, never edits it.
        wizard = self.env['logistics.billing.wizard'].with_user(biller) \
            .with_context(active_id=self.file.id).create({})
        self.assertEqual(wizard.client_email, self.client.email)
        wizard.action_create_invoice()
        self.assertTrue(self.file.invoice_id)
        self.assertEqual(self.file.invoice_id.create_uid, biller)
        with self.assertRaises(AccessError, msg="Billing does not write the customer"):
            self.client.with_user(biller).write({'email': "billing@wizard-client.cm"})

    def test_21_a_finance_agent_is_not_offered_what_would_be_refused(self):
        finance = self._user("Fin Agent W", 'finance')
        arch = self._form_arch(finance)
        self.assertNotIn('action_open_billing', arch,
                         "Finance is shown a button the action refuses")
        self.assertNotIn('action_request_reopen_imported', arch)
        self.assertNotIn('action_mark_complete', arch)
        with self.assertRaises(UserError):
            self.file.with_user(finance).action_open_billing()
        with self.assertRaises(AccessError):
            self.env['logistics.billing.wizard'].with_user(finance) \
                .with_context(active_id=self.file.id).create({})

    def test_22_a_cancelled_invoice_hands_the_file_back_to_billing(self):
        self._wizard().action_create_invoice()
        first = self.file.invoice_id
        Task = self.env['clearance.task']
        queue = [('kind', '=', 'billing'), ('file_id', '=', self.file.id)]
        self.assertFalse(Task.search(queue), "billed: out of the queue")
        first.button_cancel()
        self.assertEqual(self.file.invoice_state, 'cancel')
        self.assertTrue(Task.search(queue),
                        "a cancelled invoice puts the file back in the queue")
        self._wizard().action_create_invoice()
        self.assertNotEqual(self.file.invoice_id, first)
        self.assertEqual(self.file.invoice_id.state, 'draft')

    def test_23_a_file_opened_before_the_rule_completes_its_shipment_at_billing(self):
        """The shipment essentials became mandatory on 06/09/2026. A file
        opened before that, or reopened from Teese, reaches billing with
        them blank - and must be able to complete them there rather than
        being stuck behind a form that will not save."""
        old = self.env['logistics.file'].with_context(legacy_import=True).create({
            'customs_regime': 'im4', 'transport_by_company': 'no', 'customs_fee_amount': 30000,
            'partner_id': self.client.id, 'service_type_id': self.service.id})
        old.with_context(legacy_import=True).write({'state': 'ops_closed'})
        self.assertFalse(old.bl_awb_ref)
        wizard = self.env['logistics.billing.wizard'].with_context(
            active_id=old.id).create({})
        self.assertTrue(wizard.shipment_details_missing)
        with self.assertRaises(UserError) as caught:
            wizard.action_create_invoice()
        self.assertIn("N° BL / N° LTA", str(caught.exception))
        self.assertIn("Valeur RVC", str(caught.exception))
        # the whole block is demanded (owner 24/10/2026)
        self.assertIn("Reference", str(caught.exception))
        self.assertIn("Fournisseur", str(caught.exception))
        self.assertIn("colis", str(caught.exception))
        self.assertIn("Poids", str(caught.exception))
        self.assertIn("TC", str(caught.exception))
        # half an answer is refused in billing words, not opening words
        wizard.shipment_bl_awb_ref = "MEDUW000002"
        with self.assertRaises(ValidationError) as caught:
            wizard.action_create_invoice()
        self.assertIn("cannot be invoiced", str(caught.exception))
        wizard.write({'shipment_bl_awb_ref': "MEDUW000002",
                      'shipment_goods': "Carreaux",
                      'shipment_cargo_value': 500000,
                      'shipment_reference': "PO-77",
                      'shipment_supplier': "FOSHAN TILES",
                      'shipment_package_count': 40,
                      'shipment_weight_kg': 18000,
                      'shipment_container_count': 1,
                      'shipment_container_type': "40"})
        self.assertFalse(wizard.shipment_details_missing)
        wizard.action_create_invoice()
        self.assertEqual(old.bl_awb_ref, "MEDUW000002")
        self.assertEqual(old.goods_description, "Carreaux")
        self.assertEqual(old.cargo_value, 500000)
        self.assertEqual(old.client_reference, "PO-77")
        self.assertEqual(old.supplier_name, "FOSHAN TILES")
        self.assertEqual((old.package_count, old.weight_kg), (40, 18000))
        self.assertEqual((old.container_count, old.container_type), (1, "40"))
        self.assertTrue(old.invoice_id)

    def test_24_no_full_name_no_invoice(self):
        """The name Teese left behind is a handle, not what a client
        should read on their bill. It is asked for at billing, once, and
        kept on the customer (owner, 11/09/2026)."""
        self.client.clearance_invoice_name = False
        wizard = self._wizard()
        self.assertTrue(wizard.client_details_missing)
        # a RedirectWarning (NOT a UserError in Odoo 19): the dialog
        # carries the button to the customer record (owner 21/10/2026)
        with self.assertRaises(RedirectWarning) as caught:
            wizard.action_create_invoice()
        self.assertIn("full name", str(caught.exception))
        self.assertIn("Customer Service", str(caught.exception))
        self.assertFalse(self.file.invoice_id)
        # completed on the CUSTOMER record (Customer Service's, owner
        # 14/10/2026), the screen reads it and the invoice goes through
        self.client.clearance_invoice_name = "WIZARD CLIENT TRADING LTD"
        wizard = self._wizard()
        self.assertEqual(wizard.client_name, "WIZARD CLIENT TRADING LTD")
        self.assertFalse(wizard.client_details_missing)
        wizard.action_create_invoice()
        self.assertTrue(self.file.invoice_id)

    def test_25_the_full_name_is_on_the_customer_form_itself(self):
        """It was first placed next to `ref`, which Odoo buries in
        Sales & Purchases -> Misc, and the owner went looking for it and
        could not find it (11/09/2026). It belongs on the first screen,
        beside the Tax ID it is printed with."""
        from lxml import etree
        biller = self._user("Bill Form", 'billing')
        arch = self.env['res.partner'].with_user(biller).get_view(
            self.env.ref('base.view_partner_form').id)['arch']
        tree = etree.fromstring(arch)
        found = tree.xpath("//field[@name='clearance_invoice_name']")
        self.assertTrue(found, "the field is not on the customer form")
        # the sibling it is printed with, not a tab nobody opens
        previous = found[0].getprevious()
        self.assertIsNotNone(previous)
        self.assertEqual(previous.get('name'), 'vat',
                         "it should sit right after the Tax ID")

    # ------------------------------------------------------------------
    # A split bill (owner 07/09/2026): the disbursements on one invoice,
    # the services on another, each printed as the usual document.
    def test_30_the_bill_can_be_split_in_two(self):
        wizard = self._wizard()
        wizard.split_invoices = True
        self.assertEqual(wizard.split_debours_total, 100000)
        self.assertAlmostEqual(wizard.split_services_total,
                               32000 + wizard.service_tax_total, places=2)
        action = wizard.action_create_invoice()
        self.assertEqual(action['res_model'], 'account.move')
        self.assertNotIn('res_id', action, "two invoices open as a list")
        debours = self.file.debours_invoice_id
        services = self.file.invoice_id
        self.assertTrue(debours and services and debours != services)
        self.assertEqual(debours.clearance_invoice_kind, 'debours')
        self.assertEqual(services.clearance_invoice_kind, 'services')
        self.assertEqual(debours.logistics_file_id, self.file)
        self.assertEqual(services.logistics_file_id, self.file)
        self.assertEqual(self.file.invoice_count, 2)
        self.assertEqual(self.file._client_invoices(), debours | services)
        # the disbursements invoice: at cost, and no VAT anywhere on it
        products = debours.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product')
        self.assertEqual(set(products.mapped('clearance_category')), {'debours'})
        self.assertFalse(products.mapped('tax_ids'))
        self.assertEqual(debours.amount_tax, 0)
        self.assertEqual(debours.amount_total, 100000)
        self.assertEqual(
            sum(products.filtered(lambda l: l.account_id == self.engaged)
                .mapped('price_subtotal')), 100000, "47xx clears in full")
        # the services invoice: the commission and the fee, nothing else
        products = services.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product')
        self.assertEqual(set(products.mapped('clearance_category')),
                         {'prestation'})
        self.assertEqual(services.amount_untaxed, 2000 + 30000)
        self.assertFalse(products.filtered(
            lambda l: l.account_id == self.engaged))
        self.assertNotEqual(debours.name, services.name,
                            "two numbers, one after the other")
        # billed is billed: no third invoice
        with self.assertRaises(UserError):
            self._wizard().action_create_invoice()
        self.assertTrue(self.file.bill_stands)
        self.assertFalse(self.file.invoices_posted)
        services.action_post()
        self.assertFalse(self.file.invoices_posted, "both, not one")
        debours.action_post()
        self.assertTrue(self.file.invoices_posted)
        self.file.action_mark_complete()
        self.assertEqual(self.file.state, 'done')

    def test_34_a_cancelled_half_is_issued_again_on_its_own(self):
        """A split bill is one bill. Cancel one half and the file is not
        billed: Mark Complete refuses, the file is back in Billing's queue,
        and the screen issues that half again - the other one, posted or
        not, stands untouched."""
        Task = self.env['clearance.task']
        queue = [('kind', '=', 'billing'), ('file_id', '=', self.file.id)]
        wizard = self._wizard()
        wizard.split_invoices = True
        wizard.action_create_invoice()
        services, debours = self.file.invoice_id, self.file.debours_invoice_id
        self.assertFalse(Task.search(queue))
        services.action_post()
        debours.button_cancel()
        self.assertFalse(self.file.bill_stands)
        self.assertFalse(self.file.invoices_posted)
        with self.assertRaises(UserError):
            self.file.action_mark_complete()
        self.assertTrue(Task.search(queue), "half a bill is not a bill")
        self.assertEqual(self.file._standing_half(), services)
        again = self._wizard()
        self.assertEqual(again.reissue_kind, 'debours')
        self.assertEqual(again.standing_invoice_id, services)
        self.assertTrue(again.split_invoices, "forced while a half stands")
        action = again.action_create_invoice()
        self.assertEqual(self.file.invoice_id, services,
                         "the posted half keeps its number and its lines")
        reissued = self.file.debours_invoice_id
        self.assertNotEqual(reissued, debours)
        self.assertEqual(reissued.clearance_invoice_kind, 'debours')
        self.assertEqual(reissued.amount_total, 100000)
        self.assertEqual(action.get('res_id'), reissued.id,
                         "one invoice was issued, so it opens directly")
        self.assertTrue(self.file.bill_stands)
        self.assertFalse(Task.search(queue))
        self.assertEqual(self.file.invoice_count, 3,
                         "the cancelled one stays on record")
        reissued.action_post()
        self.file.action_mark_complete()
        self.assertEqual(self.file.state, 'done')

    def test_33b_the_client_is_told_what_they_are_charged_and_no_more(self):
        """Owner spec 08/09/2026: no "out of pocket expense undercharge"
        on the client's invoice. The disbursement lines print what the
        client is charged and add up to the same total; the difference
        stays in the ledger, on its own account."""
        wizard = self._wizard()
        wizard.debours_line_ids[0].amount_recharged = 45000    # was 60,000
        wizard.review_reason = "Client disputed the terminal charge."
        wizard.action_submit_for_review()
        self.env['ir.attachment'].create({
            'name': "agreement.pdf", 'res_model': 'logistics.file',
            'res_id': self.file.id, 'raw': b"dummy"})
        self.file.with_user(self.ops_manager).action_approve_recharge_ops()
        self.file.with_user(self.general_manager).action_approve_recharge_gm()
        self._wizard().action_create_invoice()
        invoice = self.file.invoice_id

        # the ledger is untouched: 47xx clears at cost, the shortfall has
        # its own account and its own line
        lines = invoice.invoice_line_ids
        self.assertEqual(
            sum(lines.filtered(lambda l: l.account_id == self.engaged)
                .mapped('price_subtotal')), 100000)
        adjustment = lines.filtered(
            lambda l: l.clearance_category == 'adjustment')
        self.assertEqual(adjustment.account_id, self.undercharge)
        self.assertEqual(adjustment.price_subtotal, -15000)

        # the document says only what is billed
        html = self.env['ir.actions.report']._render_qweb_html(
            'elite_clearance.report_clearance_invoice', invoice.ids)[0]
        html = html.decode() if isinstance(html, bytes) else html
        self.assertNotIn("undercharge", html.lower())
        self.assertNotIn("overcharge", html.lower())
        # each disbursement at what the client pays for it, and the
        # subtotal is the billed figure, not the cost
        debours = lines.filtered(lambda l: l.clearance_category == 'debours')
        charged = sorted(l.price_subtotal + l.clearance_adjustment
                         for l in debours)
        self.assertEqual(charged, [40000, 45000])
        money = invoice._clearance_money
        self.assertIn(money(85000), html, "the débours subtotal is charged")
        self.assertNotIn(money(60000), html, "the cost is nobody's business")
        # and the page still adds up: débours charged + services = TOTAL HT
        self.assertEqual(invoice.amount_untaxed, 85000 + 1700 + 30000)

    def test_34b_a_billed_invoice_is_cancelled_never_deleted(self):
        """Every gate reads the file's two pointers, so a deleted half
        would leave the survivor reading as the whole bill."""
        wizard = self._wizard()
        wizard.split_invoices = True
        wizard.action_create_invoice()
        debours = self.file.debours_invoice_id
        debours.button_cancel()
        with self.assertRaises(UserError):
            debours.unlink()
        self.assertTrue(debours.exists())
        self.assertFalse(self.file.bill_stands, "the half is still missing")
        with self.assertRaises(UserError):
            self.file.invoice_id.unlink()

    def test_34c_the_standing_half_cannot_be_re_negotiated(self):
        """Only the missing half is issued. What the standing half
        carries is billed and frozen: the screen counts it as charged
        and does not propose it again (24/10/2026 - the halves being
        freely composed, the standing one's lines are simply billed)."""
        wizard = self._wizard()
        wizard.split_invoices = True
        wizard.action_create_invoice()
        services = self.file.invoice_id
        self.file.debours_invoice_id.button_cancel()
        again = self._wizard()
        self.assertEqual(again.reissue_kind, 'debours')
        self.assertEqual(again.customs_fee_billed, 30000,
                         "the fee on the standing half is charged")
        self.assertEqual(again.customs_fee_amount, 0,
                         "and not proposed again")
        self.assertEqual(again.commission_billed, 2000)
        self.assertEqual(again.commission_amount, 0,
                         "the standing half carries the commission")
        again.action_create_invoice()
        self.assertEqual(self.file.invoice_id, services)
        self.assertEqual(self.file.customs_fee_amount, 30000,
                         "the declaration's fee is not rewritten")
        self.assertEqual(self.file.debours_invoice_id.amount_total, 100000)

    def test_35_the_services_half_can_be_issued_again_too(self):
        wizard = self._wizard()
        wizard.split_invoices = True
        wizard.action_create_invoice()
        services, debours = self.file.invoice_id, self.file.debours_invoice_id
        debours.action_post()
        services.button_cancel()
        again = self._wizard()
        self.assertEqual(again.reissue_kind, 'services')
        self.assertEqual(again.standing_invoice_id, debours)
        again.action_create_invoice()
        self.assertEqual(self.file.debours_invoice_id, debours)
        self.assertNotEqual(self.file.invoice_id, services)
        self.assertEqual(self.file.invoice_id.clearance_invoice_kind, 'services')
        self.assertEqual(self.file.invoice_id.amount_untaxed, 32000)
        self.assertTrue(self.file.bill_stands)
        # and the whole bill can be cancelled and issued as ONE invoice
        self.file.invoice_id.button_cancel()
        debours.button_draft()
        debours.button_cancel()
        self.assertFalse(self.file.bill_stands)
        once = self._wizard()
        self.assertFalse(once.reissue_kind)
        once.split_invoices = False
        once.action_create_invoice()
        self.assertEqual(self.file.invoice_id.clearance_invoice_kind, 'full')
        self.assertFalse(self.file.debours_invoice_id)
        self.assertFalse(self.file.billing_split)

    def test_31_a_split_bill_carries_the_shortfall_on_the_disbursements_side(self):
        wizard = self._wizard()
        wizard.split_invoices = True
        wizard.debours_line_ids[0].amount_recharged = 45000
        wizard.review_reason = "Client disputed the terminal charge."
        wizard.action_submit_for_review()
        self.assertTrue(self.file.billing_split, "the choice is recorded")
        self.env['ir.attachment'].create({
            'name': "agreement.pdf", 'res_model': 'logistics.file',
            'res_id': self.file.id, 'raw': b"dummy"})
        self.file.with_user(self.ops_manager).action_approve_recharge_ops()
        self.file.with_user(self.general_manager).action_approve_recharge_gm()
        again = self._wizard()
        self.assertTrue(again.split_invoices,
                        "Resume Billing issues what was asked for")
        again.action_create_invoice()
        debours = self.file.debours_invoice_id
        lines = debours.invoice_line_ids
        self.assertEqual(
            sum(lines.filtered(lambda l: l.account_id == self.engaged)
                .mapped('price_subtotal')), 100000, "47xx still clears at cost")
        self.assertEqual(
            lines.filtered(lambda l: l.account_id == self.undercharge)
            .price_subtotal, -15000)
        self.assertEqual(debours.amount_total, 85000,
                         "the client is charged what was agreed")
        services = self.file.invoice_id
        self.assertFalse(services.invoice_line_ids.filtered(
            lambda l: l.account_id in (self.undercharge, self.engaged)))
        self.assertEqual(services.amount_untaxed, 1700 + 30000)

    def test_32_a_split_needs_something_on_both_sides(self):
        wizard = self._wizard()
        wizard.split_invoices = True
        wizard.commission_rate = 0
        wizard.customs_fee_amount = 0
        with self.assertRaises(UserError):
            wizard.action_create_invoice()
        self.assertFalse(self.file.invoice_id)
        self.assertFalse(self.file.debours_invoice_id)

    def _advance_in_the_ledger(self, amount):
        """Money in, the way Accounting records it (owner 19/09/2026):
        bank debited, the client's own account credited, both lines
        carrying the file's analytic."""
        analytic = {str(self.file.analytic_account_id.id): 100}
        move = self.env['account.move'].create({
            'move_type': 'entry',
            'journal_id': self.cash.id,
            'line_ids': [
                (0, 0, {'account_id': self.cash.default_account_id.id,
                        'partner_id': self.client.id,
                        'debit': amount, 'credit': 0.0,
                        'analytic_distribution': analytic}),
                (0, 0, {'account_id':
                        self.client.property_account_receivable_id.id,
                        'partner_id': self.client.id,
                        'debit': 0.0, 'credit': amount,
                        'analytic_distribution': analytic}),
            ],
        })
        move.action_post()
        return move

    def test_33_each_document_of_a_split_bill_deducts_its_own_advances(self):
        """An advance on the HAD/DAU is an advance on the services; other
        advances are funds put up for the disbursements. The file's
        balance due still nets everything."""
        self._advance_in_the_ledger(20000)
        wizard = self._wizard()
        wizard.split_invoices = True
        wizard.customs_fee_amount = 5000        # replicated as the advance
        self.assertEqual(wizard.advance_had_amount, 5000)
        self.assertEqual(wizard.advance_other_amount, 20000,
                         "read out of the ledger, not typed")
        wizard.action_create_invoice()
        debours, services = self.file.debours_invoice_id, self.file.invoice_id
        self.assertEqual(debours._clearance_advances(), (None, None, 20000))
        self.assertTrue(wizard.advance_had_vat_amount,
                        "the default sales tax applies to the HAD advance")
        self.assertEqual(services._clearance_advances(),
                         (5000, wizard.advance_had_vat_amount, None))
        self.assertEqual(debours._clearance_advance_total(), 20000)
        self.assertEqual(services._clearance_advance_total(),
                         5000 + wizard.advance_had_vat_amount)
        self.assertFalse(debours._clearance_prints_vat())
        self.assertTrue(services._clearance_prints_vat())
        # 100 000 recharged + 2 000 commission + 5 000 HAD and the VAT on
        # those services, less the 5 000 advanced against that HAD, its
        # VAT, and the 20 000 in the ledger
        self.assertAlmostEqual(
            self.file.invoice_balance_due,
            100000 + 7000 + services.amount_tax
            - 25000 - wizard.advance_had_vat_amount, places=2)
        action = self.file.action_preview_invoice()
        self.assertEqual(sorted(action['context']['active_ids']),
                         sorted((debours | services).ids),
                         "Preview shows both documents")
