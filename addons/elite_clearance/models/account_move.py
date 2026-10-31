from odoo import api, fields, models
from odoo.exceptions import UserError

from .clearance_guard import called_by_workflow, is_system, trusted_flag

try:
    from odoo.addons.account.models.company import STORNO_MANDATORY_COUNTRIES
except ImportError:  # pragma: no cover - Odoo moved it
    STORNO_MANDATORY_COUNTRIES = frozenset({
        'BA', 'CN', 'CZ', 'HR', 'PL', 'RO', 'RS', 'RU', 'SI', 'SK', 'UA'})


class AccountMove(models.Model):
    _inherit = 'account.move'

    logistics_file_id = fields.Many2one(
        'logistics.file', string="Clearance File", index=True, copy=False,
        help="The clearance file this invoice bills. A file may carry "
             "several invoices over its life (the legacy system did), so "
             "this is the link of record; logistics.file.invoice_id is the "
             "current one the workflow acts on.")

    # --- legacy (Teese) provenance -------------------------------------
    # An invoice issued by the legacy system, imported as a DRAFT customer
    # invoice so it shows in Invoicing and on its file with the billing
    # reference the client knows. It is record-keeping: the revenue and the
    # receivable it produced are in the trial balance uploaded at the cutoff
    # date, so posting it would count them twice. action_post refuses.
    is_legacy = fields.Boolean(
        string="Imported (Teese)", index=True, copy=False,
        help="Issued by the legacy system. Kept as a draft for the record; "
             "it can never be posted, because its revenue is already in the "
             "trial balance uploaded at the cutoff date.")
    legacy_id = fields.Integer(string="Legacy ID", index=True, copy=False)
    legacy_amount_untaxed = fields.Monetary(
        string="Teese Fee Base (HT)", copy=False, currency_field='currency_id',
        help="As exported from the legacy system.")
    legacy_amount_total = fields.Monetary(
        string="Teese Total (TTC)", copy=False, currency_field='currency_id',
        help="As exported from the legacy system. The draft's own total is "
             "built to match it line for line.")
    legacy_amount_residual = fields.Monetary(
        string="Outstanding at Export", copy=False, currency_field='currency_id',
        help="What the legacy system still showed as due when exported. "
             "Informational: the receivable itself is in the uploaded "
             "trial balance, not here.")
    legacy_payment_state = fields.Selection(
        [('not_paid', "Not Paid"), ('partial', "Partially Paid"), ('paid', "Paid")],
        string="Teese Payment State", copy=False)

    # ------------------------------------------------------------------
    # analytic: the file number on every line that reaches the ledger
    # ------------------------------------------------------------------
    # Which part of a clearance bill this invoice is. An unsplit bill
    # carries everything ('full'); a split bill (owner 07/09/2026) issues
    # one 'debours' invoice - the out-of-pocket expenses, no VAT - and one
    # 'services' invoice for the commission and fees, with VAT. The printed
    # document reads it to leave out the rows that do not apply.
    # Since 24/10/2026 the halves of a split bill are freely composed:
    # 'services' is invoice A (the file's invoice_id), 'debours' invoice
    # B (its debours_invoice_id), whatever each carries. What the printed
    # document shows - the VAT row, the advance rows - follows the lines
    # it holds, not this flag.
    clearance_invoice_kind = fields.Selection(
        [('full', "Single invoice"),
         ('debours', "Invoice B of a split bill"),
         ('services', "Invoice A of a split bill")],
        string="Clearance Invoice Kind", copy=False, readonly=True)

    # ------------------------------------------------------------------
    # Cancelling and crediting a clearance invoice (owner spec 13/09/2026)
    # ------------------------------------------------------------------
    # A POSTED invoice is never unposted and never deleted: the entry it
    # made is the record of what the client was told, and the ledger keeps
    # it. Cancelling it therefore means raising the same entry with the
    # signs the other way round - and once that is done the invoice no
    # longer stands, even though it is still posted. This flag is what "no
    # longer stands" means to everything in the module that asks whether a
    # file is billed.
    clearance_voided = fields.Boolean(
        string="Voided", copy=False, readonly=True,
        help="Cancelled by Billing: the mirror entry has been raised. The "
             "invoice itself stays posted, because a posted entry is not "
             "unmade, but the client owes nothing on it.")
    clearance_void_reason = fields.Text(
        string="Why it was cancelled", copy=False, readonly=True)
    clearance_voided_by_id = fields.Many2one(
        'res.users', string="Cancelled By", copy=False, readonly=True)
    clearance_void_date = fields.Datetime(
        string="Cancelled On", copy=False, readonly=True)
    clearance_credit_reason = fields.Text(
        string="Why this credit note was issued", copy=False, readonly=True,
        help="On the credit note itself: what the billing agent gave as "
             "the reason before a single line was reversed.")

    @api.ondelete(at_uninstall=False)
    def _clearance_keep_billed_invoices(self):
        """A file's invoice is cancelled, never deleted.

        The file names one invoice, or the two halves of a split bill, and
        every gate - billed? posted? which half is missing? - reads those
        pointers. Deleting one would leave the survivor reading as the
        whole bill. The foreign key refuses it anyway; this says why.
        """
        files = self.env['logistics.file'].sudo().search(
            ['|', ('invoice_id', 'in', self.ids),
             ('debours_invoice_id', 'in', self.ids)])
        if files:
            raise UserError(self.env._(
                "%(inv)s is the invoice of clearance file %(file)s. Cancel "
                "it if it should not stand - the file keeps it as the "
                "record of what was billed.",
                inv=", ".join(self.filtered(
                    lambda m: m in files.invoice_id | files.debours_invoice_id
                ).mapped('name')),
                file=", ".join(files.mapped('name'))))

    def _clearance_analytic_distribution(self):
        """The file's analytic account as a distribution, or False."""
        self.ensure_one()
        account = self.logistics_file_id.analytic_account_id
        return {str(account.id): 100} if account else False

    def _clearance_stamp_analytic(self, force=False):
        """Tag every line of a clearance move with its file's analytic account.

        The owner's rule of 03/09/2026: everything clearance does that
        reaches the general ledger carries the file number - income,
        expense, asset and liability lines alike, including the receivable
        and the tax lines Odoo computes for itself.

        The consequence is deliberate and worth knowing: because every line
        of a balanced move is tagged, the analytic account's BALANCE nets to
        zero. It stops being a per-file profit figure and becomes a complete
        per-file journal - every posting on the file, in one place, whatever
        the account. Per-file margin comes from the file's own totals
        (out-of-pocket, commission, customs fee) or from an analytic report
        filtered by account type.

        Existing distributions are never overwritten: a line that already
        names an account keeps it - unless `force`, which is for a client
        receipt moved from one file to another, where the whole entry
        belongs to the new file and the old tag would be a lie.
        """
        for move in self:
            distribution = move._clearance_analytic_distribution()
            if not distribution:
                continue
            lines = move.line_ids.filtered(
                lambda line: (force or not line.analytic_distribution)
                and line.display_type not in ('line_section', 'line_note'))
            if lines:
                lines.analytic_distribution = distribution

    @api.model_create_multi
    def create(self, vals_list):
        self._clearance_guard_invoicing([
            vals.get('move_type') or self.env.context.get('default_move_type')
            or 'entry' for vals in vals_list])
        moves = super().create(vals_list)
        # Stamped at creation so a draft shows the file on every line, and
        # again at posting for the lines Odoo adds on its own.
        moves._clearance_stamp_analytic()
        return moves

    # ------------------------------------------------------------------
    # Issued, then confirmed (owner 24/10/2026)
    # ------------------------------------------------------------------
    # The billing screen ISSUES the invoice: a draft that already carries
    # its own number, unique and sequential, posted to nothing. It stays
    # frozen - lines, client, currency - until it is CONFIRMED (posted),
    # or cancelled, in which case the number is spent and not reused. A
    # contested invoice is cancelled or credited; it is never edited.
    FROZEN_MOVE_FIELDS = ('invoice_line_ids', 'line_ids', 'partner_id',
                          'currency_id', 'journal_id', 'fiscal_position_id',
                          'invoice_payment_term_id')

    def _clearance_issued(self):
        """The clearance invoices among these that are issued and not
        yet confirmed - the frozen ones."""
        return self.filtered(
            lambda m: m.logistics_file_id and m.move_type == 'out_invoice'
            and m.state == 'draft' and not m.is_legacy
            and m.name and m.name != '/')

    # A clearance invoice is credited or cancelled through its own
    # wizards - the reason first, the file kept in step - never by Odoo's
    # Credit Note, Cancel or Reset to Draft (owner 28/10/2026, role audit
    # item 12): those left the file reading billed.
    def _clearance_guard_native(self, what):
        documents = self.filtered(
            lambda m: m.logistics_file_id
            and m.move_type in ('out_invoice', 'out_refund'))
        if not documents or is_system(self.env) or called_by_workflow() \
                or trusted_flag(self.env, 'clearance_unlock'):
            return
        raise UserError(self.env._(
            "%(inv)s is a clearance document: %(what)s is not done with "
            "Odoo's own button. Use Credit Note or Cancel Invoice at the top "
            "of the invoice - they take the reason and keep the file in "
            "step.", inv=", ".join(documents.mapped('display_name')), what=what))

    # Billing and Finance have the Invoicing rights their work needs, and
    # no more (owner 28/10/2026, role audit item 19): Billing writes
    # customer invoices and credit notes, Finance those and journal
    # entries; neither enters a vendor bill. Checked here rather than by a
    # record rule, because Odoo's own "All Journal Entries" rule for
    # Invoicing users is OR-ed with any rule of ours. An accountant, an
    # administrator and the module's own code pass.
    INVOICING_SCOPE = {
        'elite_clearance.group_clearance_billing': ('out_invoice', 'out_refund'),
        'elite_clearance.group_clearance_finance': ('out_invoice', 'out_refund', 'entry'),
    }

    def _clearance_guard_invoicing(self, move_types):
        user = self.env.user
        if is_system(self.env) or user.has_group('account.group_account_user') \
                or called_by_workflow():
            return
        allowed, scoped = set(), False
        for group, types in self.INVOICING_SCOPE.items():
            if user.has_group(group):
                scoped = True
                allowed.update(types)
        if scoped and set(move_types) - allowed:
            raise UserError(self.env._(
                "Clearance Billing and Finance do not enter vendor bills or "
                "receipts: the Accounting team does."))

    def button_cancel(self):
        self._clearance_guard_native(self.env._("cancelling"))
        return super().button_cancel()

    def button_draft(self):
        self._clearance_guard_native(self.env._("resetting to draft"))
        return super().button_draft()

    def action_reverse(self):
        self._clearance_guard_native(self.env._("a credit note"))
        return super().action_reverse()

    def _clearance_check_frozen(self, vals):
        if trusted_flag(self.env, 'clearance_unlock') or trusted_flag(
                self.env, 'clearance_migration'):
            return
        touched = [f for f in self.FROZEN_MOVE_FIELDS if f in vals]
        if not touched:
            return
        frozen = self._clearance_issued()
        if frozen:
            raise UserError(self.env._(
                "%(inv)s is issued and waiting to be confirmed: its lines "
                "and its client are frozen under that number. Confirm it, "
                "or cancel it (the number is not reused) and bill the file "
                "again from the billing screen.",
                inv=", ".join(frozen.mapped('name'))))

    def write(self, vals):
        self._clearance_check_frozen(vals)
        self._clearance_guard_invoicing(self.mapped('move_type'))
        return super().write(vals)

    def _sequence_matches_date(self):
        """A clearance invoice keeps the number it was issued under.

        Odoo re-reads the year out of a posted move's name and, when the
        invoice date disagrees, drops the name and numbers the move from
        the journal sequence. An invoice issued as EL26IM0984 in December
        and confirmed in January would come out INV/2027/0001. The series
        is imposed by the file, so the name is right by construction.
        """
        if (self.logistics_file_id and self.move_type in ('out_invoice', 'out_refund')
                and self.name and self.name != '/'):
            return True
        return super()._sequence_matches_date()

    def _post(self, soft=True):
        self._clearance_stamp_analytic()
        posted = super()._post(soft=soft)
        # The Head of Customer Service closes a file once everything on it
        # is posted and nothing is left to bill: tell them when that
        # moment comes (owner 10/10/2026 - nobody was).
        Task = self.env['clearance.task']
        for file in posted.filtered(
                lambda m: m.move_type in ('out_invoice', 'out_refund')
        ).logistics_file_id:
            Task._notify_if_queued(
                'file_close', file, detail=self.env._("Billed and posted"))
        return posted

    # The guard that refused to post an is_legacy invoice is gone (owner
    # 20/10/2026, brief v3): the general ledger loaded from Sage no longer
    # carries the Teese revenue, so every Teese invoice is posted. The
    # ZIP importer's drafts are deleted before the new load runs.


    # ------------------------------------------------------------------
    # What the printed clearance invoice needs and Odoo will not give it.
    # ------------------------------------------------------------------
    def _get_name_invoice_report(self):
        """A clearance invoice prints Elimelec's own document.

        This is the hook Odoo's own localisations use to swap the invoice
        template. Anything without a clearance file keeps Odoo's standard
        report, so ordinary invoicing is untouched.
        """
        self.ensure_one()
        if self.logistics_file_id and self.move_type in ('out_invoice',
                                                         'out_refund'):
            return 'elite_clearance.report_clearance_invoice_document'
        return super()._get_name_invoice_report()

    def _clearance_report_lang(self):
        """French for formatting - but only if French is installed.

        res.lang holds only the languages actually installed, and Odoo
        raises "Invalid language code" the moment a t-field formats against
        one that is missing. Forcing fr_FR therefore took the whole report
        down on any database without it. The document's wording is
        hardcoded French regardless; this decides number and date
        formatting only, so falling back costs almost nothing and keeps
        the invoice printable.
        """
        self.ensure_one()
        codes = self.env['res.lang'].sudo().search([]).mapped('code')
        if 'fr_FR' in codes:
            return 'fr_FR'
        for code in codes:
            if code.startswith('fr'):
                return code
        return self.env.context.get('lang') or 'en_US'

    def _clearance_amount_in_words(self, amount):
        """`CINQ MILLIONS ... XAF`, the way the document reads.

        Odoo's own amount_to_text follows the reader's language and appends
        the currency's UNIT LABEL ("Units", "Francs CFA"). This invoice is
        always French and always ends in the currency CODE, so the words
        are built here rather than borrowed.
        """
        self.ensure_one()
        currency = self.currency_id
        rounded = int(round(amount or 0.0))
        try:
            from num2words import num2words
            words = num2words(rounded, lang='fr')
        except (ImportError, NotImplementedError):
            # num2words is a hard dependency of Odoo 19, so this is the
            # belt to the braces: a figure is better than a blank line.
            words = "{:,}".format(rounded).replace(",", " ")
        return "%s %s" % (words.upper(), currency.name or "")

    def _clearance_quantity_text(self, quantity):
        """A quantity as the document shows it: whole when it is."""
        text = "{:,.2f}".format(quantity or 0.0).rstrip('0').rstrip('.')
        return text.replace(',', ' ')

    def _clearance_cargo_value_text(self):
        """The Valeur Facture as the owner's model prints it: the figure
        in the cargo currency's own precision, the ISO code right after
        (33 066 996XAF)."""
        self.ensure_one()
        file = self.logistics_file_id
        currency = file.cargo_value_currency_id or self.currency_id
        places = currency.decimal_places or 0
        text = "{:,.{p}f}".format(file.cargo_value or 0.0, p=places)
        whole, _dot, fraction = text.partition(".")
        whole = whole.replace(",", " ")
        figure = "%s,%s" % (whole, fraction) if fraction else whole
        return "%s%s" % (figure, currency.name or "")

    def _clearance_money(self, amount):
        """A figure the way the document shows it: space-grouped, and to
        the currency's own precision rather than a hardcoded zero."""
        self.ensure_one()
        places = self.currency_id.decimal_places or 0
        text = "{:,.{p}f}".format(amount or 0.0, p=places)
        whole, _dot, fraction = text.partition(".")
        whole = whole.replace(",", " ")
        return "%s,%s" % (whole, fraction) if fraction else whole

    def _clearance_service_tax_label(self):
        """The VAT wording plus the rate actually charged, e.g.
        `TVA SUR PRESTATIONS (19,25%)`."""
        self.ensure_one()
        label = (self.company_id.clearance_invoice_vat_label
                 or "TVA SUR PRESTATIONS")
        taxes = self.invoice_line_ids.mapped('tax_ids').filtered(
            lambda t: t.amount_type == 'percent')
        if not taxes:
            return label
        rate = "{:.2f}".format(taxes[0].amount).rstrip('0').rstrip('.')
        return "%s (%s%%)" % (label, rate.replace('.', ','))

    def _clearance_invoice_banks(self):
        """The accounts the owner chose, in the order they chose them."""
        self.ensure_one()
        chosen = self.company_id.clearance_invoice_bank_ids
        if chosen:
            return chosen
        return self.company_id.partner_id.bank_ids[:2]

    def _clearance_advances(self):
        """The client's advances this invoice deducts: (HAD/DAU, VAT on
        HAD/DAU, other), each None when the row does not belong on it.

        An advance on the HAD/DAU - and the VAT on it - is an advance on the
        SERVICES; "other advances" are funds the client put up for the
        disbursements. An unsplit invoice deducts all four, rows printed
        even at zero as the model document does; a split invoice deducts
        its own side's and omits the other rows.

        The fourth is different in kind from the first three: those are
        figures the biller types on the face of the document, while this
        one is the sum of receipts actually posted against the client's
        account for this file (owner spec 15/09/2026). It follows "other
        advances" to the disbursements side of a split bill, because that
        is what a client puts money up for. It prints only when there is
        one, so an invoice for a client who has paid nothing in advance
        reads exactly as it did before.
        """
        self.ensure_one()
        file = self.logistics_file_id
        kind = self.clearance_invoice_kind or 'full'
        if self._clearance_is_credit_note():
            # An advance was deducted on the invoice. Deducting it again
            # on the document that reverses that invoice would say the
            # client is owed money they were never charged.
            return (None, None, None)
        if kind == 'full':
            return (file.advance_had_amount, file.advance_had_vat_amount,
                    file.advance_other_amount)
        # A split bill, freely composed (owner 24/10/2026): the HAD rows
        # go with the document carrying the customs fee line, the other
        # advances with the one carrying the disbursements - and only on
        # a document addressed to the file's own client, whose money it
        # is. A document carrying neither prints no advance row.
        lines = self.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product' and not l.clearance_credited)
        has_fee = bool(lines.filtered(
            lambda l: l.clearance_service_kind == 'customs_fee'))
        has_debours = bool(lines.filtered(
            lambda l: l.clearance_category == 'debours'))
        other = None
        if self.partner_id == file.partner_id:
            twin = ((file.invoice_id | file.debours_invoice_id) - self).filtered(
                lambda m: m._clearance_stands()
                and m.partner_id == file.partner_id)
            twin_has_debours = bool(twin.invoice_line_ids.filtered(
                lambda l: l.clearance_category == 'debours'
                and not l.clearance_credited))
            if has_debours or not twin_has_debours:
                other = file.advance_other_amount
        return (file.advance_had_amount if has_fee else None,
                file.advance_had_vat_amount if has_fee else None,
                other)

    def _clearance_prints_vat(self):
        """A document carrying only disbursements shows no VAT row - there
        is none; every other clearance invoice shows it, at zero if need
        be. Read off the lines since 24/10/2026: a split bill's halves
        are composed freely, so the flag no longer says what is on it."""
        self.ensure_one()
        if (self.clearance_invoice_kind or 'full') == 'full':
            return True
        return bool(self.invoice_line_ids.filtered(
            lambda l: l.display_type == 'product'
            and l.clearance_category != 'debours'))

    def _clearance_advance_total(self):
        self.ensure_one()
        return sum(amount for amount in self._clearance_advances() if amount)

    def _clearance_is_credit_note(self):
        """The same document, saying it is a credit note (owner
        19/09/2026): same layout, same blocks, same figures - the
        difference is the title, the reference to the invoice it
        reverses, and the reason it was raised."""
        self.ensure_one()
        return self.move_type == 'out_refund'

    def _clearance_document_title(self):
        self.ensure_one()
        if self._clearance_is_credit_note():
            return self.company_id.clearance_credit_note_title or "Avoir N°"
        return self.company_id.clearance_invoice_title or "Facture doit N°"

    def action_clearance_print(self):
        """The clearance document, confirmed or not (owner 26/10/2026):
        an issued invoice may be previewed and downloaded before it is
        confirmed."""
        self.ensure_one()
        return self.env.ref(
            'elite_clearance.action_report_clearance_invoice').report_action(
                self, config=False)

    def _clearance_designation(self, line):
        """What the Désignation column prints for one line.

        Every line of a credit note is prefixed (owner 19/09/2026), so
        that somebody reading a single row - rather than the heading at
        the top of the page - can see that it reverses a charge and does
        not make one.
        """
        self.ensure_one()
        # The client reads the wording Billing chose for them; the journal
        # item keeps the category and the description, which is what the
        # ledger and the analytic lines show (owner 14/10/2026).
        name = line.clearance_print_name or line.name or ""
        if self._clearance_is_credit_note():
            return self.env._("Avoir — %s", name)
        return name

    # ------------------------------------------------------------------
    # Cancelling and crediting (owner spec 13/09/2026)
    # ------------------------------------------------------------------
    def _clearance_stands(self):
        """Is this still a bill the client owes?

        Draft or posted, and not voided. Everything that asks "is the file
        billed?", "is there anything left to bill?" or "is this
        disbursement already recharged?" comes through here, so there is
        one answer and not four.
        """
        self.ensure_one()
        return self.state != 'cancel' and not self.clearance_voided

    def _clearance_credit_note_name(self):
        """AV26IM0001 - credit notes have their own series, per service
        type, so a credit note is never mistaken for an invoice."""
        self.ensure_one()
        file = self.logistics_file_id
        if not file:
            return False
        return self.env['logistics.file']._next_reference(
            'credit', file.service_type_id, self.company_id,
            partner=self.partner_id)

    def _clearance_adjustment_account(self, amount):
        """Where the share of a recharge adjustment goes when one
        disbursement line is credited on its own."""
        self.ensure_one()
        existing = self.invoice_line_ids.filtered(
            lambda line: line.clearance_category == 'adjustment')
        if existing:
            return existing[0].account_id
        company = self.company_id
        account = (company.clearance_oop_overcharge_account_id if amount > 0
                   else company.clearance_oop_undercharge_account_id)
        if not account:
            raise UserError(self.env._(
                "Configure the disbursement over/undercharge accounts under "
                "Clearance - Configuration - Settings before crediting a "
                "line that was recharged at other than cost."))
        return account

    def _clearance_creditable_lines(self, standing_only=False):
        """The lines a credit note may reverse.

        The product lines, and never the aggregate recharge adjustment:
        that line carries the difference between what the disbursements
        cost and what the client was charged, is printed nowhere, and on
        its own means nothing to anybody. It is reversed through the lines
        it belongs to instead - each takes its own share with it, and the
        shares add back to the aggregate exactly.
        """
        self.ensure_one()
        lines = self.invoice_line_ids.filtered(
            lambda line: line.display_type == 'product'
            and line.clearance_category != 'adjustment')
        if standing_only:
            lines = lines.filtered(lambda line: not line.clearance_credited)
        return lines

    def _clearance_credit_line_vals(self, line):
        """One line of the credit note, mirroring one line of the invoice."""
        return {
            'name': line.name,
            'quantity': line.quantity,
            'price_unit': line.price_unit,
            'discount': line.discount,
            'product_id': line.product_id.id or False,
            'account_id': line.account_id.id,
            'tax_ids': [fields.Command.set(line.tax_ids.ids)],
            'analytic_distribution': line.analytic_distribution,
            'clearance_category': line.clearance_category,
            'clearance_unit': line.clearance_unit,
            'clearance_service_kind': line.clearance_service_kind,
            'clearance_print_name': line.clearance_print_name,
            # The share of the recharge adjustment is a posting of its own,
            # added beside this line, so the copy carries none of it.
            'clearance_adjustment': 0.0,
        }

    def _clearance_ensure_swapped(self):
        """A reversal debits what the invoice credited - assert it here.

        What decides between the two presentations is one company switch,
        `account_storno`, and it is a stored compute over the fiscal
        country that a chart-of-accounts load flips by itself. The owner
        has settled this twice in the other direction and once back
        (13/09 swapped, 14/09 negated, 19/09 swapped), so it is asserted
        at the moment a reversal is raised rather than trusted to have
        stayed where a migration put it, and said out loud in the chatter
        on the one occasion it has to act.

        A company trading where storno is mandatory is never touched.
        """
        self.ensure_one()
        company = self.company_id
        if not company.account_storno:
            return
        if company.account_fiscal_country_id.code in STORNO_MANDATORY_COUNTRIES:
            return
        company.sudo().account_storno = False
        self.message_post(body=self.env._(
            "Storno accounting was switched off for %s, so this reversal "
            "debits what the invoice credited instead of booking the same "
            "columns again with a minus sign.", company.display_name))

    def _clearance_raise_credit_note(self, lines, reason):
        """Raise the reversing entry for `lines`, post it, and match it off.

        The owner's rule of 13/09/2026: cancelling an invoice books the
        original entry again with the signs the other way round - debit
        what was credited, credit what was debited, for the same amounts.
        A customer credit note carrying the same lines produces exactly
        that, so the credit note IS the reversing entry rather than a
        document standing beside one. It is posted straight away: an
        unposted reversal reverses nothing.

        The signs go the OTHER WAY ROUND, not negative (owner 19/09/2026,
        reversing the instruction of five days earlier): where the invoice
        debited the receivable and credited sales, the credit note debits
        sales and credits the receivable. That is what an out_refund does
        by itself, so all this has to do is NOT ask for storno accounting.

        Each line brings its share of the recharge adjustment with it.
        The aggregate adjustment line is never reversed directly and is
        never offered for selection: on its own it means nothing to
        anybody, and the shares add back to it exactly.
        """
        self.ensure_one()
        if self.state != 'posted':
            raise UserError(self.env._(
                "%s is not posted, so there is no entry to reverse.",
                self.name))
        if not lines:
            raise UserError(self.env._(
                "Choose at least one line to credit on %s.", self.name))
        self._clearance_ensure_swapped()
        commands = []
        for line in lines:
            commands.append(fields.Command.create(
                self._clearance_credit_line_vals(line)))
            share = line.clearance_adjustment
            if share and line.clearance_category == 'debours':
                commands.append(fields.Command.create({
                    'name': self.env._("Ajustement sur débours - %s", line.name),
                    'quantity': 1.0,
                    'price_unit': share,
                    'account_id': self._clearance_adjustment_account(share).id,
                    'tax_ids': [fields.Command.clear()],
                    'clearance_category': 'adjustment',
                    'analytic_distribution': line.analytic_distribution,
                }))
        credit = self.env['account.move'].create({
            'move_type': 'out_refund',
            'journal_id': self.journal_id.id,
            'company_id': self.company_id.id,
            'partner_id': self.partner_id.id,
            'currency_id': self.currency_id.id,
            'invoice_date': fields.Date.context_today(self),
            'logistics_file_id': self.logistics_file_id.id,
            'clearance_invoice_kind': self.clearance_invoice_kind,
            'clearance_credit_reason': reason,
            'reversed_entry_id': self.id,
            'invoice_origin': self.name,
            'ref': self.env._("Reversal of %s", self.name),
            'name': self._clearance_credit_note_name() or '/',
            'invoice_line_ids': commands,
        })
        credit.action_post()
        self._clearance_match_credit_note(credit)
        return credit

    def _clearance_match_credit_note(self, credit):
        """Set the credit note against the invoice, so the receivable shows
        what is really still due rather than both documents in full."""
        self.ensure_one()
        lines = (self | credit).line_ids.filtered(
            lambda line: line.display_type == 'payment_term'
            and not line.reconciled and line.account_id.reconcile)
        # account by account: the client is debited by nature on up to
        # three receivable accounts (owner 26/10/2026)
        for account in lines.mapped('account_id'):
            group = lines.filtered(lambda line: line.account_id == account)
            if len(group) > 1:
                group.reconcile()


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    # What an issued, unconfirmed clearance invoice's lines may not lose
    # (owner 24/10/2026). The accounting columns Odoo keeps in step by
    # itself are not on the list.
    FROZEN_LINE_FIELDS = ('price_unit', 'quantity', 'discount', 'tax_ids',
                          'product_id', 'account_id')

    def write(self, vals):
        if (not trusted_flag(self.env, 'clearance_unlock')
                and not trusted_flag(self.env, 'clearance_migration')
                and any(f in vals for f in self.FROZEN_LINE_FIELDS)):
            frozen = self.move_id._clearance_issued()
            if frozen:
                raise UserError(self.env._(
                    "%(inv)s is issued and waiting to be confirmed: its "
                    "lines are frozen under that number. Confirm it, or "
                    "cancel it and bill the file again.",
                    inv=", ".join(frozen.mapped('name'))))
        return super().write(vals)

    clearance_category = fields.Selection(
        [('debours', "Débours"), ('prestation', "Prestations"),
         ('adjustment', "Recharge adjustment"),
         # a migrated invoice's VAT, given as its own line because the
         # old system's VAT is not reproducible from a rate (brief v3)
         ('vat', "VAT (migrated)")],
        string="Clearance Category", copy=False,
        help="Which block of the printed clearance invoice this line "
             "belongs under. An 'adjustment' line is accounting only: it "
             "carries the difference between what a disbursement cost and "
             "what the client is charged, and is NOT printed.")
    clearance_adjustment = fields.Monetary(
        string="Recharge Adjustment", copy=False,
        help="The difference between what this disbursement cost and what "
             "the client is charged for it. The line posts AT COST so the "
             "out-of-pocket account clears in full, and the invoice prints "
             "the two added together - so correcting the line moves the "
             "printed figure with it. Zero means charged at cost.")
    # "Billing Unit", not "Unit": account's own product_uom_id is already
    # labelled Unit, and two fields of one model with the same label is a
    # WARNING at every module load - which is what turns an Odoo.sh build
    # yellow (08/10/2026). The printed column header is the template's own.
    clearance_unit = fields.Char(
        string="Billing Unit", copy=False,
        help="Printed as Unité, e.g. Par dossier or Par Conteneur.")
    # What the Désignation column prints when it is not the label. The
    # label stays "category — description" so the ledger reads the same
    # whatever the client is shown (owner 14/10/2026).
    clearance_print_name = fields.Char(
        string="Printed As", copy=False,
        help="The wording printed on the client's invoice for this line, "
             "when it differs from the label the ledger shows.")
    # A line that has been credit-noted is spent: the disbursement behind
    # it is billable again, and the service on it may be charged again.
    # The credit note is the record of the reversal; this is what the rest
    # of the module reads, because it answers per LINE and a credit note
    # may cover only some of them.
    clearance_credited = fields.Boolean(
        string="Credited", copy=False, readonly=True,
        help="This line has been reversed by a credit note. What it "
             "billed can be billed again.")
    clearance_service_kind = fields.Selection(
        [('commission', "Commission on disbursements"),
         ('customs_fee', "Honoraires Agréés en Douane"),
         ('file_fee', "Frais de dossier"),
         ('handling', "Handling – due to customer"),
         ('other', "Other billable service")],
        string="Clearance Service", copy=False,
        help="Which standing service line this is, so the billing screen "
             "knows what has already been charged on an earlier invoice "
             "and does not propose it twice.")
