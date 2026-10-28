"""One clearance file, from opening to closing, done by the roles
themselves (owner, 28/10/2026).

A DIAGNOSTIC, not a regression test: every step is performed by the
role that owns it, as a restricted user, through the screen it uses -
the form is opened with that user's rights the way the browser opens it
(`Form`, which reads with the view's own field list), the button is
pressed as that user. Nothing is done under sudo that a person would do.

Each step runs under its own savepoint. When the role is refused, the
refusal is recorded with its message and the step is then completed as
the superuser, so the walk reaches the end and one run reports every
blocked step. The report is logged as a table; the test fails at the end
if any step was blocked, so CI shows it.
"""

import base64
import contextlib
import logging
import re

from odoo import fields
from odoo.tests import Form, TransactionCase, tagged

from .holding import give_holding_account

_logger = logging.getLogger(__name__)

PDF = base64.b64encode(b"%PDF-1.4 piece justificative")


@tagged('post_install', '-at_install', 'walkthrough')
class TestRoleWalkthrough(TransactionCase):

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
        cls.pending = account('W4711', "Debours a engager", 'liability_current', True)
        cls.advances = account('W42110', "Personnel debours avances", 'asset_current', True)
        cls.income = account('W7062', "Honoraires", 'income')
        cls.commission = account('W7063', "Commissions", 'income')
        cls.service_fee = account('W7064', "HAD", 'income')
        cls.file_fee = account('W7065', "Frais de dossier", 'income')
        cls.under = account('W6582', "Ajustement charge", 'expense')
        cls.over = account('W7582', "Ajustement produit", 'income')
        Journal = env['account.journal']
        cls.sale_journal = Journal.create({'name': "Ventes W", 'type': 'sale', 'code': 'WSAL'})
        cls.misc_journal = Journal.create({'name': "OD W", 'type': 'general', 'code': 'WOD'})
        cls.cash = Journal.create({'name': "Caisse W", 'type': 'cash', 'code': 'WCSH'})
        cls.bank = Journal.create({'name': "Banque W", 'type': 'bank', 'code': 'WBNK'})
        give_holding_account(cls.bank)
        cls.vat = env['account.tax'].create({
            'name': "TVA 19,25% W", 'amount': 19.25,
            'amount_type': 'percent', 'type_tax_use': 'sale'})

        # --- the people --------------------------------------------------
        G = 'elite_clearance.group_clearance_'

        def user(name, *groups):
            return env['res.users'].create({
                'name': name,
                'login': re.sub(r'[^a-z]+', '.', name.lower()).strip('.') + "@walk.test",
                'group_ids': [(6, 0, [env.ref(G + g).id for g in groups])]})

        cls.cs = user("Walk CS Agent", 'customer_service')
        cls.csm = user("Walk Head of CS", 'customer_service_manager')
        cls.ops = user("Walk Ops Agent", 'operations')
        cls.opsm = user("Walk Head of Ops", 'ops_manager')
        cls.tr = user("Walk Transit Agent", 'transit')
        cls.trm = user("Walk Head of Transit", 'transit_manager')
        cls.lg = user("Walk Logistics Agent", 'logistics')
        cls.lgm = user("Walk Head of Logistics", 'logistics_manager')
        cls.fin = user("Walk Finance Agent", 'finance')
        cls.finm = user("Walk Head of Finance", 'finance_manager')
        cls.cashier = user("Walk Cashier", 'cashier')
        cls.tres = user("Walk Treasury", 'treasury')
        cls.bill = user("Walk Billing Agent", 'billing')
        cls.gm = user("Walk General Manager", 'manager')
        cls.roles = {
            'CS': cls.cs, 'CSM': cls.csm, 'OPS': cls.ops, 'OPSM': cls.opsm,
            'TR': cls.tr, 'TRM': cls.trm, 'LG': cls.lg, 'LGM': cls.lgm,
            'FIN': cls.fin, 'FINM': cls.finm, 'CASH': cls.cashier,
            'TRES': cls.tres, 'BILL': cls.bill, 'GM': cls.gm}
        cls.tag = {u.id: t for t, u in cls.roles.items()}
        for agent in (cls.cs, cls.ops, cls.tr, cls.lg):
            env['hr.employee'].create({'name': agent.name, 'user_id': agent.id})

        # --- master data, invented -----------------------------------------
        cls.client = env['res.partner'].create({
            'name': "WALK IMPORTS", 'is_company': True,
            'clearance_invoice_name': "SOCIETE WALK IMPORTS SARL",
            'street': "BP 1000 DOUALA", 'email': "walk@imports.example",
            'vat': "M000000000777W", 'company_registry': "RC/DLA/2026/B/0777"})
        cls.terminal = env['res.partner'].create({
            'name': "Terminal Walk", 'is_company': True, 'supplier_rank': 1,
            'email': "facturation@terminal-walk.example"})
        cls.carrier_a = env['res.partner'].create({
            'name': "Transports Walk A", 'is_company': True, 'supplier_rank': 1,
            'phone': "+237 699 11 11 11", 'email': "a@transports-walk.example"})
        cls.carrier_b = env['res.partner'].create({
            'name': "Transports Walk B", 'is_company': True, 'supplier_rank': 1,
            'phone': "+237 699 22 22 22"})
        cls.port_cat = env['logistics.expense.category'].create({
            'name': "Frais portuaires W", 'code': "W-PORT", 'justification': 'justifiable'})
        cls.transit_cat = env['logistics.expense.category'].create({
            'name': "Frais de transit W", 'code': "W-TRS", 'justification': 'justifiable'})
        cls.transport_cat = env['logistics.expense.category'].create({
            'name': "Transport livraison W", 'code': "W-TLV", 'justification': 'justifiable'})
        cls.service = env['logistics.service.type'].search([('code', '=', 'IM')], limit=1) \
            or env['logistics.service.type'].create({
                'name': "Import Maritime", 'code': "IM", 'commission_rate': 2.0})
        if not cls.service.commission_rate:
            cls.service.commission_rate = 2.0
        cls.port = env['logistics.port'].search([], limit=1) or env['logistics.port'].create(
            {'name': "Douala W", 'code': "WDLA"})
        cls.incoterm = (env['account.incoterms'].search([('code', '=', 'CIF')], limit=1)
                        or env['account.incoterms'].create(
                            {'name': "Cost, Insurance and Freight", 'code': 'CIF'}))
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_oop_payable_account_id': cls.pending.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_fee_account_id': cls.income.id,
            'clearance_commission_account_id': cls.commission.id,
            'clearance_service_fee_account_id': cls.service_fee.id,
            'clearance_file_fee_account_id': cls.file_fee.id,
            'clearance_oop_undercharge_account_id': cls.under.id,
            'clearance_oop_overcharge_account_id': cls.over.id,
            'clearance_sale_journal_id': cls.sale_journal.id,
            'clearance_misc_journal_id': cls.misc_journal.id,
            'clearance_service_tax_ids': [(6, 0, cls.vat.ids)],
            'clearance_transport_vendor_ids': [(6, 0, (cls.carrier_a | cls.carrier_b).ids)],
        })
        # every approver list empty: the groups decide, as on a fresh base
        for name, field in company._fields.items():
            if name.startswith('clearance_') and name.endswith('_approver_ids'):
                company[name] = [(5, 0, 0)]
        cls.results = []

    # ================================================================ harness
    @contextlib.contextmanager
    def step(self, sid, who, what, fallback=None):
        """Run a step as its role; record what happened; on refusal run
        `fallback` (the same act as the superuser) so the walk goes on."""
        user = self.roles.get(who) if isinstance(who, str) else who
        tag = who if isinstance(who, str) else self.tag.get(who.id, who.name)
        try:
            with self.env.cr.savepoint():
                yield user
        except Exception as error:                            # noqa: BLE001
            self.env.invalidate_all()
            text = " ".join(str(error).split())[:300]
            self.results.append((sid, tag, what, 'BLOCKED',
                                 "%s: %s" % (type(error).__name__, text)))
            _logger.warning("WALK %s %s BLOCKED - %s: %s", sid, tag,
                            type(error).__name__, text, exc_info=True)
            if fallback:
                try:
                    with self.env.cr.savepoint():
                        fallback()
                except Exception as error2:                   # noqa: BLE001
                    self.env.invalidate_all()
                    self.results.append((sid, 'SU', what + " (as superuser)", 'BROKEN',
                                         "%s: %s" % (type(error2).__name__,
                                                     " ".join(str(error2).split())[:300])))
                    _logger.warning("WALK %s superuser fallback failed", sid, exc_info=True)
        else:
            self.results.append((sid, tag, what, 'OK', ""))

    def note(self, sid, who, what, status, detail=""):
        self.results.append((sid, who, what, status, detail))

    def check(self, condition, message):
        if not condition:
            raise AssertionError(message)

    def screen(self, sid, record, roles, what="opens the screen"):
        """Open the record's form as each role, the browser's path."""
        for tag in roles:
            with self.step(sid, tag, "%s: %s %s" % (what, record._name, record.display_name)) as u:
                Form(record.with_user(u))

    def attach(self, record, user, name="piece.pdf", **extra):
        vals = {'name': name, 'res_model': record._name, 'res_id': record.id,
                'datas': PDF}
        vals.update(extra)
        return self.env['ir.attachment'].with_user(user).create(vals)

    def tasks(self, user, kind):
        return self.env['clearance.task'].with_user(user).search([('kind', '=', kind)])

    def queued(self, user, kind, record):
        return any(t.res_model == record._name and t.res_id == record.id
                   for t in self.tasks(user, kind))

    def capture(self, file, user, **vals):
        """Add a Disbursement, through the dialog, as `user`."""
        ctx = file.with_user(user).action_add_expense()['context']
        f = Form(self.env['logistics.expense.capture.wizard'].with_user(user)
                 .with_context(**ctx))
        for name, value in vals.items():
            setattr(f, name, value)
        wizard = f.save()
        self.attach(wizard, user, "devis.pdf")
        before = file.expense_ids
        wizard.action_submit_close()
        file.invalidate_recordset()
        return file.expense_ids - before

    def pay(self, exp, user, receipt):
        wizard = self.env['logistics.expense.settle.wizard'].with_user(
            user).with_context(active_id=exp.id).create({})
        if receipt:
            doc = self.attach(wizard, user, "recu.pdf")
            wizard.write({'attachment_ids': [(4, doc.id)]})
        wizard.action_pay()

    def su_pay(self, exp, receipt):
        wizard = self.env['logistics.expense.settle.wizard'].with_context(
            active_id=exp.id).create({})
        if receipt:
            doc = self.attach(wizard, self.env.user, "recu.pdf")
            wizard.write({'attachment_ids': [(4, doc.id)]})
        wizard.action_pay()

    # ================================================================ walk
    def test_01_one_file_start_to_finish(self):
        try:
            self._walk()
        finally:
            self._report()

    def _walk(self):
        Expense = self.env['logistics.expense']

        # ---------------------------------------------------- A. opening
        file = self.env['logistics.file']
        vals = {
            'partner_id': self.client, 'service_type_id': self.service,
            'customs_regime': 'im4', 'transport_by_company': 'yes',
            'bl_awb_ref': "WALKBL0000001", 'client_reference': "CDE-WALK",
            'supplier_name': "SHANDONG WALK", 'goods_description': "CARREAUX CERAMIQUE",
            'cargo_value': 41250000.0, 'cargo_value_currency_id': self.env.company.currency_id,
            'shipment_type': 'container', 'importer_name': "WALK IMPORTS",
            'incoterm_id': self.incoterm, 'port_id': self.port,
            'container_count': 2, 'container_type': "40",
            'package_count': 860, 'weight_kg': 14367.0}

        def su_create():
            nonlocal file
            file = self.env['logistics.file'].create(
                {k: (v.id if hasattr(v, 'id') else v) for k, v in vals.items()})

        with self.step('A1', 'CS', "creates the file on the form", su_create) as u:
            f = Form(self.env['logistics.file'].with_user(u))
            for name, value in vals.items():
                setattr(f, name, value)
            file = f.save()
            file = self.env['logistics.file'].browse(file.id)
            self.check(file.transport_by_company == 'yes', "the transport answer was kept")

        with self.step('A2', 'CS', "receives the documents on the checklist",
                       lambda: file.document_ids.write({'received': True})) as u:
            f = Form(file.with_user(u))
            for i in range(len(f.document_ids)):
                with f.document_ids.edit(i) as line:
                    line.received = True
            f.save()
            self.check(all(file.document_ids.filtered('is_mandatory').mapped('received')),
                       "every mandatory document received")

        with self.step('A3', 'CS', "requests the opening",
                       lambda: file.action_request_opening()) as u:
            file.with_user(u).action_request_opening()
        with self.step('A4', 'CSM', "sees the opening in My Tasks") as u:
            self.check(self.queued(u, 'file_open', file), "file_open row for the Head of CS")
        self.screen('A5', file, ['CSM'])
        with self.step('A6', 'CSM', "approves the opening - work starts",
                       lambda: file.action_approve_opening()) as u:
            file.with_user(u).action_approve_opening()
            self.check(file.state == 'in_progress', "in progress")
        # every role opens the file
        self.screen('A7', file, list(self.roles))
        with self.step('A8', 'LG', "is handed the transport quotation in My Tasks") as u:
            self.check(self.queued(u, 'transport_quote', file), "transport_quote row")

        # ---------------------------------------------------- B. transport
        req = self.env['logistics.transport.request']

        def su_request():
            nonlocal req
            req = self.env['logistics.transport.request'].create({
                'file_id': file.id, 'category_id': self.transport_cat.id,
                'object_description': "2 x 40 carreaux",
                'delivery_location': "Entrepot client, Bonaberi"})
            for vendor, amount, sel in ((self.carrier_a, 120000, True),
                                        (self.carrier_b, 135000, False)):
                q = self.env['logistics.transport.quotation'].create({
                    'request_id': req.id, 'vendor_id': vendor.id,
                    'transport_amount': amount})
                self.attach(q, self.env.user, "offre.pdf")

        with self.step('B1', 'LG', "opens the task and keys two quotations", su_request) as u:
            task = self.tasks(u, 'transport_quote').filtered(lambda t: t.res_id == file.id)
            action = task.with_user(u).action_open()
            f = Form(self.env['logistics.transport.request'].with_user(u)
                     .with_context(**action['context']))
            f.category_id = self.transport_cat
            f.delivery_location = "Entrepot client, Bonaberi"
            for vendor, amount, sel in ((self.carrier_a, 120000, True),
                                        (self.carrier_b, 135000, False)):
                with f.quotation_ids.new() as q:
                    q.vendor_id = vendor
                    q.transport_amount = amount
                    if vendor == self.carrier_a:
                        q.payment_scheme = 'advance'
                        q.advance_percent = 30.0
                        q.payment_conditions = "Solde a la livraison"
            req = f.save()
            req = self.env['logistics.transport.request'].browse(req.id)
            for q in req.quotation_ids:
                self.attach(q, u, "offre.pdf")
            self.check(req.quotation_ids.filtered(lambda q: q.vendor_id == self.carrier_a)
                       .vendor_phone == "+237 699 11 11 11", "the phone from the vendor record")
        with self.step('B2', 'LG', "prints a quotation") as u:
            self.env['ir.actions.report'].with_user(u)._render_qweb_html(
                'elite_clearance.report_transport_quotation', req.quotation_ids[:1].ids)
        with self.step('B3', 'LG', "submits for approval", lambda: req.action_submit()) as u:
            req.with_user(u).action_submit()
        for sid, tag, kind, method in (('B4', 'OPSM', 'transport_ops', 'action_approve_ops'),
                                       ('B5', 'CSM', 'transport_cs', 'action_approve_cs'),
                                       ('B6', 'GM', 'transport_gm', 'action_approve_gm')):
            with self.step(sid + 'a', tag, "sees the quotation in My Tasks") as u:
                self.check(self.queued(u, kind, req), "%s row" % kind)
            self.screen(sid + 'b', req, [tag])
            # the Head of Service Operations retains the offer as they sign
            # (owner 28/10/2026), the two others confirm it
            alpha = req.quotation_ids.filtered(lambda q: q.vendor_id == self.carrier_a)

            def sign(m=method):
                if m == 'action_approve_ops':
                    return req._retain_and_approve(alpha)
                return getattr(req, m)()
            with self.step(sid + 'c', tag, "signs (%s)" % method, sign) as u:
                outcome = getattr(req.with_user(u), method)()
                if isinstance(outcome, dict) and outcome.get('res_model'):
                    f = Form(self.env[outcome['res_model']].with_user(u)
                             .with_context(**outcome['context']))
                    f.quotation_id = alpha
                    f.save().action_confirm()
        with self.step('B7', 'GM', "the order went out and the disbursements exist") as u:
            self.check(req.state == 'approved', "approved, reads %s" % req.state)
            self.check(req.order_name and req.order_sent, "order numbered and e-mailed")
            self.check(len(req.expense_ids) == 2, "advance + balance: %s" % len(req.expense_ids))
        transport_exps = req.expense_ids
        self.screen('B8', req, ['LG', 'FIN'], "reads the approved request")

        # ---------------------------------------------------- C. disbursements
        port = Expense
        with self.step('C1', 'OPS', "keys a port charge through the dialog") as u:
            port = self.capture(file, u, category_id=self.port_cat, description="Manutention",
                                amount=100000, vendor_id=self.terminal, journal_id=self.cash)
            self.check(port.state == 'submitted', "submitted")
            self.check(port.originating_team == 'operations', "Operations' cost")
        if not port:
            port = Expense.create({'file_id': file.id, 'category_id': self.port_cat.id,
                                  'description': "Manutention", 'amount': 100000,
                                  'vendor_id': self.terminal.id, 'journal_id': self.cash.id,
                                  'originating_team': 'operations'})
            self.attach(port, self.env.user, "devis.pdf")
            port.action_submit()
        advance = Expense
        with self.step('C2', 'TR', "keys a staff advance through the dialog") as u:
            advance = self.capture(file, u, category_id=self.transit_cat,
                                   description="Frais de transit", amount=40000,
                                   journal_id=self.cash, is_advance=True)
            self.check(advance.payment_mode == 'advance' and advance.originating_team == 'transit',
                       "an advance, Transit's")
        if not advance:
            advance = Expense.create({'file_id': file.id, 'category_id': self.transit_cat.id,
                                     'description': "Frais de transit", 'amount': 40000,
                                     'journal_id': self.cash.id, 'payment_mode': 'advance',
                                     'employee_id': self.tr.employee_id.id,
                                     'originating_team': 'transit'})
            advance.action_submit()
        bankcost = Expense
        with self.step('C3', 'CS', "keys a bank-paid cost through the dialog") as u:
            bankcost = self.capture(file, u, category_id=self.port_cat, description="Redevance",
                                    amount=60000, vendor_id=self.terminal, journal_id=self.bank)
        if not bankcost:
            bankcost = Expense.create({'file_id': file.id, 'category_id': self.port_cat.id,
                                      'description': "Redevance", 'amount': 60000,
                                      'vendor_id': self.terminal.id, 'journal_id': self.bank.id,
                                      'originating_team': 'customer_service'})
            self.attach(bankcost, self.env.user, "devis.pdf")
            bankcost.action_submit()

        for sid, exp, head in (('C4', port, 'OPSM'), ('C5', advance, 'TRM'), ('C6', bankcost, 'CSM')):
            with self.step(sid + 'a', head, "sees %s in My Tasks" % exp.name) as u:
                self.check(self.queued(u, 'expense_approve', exp), "expense_approve row")
            self.screen(sid + 'b', exp, [head])
            with self.step(sid + 'c', head, "approves %s" % exp.name,
                           lambda e=exp: e.action_approve()) as u:
                exp.with_user(u).action_approve()

        for sid, exp in (('C7', port), ('C8', advance), ('C9', bankcost),
                         ('C10', transport_exps[:1]), ('C11', transport_exps[1:2])):
            if not exp:
                continue
            with self.step(sid + 'a', 'FIN', "sees %s to prepare" % exp.name) as u:
                self.check(self.queued(u, 'settlement_key', exp), "settlement_key row")
            self.screen(sid + 'b', exp, ['FIN'])
            with self.step(sid + 'c', 'FIN', "confirms the channel and sends %s" % exp.name,
                           lambda e=exp: e.action_submit_settlement()) as u:
                if exp in transport_exps:
                    exp.with_user(u).write({'journal_id': self.bank.id})
                exp.with_user(u).action_submit_settlement()
            with self.step(sid + 'd', 'FINM', "signs the settlement of %s" % exp.name,
                           lambda e=exp: e.action_approve_settlement()) as u:
                self.check(self.queued(u, 'settlement_approve', exp), "settlement_approve row")
                exp.with_user(u).action_approve_settlement()
            payer = 'CASH' if exp.journal_id.type == 'cash' else 'TRES'
            kind = 'disburse_cash' if payer == 'CASH' else 'disburse_bank'
            receipt = payer == 'TRES'
            with self.step(sid + 'e', payer, "pays %s" % exp.name,
                           lambda e=exp, r=receipt: self.su_pay(e, r)) as u:
                self.check(self.queued(u, kind, exp), "%s row" % kind)
                self.pay(exp, u, receipt)
                self.check(exp.state == 'settled', "settled")

        # the cash collected is signed for by whoever collected it
        for sid, exp, who in (('C12', port, 'OPS'), ('C13', advance, 'TR')):
            with self.step(sid, who, "signs off the cash collected for %s" % exp.name,
                           lambda e=exp: e.action_sign_off_cash()) as u:
                self.check(self.queued(u, 'cash_signoff', exp), "cash_signoff row")
                exp.with_user(u).action_sign_off_cash()
        with self.step('C14', 'CS', "sends the payment evidence to the third party") as u:
            action = bankcost.with_user(u).action_send_payment_evidence()
            composer = self.env['mail.compose.message'].with_user(u).with_context(
                action['context']).create({'body': "<p>Ci-joint.</p>"})
            composer._action_send_mail()

        # the advance: justified by its holder, accepted by Transit, signed by Finance
        with self.step('C15', 'TR', "justifies the advance (own task)",
                       lambda: advance.action_submit_justification()) as u:
            self.check(self.queued(u, 'advance_justify', advance), "advance_justify row")
            self.attach(advance, u, "recus.pdf")
            advance.with_user(u).action_submit_justification()
        with self.step('C16', 'TRM', "accepts the justification",
                       lambda: advance.action_justify()) as u:
            self.check(self.queued(u, 'justification_approve', advance), "justification_approve row")
            advance.with_user(u).action_justify()
        with self.step('C17', 'FINM', "signs the reclassification",
                       lambda: advance.action_justify_finance()) as u:
            advance.with_user(u).action_justify_finance()
            self.check(advance.state == 'justified', "justified")

        # ---------------------------------------------------- D. closing ops
        # the customs fee is the billing screen's, not the file's: nothing
        # for Operations to key before closing
        with self.step('D1', 'OPSM', "sees the file to close in My Tasks") as u:
            self.check(self.queued(u, 'ops_close', file), "ops_close row")
        with self.step('D2', 'OPSM', "closes for operations",
                       lambda: file.action_close_operations()) as u:
            file.with_user(u).action_close_operations()
            self.check(file.state == 'ops_closed', "OK for billing, reads %s" % file.state)

        # ---------------------------------------------------- E. billing
        invoices = self.env['account.move']

        def su_bill():
            nonlocal invoices
            before = file._client_invoices()
            self.env['logistics.billing.wizard'].with_context(
                active_id=file.id).create({}).action_create_invoice()
            invoices = file._client_invoices() - before

        with self.step('E1', 'BILL', "sees the file in My Tasks") as u:
            self.check(self.queued(u, 'billing', file), "billing row")
        self.screen('E2', file, ['BILL'])
        with self.step('E3', 'BILL', "issues the invoice on the billing screen", su_bill) as u:
            action = file.with_user(u).action_open_billing() \
                if hasattr(file, 'action_open_billing') else {'context': {'active_id': file.id}}
            ctx = dict(action.get('context') or {}, active_id=file.id)
            f = Form(self.env['logistics.billing.wizard'].with_user(u).with_context(**ctx))
            wizard = f.save()
            before = file.sudo()._client_invoices()
            wizard.action_create_invoice()
            invoices = file.sudo()._client_invoices() - before
            self.check(invoices, "an invoice was issued")
        for inv in invoices:
            self.screen('E4', inv, ['BILL'])
            with self.step('E5', 'BILL', "previews the clearance document") as u:
                self.env['ir.actions.report'].with_user(u)._render_qweb_html(
                    'elite_clearance.report_clearance_invoice', inv.ids)
            with self.step('E6', 'BILL', "confirms %s" % (inv.name or "the invoice"),
                           lambda i=inv: i.action_post()) as u:
                inv.with_user(u).action_post()
        with self.step('E7', 'BILL', "closes the file", lambda: file.action_mark_complete()) as u:
            file.with_user(u).action_mark_complete()
            self.check(file.state == 'done', "closed")

        # ---------------------------------------------------- F. reopening
        reason = self.env.ref('elite_clearance.reopen_reason_other', raise_if_not_found=False)
        with self.step('F1', 'CSM', "reopens the file for billing") as u:
            self.env['logistics.file.reopen.wizard'].with_user(u).create({
                'file_id': file.id, 'reason_id': reason.id, 'target_state': 'ops_closed',
                'reason': "Avoir a emettre."}).action_reopen()
            self.check(file.state == 'ops_closed', "back with billing")
        self.screen('F2', file, list(self.roles), "reads the reopened file")

    # ================================================================ report
    def _report(self):
        lines = ["", "ROLE WALK-THROUGH - one file, every step by its role", "",
                 "| Step | Role | What | Result | Detail |", "|---|---|---|---|---|"]
        for sid, who, what, status, detail in self.results:
            lines.append("| %s | %s | %s | %s | %s |" % (
                sid, who, what.replace("|", "/"), status, detail.replace("|", "/")))
        blocked = [r for r in self.results if r[3] != 'OK']
        lines.append("")
        lines.append("%s steps, %s blocked or broken" % (len(self.results), len(blocked)))
        _logger.info("\n".join(lines))
        if blocked:
            _logger.error("WALK-THROUGH: %s step(s) blocked or broken:\n%s", len(blocked),
                          "\n".join("%s %s %s - %s" % (r[0], r[1], r[2], r[4]) for r in blocked))
        self.assertFalse(blocked, "%s step(s) blocked; see the table in the log" % len(blocked))
