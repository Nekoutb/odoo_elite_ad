"""Pictures of the real application, for the user manual and the UAT script.

The owner cannot be asked to screenshot fifty screens by hand, and a
manual drawn from memory is a manual that lies the first time a label
changes. CI already drives a real Chrome through this module, so the
same browser takes the pictures: every screen is the application as it
actually renders.

The database is branded and populated first - ELIMELEC SARL, plausible
files standing at every stage of their workflow, disbursements at each
step of theirs - because a manual illustrated with "YourCompany" and
empty lists teaches nobody anything. Every client, supplier and staff
name below is INVENTED: the manual circulates, and a real customer's
details do not belong in a document that circulates (owner,
11/09/2026).

Opt-in, because it is slow: set CLEARANCE_MANUAL_SHOTS. CI sets it on
the test job and the images come back under screenshots/ in the
browser-install artifact.

Every shot is attempted even when an earlier one fails, and the test
reports all the failures together at the end: one run should tell us
about every broken selector, not just the first. The records a screen
needs are built in the test itself, each group under its own
savepoint: a fixture that cannot be built costs its own pictures and
nothing else (08/10/2026).
"""

import base64
import contextlib
import logging
import os
import pathlib
import time

import odoo.tools
from odoo import fields
from odoo.tests import HttpCase, tagged
from odoo.tests.common import ChromeBrowser, get_db_name
from .holding import give_holding_account

_logger = logging.getLogger(__name__)

SHOOT = os.environ.get('CLEARANCE_MANUAL_SHOTS')

DEBOURS = [
    ("Retrait tardif", 23850),
    ("RTC Acconage & relevage", 1467524),
    ("Surestaries", 3094977),
    ("Transport Dry MSC", 220640),
]

RECEIPT = base64.b64encode(b"%PDF-1.4 recu de caisse")
# the role logins the v14 screens are taken as (invented people)
PASSWORD = "Camera-Clearance-2026"


@tagged('post_install', '-at_install')
class TestManualScreenshots(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not SHOOT:
            return
        env = cls.env
        company = env.company

        # --- the company the manual is written for -------------------
        company.write({
            'name': "ELIMELEC SARL",
            'street': "2eme Niveau Immeuble la Rose, Akwa",
            'city': "Douala", 'zip': "BP 5077",
            'phone': "(+237) 233 43 21 09",
            'email': "contact@elimelec-cm.example",
            'vat': "M051612521065D",
            'company_registry': "RC/DLA/2018/B/2056",
            # the printed receipts carry the country (24/10/2026)
            'country_id': env.ref('base.cm').id,
        })
        env.ref('base.user_admin').write({
            'name': "A. MBARGA", 'password': 'admin'})

        if not company.chart_template:
            env['account.chart.template'].try_loading('generic_coa', company)
        # The manual must not quote dollars at a Douala clearing agent.
        # The company's CURRENCY cannot be swapped - account.company
        # refuses it once any journal item exists, and in a shared test
        # database they always do - so the currency it already has is
        # made to present as the franc: same symbol, same whole-franc
        # rounding as XAF. Cosmetic, and confined to the test database
        # that produces these pictures.
        # Only the symbol: the rounding cannot be reduced either once
        # entries exist, and the currency itself cannot be swapped.
        company.currency_id.write({'symbol': "FCFA", 'position': 'after'})
        Account = env['account.account']

        def account(code, name, kind, reconcile=False):
            return Account.create({'code': code, 'name': name,
                                   'account_type': kind,
                                   'reconcile': reconcile})

        cls.engaged = account('M4716', "Debours engages", 'asset_current', True)
        cls.advances = account('M42110', "Personnel debours avances",
                               'asset_current', True)
        cls.income = account('M7062', "Honoraires de transit", 'income')
        cls.under = account('M6582', "Ajustement debours (charge)", 'expense')
        cls.over = account('M7582', "Ajustement debours (produit)", 'income')
        cls.sale_journal = env['account.journal'].create({
            'name': "Factures clients", 'type': 'sale', 'code': 'MSAL'})
        cls.cash = env['account.journal'].create({
            'name': "Caisse principale", 'type': 'cash', 'code': 'MCSH'})
        cls.bank = env['account.journal'].create({
            'name': "AFRILAND FIRST BANK", 'type': 'bank', 'code': 'MAFB'})
        give_holding_account(cls.bank)
        cls.vat = env['account.tax'].create({
            'name': "TVA 19,25%", 'amount': 19.25,
            'amount_type': 'percent', 'type_tax_use': 'sale'})
        company.write({
            'clearance_oop_account_id': cls.engaged.id,
            'clearance_advance_account_id': cls.advances.id,
            'clearance_fee_account_id': cls.income.id,
            'clearance_commission_account_id': cls.income.id,
            'clearance_service_fee_account_id': cls.income.id,
            'clearance_oop_undercharge_account_id': cls.under.id,
            'clearance_oop_overcharge_account_id': cls.over.id,
            'clearance_sale_journal_id': cls.sale_journal.id,
            'clearance_service_tax_ids': [(6, 0, cls.vat.ids)],
        })

        # --- an invented client, supplier and declarant --------------
        cls.client = env['res.partner'].create({
            'name': "SONICAM", 'is_company': True,
            'clearance_invoice_name':
                "SOCIETE NOUVELLE DES IMPORTS DU CAMEROUN",
            'street': "BP 4477 DOUALA - ZONE INDUSTRIELLE BASSA",
            'phone': "(+237) 691 000 111",
            'email': "imports@sonicam.example",
            'vat': "M071300046804A",
            'company_registry': "RC/DLA/2014/B/0771"})
        cls.vendor = env['res.partner'].create({
            'name': "Douala International Terminal",
            'is_company': True, 'supplier_rank': 1,
            'email': "facturation@dit-terminal.example"})
        cls.category = env['logistics.expense.category'].create({
            'name': "Frais portuaires", 'code': "M-PORT",
            'justification': 'justifiable'})
        cls.service = env['logistics.service.type'].search(
            [('code', '=', 'IM')], limit=1)
        cls.port = env['logistics.port'].search([], limit=1)
        cls.employee = env['hr.employee'].create({'name': "J. ETOUNDI"})
        # the person taking the pictures also holds a cash advance, so
        # My Tasks shows "Justify your cash advance" as the holder sees it
        # (demo data already gives the administrator an employee, and an
        # employee's user is unique per company - reuse it)
        admin = env.ref('base.user_admin')
        cls.holder = env['hr.employee'].search([
            ('user_id', '=', admin.id), ('company_id', '=', company.id)],
            limit=1)
        if cls.holder:
            cls.holder.write({'name': "A. MBARGA"})
        else:
            cls.holder = env['hr.employee'].create({
                'name': "A. MBARGA", 'user_id': admin.id})

        # a file being worked, with disbursements standing at each stage
        cls.file_work = cls._new_file("MSCU7741203")
        cls._receive(cls.file_work)
        cls._open(cls.file_work)
        keyed = [cls._disbursement(cls.file_work, d, a) for d, a in DEBOURS]
        cls.exp_submitted = keyed[1]
        cls.exp_submitted.action_submit()
        cls.exp_approved = keyed[2]
        cls.exp_approved.action_submit()
        cls.exp_approved.action_approve()

        # a file ready to bill
        cls.file_bill = cls._ready_to_bill("MEDUW8830155")

        # and one already billed, for the invoice chapter
        cls.file_done = cls._ready_to_bill("CMAU4410987", DEBOURS[1:2])
        cls.invoice = cls._bill(cls.file_done)

    # ------------------------------------------------------------- fixtures
    @classmethod
    def _new_file(cls, ref):
        return cls.env['logistics.file'].create({
            'user_id': cls.env.ref('base.user_admin').id,
            'partner_id': cls.client.id,
            'service_type_id': cls.service.id,
            'customs_regime': 'im4', 'transport_by_company': 'no',
            'bl_awb_ref': ref,
            'client_reference': "CDE-2026-0413",
            'supplier_name': "SHANDONG CHUNLONG IMP & EXP",
            'customs_declaration_ref': "2026IM0540",
            'goods_description': "CARREAUX CERAMIQUE",
            'cargo_value': 41250000.0,
            # every Cargo & Routing field the form requires in draft: a
            # draft left short of one cannot be saved, and a header button
            # saves before it acts - the click then does nothing, with no
            # server call and no error (49_refuse_reason, 12/10/2026)
            'cargo_value_currency_id': cls.env.company.currency_id.id,
            'shipment_type': 'container',
            'importer_name': "SONICAM",
            'incoterm_id': cls.env['account.incoterms'].search(
                [('code', '=', 'CIF')], limit=1).id or False,
            'port_id': cls.port.id,
            'employee_id': cls.employee.id,
            'container_count': 2, 'container_type': "40",
            'package_count': 860, 'weight_kg': 14367.0})

    @classmethod
    def _receive(cls, file, leave_one_outstanding=False):
        """Tick the checklist the way the office does. Work cannot
        start while a mandatory document is missing - that gate is
        the point of the waiver chapter, so the picture shows a real
        checklist rather than a bypassed one."""
        lines = file.document_ids
        if leave_one_outstanding:
            lines = lines[1:]
        lines.write({'received': True,
                     'date_received': fields.Datetime.now()})

    @classmethod
    def _open(cls, file):
        """The real path (owner, 02/10/2026): the agent asks, the Head
        of Customer Service signs, and the signature starts the work."""
        file.action_request_opening()
        file.action_approve_opening()

    @classmethod
    def _disbursement(cls, file, description, amount, **extra):
        vals = {'file_id': file.id, 'category_id': cls.category.id,
                'description': description, 'amount': amount,
                'journal_id': cls.cash.id}
        if 'employee_id' not in extra:
            vals['vendor_id'] = cls.vendor.id
        vals.update(extra)
        return cls.env['logistics.expense'].create(vals)

    @classmethod
    def _approve_settlement(cls, expense):
        expense.action_submit()
        expense.action_approve()
        expense.action_submit_settlement()
        expense.action_approve_settlement()

    @classmethod
    def _pay(cls, expense):
        """Disburse through the dialog, with the till receipt attached:
        nothing is paid out without evidence (owner, 01/10/2026)."""
        wizard = cls.env['logistics.expense.settle.wizard'].with_context(
            active_id=expense.id).create({})
        receipt = cls.env['ir.attachment'].create({
            'name': "recu_caisse.pdf", 'res_model': wizard._name,
            'res_id': wizard.id, 'datas': RECEIPT})
        wizard.write({'attachment_ids': [(4, receipt.id)]})
        wizard.action_pay()

    @classmethod
    def _settle(cls, expense):
        cls._approve_settlement(expense)
        cls._pay(expense)

    @classmethod
    def _ready_to_bill(cls, ref, debours=DEBOURS):
        file = cls._new_file(ref)
        cls._receive(file)
        cls._open(file)
        for description, amount in debours:
            cls._settle(cls._disbursement(file, description, amount))
        file.customs_fee_amount = 256974
        file.action_close_operations()
        return file

    @classmethod
    def _bill(cls, file, post=False):
        cls.env['logistics.billing.wizard'].with_context(
            active_id=file.id).create({}).action_create_invoice()
        invoice = file.invoice_id
        invoice.invoice_date = fields.Date.context_today(invoice)
        if post:
            invoice.action_post()
        return invoice

    # ------------------------------------------------------------------
    def _evaluate(self, browser, expression):
        """Run an expression in the page and return its value.

        _websocket_request already unwraps the envelope, so the payload
        is {'result': {'type': ..., 'value': ...}} - one level, not two.
        Reading it one key too deep returned None for everything, which
        looked exactly like "the element is not there" (11/09/2026).
        """
        answer = browser._websocket_request('Runtime.evaluate', params={
            'expression': expression, 'awaitPromise': False})
        return (answer or {}).get('result', {}).get('value')

    def _click(self, browser, selector):
        if selector.startswith('tab:'):
            label = selector[4:]
            outcome = self._evaluate(browser, """
                (() => {
                    const el = [...document.querySelectorAll('.o_notebook_headers .nav-link')]
                        .find(a => a.textContent.trim() === %r);
                    if (!el) { return "missing"; }
                    el.click();
                    return "clicked";
                })()
            """ % label)
            if outcome != "clicked":
                raise AssertionError("no tab %s" % label)
            time.sleep(1.2)
            return
        outcome = self._evaluate(browser, """
            (() => {
                const el = document.querySelector(%r);
                if (!el) { return "missing"; }
                el.click();
                return "clicked";
            })()
        """ % selector)
        if outcome != "clicked":
            raise AssertionError("nothing matched %s. Present: %s"
                                 % (selector, self._inventory(browser)))
        time.sleep(1.6)          # let Owl render what the click opened

    def _scroll_to(self, browser, selector):
        found = self._evaluate(browser, """
            (() => {
                const el = document.querySelector(%r);
                if (!el) { return "missing"; }
                el.scrollIntoView({block: "center"});
                return "scrolled";
            })()
        """ % selector)
        if found != "scrolled":
            raise AssertionError("nothing matched %s. Present: %s"
                                 % (selector, self._inventory(browser)))
        time.sleep(0.9)

    def _wait_for(self, browser, selector, timeout=25):
        """_wait_ready RETURNS on timeout rather than raising, so a
        missing element looks like a rendered page. Check it."""
        browser._wait_ready(
            "!!document.querySelector(%r)" % selector, timeout=timeout)
        if self._evaluate(browser, "!!document.querySelector(%r)" % selector):
            return
        raise AssertionError("%s never appeared. Present: %s"
                             % (selector, self._inventory(browser)))

    def _inventory(self, browser):
        """What the page actually offers, for when a selector misses."""
        return self._evaluate(browser, """
            (() => {
                const names = [...document.querySelectorAll("[name]")]
                    .map(e => e.tagName.toLowerCase() + "[" +
                              e.getAttribute("name") + "]");
                return [...new Set(names)].slice(0, 70).join(" ");
            })()
        """)

    # ------------------------------------------------------------------
    def _build_scenes(self):
        """The records the newer chapters show, each group under its own
        savepoint so that one that cannot be built costs only its own
        pictures. Returns {name: record_or_None} and the list of groups
        that failed."""
        cls = type(self)
        scenes = {}
        skipped = []

        def scene(name, build):
            try:
                with self.env.cr.savepoint():
                    scenes.update(build())
            except Exception as error:                        # noqa: BLE001
                self.env.invalidate_all()
                skipped.append("%s -> %s" % (name, error))

        def opening():
            draft = cls._new_file("OOLU2209911")
            cls._receive(draft)
            requested = cls._new_file("HLCU4471002")
            cls._receive(requested)
            requested.action_request_opening()
            refused = cls._new_file("MRKU6630075")
            cls._receive(refused)
            refused.action_request_opening()
            refused.write({'opening_note': (
                "La valeur en douane ne correspond pas a la facture "
                "fournisseur : verifier avant ouverture.")})
            refused.action_refuse_opening()
            return {'file_draft': draft, 'file_requested': requested,
                    'file_refused': refused}

        def waiver():
            waiting = cls._new_file("TCLU7781230")
            cls._receive(waiting, leave_one_outstanding=True)
            asked = cls._new_file("TEMU4452109")
            cls._receive(asked, leave_one_outstanding=True)
            asked.write({'waiver_reason': (
                "Original du connaissement attendu par DHL le 12/10 ; "
                "le navire est a quai et les surestaries courent.")})
            asked.action_request_waiver()
            return {'file_waiver': waiting, 'file_waiver_req': asked}

        def payment():
            to_pay = cls._disbursement(
                cls.file_work, "Frais de manutention terminal", 184500)
            cls._approve_settlement(to_pay)
            paid = cls._disbursement(
                cls.file_work, "Scanner conteneur", 61000)
            cls._settle(paid)
            sent = cls._disbursement(
                cls.file_work, "Plombage conteneur", 15000)
            sent.action_submit()
            sent.action_approve()
            sent.action_submit_settlement()
            return {'exp_pay': to_pay, 'exp_paid': paid, 'exp_sent': sent,
                    # the entry the payment made, every line labelled
                    # `<category> / <file>` (owner, 10/10/2026)
                    'move_paid': paid.settlement_move_id}

        def advance():
            file = cls._new_file("SEGU5518870")
            cls._receive(file)
            cls._open(file)

            def staff_advance(description, amount):
                exp = cls._disbursement(file, description, amount,
                                        employee_id=cls.holder.id)
                cls._settle(exp)
                return exp

            held = staff_advance("Frais de transit portuaire", 150000)
            submitted = staff_advance("Droits de timbre et photocopies", 42500)
            self.env['ir.attachment'].create({
                'name': "justificatifs.pdf",
                'res_model': 'logistics.expense', 'res_id': submitted.id,
                'datas': RECEIPT})
            submitted.action_submit_justification()
            signed = staff_advance("Transport des plis en douane", 25000)
            self.env['ir.attachment'].create({
                'name': "recus_taxi.pdf",
                'res_model': 'logistics.expense', 'res_id': signed.id,
                'datas': RECEIPT})
            signed.action_submit_justification()
            signed.action_justify()
            return {'file_adv': file, 'exp_adv': held,
                    'exp_just': submitted, 'exp_just_ops': signed}

        def recharge():
            file = cls._ready_to_bill("CMAU5520018")
            file.write({
                'recharge_amount': file.oop_total - 150000,
                'recharge_reason': (
                    "Geste commercial convenu avec le client : une partie "
                    "des surestaries reste a notre charge.")})
            return {'file_recharge': file}

        def posted():
            file = cls._ready_to_bill("OOLU1193340")
            return {'file_posted': file,
                    'invoice_posted': cls._bill(file, post=True)}

        def closed():
            file = cls._ready_to_bill("MSKU2240911", DEBOURS[:2])
            cls._bill(file, post=True)
            file.action_mark_complete()
            return {'file_closed': file}

        def partial():
            file = cls._ready_to_bill("TGHU6604472", DEBOURS[:2])
            cls._bill(file, post=True)
            self.env['logistics.file.reopen.wizard'].create({
                'reason_id': self.env.ref('elite_clearance.reopen_reason_other').id, 'file_id': file.id, 'target_state': 'in_progress',
                'reason': "Facture de surestaries recue apres facturation."
            }).action_reopen()
            cls._settle(cls._disbursement(file, *DEBOURS[2]))
            file.action_close_operations()
            return {'file_partial': file}

        def void():
            file = cls._ready_to_bill("MSKU8812001", DEBOURS[:1])
            invoice = cls._bill(file, post=True)
            self.env['logistics.invoice.cancel.wizard'].create({
                'invoice_id': invoice.id,
                'reason': "Facture emise au mauvais client ; a refaire.",
            }).action_cancel_invoice()
            return {'invoice_void': invoice}

        def credit():
            file = cls._ready_to_bill("HLXU3309876")
            invoice = cls._bill(file, post=True)
            wizard = self.env['logistics.invoice.credit.wizard'].with_context(
                active_id=invoice.id).create({
                    'reason': "Surestaries facturees deux fois : la ligne "
                              "est annulee."})
            wizard.line_ids[:1].write({'selected': True})
            wizard.action_create_credit_note()
            note = self.env['account.move'].search([
                ('logistics_file_id', '=', file.id),
                ('move_type', '=', 'out_refund')], limit=1)
            return {'credit_note': note}

        def receipt():
            payment = self.env['account.payment'].create({
                'payment_type': 'inbound', 'partner_type': 'customer',
                'partner_id': cls.client.id, 'amount': 1500000,
                'journal_id': cls.bank.id,
                'date': fields.Date.context_today(self.env.user)})
            payment.action_post()
            return {'payment': payment}

        # --- Saturday 10/10/2026 (19.0.45 - 19.0.47) ---------------------
        def review():
            """A recharge above cost, each line saying why; the Head of
            Service Operations reads it on the billing screen itself."""
            file = cls._ready_to_bill("TRHU3391120")
            wizard = self.env['logistics.billing.wizard'].with_context(
                active_id=file.id).create({})
            line = wizard.debours_line_ids.filtered(
                lambda l: l.name == "Surestaries")[:1] or wizard.debours_line_ids[:1]
            line.write({
                'amount_recharged': line.amount_engaged + 75000,
                'comment': "Surestaries majorees : 3 jours d'attente "
                           "imputables au client."})
            wizard.action_submit_for_review()
            return {'file_review': file}

        def voucher():
            """Two disbursements paid from the till: the voucher the system
            printed at Disburse / Pay, and the signed copy the cashier
            brought back for the second one."""
            printed = cls._disbursement(cls.file_work, "Timbres fiscaux", 12500)
            cls._settle(printed)
            signed = cls._disbursement(
                cls.file_work, "Frais de passage en douane", 37000)
            cls._settle(signed)
            self.env['ir.attachment'].create({
                'name': "avance_frais_signee.pdf",
                'res_model': 'logistics.expense', 'res_id': signed.id,
                'datas': RECEIPT, 'clearance_kind': 'signed'})
            return {'exp_voucher': printed, 'exp_signed': signed}

        # --- UAT v12 (owner, 24/10/2026) ------------------------------------
        MIG = {'clearance_migration': True}

        def legacy_settings():
            """The four migration accounts, the miscellaneous journal and
            the TEESE payment channels - what Settings asks for before a
            load (19.0.55)."""
            Account = self.env['account.account']

            def account(code, name, kind, reconcile=False):
                return Account.create({'code': code, 'name': name,
                                       'account_type': kind,
                                       'reconcile': reconcile})
            legacy_oop = account('M471100', "Debours ancien systeme",
                                 'asset_current', True)
            vat = account('M443100', "TVA collectee", 'liability_current')
            gain = account('M758801', "Gain sur debours", 'income_other')
            loss = account('M658801', "Perte sur debours", 'expense')
            misc = self.env['account.journal'].create({
                'name': "Operations diverses", 'type': 'general',
                'code': 'MJOD'})
            self.env.company.write({
                'clearance_legacy_oop_account_id': legacy_oop.id,
                'clearance_vat_account_id': vat.id,
                'clearance_oop_gain_account_id': gain.id,
                'clearance_oop_loss_account_id': loss.id,
                'clearance_misc_journal_id': misc.id,
            })
            Channel = self.env['clearance.payment.channel']
            Channel.create({'name': "CAISSE PRINCIPALE", 'journal_id': cls.cash.id,
                            'contra_account_id': account(
                                'M571101', "Caisse principale en transit",
                                'asset_current', True).id})
            Channel.create({'name': "AFRILAND", 'journal_id': cls.bank.id})
            return {'legacy_settings': self.env.company}

        def legacy_file(name, opened, **extra):
            vals = {'name': name, 'partner_id': cls.client.id,
                    'service_type_id': cls.service.id,
                    'date_opened': opened, 'customs_regime': 'im4', 'transport_by_company': 'no',
                    'bl_awb_ref': "MSCU" + name[-4:] + "118", 'client_reference': "REF-TEST", 'supplier_name': "FOURNISSEUR TEST",
                    'goods_description': "PIECES DETACHEES AUTOMOBILES",
                    'cargo_value': 18500000.0, 'package_count': 120,
                    'weight_kg': 9800.0, 'shipment_type': 'container',
                    'container_count': 1, 'container_type': "20",
                    'importer_name': "SONICAM", 'port_id': cls.port.id,
                    'cargo_value_currency_id': self.env.company.currency_id.id,
                    'incoterm_id': self.env['account.incoterms'].search(
                        [('code', '=', 'CIF')], limit=1).id or False}
            vals.update(extra)
            file = self.env['logistics.file'].with_context(**MIG).create(vals)
            file.write({'state': 'in_progress'})
            return file

        def legacy_expense(file, description, amount, target, teese_ref,
                           paid_on="2026-09-10", channel="CAISSE PRINCIPALE",
                           accounting='post', advance=False, **extra):
            vals = {'file_id': file.id, 'category_id': cls.category.id,
                    'description': description, 'amount': amount,
                    'teese_ref': teese_ref, 'target_state': target,
                    'accounting': accounting,
                    'date_requested': "2026-09-01",
                    'date_submitted': "2026-09-01 08:00:00",
                    'date_approved': "2026-09-02 08:00:00"}
            if advance:
                vals.update({'payment_mode': 'advance',
                             'employee_id': cls.holder.id})
            else:
                vals['vendor_id'] = cls.vendor.id
            if channel:
                vals['teese_channel'] = channel
            if target in ('settled', 'justified'):
                vals['date_settled'] = paid_on + " 10:00:00"
            if target == 'justified':
                vals['date_justified'] = paid_on + " 12:00:00"
            vals.update(extra)
            return self.env['logistics.expense'].with_context(**MIG).create(vals)

        def legacy_invoice(file, number, debours, services=(), vat=0.0,
                           when="2026-09-15", refund=False):
            lines = []
            for row in debours:
                lines.append((0, 0, {
                    'name': row[0], 'quantity': 1, 'price_unit': row[1],
                    'clearance_category': 'debours',
                    'is_handling': bool(row[2]) if len(row) > 2 else False,
                    'tax_ids': [(5, 0, 0)]}))
            for name, amount, kind in services:
                lines.append((0, 0, {
                    'name': name, 'quantity': 1, 'price_unit': amount,
                    'clearance_category': 'prestation',
                    'clearance_service_kind': kind, 'tax_ids': [(5, 0, 0)]}))
            if vat:
                lines.append((0, 0, {
                    'name': "TVA", 'quantity': 1, 'price_unit': vat,
                    'clearance_category': 'vat', 'tax_ids': [(5, 0, 0)]}))
            return self.env['account.move'].with_context(**MIG).create({
                'move_type': 'out_refund' if refund else 'out_invoice',
                'journal_id': cls.sale_journal.id,
                'partner_id': file.partner_id.id, 'name': number,
                'invoice_date': when, 'invoice_date_due': when,
                'logistics_file_id': file.id, 'teese_ref': number,
                'invoice_line_ids': lines})

        def legacy():
            """Files loaded from TEESE and finalized: one billed and fully
            paid (its result a gain, its staff advance closed without
            documents), one with three documents (one result entry), one
            open with costs awaiting payment and advances on both sides
            of the cutoff, one billed with a cost awaiting the Sage
            confirmation, one re-opened for additional billing."""
            paid = legacy_file("2026IM0188", "2026-04-07")
            legacy_expense(paid, "Droits et taxes de douane", 4120000,
                           'settled', "FA26040911", paid_on="2026-08-12",
                           accounting='record_only')
            legacy_expense(paid, "Frais de magasinage", 365000, 'settled',
                           "FA26041004", paid_on="2026-09-05")
            adv = legacy_expense(paid, "Frais de transit portuaire", 150000,
                                 'settled', "FA26041009", paid_on="2026-09-08",
                                 advance=True)
            inv_paid = legacy_invoice(
                paid, "EL26IM0188",
                debours=[("Droits et taxes", 4120000), ("Magasinage", 400000),
                         ("Transit portuaire", 165000),
                         ("Handling", 120000, True)],
                services=[("Honoraires Agrees en Douane", 310000, 'customs_fee'),
                          ("Commission sur debours", 46850, 'commission')],
                vat=68694, when="2026-09-16")
            several = legacy_file("2026IM0203", "2026-04-21")
            legacy_expense(several, "Droits et taxes de douane", 2600000,
                           'settled', "FA26041122", paid_on="2026-08-20",
                           accounting='record_only')
            legacy_invoice(several, "EL26IM0203A", debours=[("Droits et taxes", 1500000)],
                           when="2026-09-10")
            legacy_invoice(several, "EL26IM0203B", debours=[("Droits et taxes", 1300000)],
                           when="2026-09-21")
            legacy_invoice(several, "AV26IM0203", debours=[("Droits et taxes", 100000)],
                           when="2026-09-25", refund=True)
            # below the numbering scene's 2026IM0214: a later name would
            # block the series from continuing (CI, 24/10/2026)
            open_file = legacy_file("2026IM0141", "2026-03-02")
            legacy_expense(open_file, "Droits et taxes de douane", 3310000,
                           'settled', "FA26060712", paid_on="2026-08-28",
                           accounting='record_only')
            waiting = legacy_expense(
                open_file, "Frais de scanner", 285000, 'approved', "FA26060818",
                channel=None, sage_match="AFB-2214 03/09/2026 proposed")
            legacy_expense(open_file, "Timbres et photocopies", 22500, 'settled',
                           "FA26060820", paid_on="2026-08-15",
                           accounting='record_only', advance=True)
            recent = legacy_expense(open_file, "Transport des plis en douane",
                                    40000, 'settled', "FA26060902",
                                    paid_on="2026-09-22", advance=True)
            pending = legacy_file("2026IM0197", "2026-04-14")
            legacy_expense(pending, "Droits et taxes de douane", 1980000,
                           'settled', "FA26041030", paid_on="2026-08-19",
                           accounting='record_only')
            sage = legacy_expense(
                pending, "Surestaries", 412000, 'approved', "FA26041101",
                channel=None, sage_match="AFB-2237 09/09/2026 proposed")
            legacy_invoice(pending, "EL26IM0197",
                           debours=[("Droits et taxes", 1980000), ("Surestaries", 412000)],
                           when="2026-09-12")
            reopened = legacy_file("2026IM0176", "2026-03-30")
            legacy_expense(reopened, "Droits et taxes de douane", 1450000,
                           'settled', "FA26040402", paid_on="2026-08-05",
                           accounting='record_only')
            legacy_invoice(reopened, "EL26IM0176",
                           debours=[("Droits et taxes", 1500000)], when="2026-09-03")
            files = paid | several | open_file | pending | reopened
            files.action_migration_finalize()
            self.env['logistics.file.reopen.wizard'].create({
                'file_id': reopened.id,
                'reason_id': self.env.ref(
                    'elite_clearance.reopen_reason_additional_expenditure').id,
                'reason': "Facture de scanner recue apres la facturation TEESE.",
                'target_state': 'in_progress'}).action_reopen()
            result_move = paid._result_moves()[:1]
            return {'legacy_paid': paid, 'legacy_invoice': inv_paid,
                    'legacy_several': several, 'legacy_open': open_file,
                    'legacy_waiting': waiting, 'legacy_recent': recent,
                    'legacy_sage': sage, 'legacy_reopened': reopened,
                    'legacy_advance': adv, 'legacy_result': result_move}

        def handling():
            """A new bill carrying the Handling component (19.0.56)."""
            file = cls._ready_to_bill("MSKU9931270", DEBOURS[:2])
            hand = self.env['logistics.billing.service'].search(
                [('is_handling', '=', True)], limit=1)
            wizard = self.env['logistics.billing.wizard'].with_context(
                active_id=file.id).create({
                    'service_line_ids': [(0, 0, {
                        'service_id': hand.id, 'name': hand.name,
                        'amount': 300000})]})
            wizard.action_create_invoice()
            invoice = file.invoice_id
            invoice.invoice_date = fields.Date.context_today(invoice)
            invoice.action_post()
            return {'file_handling': file, 'invoice_handling': invoice}

        def customer_gap():
            """A customer with no NIU: the file opens, the invoice is
            refused (owner, 21/10/2026)."""
            partner = self.env['res.partner'].create({
                'name': "CAMEROUN TEXTILES INDUSTRIES", 'is_company': True,
                'street': "BP 1133 DOUALA - BONABERI",
                'company_registry': "RC/DLA/2011/B/0309"})
            file = cls._new_file("TEMU8820034")
            file.write({'partner_id': partner.id, 'importer_name': partner.name})
            cls._receive(file)
            cls._open(file)
            ready = cls._new_file("OOLU6610722")
            ready.write({'partner_id': partner.id, 'importer_name': partner.name})
            cls._receive(ready)
            cls._open(ready)
            cls._settle(cls._disbursement(ready, *DEBOURS[1]))
            ready.customs_fee_amount = 256974
            ready.action_close_operations()
            return {'file_gap': file, 'file_gap_ready': ready}

        def bank():
            """A disbursement paid by the Treasury from the bank, and the
            bank's statement lines as the bank exports them."""
            paid = cls._disbursement(cls.file_work, "Frais de relevage", 212000,
                                     journal_id=cls.bank.id)
            cls._settle(paid)
            Line = self.env['account.bank.statement.line']
            today = fields.Date.context_today(self.env.user)
            lines = Line.create([
                {'journal_id': cls.bank.id, 'date': today,
                 'payment_ref': "VIR DOUALA INTERNATIONAL TERMINAL FACT 2026-0413",
                 'partner_id': cls.vendor.id, 'amount': -212000},
                {'journal_id': cls.bank.id, 'date': today,
                 'payment_ref': "FRAIS TENUE DE COMPTE",
                 'amount': -15000},
                {'journal_id': cls.bank.id, 'date': today,
                 'payment_ref': "VIR SONICAM REGLEMENT EL26IM0019",
                 'partner_id': cls.client.id, 'amount': 2500000},
            ])
            action = self.env['ir.actions.act_window'].create({
                'name': "Transactions - AFRILAND FIRST BANK",
                'res_model': 'account.bank.statement.line',
                'view_mode': 'list',
                'domain': "[('journal_id', '=', %d)]" % cls.bank.id})
            return {'bank_paid': paid, 'bank_lines': lines,
                    'bank_transactions': action}

        def till():
            """The till's own movements outside the application, grouped
            in the day's cash register with the counted balance."""
            Line = self.env['account.bank.statement.line']
            today = fields.Date.context_today(self.env.user)
            lines = Line.create([
                {'journal_id': cls.cash.id, 'date': today,
                 'payment_ref': "Approvisionnement caisse depuis AFB",
                 'amount': 500000},
                {'journal_id': cls.cash.id, 'date': today,
                 'payment_ref': "Carburant vehicule de service - recu n 117",
                 'amount': -25000},
            ])
            register = self.env['account.bank.statement'].create({
                'name': "Caisse du %s" % today.strftime('%d/%m/%Y'),
                'journal_id': cls.cash.id,
                'line_ids': [(6, 0, lines.ids)],
                'balance_end_real': lines[0].amount + lines[1].amount})
            action = self.env['ir.actions.act_window'].create({
                'name': "Transactions - Caisse principale",
                'res_model': 'account.bank.statement.line',
                'view_mode': 'list',
                'domain': "[('journal_id', '=', %d)]" % cls.cash.id})
            return {'till_register': register, 'till_transactions': action}

        def cash_receipt():
            """A customer's advance brought in cash: a receipt on the till,
            then put against the file."""
            payment = self.env['account.payment'].create({
                'payment_type': 'inbound', 'partner_type': 'customer',
                'partner_id': cls.client.id, 'amount': 1000000,
                'journal_id': cls.cash.id,
                'memo': "Avance dossier - recu n 118 - remis par M. NGO",
                'date': fields.Date.context_today(self.env.user)})
            payment.action_post()
            return {'cash_payment': payment}


        # --- UAT v14 (owner, 28/10/2026): the screens of UAT-52 to UAT-88,
        # several of them as the role concerned, logged in as that role
        G = 'elite_clearance.group_clearance_'
        people = self.people = {}

        def attach(record, user=None, kind=None, name="justificatif.pdf"):
            vals = {'name': name, 'res_model': record._name,
                    'res_id': record.id, 'datas': RECEIPT}
            if kind:
                vals['clearance_kind'] = kind
            Attachment = self.env['ir.attachment']
            return (Attachment.with_user(user) if user else Attachment).create(vals)

        def roles():
            for login, name, group in (
                    ('cam.ops', "P. NGONO", 'operations'),
                    ('cam.opsm', "R. ABENA", 'ops_manager'),
                    ('cam.cs', "C. EBOGO", 'customer_service'),
                    ('cam.csm', "M. FOTSO", 'customer_service_manager'),
                    ('cam.tr', "T. NANA", 'transit'),
                    ('cam.lg', "L. ATANGANA", 'logistics'),
                    ('cam.gm', "G. ESSOMBA", 'manager')):
                user = self.env['res.users'].create({
                    'name': name, 'login': login, 'password': PASSWORD,
                    'group_ids': [(6, 0, [self.env.ref(G + group).id])]})
                people[login] = user
                if group in ('operations', 'transit', 'logistics'):
                    self.env['hr.employee'].create(
                        {'name': name, 'user_id': user.id})
            return {}

        def urgent():
            ops = people['cam.ops']
            category = self.env['logistics.expense.category'].create({
                'name': "Débours urgent", 'code': "M-URG",
                'justification': 'justifiable', 'is_urgent': True})
            exp = self.env['logistics.expense'].with_user(ops).create({
                'file_id': cls.file_work.id, 'category_id': category.id,
                'description': "Frais de BL - document a suivre",
                'amount': 45000, 'vendor_id': cls.vendor.id,
                'journal_id': cls.cash.id})
            exp.with_user(ops).action_submit()
            exp.with_user(people['cam.opsm']).action_approve()
            return {'exp_urgent': exp}

        def cancelled():
            ops = people['cam.ops']
            exp = self.env['logistics.expense'].with_user(ops).create({
                'file_id': cls.file_work.id, 'category_id': cls.category.id,
                'description': "Pesage - annule", 'amount': 18000,
                'vendor_id': cls.vendor.id, 'journal_id': cls.cash.id})
            attach(exp, ops)
            exp.with_user(ops).action_submit()
            exp.with_user(ops).action_cancel_expense()
            return {'exp_cancelled': exp}

        def refund():
            exp = cls._disbursement(cls.file_work, "Avoir terminal - remboursement", -30000)
            attach(exp)
            cls._settle(exp)
            return {'exp_refund': exp}

        def signoff():
            exp = cls._disbursement(cls.file_work, "Frais de scanner", 25000)
            attach(exp)
            cls._settle(exp)
            exp.action_sign_off_cash()
            return {'exp_signoff': exp,
                    'accrual_move': cls.exp_approved.accrual_move_id}

        def net_zero():
            file = cls._ready_to_bill("MSCU5512870", DEBOURS[:2])
            first, second = file.expense_ids.filtered(lambda e: e.amount > 0)[:2]
            first.write({'recharge_amount': first.amount + 40000})
            second.write({'recharge_amount': second.amount - 40000})
            return {'file_net_zero': file}

        def nondecl():
            partner = self.env['res.partner'].create({
                'name': "KAMTRANS NEGOCE", 'is_company': True,
                'clearance_invoice_name': "KAMTRANS NEGOCE SARL",
                'street': "BP 3310 DOUALA", 'email': "contact@kamtrans.example",
                'vat': "M091800012345K", 'company_registry': "RC/DLA/2019/B/1103",
                'clearance_non_declarable': True})
            file = cls._new_file("MAEU6610442")
            file.partner_id = partner
            cls._receive(file)
            cls._open(file)
            cls._settle(cls._disbursement(file, "Surestaries", 640000))
            file.customs_fee_amount = 150000
            file.action_close_operations()
            invoice = cls._bill(file, post=True)
            return {'partner_nd': partner, 'invoice_nd': invoice}

        def transport():
            lg, opsm = people['cam.lg'], people['cam.opsm']
            category = self.env['logistics.expense.category'].create({
                'name': "Transport livraison", 'code': "M-TLV",
                'justification': 'justifiable'})
            carrier_a = self.env['res.partner'].create({
                'name': "TRANSPORTS MBOUDA & FILS", 'is_company': True,
                'supplier_rank': 1, 'phone': "(+237) 699 41 22 10",
                'email': "devis@mbouda-transports.example"})
            carrier_b = self.env['res.partner'].create({
                'name': "SOTRACAM LOGISTIQUE", 'is_company': True,
                'supplier_rank': 1, 'phone': "(+237) 677 10 54 88"})
            self.env.company.clearance_transport_vendor_ids = [
                (6, 0, (carrier_a | carrier_b).ids)]

            def file_yes(ref):
                file = cls._new_file(ref)
                file.transport_by_company = 'yes'
                cls._receive(file)
                cls._open(file)
                return file
            file = file_yes("MSCU9028871")
            fresh = file_yes("MSCU9028893")
            Request = self.env['logistics.transport.request'].with_user(lg)
            Quote = self.env['logistics.transport.quotation'].with_user(lg)

            def request(offers, location="Entrepot SONICAM, Bonaberi"):
                req = Request.create({
                    'file_id': file.id, 'category_id': category.id,
                    'object_description': "2 x 40' CARREAUX CERAMIQUE",
                    'delivery_location': location})
                quotes = []
                for vendor, amount, selected, advance in offers:
                    vals = {'request_id': req.id, 'vendor_id': vendor.id,
                            'transport_amount': amount,
                            'vendor_reference': "DEV-2026-%d" % (amount // 1000)}
                    if advance:
                        vals.update({'payment_scheme': 'advance',
                                     'advance_percent': advance,
                                     'payment_conditions': "Solde a la livraison, sur bon de livraison signe"})
                    quote = Quote.create(vals)
                    attach(quote, lg, name="offre_%s.pdf" % vendor.name.split()[0].lower())
                    quotes.append(quote)
                return req, quotes
            draft, quotes = request([(carrier_a, 120000, True, 30.0),
                                     (carrier_b, 135000, False, 0.0)])
            tier, _q = request([(carrier_a, 200000, True, 0.0)])
            cs_turn, _q = request([(carrier_a, 110000, True, 0.0),
                                   (carrier_b, 118000, False, 0.0)])
            cs_turn.with_user(lg).action_submit()
            cs_turn.with_user(opsm)._retain_and_approve(cs_turn.quotation_ids[:1])
            done, _q = request([(carrier_a, 125000, True, 30.0),
                                (carrier_b, 140000, False, 0.0)])
            done.with_user(lg).action_submit()
            done.with_user(opsm)._retain_and_approve(done.quotation_ids[:1])
            done.with_user(people['cam.csm']).action_approve_cs()
            done.with_user(people['cam.gm']).action_approve_gm()
            return {'transport_draft': draft, 'transport_quote': quotes[0],
                    'transport_tier': tier, 'transport_cs_turn': cs_turn,
                    'transport_approved': done, 'file_transport': file,
                    'file_transport_fresh': fresh}

        def head_keyed():
            opsm = people['cam.opsm']
            exp = self.env['logistics.expense'].with_user(opsm).create({
                'file_id': cls.file_work.id, 'category_id': cls.category.id,
                'description': "Location chariot elevateur", 'amount': 85000,
                'vendor_id': cls.vendor.id, 'journal_id': cls.cash.id})
            attach(exp, opsm)
            exp.with_user(opsm).action_submit()
            return {'exp_head': exp}

        def undercharge():
            file = cls._ready_to_bill("TGHU7730918", DEBOURS[:2])
            file.with_context(clearance_recharge_sync=True).write({
                'recharge_amount': file.oop_total - 50000,
                'recharge_reason': "Geste commercial accorde au client.",
                'recharge_state': 'ops_approved'})
            return {'file_undercharge': file}

        def advance_nodoc():
            exp = cls._disbursement(cls.file_work, "Avance timbres", 20000,
                                    employee_id=cls.holder.id)
            cls._settle(exp)
            return {'exp_adv_nodoc': exp}

        def waiver_refused():
            ops, opsm = people['cam.ops'], people['cam.opsm']
            file = cls._new_file("MEDU1188350")
            cls._receive(file)
            cls._open(file)
            exp = self.env['logistics.expense'].with_user(ops).create({
                'file_id': file.id, 'category_id': cls.category.id,
                'description': "Avance frais de magasinage", 'amount': 60000,
                'employee_id': ops.employee_id.id, 'journal_id': cls.cash.id})
            exp.with_user(ops).action_submit()
            exp.with_user(opsm).action_approve()
            exp = self.env['logistics.expense'].browse(exp.id)
            exp.action_submit_settlement()
            exp.action_approve_settlement()
            cls._pay(exp)
            file.with_user(ops).write({'advance_waiver_reason':
                                       "Recus attendus la semaine prochaine."})
            file.with_user(ops).action_request_advance_waiver()
            return {'file_waiver_refused': file}

        def numbering():
            """The last Teese reference, so numbering continues from it.
            Built LAST: every file opened after it takes the next number."""
            cls.service.write({'legacy_last_file_ref': "2026IM0214"})
            return {'numbering': cls.service}

        for name, build in (("opening", opening), ("waiver", waiver),
                            ("payment", payment), ("advance", advance),
                            ("recharge", recharge), ("posted", posted),
                            ("closed", closed), ("partial", partial),
                            ("void", void), ("credit", credit),
                            ("receipt", receipt), ("review", review),
                            ("voucher", voucher),
                            ("legacy_settings", legacy_settings),
                            ("legacy", legacy), ("handling", handling),
                            ("customer_gap", customer_gap), ("bank", bank),
                            ("till", till), ("cash_receipt", cash_receipt),
                            ("roles", roles), ("urgent", urgent),
                            ("cancelled", cancelled), ("refund", refund),
                            ("signoff", signoff), ("net_zero", net_zero),
                            ("nondecl", nondecl), ("transport", transport),
                            ("head_keyed", head_keyed),
                            ("undercharge", undercharge),
                            ("advance_nodoc", advance_nodoc),
                            ("waiver_refused", waiver_refused),
                            ("numbering", numbering)):
            scene(name, build)
        return scenes, skipped

    # ------------------------------------------------------------------
    def test_01_the_screens_the_manual_shows(self):
        if not SHOOT:
            self.skipTest("set CLEARANCE_MANUAL_SHOTS to capture the manual")

        scenes, skipped = self._build_scenes()
        for line in skipped:
            _logger.info("manual screenshots: scene not built: %s", line)

        failures = []
        taken = []
        browser = ChromeBrowser(self, headless=True)
        with self.allow_requests(browser=browser), contextlib.ExitStack() as atexit:
            atexit.enter_context(browser.cleanup)
            self.authenticate('admin', 'admin', browser=browser)
            self.cr.flush()
            self.cr.clear()

            current = ['admin']

            def as_user(login):
                if current[0] != login:
                    self.authenticate(login, 'admin' if login == 'admin' else PASSWORD,
                                      browser=browser)
                    current[0] = login

            def shot(name, url, wait=".o_content", clicks=(), scroll=None,
                     then=None, user='admin'):
                """One screen. A failure is recorded, never raised: one
                run should report every broken selector at once.

                save_test_file insists the prefix matches \\w*_ - a hyphen
                raises inside the screenshot's own callback, where nothing
                reports it.
                """
                try:
                    as_user(user)
                    browser.navigate_to("%s%s" % (self.base_url(), url),
                                        wait_stop=True)
                    self._wait_for(browser, wait)
                    # wait for each thing just before touching it: a
                    # scroll target inside a dialog does not exist until
                    # the click that opens the dialog has happened
                    for selector in clicks:
                        if not selector.startswith('tab:'):
                            self._wait_for(browser, selector, timeout=15)
                        self._click(browser, selector)
                    if then:
                        self._wait_for(browser, then, timeout=15)
                    if scroll:
                        self._wait_for(browser, scroll, timeout=15)
                        self._scroll_to(browser, scroll)
                    time.sleep(1.0)
                    browser.take_screenshot(
                        "manual_%s_" % name).result(timeout=30)
                    taken.append(name)
                except Exception as error:                    # noqa: BLE001
                    failures.append("%s -> %s" % (name, error))

            def action(xmlid, module='elite_clearance'):
                return self.env.ref('%s.%s' % (module, xmlid)).id

            def scene_shot(key, name, url_fmt, **kw):
                """A shot of a scene record, skipped when the scene could
                not be built (already reported above)."""
                record = scenes.get(key)
                if record:
                    shot(name, url_fmt % record.id, **kw)

            files = action('action_logistics_file')
            expenses = action('action_logistics_expense')
            form = "/odoo/action-%d/%%d" % files
            expense_form = "/odoo/action-%d/%%d" % expenses
            modal = ".modal .o_form_view"
            by_action = "button[name='%d']"

            # 1-2  the application, and where the work waits
            shot("01_files", "/odoo/action-%d" % files)
            shot("02_my_tasks", "/odoo/action-%d"
                 % action('action_clearance_tasks'))

            # 3  opening a file
            shot("03_new_file", "/odoo/action-%d/new" % files,
                 wait=".o_form_view")
            shot("04_file_open", form % self.file_work.id, wait=".o_form_view")
            shot("05_cargo_routing", form % self.file_work.id,
                 wait=".o_form_view", scroll=".o_field_widget[name='not_containerised']")
            scene_shot('file_draft', "19_opening_request", form,
                       wait=".o_form_view")
            scene_shot('file_requested', "20_opening_approve", form,
                       wait=".o_form_view")
            scene_shot('file_refused', "21_opening_refused", form,
                       wait=".o_form_view")

            # 4  the document checklist, and the waiver
            shot("06_checklist", form % self.file_work.id, wait=".o_form_view",
                 scroll=".o_field_widget[name='document_ids']")
            scene_shot('file_waiver', "22_waiver_request", form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='waiver_reason']")
            scene_shot('file_waiver_req', "23_waiver_approve", form,
                       wait=".o_form_view")

            # 5  recording a disbursement
            shot("07_expense_list", form % self.file_work.id,
                 wait=".o_form_view",
                 scroll=".o_field_widget[name='expense_ids']")
            shot("08_expense_dialog", form % self.file_work.id,
                 wait=".o_form_view",
                 clicks=["button[name='action_add_expense']"])

            # 6  approving it, keying the payment, paying it
            shot("09_expense_submitted", expense_form % self.exp_submitted.id,
                 wait=".o_form_view")
            shot("10_expense_settlement", expense_form % self.exp_approved.id,
                 wait=".o_form_view")
            scene_shot('exp_sent', "47_settlement_approve", expense_form,
                       wait=".o_form_view")
            scene_shot('exp_pay', "24_expense_pay", expense_form,
                       wait=".o_form_view")
            scene_shot('exp_pay', "25_settle_dialog", expense_form,
                       wait=".o_form_view",
                       clicks=["button[name='action_open_settle_wizard']"],
                       then=modal)
            scene_shot('exp_paid', "26_expense_paid", expense_form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='payment_evidence_ids']")
            scene_shot('exp_paid', "27_send_evidence", expense_form,
                       wait=".o_form_view",
                       clicks=["button[name='action_send_payment_evidence']"],
                       then=modal)

            # 7  a cash advance, and its justification
            scene_shot('exp_adv', "28_advance_justify", expense_form,
                       wait=".o_form_view")
            scene_shot('exp_just', "29_justification_ops", expense_form,
                       wait=".o_form_view")
            scene_shot('exp_just_ops', "30_justification_finance",
                       expense_form, wait=".o_form_view")
            scene_shot('file_adv', "31_advance_gate", form,
                       wait=".o_form_view")

            # 8  closing for operations
            shot("32_ops_close_refused", form % self.file_work.id,
                 wait=".o_form_view",
                 clicks=["button[name='action_close_operations']"],
                 then=".modal")
            shot("11_ops_close", form % self.file_bill.id, wait=".o_form_view")

            # 9  billing, the recharge review and the split
            shot("12_billing_dialog", form % self.file_bill.id,
                 wait=".o_form_view",
                 clicks=["button[name='action_open_billing']"])
            shot("13_billing_totals", form % self.file_bill.id,
                 wait=".o_form_view",
                 clicks=["button[name='action_open_billing']"],
                 scroll="%s .oe_subtotal_footer" % modal)
            shot("18_billing_split", form % self.file_bill.id,
                 wait=".o_form_view",
                 clicks=["button[name='action_open_billing']",
                         "%s .o_field_widget[name='split_invoices'] input"
                         % modal],
                 scroll="%s .oe_subtotal_footer" % modal)
            scene_shot('file_recharge', "33_recharge_approve", form,
                       wait=".o_form_view")

            # 10  the invoice, and the document the client receives
            shot("14_invoice_form", "/odoo/account.move/%d" % self.invoice.id,
                 wait=".o_form_view")
            shot("15_invoice_document",
                 "/report/html/elite_clearance.report_clearance_invoice/%d"
                 % self.invoice.id, wait=".o_clearance_invoice")
            scene_shot('file_posted', "34_file_close", form,
                       wait=".o_form_view")

            # 11  withdrawing a bill
            scene_shot('invoice_posted', "35_credit_wizard",
                       "/odoo/account.move/%d", wait=".o_form_view",
                       clicks=[by_action % action('action_invoice_credit_wizard')],
                       then=modal)
            scene_shot('invoice_posted', "36_cancel_wizard",
                       "/odoo/account.move/%d", wait=".o_form_view",
                       clicks=[by_action % action('action_invoice_cancel_wizard')],
                       then=modal)
            scene_shot('invoice_void', "37_invoice_cancelled",
                       "/odoo/account.move/%d", wait=".o_form_view")
            scene_shot('credit_note', "38_credit_note",
                       "/odoo/account.move/%d", wait=".o_form_view")

            # 12  closing, reopening, billing what arrived late
            scene_shot('file_closed', "39_file_closed", form,
                       wait=".o_form_view")
            # a billed file is locked: its reopening is the "Re-open for
            # Additional Billing" button, which opens the same wizard
            scene_shot('file_closed', "40_reopen_wizard", form,
                       wait=".o_form_view",
                       clicks=["button[name='action_reopen_for_billing']"],
                       then=modal)
            scene_shot('file_partial', "41_billing_partial", form,
                       wait=".o_form_view",
                       clicks=["button[name='action_open_billing']"],
                       scroll="%s .o_field_widget[name='billed_line_ids']" % modal)

            # 13  a client's advance, received in Accounting
            scene_shot('payment', "42_payment_receipt",
                       "/odoo/account.payment/%d", wait=".o_form_view")
            scene_shot('payment', "43_payment_attribution",
                       "/odoo/account.payment/%d", wait=".o_form_view",
                       clicks=["button[name='action_clearance_attribute']"],
                       then=modal)

            # 14  reporting, settings and roles
            shot("16_turnaround", "/odoo/action-%d"
                 % action('action_clearance_turnaround'))
            shot("17_settings", "/odoo/action-%d"
                 % action('action_clearance_config_settings'),
                 wait=".o_form_view")
            shot("44_gm_settings", "/odoo/action-%d"
                 % action('action_clearance_settings_wizard'),
                 wait=".o_form_view")
            shot("45_user_roles", "/odoo/action-%d/%d"
                 % (action('action_res_users', 'base'),
                    self.env.ref('base.user_admin').id),
                 wait=".o_form_view")
            shot("46_invoices", "/odoo/action-%d"
                 % action('action_clearance_invoices'))

            # 15  Saturday 10/10/2026: numbering, a refusal's reason, the
            #     review on the billing screen, the till voucher, the
            #     ledger labels, the VAT-exempt customer
            if scenes.get('numbering'):
                shot("48_file_numbering", "/odoo/action-%d"
                     % action('action_logistics_service_type_numbering'))
            scene_shot('file_requested', "49_refuse_reason", form,
                       wait=".o_form_view",
                       clicks=["button[name='action_open_rejection']"],
                       then=modal)
            scene_shot('file_review', "50_billing_review", form,
                       wait=".o_form_view",
                       clicks=["button[name='action_open_billing_review']"],
                       then=modal)
            scene_shot('file_review', "51_line_comments", form,
                       wait=".o_form_view",
                       clicks=["button[name='action_open_billing_review']"],
                       scroll="%s .o_field_widget[name='debours_line_ids']" % modal)
            scene_shot('exp_voucher', "52_cash_voucher", expense_form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='cash_voucher_ids']")
            scene_shot('exp_voucher', "53_voucher_document",
                       "/report/html/elite_clearance.report_cash_voucher/%d",
                       wait=".o_clearance_voucher")
            # no signed paper copy since 28/10/2026: the generated voucher
            # and the sign-off are the box the manual shows
            scene_shot('exp_signed', "54_signed_voucher", expense_form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='cash_voucher_ids']")
            scene_shot('move_paid', "55_ledger_labels", "/odoo/account.move/%d",
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='line_ids']")
            shot("56_customer_vat", "/odoo/res.partner/%d" % self.client.id,
                 wait=".o_form_view",
                 scroll=".o_field_widget[name='clearance_vat_exempt']")

            # 16  UAT v12 (24/10/2026): reopening reasons, the migration
            #     settings, Handling, the customer gap
            shot("57_reopen_reasons", "/odoo/action-%d"
                 % action('action_logistics_reopen_reason'))
            shot("58_reopenings", "/odoo/action-%d"
                 % action('action_logistics_file_reopening'))
            if scenes.get('legacy_settings'):
                shot("59_legacy_settings", "/odoo/action-%d"
                     % action('action_clearance_settings_wizard'),
                     wait=".o_form_view",
                     scroll=".o_field_widget[name='clearance_legacy_oop_account_id']")
                shot("60_payment_channels", "/odoo/action-%d"
                     % action('action_clearance_payment_channel'))
            shot("61_expense_numbering", "/odoo/action-%d" % expenses)
            scene_shot('invoice_handling', "62_invoice_handling",
                       "/odoo/account.move/%d", wait=".o_form_view",
                       scroll=".o_field_widget[name='invoice_line_ids']")
            scene_shot('invoice_handling', "63_handling_entry",
                       "/odoo/account.move/%d", wait=".o_form_view",
                       clicks=["a[name='aml_tab']"],
                       scroll=".o_field_widget[name='line_ids']")
            if scenes.get('invoice_handling'):
                shot("64_handling_report", "/odoo/action-%d"
                     % action('action_clearance_handling_due'))
            scene_shot('file_handling', "65_file_handling", form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='handling_billed']")
            scene_shot('file_gap', "66_customer_banner", form,
                       wait=".o_form_view")
            # the refusal is raised at the Billing button itself: the
            # dialog that opens is the warning, not the billing screen
            scene_shot('file_gap_ready', "67_billing_refused", form,
                       wait=".o_form_view",
                       clicks=["button[name='action_open_billing']"],
                       then=".modal")

            # 17  section O: the legacy files, their result, the Sage
            #     actions, the migrated advances, the re-opened file
            if scenes.get('legacy_paid'):
                shot("68_legacy_files", "/odoo/action-%d"
                     % action('action_logistics_file_legacy'))
                shot("74_awaiting_payment", "/odoo/action-%d"
                     % action('action_logistics_expense_awaiting_payment'))
            scene_shot('legacy_paid', "69_legacy_file", form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='billing_status']")
            scene_shot('legacy_invoice', "70_legacy_invoice",
                       "/odoo/account.move/%d", wait=".o_form_view",
                       scroll=".o_field_widget[name='invoice_line_ids']")
            scene_shot('legacy_paid', "71_debours_result", form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='debours_result']")
            scene_shot('legacy_result', "72_result_entry",
                       "/odoo/account.move/%d", wait=".o_form_view",
                       scroll=".o_field_widget[name='line_ids']")
            scene_shot('legacy_several', "73_result_several", form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='debours_result']")
            scene_shot('legacy_sage', "75_sage_wizard", expense_form,
                       wait=".o_form_view",
                       clicks=["button[name='action_open_sage_payment_wizard']"],
                       then=modal)
            scene_shot('legacy_advance', "76_migrated_advance", expense_form,
                       wait=".o_form_view")
            scene_shot('legacy_recent', "77_migrated_advance_open", expense_form,
                       wait=".o_form_view")
            scene_shot('legacy_reopened', "78_legacy_reopened", form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='billing_status']")

            # 18  section P: the bank statement, the till, a cash receipt
            shot("79_dashboard", "/odoo/action-%d"
                 % action('open_account_journal_dashboard_kanban', 'account'),
                 wait=".o_kanban_view")
            scene_shot('bank_transactions', "80_bank_transactions",
                       "/odoo/action-%d")
            scene_shot('bank_paid', "81_bank_payment", expense_form,
                       wait=".o_form_view")
            scene_shot('till_transactions', "82_till_transactions",
                       "/odoo/action-%d")
            scene_shot('till_register', "83_cash_register",
                       "/odoo/account.bank.statement/%d", wait=".o_form_view")
            scene_shot('invoice_posted', "84_register_payment",
                       "/odoo/account.move/%d", wait=".o_form_view",
                       clicks=["button[name='action_register_payment']"],
                       then=modal)
            scene_shot('cash_payment', "85_cash_receipt",
                       "/odoo/account.payment/%d", wait=".o_form_view")
            scene_shot('cash_payment', "86_payment_receipt_document",
                       "/report/html/account.report_payment_receipt/%d",
                       wait="div.page")

            # 19  UAT v14 (28/10/2026): UAT-52 to UAT-88
            settings = "/odoo/action-%d" % action('action_clearance_settings_wizard')
            transport_form = "/odoo/action-%d/%%d" % action('action_logistics_transport_request')
            tasks = "/odoo/action-%d" % action('action_clearance_tasks')
            shot("87_cargo_currencies", "/odoo/action-%d"
                 % action('action_clearance_cargo_currency_wizard'), wait=".o_form_view")
            shot("88_cargo_value", form % self.file_work.id, wait=".o_form_view",
                 scroll=".o_field_widget[name='cargo_value_currency_id']")
            shot("89_reference_series", "/odoo/action-%d"
                 % action('action_clearance_reference_series_open'))
            shot("90_receivables", settings, wait=".o_form_view",
                 scroll=".o_field_widget[name='clearance_receivable_debours_account_id']")
            shot("91_required_red", "/odoo/action-%d/new" % files, wait=".o_form_view")
            scene_shot('exp_urgent', "92_urgent_convert", expense_form,
                       wait=".o_form_view", user='cam.ops')
            scene_shot('accrual_move', "93_vendor_ledger", "/odoo/account.move/%d",
                       wait=".o_form_view")
            scene_shot('exp_cancelled', "94_cancelled", expense_form,
                       wait=".o_form_view", user='cam.ops')
            scene_shot('exp_refund', "95_refund", expense_form, wait=".o_form_view")
            scene_shot('exp_signoff', "96_cash_signoff", expense_form, wait=".o_form_view",
                       scroll=".o_field_widget[name='cash_signoff_user_id']")
            shot("97_had_advance", form % self.file_bill.id, wait=".o_form_view",
                 clicks=["button[name='action_open_billing']"], then=modal,
                 scroll=".modal .o_field_widget[name='advance_had_amount']")
            shot("98_shipment_block", form % self.file_bill.id, wait=".o_form_view",
                 clicks=["button[name='action_open_billing']"], then=modal,
                 scroll=".modal .o_field_widget[name='shipment_bl_awb_ref']")
            scene_shot('file_net_zero', "99_net_zero", form, wait=".o_form_view",
                       clicks=["button[name='action_open_billing']"], then=modal)
            shot("101_issued_invoice", "/odoo/account.move/%d" % self.invoice.id,
                 wait=".o_form_view")
            shot("102_billing_template", "/odoo/action-%d/new"
                 % action('action_logistics_billing_template'), wait=".o_form_view")
            shot("103_invoice_print", "/report/html/elite_clearance.report_clearance_invoice/%d"
                 % self.invoice.id, wait="div.page")
            scene_shot('partner_nd', "105_non_declarable", "/odoo/res.partner/%d",
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='clearance_non_declarable']")
            scene_shot('invoice_nd', "106_undeclared_number", "/odoo/account.move/%d",
                       wait=".o_form_view")
            shot("109_transport_settings", settings, wait=".o_form_view",
                 clicks=["tab:Transport"],
                 scroll=".o_field_widget[name='clearance_transport_tier1_max']")
            shot("110_transport_conditions", "/odoo/action-%d"
                 % action('action_logistics_transport_condition'))
            scene_shot('file_transport_fresh', "111_transport_answer", form,
                       wait=".o_form_view",
                       scroll=".o_field_widget[name='transport_by_company']")
            shot("112_transport_task", tasks, user='cam.lg')
            shot("113_opening_greyed", form % self.file_work.id, wait=".o_form_view",
                 scroll=".o_field_widget[name='cargo_value']", user='cam.ops')
            shot("114_dialog_requester", form % self.file_work.id, wait=".o_form_view",
                 clicks=["button[name='action_add_expense']"], then=modal,
                 user='cam.ops')
            scene_shot('exp_head', "115_head_to_gm", expense_form,
                       wait=".o_form_view", user='cam.gm')
            shot("116_take_back", expense_form % self.exp_submitted.id,
                 wait=".o_form_view")
            scene_shot('exp_adv_nodoc', "118_justify_refused", expense_form,
                       wait=".o_form_view",
                       clicks=["button[name='action_submit_justification']"],
                       then=".modal")
            scene_shot('transport_draft', "119_transport_request", transport_form,
                       wait=".o_form_view", user='cam.lg')
            scene_shot('transport_quote', "120_quotation_print",
                       "/report/html/elite_clearance.report_transport_quotation/%d",
                       wait="div.page")
            scene_shot('transport_tier', "121_tier_refused", transport_form,
                       wait=".o_form_view", user='cam.lg',
                       clicks=["button[name='action_submit']"], then=".modal")
            scene_shot('transport_cs_turn', "122_cs_signature", transport_form,
                       wait=".o_form_view", user='cam.csm')
            scene_shot('transport_approved', "123_purchase_order",
                       "/report/html/elite_clearance.report_transport_order/%d",
                       wait="div.page")
            scene_shot('file_transport', "124_transport_close_refused", form,
                       wait=".o_form_view", user='cam.opsm',
                       clicks=["button[name='action_close_operations']"],
                       then=".modal")
            scene_shot('file_undercharge', "125_refuse_undercharge", form,
                       wait=".o_form_view", user='cam.gm')
            scene_shot('invoice_posted', "126_invoice_buttons", "/odoo/account.move/%d",
                       wait=".o_form_view")
            shot("127_menus_cs", "/odoo/action-%d" % files, user='cam.cs',
                 clicks=["[data-menu-xmlid='elite_clearance.menu_clearance_config']"],
                 then=".dropdown-menu")
            scene_shot('file_waiver_refused', "129_waiver_refused", form,
                       wait=".o_form_view", user='cam.opsm',
                       clicks=["button[name='action_approve_advance_waiver']"],
                       then=".modal")
            # LAST: the Transit agent named alone to close for operations -
            # set only now, or the Head of Service Operations would have
            # lost the button in the shots above
            if 'cam.tr' in getattr(self, 'people', {}):
                self.env.company.clearance_ops_close_approver_ids = [
                    (6, 0, self.people['cam.tr'].ids)]
                self.env.flush_all()
            shot("107_named_approvers", settings, wait=".o_form_view",
                 clicks=["tab:Approvals"],
                 scroll=".o_field_widget[name='clearance_ops_close_approver_ids']")
            shot("108_named_close", form % self.file_work.id, wait=".o_form_view",
                 user='cam.tr')
            as_user('admin')

            time.sleep(2.0)

        shots = pathlib.Path(odoo.tools.config['screenshots']) / get_db_name()
        written = sorted((shots / 'screenshots').glob('manual_*.png'))
        for image in written:
            self.assertGreater(image.stat().st_size, 4000, image.name)
        self.assertFalse(failures, "screens that did not capture:\n  - %s"
                         % "\n  - ".join(failures))
        self.assertEqual(len(written), len(taken))
        _logger.info("manual screenshots: %d screens, %d scenes skipped",
                     len(taken), len(skipped))
