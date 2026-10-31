from odoo import api, fields, models
from odoo.exceptions import UserError

# Every approval checkpoint in the module resolves through this table:
#   kind -> (company field holding the explicit approver list,
#            fallback security group when that list is empty,
#            wording used in the refusal message)
APPROVAL_KINDS = {
    # The Head of Customer Service signs a document waiver, and the
    # signature starts the work (owner, 01/10/2026) - it was the General
    # Manager's until then.
    'waiver': ("clearance_waiver_approver_ids",
               ('elite_clearance.group_clearance_customer_service_manager',),
               "approve documentation waivers"),
    # An expense is approved by the manager of ANY originating team, not by
    # the general manager and never by Finance.
    'expense': ("clearance_expense_approver_ids",
                ('elite_clearance.group_clearance_ops_manager',
                 'elite_clearance.group_clearance_customer_service_manager',
                 'elite_clearance.group_clearance_transit_manager',
                 'elite_clearance.group_clearance_logistics_manager'),
                "approve expenses before disbursement"),
    # Finance proposes how an expense is paid; the Head of Service Finance signs it.
    'settlement': ("clearance_settlement_approver_ids",
                   ('elite_clearance.group_clearance_finance_manager',),
                   "approve the settlement method of an expense"),
    'finance': ("clearance_finance_approver_ids",
                ('elite_clearance.group_clearance_finance',),
                "settle and justify disbursements"),
    'billing': ("clearance_billing_approver_ids",
                ('elite_clearance.group_clearance_billing',),
                "approve billing and completion"),
    # Billing proposes a new revenue line; Operations decides whether the
    # company charges for it at all.
    'billing_service': ("clearance_billing_service_approver_ids",
                        ('elite_clearance.group_clearance_ops_manager',),
                        "approve a new billable service"),
    # Finance keys the settlement, the Head of Service Finance signs it, then the
    # money leaves through whoever holds the till or the bank.
    'cash_disburse': ("clearance_cashier_approver_ids",
                      ('elite_clearance.group_clearance_cashier',),
                      "disburse cash from a till"),
    'bank_disburse': ("clearance_treasury_approver_ids",
                      ('elite_clearance.group_clearance_treasury',),
                      "pay from a bank or mobile-money account"),
    # An imported file is history; billing it again is an exception the
    # Head of Service Operations signs after review.
    'reopen_imported': ("clearance_reopen_imported_approver_ids",
                        ('elite_clearance.group_clearance_ops_manager',),
                        "approve reopening an imported file"),
    # Reclassifying an advance to the billable account is an operational
    # judgement about whether the documents really support it.
    'justification_finance': ("clearance_justification_finance_approver_ids",
                              ('elite_clearance.group_clearance_finance_manager',),
                              "sign an advance justification"),
    # ... by the head of the service that keyed the advance (owner
    # 27/10/2026), the same head who approved it.
    'justification': ("clearance_justification_approver_ids",
                      ('elite_clearance.group_clearance_ops_manager',
                       'elite_clearance.group_clearance_customer_service_manager',
                       'elite_clearance.group_clearance_transit_manager',
                       'elite_clearance.group_clearance_logistics_manager'),
                      "approve the justification of a staff advance"),
    # Recharging the client at anything other than cost. Above cost needs
    # Operations; below cost needs Operations AND the Head of Service Finance,
    # because the company is giving margin away.
    'recharge_ops': ("clearance_recharge_ops_approver_ids",
                     ('elite_clearance.group_clearance_ops_manager',),
                     "approve a change to the disbursement recharge"),
    'recharge_gm': ("clearance_recharge_gm_approver_ids",
                    ('elite_clearance.group_clearance_manager',),
                    "approve recharging the client BELOW cost"),
    # Closing a billed file is the Billing Agent's own decision and costs
    # nothing. REOPENING one is not: a closed file is the record of a
    # finished job, and going back into it - for more billing, a credit
    # note, any adjustment at all - is the Head of Service Operations's call
    # (owner spec 14/09/2026).
    # Reopening is the Head of Customer Service's (owner 20/10/2026, brief
    # v3 answer 5) - it was the Head of Service Operations' from 14/09.
    'reopen': ("clearance_reopen_approver_ids",
               ('elite_clearance.group_clearance_customer_service_manager',),
               "reopen a closed file"),
    # The accountant confirms a Sage payment or cancels an approval on a
    # disbursement nobody paid (brief v3, 6.5; D2).
    'sage_confirm': ("clearance_sage_confirm_approver_ids",
                     ('elite_clearance.group_clearance_finance_manager',),
                     "confirm a Sage payment or cancel an approval"),
    # Opening a file and closing it for good are Customer Service's, and
    # the head of that service signs both (owner spec 02/10/2026).
    'file_open': ("clearance_file_open_approver_ids",
                  ('elite_clearance.group_clearance_customer_service_manager',),
                  "approve the opening of a file"),
    # The Billing Agent closes the file once its bill is issued (owner
    # 24/10/2026); the Head of Customer Service still may.
    'file_close': ("clearance_file_close_approver_ids",
                   ('elite_clearance.group_clearance_billing',
                    'elite_clearance.group_clearance_customer_service_manager'),
                   "close a file for good"),
    'ops_close': ("clearance_ops_close_approver_ids",
                  ('elite_clearance.group_clearance_ops_manager',),
                  "close a file for operations"),
    'advance_waiver': ("clearance_advance_waiver_approver_ids",
                       ('elite_clearance.group_clearance_ops_manager',),
                       "waive unjustified staff advances so a file can be "
                       "billed"),
    # A transport quotation is signed three times, in this order (owner
    # 27/10/2026): the Head of Service Operations, the Head of Customer
    # Service, the General Manager - whose signature sends the order.
    'transport_ops': ("clearance_transport_ops_approver_ids",
                      ('elite_clearance.group_clearance_ops_manager',),
                      "approve a transport quotation (Operations)"),
    'transport_cs': ("clearance_transport_cs_approver_ids",
                     ('elite_clearance.group_clearance_customer_service_manager',),
                     "approve a transport quotation (Customer Service)"),
    'transport_gm': ("clearance_transport_gm_approver_ids",
                     ('elite_clearance.group_clearance_manager',),
                     "approve a transport quotation and issue the order "
                     "(General Manager)"),
}


class ResCompany(models.Model):
    _inherit = 'res.company'

    clearance_oop_account_id = fields.Many2one(
        'account.account', string="Engaged Disbursements Account (47xx)",
        help="47xx Débours engagés. A disbursement reaches this account only "
             "once it is supported: paid direct, or advanced to staff and "
             "then justified with documents. The client invoice recharges "
             "this account at cost, which clears it. Nothing outside this "
             "account is ever billed.",
    )
    clearance_advance_account_id = fields.Many2one(
        'account.account', string="Staff Advances Account (421101)",
        help="421101 Personnel débours avancés. Money handed to a staff "
             "member sits here, against that person as auxiliary, until "
             "they produce the supporting documents. It is their debt, not "
             "the client's, and it is never invoiced from here.",
    )
    clearance_fee_account_id = fields.Many2one(
        'account.account', string="Fee Income Account (default)",
        help="Fallback income account for fee lines. Used only where the "
             "commission and service-fee accounts below are left empty.",
    )
    clearance_oop_undercharge_account_id = fields.Many2one(
        'account.account', string="Disbursement Undercharge Account",
        help="Expense account carrying what was disbursed for the client "
             "but deliberately not recharged. 47xx still clears in full; "
             "the shortfall is booked here as a cost of the decision.",
    )
    clearance_oop_overcharge_account_id = fields.Many2one(
        'account.account', string="Disbursement Overcharge Account",
        help="Income account carrying anything charged above what was "
             "actually disbursed. Kept apart from the commission and the "
             "service fee so the margin taken on débours is visible.",
    )
    clearance_commission_account_id = fields.Many2one(
        'account.account', string="Commission Income Account (706x)",
        help="Where the clearance commission is credited - the percentage "
             "of the out-of-pocket total set on the service type. A "
             "subdivision of 706 Services vendus.",
    )
    clearance_service_fee_account_id = fields.Many2one(
        'account.account', string="Service Fee Income Account (706x)",
        help="Where the customs service fee keyed from the declaration is "
             "credited. Also a subdivision of 706, kept apart from the "
             "commission so the two revenue streams are reportable.",
    )
    # The undisclosed series: ONE for files and ONE for invoices, for the
    # whole company rather than per service type, because the owner sets
    # them up once and they carry on from a number already in use
    # (owner spec 15/09/2026).
    clearance_oop_payable_account_id = fields.Many2one(
        'account.account', string="Débours à Engager (471xx)",
        help="Where an approved disbursement waits between being approved "
             "and being paid: approval posts Dr this account / Cr the "
             "vendor (401); paying it moves the debit across to Débours "
             "Engagés, which is what billing recharges. Empty: approval "
             "debits Débours Engagés directly. Files opened on or before "
             "the legacy cutoff keep 471100.")
    clearance_credit_note_title = fields.Char(
        string="Credit note title", default="Avoir N°",
        help="Printed where the invoice says 'Facture doit N°'. The credit "
             "note is the same document as the invoice; this is one of the "
             "three things that differ on it.")
    clearance_undisclosed_file_sequence_id = fields.Many2one(
        'ir.sequence', string="Undisclosed File Numbering",
        help="Where a file's reference comes from when its client is an "
             "undisclosed account. Set the prefix and the next number on "
             "the sequence itself, once, and it carries on from there.")
    clearance_undisclosed_invoice_sequence_id = fields.Many2one(
        'ir.sequence', string="Undisclosed Invoice Numbering",
        help="Where an invoice's reference comes from when its client is "
             "an undisclosed account.")
    clearance_file_fee_account_id = fields.Many2one(
        'account.account', string="Frais de Dossier Income Account (706x)",
        help="Where the file-opening fee is credited. A third subdivision "
             "of 706 beside the commission and the customs fee, so the "
             "three revenue streams are reportable apart (owner spec "
             "15/09/2026).",
    )
    # --- what the printed invoice says -----------------------------
    # ONLY the strings Odoo has nowhere else to keep. The logo, NIU, RC,
    # address and bank accounts are read from the company and its bank
    # accounts, never copied here: a second copy would keep printing the
    # old account number after somebody updated the real one.
    clearance_invoice_title = fields.Char(
        string="Invoice Title", default="Facture doit N°",
        help="Printed above the invoice number.")
    # The letterhead of the cash voucher (owner 10/10/2026): logo, name,
    # address, NIU, RCCM and telephone are the company's own record; only
    # the tagline under the name has nowhere else to live.
    clearance_letterhead_tagline = fields.Char(
        string="Letterhead Tagline",
        default="Commissionnaire en Douane Agréé Cameroun & Zone CEMAC",
        help="Printed under the company name on the cash voucher.")
    clearance_cash_voucher_title = fields.Char(
        string="Cash Voucher Title", default="AVANCE FRAIS N°",
        help="Printed above the disbursement reference on the cash voucher.")
    clearance_invoice_vat_label = fields.Char(
        string="VAT Line Label", default="TVA SUR PRESTATIONS",
        help="The rate is appended automatically from the tax actually "
             "charged, so this is the wording only.")
    clearance_invoice_payment_terms = fields.Char(
        string="Payment Conditions", default="As per agreement with customer",
        help="Printed in the bank block when the invoice carries no payment "
             "term of its own.")
    # Equivalent containers (owner 16/10/2026): cargo that is not
    # containerised still counts as a number of containers, the weight
    # divided by this, so a file is sized the same way whatever it carries.
    # The currencies a cargo value may be declared in (owner 24/10/2026):
    # EUR on day one, and Customer Service adds others under Clearance ->
    # Configuration -> Cargo Currencies without an administrator. The
    # list is the company's own: it does not activate the currency for
    # Accounting, which is a different decision.
    clearance_cargo_currency_ids = fields.Many2many(
        'res.currency', 'clearance_company_cargo_currency_rel',
        'company_id', 'currency_id', string="Cargo Currencies",
        context={'active_test': False},
        help="The currencies offered for a file's Valeur RVC, besides the "
             "company's own. Customer Service maintains the list under "
             "Clearance -> Configuration -> Cargo Currencies.")
    clearance_tonnes_per_container = fields.Float(
        string="Tonnes per Equivalent Container", digits=(8, 2),
        help="For a file ticked Not Containerised: the cargo weight is "
             "divided by this and rounded to the nearest whole number, "
             "never below 1. At 35 tonnes, 40 tonnes of cargo count as "
             "1 equivalent container and 60 tonnes as 2. Empty: every "
             "non-containerised file counts as 1.")
    clearance_invoice_complaint_days = fields.Integer(
        string="Complaints Window (days)", default=15,
        help="Printed as 'Max period for complaints regarding invoices'.")
    clearance_invoice_bank_ids = fields.Many2many(
        'res.partner.bank', 'res_company_clearance_invoice_bank_rel',
        'company_id', 'bank_id', string="Bank Accounts on the Invoice",
        help="Which accounts print, and in what order. Empty prints the "
             "first two the company has.")

    # Manifesting vendors (owner 16/10/2026): keying a disbursement
    # against one of these reveals the Manifesting Date before the amount.
    clearance_manifesting_vendor_ids = fields.Many2many(
        'res.partner', 'res_company_clearance_manifesting_vendor_rel',
        'company_id', 'partner_id', string="Manifesting Vendors",
        help="The shipping lines and agents whose disbursement carries "
             "the manifesting date. Keying a cost against one of them "
             "asks for the date before the amount, and paying that cost "
             "ends the transit time of an Import Maritime file.")
    clearance_service_tax_ids = fields.Many2many(
        'account.tax', 'res_company_clearance_service_tax_rel',
        'company_id', 'tax_id', string="VAT on Service Fees",
        domain="[('type_tax_use', '=', 'sale')]",
        help="Applied to commission, customs fees and any other service "
             "line on a clearance invoice. Disbursements are NEVER taxed "
             "here: they are the client's own liability paid on their "
             "behalf, outside the scope of VAT.")

    clearance_misc_journal_id = fields.Many2one(
        'account.journal', string="Clearance Miscellaneous Journal",
        domain="[('type', '=', 'general')]",
        help="Journal used for advance-justification entries.",
    )
    clearance_sale_journal_id = fields.Many2one(
        'account.journal', string="Clearance Sales Journal",
        domain="[('type', '=', 'sale')]",
        help="Journal the client clearance invoice is raised in. "
             "Empty = the company's first sales journal.",
    )
    clearance_waiver_approver_ids = fields.Many2many(
        'res.users', 'clearance_waiver_approver_rel', string="Waiver Approvers",
        help="Who may approve starting work with incomplete documentation. "
             "Empty = any Clearance Manager.")
    clearance_expense_approver_ids = fields.Many2many(
        'res.users', 'clearance_expense_approver_rel', string="Expense Approvers",
        help="Who may approve expenses before disbursement. "
             "Empty = any Clearance Manager.")
    clearance_finance_approver_ids = fields.Many2many(
        'res.users', 'clearance_finance_approver_rel', string="Disbursement (Finance) Approvers",
        help="Who may settle disbursements and justify advances. "
             "Empty = any Clearance Finance user.")
    clearance_billing_service_approver_ids = fields.Many2many(
        'res.users', 'res_company_clearance_billing_service_approver_rel',
        'company_id', 'user_id', string="Billable Service Approvers",
        help="Who may approve a new billable service proposed by Billing. "
             "Empty = any Head of Service Operations.")

    clearance_billing_approver_ids = fields.Many2many(
        'res.users', 'clearance_billing_approver_rel', string="Billing Approvers",
        help="Who may raise the client invoice and mark files complete. "
             "Empty = any Billing Agent. A name here REPLACES the group: "
             "list nobody unless you mean to exclude everyone else.")
    clearance_settlement_approver_ids = fields.Many2many(
        'res.users', 'clearance_settlement_approver_rel',
        string="Settlement Approvers",
        help="Who may approve how an expense is paid once Finance has set "
             "the payment mode, vendor, holder and journal. Empty = any "
             "Clearance Head of Service Finance.")
    clearance_file_open_approver_ids = fields.Many2many(
        'res.users', 'clearance_file_open_approver_rel',
        string="File Opening Approvers",
        help="Who approves a file a Customer Service Agent has opened, "
             "before work can start on it. Empty = any Head of Customer "
             "Service.")
    clearance_file_close_approver_ids = fields.Many2many(
        'res.users', 'clearance_file_close_approver_rel',
        string="File Closing Approvers",
        help="Who closes a billed file for good. Empty = any Head of "
             "Customer Service.")
    clearance_reopen_approver_ids = fields.Many2many(
        'res.users', 'clearance_reopen_approver_rel',
        string="Reopening Approvers",
        help="Who may reopen a file that has been closed. Empty = any "
             "Head of Customer Service.")
    clearance_sage_confirm_approver_ids = fields.Many2many(
        'res.users', 'clearance_sage_confirm_approver_rel',
        string="Sage Payment Confirmation Approvers",
        help="Who may confirm, on an approved disbursement nobody paid "
             "here, that its payment is in the Sage ledger - or cancel "
             "the approval. Empty = any Head of Service Finance.")
    clearance_ops_close_approver_ids = fields.Many2many(
        'res.users', 'clearance_ops_close_approver_rel',
        string="Operations Close Approvers",
        help="Who may close a file for operations. Empty = any Clearance "
             "Head of Service Operations.")
    clearance_justification_approver_ids = fields.Many2many(
        'res.users', 'clearance_justification_approver_rel',
        string="Justification Approvers",
        help="Who may approve that the documents attached to a staff advance "
             "really justify it. Empty = any Clearance Head of Service Operations.")
    clearance_justification_finance_approver_ids = fields.Many2many(
        'res.users', 'clearance_justification_finance_approver_rel',
        string="Justification Signatories",
        help="Who signs the reclassification of a justified advance from "
             "421101 to the billable account. Empty = any Clearance "
             "Head of Service Finance.")
    clearance_recharge_ops_approver_ids = fields.Many2many(
        'res.users', 'clearance_recharge_ops_approver_rel',
        string="Recharge Adjustment Approvers (Operations)",
        help="Who may approve recharging the client at anything other than "
             "cost. Empty = any Clearance Head of Service Operations.")
    clearance_recharge_gm_approver_ids = fields.Many2many(
        'res.users', 'clearance_recharge_gm_approver_rel',
        string="Below-Cost Recharge Approvers (General Manager)",
        help="Who must also approve when the recharge is BELOW what was "
             "actually disbursed - the company is absorbing the difference. "
             "Empty = any Clearance Manager.")
    clearance_cashier_approver_ids = fields.Many2many(
        'res.users', 'clearance_cashier_approver_rel',
        string="Cashiers",
        help="Who may disburse from a cash till once the Head of Service Finance "
             "has approved the settlement. Empty = any Clearance Cashier.")
    clearance_treasury_approver_ids = fields.Many2many(
        'res.users', 'clearance_treasury_approver_rel',
        string="Treasury",
        help="Who may pay from a bank or mobile-money journal once the "
             "Head of Service Finance has approved the settlement. Empty = any "
             "Clearance Treasury user.")
    clearance_reopen_imported_approver_ids = fields.Many2many(
        'res.users', 'clearance_reopen_imported_approver_rel',
        string="Imported-File Reopening Approvers",
        help="Who may approve reopening a file imported from the legacy "
             "system so it can be worked and billed again. Empty = any "
             "Clearance Head of Service Operations.")
    clearance_advance_waiver_approver_ids = fields.Many2many(
        'res.users', 'clearance_advance_waiver_approver_rel',
        string="Unjustified Advance Waiver Approvers",
        help="Who may allow a file to be billed while a staff advance is "
             "still unjustified. Empty = any Clearance Head of Service Operations.")

    # Transport quotations (owner 27/10/2026): how many offers an amount
    # calls for, from whom, and who signs.
    clearance_transport_tier1_max = fields.Float(
        string="Transport Tier 1 - Up To", digits=(16, 0), default=150000.0,
        help="Below this amount, the first tier applies: as many "
             "quotations as set beside it. 150 000 by default.")
    clearance_transport_tier2_max = fields.Float(
        string="Transport Tier 2 - Up To", digits=(16, 0), default=500000.0,
        help="From the first threshold up to this amount, the second tier "
             "applies; above it, the third. 500 000 by default.")
    clearance_transport_tier1_quotes = fields.Integer(
        string="Quotations Required - Tier 1", default=1,
        help="At least this many quotations from approved transporters "
             "below the first threshold. One by default.")
    clearance_transport_tier2_quotes = fields.Integer(
        string="Quotations Required - Tier 2", default=2,
        help="Between the two thresholds. Two by default.")
    clearance_transport_tier3_quotes = fields.Integer(
        string="Quotations Required - Tier 3", default=3,
        help="Above the second threshold. Three by default.")
    clearance_transport_vendor_ids = fields.Many2many(
        'res.partner', 'res_company_clearance_transport_vendor_rel',
        'company_id', 'partner_id', string="Approved Transporters",
        help="The transporters the General Manager has approved. A "
             "quotation is taken from these and no other; a transport "
             "request naming anybody else is refused at submission.")
    clearance_transport_extra_clause = fields.Text(
        string="Additional Costs Clause",
        default="Aucun coût additionnel ne sera engagé sans en avoir "
                "préalablement informé la société et obtenu son accord "
                "écrit.",
        help="Proposed on every transport quotation and printed on the "
             "quotation and the purchase order.")
    clearance_transport_ops_approver_ids = fields.Many2many(
        'res.users', 'clearance_transport_ops_approver_rel',
        string="Transport Quotation Approvers (Operations)",
        help="The first signature on a transport quotation. Empty = any "
             "Head of Service Operations.")
    clearance_transport_cs_approver_ids = fields.Many2many(
        'res.users', 'clearance_transport_cs_approver_rel',
        string="Transport Quotation Approvers (Customer Service)",
        help="The second signature. Empty = any Head of Customer Service.")
    clearance_transport_gm_approver_ids = fields.Many2many(
        'res.users', 'clearance_transport_gm_approver_rel',
        string="Transport Quotation Approvers (General Manager)",
        help="The third signature, which sends the purchase order and "
             "creates the disbursement. Empty = any General Manager.")

    def _clearance_transport_tier(self, amount):
        """(quotations required, the tier as words) for an amount."""
        self.ensure_one()
        tier1 = self.clearance_transport_tier1_max or 0.0
        tier2 = self.clearance_transport_tier2_max or 0.0
        money = lambda v: "{:,.0f}".format(v).replace(",", " ")  # noqa: E731
        if amount < tier1:
            return (max(self.clearance_transport_tier1_quotes, 1),
                    self.env._("under %s", money(tier1)))
        if amount < tier2:
            return (max(self.clearance_transport_tier2_quotes, 1),
                    self.env._("from %(low)s to %(high)s",
                               low=money(tier1), high=money(tier2)))
        return (max(self.clearance_transport_tier3_quotes, 1),
                self.env._("%s and above", money(tier2)))

    def _clearance_letterhead_details(self):
        """Address, NIU, RCCM and telephone, as the invoice footer reads
        them: one line, dash-separated, from the company record."""
        self.ensure_one()
        address = " ".join(p for p in (self.street, self.street2, self.zip,
                                       self.city) if p)
        parts = [address]
        if self.vat:
            parts.append("NIU : %s" % self.vat)
        if self.company_registry:
            parts.append("RCCM : %s" % self.company_registry)
        if self.phone:
            parts.append("Tel : %s" % self.phone)
        return " - ".join(p for p in parts if p)

    def _clearance_service_taxes(self, partner=None):
        """The VAT charged on a clearance invoice's service lines.

        The tax named in Clearance Settings ("VAT on Service Fees") wins;
        left empty, the company's Default Sales Tax from the Accounting
        settings applies (owner 10/10/2026 - an invoice was issued with no
        VAT at all because only the first was read). A client ticked
        Exempt from VAT pays none, whatever is configured.
        """
        self.ensure_one()
        if partner and partner.commercial_partner_id.clearance_vat_exempt:
            return self.env['account.tax']
        return self.clearance_service_tax_ids or self.account_sale_tax_id

    def _clearance_may(self, kind):
        """Whether the current user passes this checkpoint - asked by the
        screens, which show a button only to whoever it is for."""
        try:
            self._clearance_check_approver(kind)
        except UserError:
            return False
        return True

    @api.model
    def _clearance_sync_named_approvers(self):
        """Everybody named in an approver list carries the marker group,
        and nobody else does (owner 28/10/2026, role audit item 22)."""
        group = self.env.ref('elite_clearance.group_clearance_named_approver',
                             raise_if_not_found=False)
        if not group:
            return
        companies = self.sudo().with_context(active_test=False).search([])
        named = self.env['res.users']
        for field_name, _groups, _label in APPROVAL_KINDS.values():
            named |= companies.mapped(field_name)
        current = group.sudo().user_ids
        commands = [(3, user.id) for user in current - named] \
            + [(4, user.id) for user in named - current]
        if commands:
            group.sudo().write({'user_ids': commands})

    def write(self, vals):
        res = super().write(vals)
        if any(name.startswith('clearance_') and name.endswith('_approver_ids')
               for name in vals):
            self._clearance_sync_named_approvers()
        return res

    def _clearance_check_approver(self, kind):
        """Enforce the configured approver list for a checkpoint; fall back
        to the default security group when no list is configured."""
        self.ensure_one()
        field_name, group_xmlids, label = APPROVAL_KINDS[kind]
        approvers = self[field_name]
        user = self.env.user
        # The Clearance Administrator passes every gate (owner 07/10/2026)
        # - the named approver lists included. A list is how a company
        # narrows a checkpoint to particular people; it was also, the owner
        # found on 10/10/2026, what stopped the one role meant to do
        # everything from doing anything the list covered.
        if user.has_group('elite_clearance.group_clearance_admin'):
            return
        if approvers:
            if user not in approvers:
                raise UserError(self.env._(
                    "You are not among the users configured to %(what)s "
                    "(Settings → Clearance).", what=label))
        elif not any(user.has_group(g) for g in group_xmlids):
            raise UserError(self.env._(
                "You do not have the rights to %(what)s.", what=label))
