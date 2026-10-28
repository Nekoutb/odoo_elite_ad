from odoo import api, fields, models

from .clearance_guard import called_by_workflow, guard_workflow, is_system, signs_own, trusted_flag
from .logistics_expense import BILL_SIDES, PARAM_SIDES, UNJUSTIFIED_ADVANCE_STATES

CS_GROUP = 'elite_clearance.group_clearance_customer_service'
from odoo.exceptions import RedirectWarning, UserError, ValidationError


class LogisticsFile(models.Model):
    """A clearance job file — the object the whole workflow hangs on.

    One file = one clearance instruction from one client. Out-of-pocket
    expenses, cash advances and the client invoice all point at this record
    and carry its analytic account, which is what makes per-file
    profitability fall out of the accounting.
    """

    _name = 'logistics.file'
    _description = "Clearance File"
    _inherit = ['mail.thread', 'mail.activity.mixin',
                'clearance.documents.mixin', 'clearance.rejection.mixin']
    _order = 'date_opened desc, create_date desc, id desc'
    _rec_names_search = ['name', 'partner_id.name', 'customs_declaration_ref']

    # --- identification -------------------------------------------------
    name = fields.Char(
        string="File Reference", required=True, copy=False, readonly=True,
        default="New", index=True,
    )
    partner_id = fields.Many2one(
        'res.partner', string="Client", required=True, index=True,
        tracking=True, domain="[('is_company', '=', True)]",
    )
    partner_slug = fields.Char(
        related='partner_id.clearance_slug', string="Client Slug",
        readonly=True,
        help="The client's three letters, as they appear in this file's "
             "analytic tag. Assigned when the client's first file is opened.")
    service_type_id = fields.Many2one(
        'logistics.service.type', string="Service Type", required=True,
        tracking=True,
    )
    user_id = fields.Many2one(
        'res.users', string="Responsible", tracking=True,
        default=lambda self: self.env.user, domain="[('share', '=', False)]",
    )
    company_id = fields.Many2one(
        'res.company', required=True, index=True,
        default=lambda self: self.env.company,
    )

    # --- operational references ----------------------------------------
    transit_authorisation_ref = fields.Char(
        string="Transit Order / Authorisation", tracking=True,
        help="The client's transit order or authorisation to act.",
    )
    customs_regime = fields.Selection(
        [('im4', "IM4 - Mise à la consommation"),
         ('im5', "IM5 - Admission temporaire"),
         ('im7', "IM7 - Entrepôt"),
         ('im8', "IM8 - Transit"),
         # owner 16/10/2026: a regime of its own, no special rule - these
         # files are routinely billed, reopened for more cost, and billed
         # again, which partial billing already allows
         ('im9', "IM9 - Autres régimes d'importation")],
        string="Customs Regime", tracking=True, index=True,
        help="The regime declared to Customs. It decides what the file is "
             "for, so it is chosen when the file is opened and cannot be "
             "left blank once work starts.")
    customs_declaration_ref = fields.Char(string="Customs Declaration", tracking=True)
    bl_awb_ref = fields.Char(
        string="BL / AWB", tracking=True,
        help="Printed on the invoice as N° BL/N° LTA. Required to "
             "open a file: the client's invoice cannot be issued "
             "without it.")
    date_opened = fields.Date(
        string="Opened On", default=fields.Date.context_today, required=True,
    )
    date_target = fields.Date(string="Target Clearance Date", tracking=True)
    date_closed = fields.Date(string="Closed On", readonly=True, copy=False)
    # The clock the reporting section reads. Every one of these is written
    # by the action that performs the step, never by hand, so a turnaround
    # figure is a record of what happened rather than what was typed.
    date_started = fields.Datetime(
        string="Work Started", readonly=True, copy=False)
    date_ops_closed = fields.Datetime(
        string="Closed for Operations", readonly=True, copy=False)
    # The whole job measured (owner 16/10/2026). Stored, because the
    # turnaround view reads them in SQL; recomputed from the documents
    # and the disbursements as they move.
    commercial_invoice_received = fields.Datetime(
        compute='_compute_turnaround_dates', store=True,
        string="Commercial Invoice Received",
        help="When the commercial invoice was received on the checklist. "
             "The overall turnaround starts here.")
    documents_received_on = fields.Datetime(
        compute='_compute_turnaround_dates', store=True,
        string="All Documents Received",
        help="When the last mandatory document of the checklist was "
             "received. Empty while one is still missing.")
    manifesting_date = fields.Date(
        compute='_compute_turnaround_dates', store=True,
        string="Manifesting Date",
        help="Keyed on the disbursement against a manifesting vendor.")
    manifesting_paid_on = fields.Datetime(
        compute='_compute_turnaround_dates', store=True,
        string="Manifesting Vendor Paid On",
        help="When Finance paid the manifesting vendor's disbursement.")
    delivery_date = fields.Date(
        compute='_compute_turnaround_dates', store=True,
        string="Delivery Date",
        help="Keyed on the transport disbursement when its advance is "
             "justified. The overall turnaround ends here.")
    transit_start = fields.Datetime(
        compute='_compute_turnaround_dates', store=True,
        string="Transit Starts",
        help="Per the service type's rule (Configuration -> Transit Time "
             "Settings).")
    transit_end = fields.Datetime(
        compute='_compute_turnaround_dates', store=True,
        string="Transit Ends")
    overall_turnaround_days = fields.Float(
        compute='_compute_turnaround_days', digits=(8, 1),
        string="Overall Turnaround (days)",
        help="From the commercial invoice received to the delivery.")
    transit_days = fields.Float(
        compute='_compute_turnaround_days', digits=(8, 1),
        string="Transit Time (days)")
    date_billed = fields.Datetime(
        string="Invoiced On", readonly=True, copy=False)
    note = fields.Html(string="Internal Notes")

    # --- cargo & routing (from the legacy dossier) -----------------------
    port_id = fields.Many2one('logistics.port', string="Port", tracking=True)
    employee_id = fields.Many2one(
        'hr.employee', string="Follow-up Employee", tracking=True,
        help="The staff member who followed the file in Teese. Kept for the "
             "imported files only: the owner removed it from the form on "
             "10/10/2026, because the Responsible user already names who "
             "follows a file.")
    shipment_type = fields.Selection(
        [('container', "Container"),
         ('conventional', "Conventional / break-bulk"),
         ('flatbed', "Flatbed truck")],
        string="Shipment Type")
    not_containerised = fields.Boolean(
        string="Not Containerised",
        help="The goods are not in a container - break-bulk, conventional "
             "or loose cargo. The container count and type are then not "
             "asked for, and are cleared.")
    container_count = fields.Integer(string="Containers")
    # Owner 16/10/2026: a non-containerised file still counts as a number
    # of containers - its weight over the company's tonnes per container,
    # to the nearest whole number and never below one; 40 tonnes at 35
    # tonnes per container is ONE (the owner's example). A containerised
    # file counts its real containers, so the two kinds add up.
    equivalent_container_count = fields.Integer(
        compute='_compute_equivalent_container_count', store=True,
        string="Equivalent Containers",
        help="A containerised file counts its containers. A file ticked "
             "Not Containerised counts its weight divided by the tonnes "
             "per equivalent container set under Settings, rounded to "
             "the nearest whole number and never below 1.")
    package_count = fields.Integer(string="Packages")
    weight_kg = fields.Float(string="Weight (kg)", digits=(16, 3))
    # A Float with two decimals, NOT a Monetary on the company currency:
    # a Monetary rounds to its currency on every write, and XAF has no
    # cents, so 21 894,54 EUR was stored as 21 895 (owner's Teese
    # invoice, 24/10/2026). The widget reads the cargo currency for the
    # symbol and the decimals it shows.
    cargo_value = fields.Float(
        string="Cargo Value", digits=(16, 2),
        help="Declared value of the goods, in the cargo value currency.")
    legacy_customs_regime = fields.Char(
        string="Legacy Regime", readonly=True, copy=False,
        help="Whatever Teese recorded as the regime, kept verbatim. New "
             "files use the Customs Regime field, which is a closed list.")
    container_type = fields.Char(
        string="Container Type", help="e.g. 20, 40, 40HC.")
    goods_description = fields.Char(
        string="Goods", help="Printed on the invoice as Produits.")
    supplier_name = fields.Char(
        string="Supplier", help="The shipper or supplier, printed on the "
                                "invoice as Fournisseur.")
    # "Reference" (owner 24/10/2026): free text keyed by the operator when
    # the file is opened, printed under Reference on the invoice.
    client_reference = fields.Char(
        string="Reference",
        help="Free text keyed when the file is opened - the client's own "
             "reference for this shipment. Printed under Reference on the "
             "invoice, and demanded before the file is billed.")
    cargo_value_currency_id = fields.Many2one(
        'res.currency', string="Cargo Value Currency",
        context={'active_test': False},
        help="The currency the declared value is expressed in - often not "
             "XAF. Offered from the cargo currencies Customer Service "
             "maintains (Configuration -> Cargo Currencies). Empty prints "
             "in the company currency.")
    cargo_currency_ids = fields.Many2many(
        'res.currency', compute='_compute_cargo_currencies',
        string="Offered Cargo Currencies", context={'active_test': False},
        help="The company's cargo currencies plus its own: what the Cargo "
             "Value Currency field offers.")
    cargo_display_currency_id = fields.Many2one(
        'res.currency', compute='_compute_cargo_currencies',
        string="Cargo Value Shown In",
        help="The cargo value currency, or the company's when none is set: "
             "what the Cargo Value widget formats with.")

    @api.depends('cargo_value_currency_id', 'company_id',
                 'company_id.clearance_cargo_currency_ids')
    def _compute_cargo_currencies(self):
        for file in self:
            company = file.company_id or self.env.company
            file.cargo_currency_ids = (
                company.sudo().clearance_cargo_currency_ids
                | company.currency_id
                | file.cargo_value_currency_id)
            file.cargo_display_currency_id = (
                file.cargo_value_currency_id or company.currency_id)
    incoterm_id = fields.Many2one('account.incoterms', string="Incoterm")
    importer_name = fields.Char(
        string="Importer",
        help="The importer of record when it is not the client.")

    # --- legacy (Teese) provenance -------------------------------------
    legacy_id = fields.Integer(
        string="Legacy ID", index=True, copy=False,
        help="Identifier of this dossier in the legacy Teese system. Set "
             "only by the migration; makes re-imports idempotent.")
    legacy_type_name = fields.Char(
        string="Legacy Type", copy=False,
        help="The dossier type exactly as the legacy system labelled it, "
             "kept because the mapping to a service type is a judgement.")

    # --- analytic -------------------------------------------------------
    analytic_account_id = fields.Many2one(
        'account.analytic.account', string="Analytic Account",
        readonly=True, copy=False, ondelete='restrict',
        help="Created automatically with the file. Every cost and revenue "
             "posted later carries this tag, which is what makes per-file "
             "profitability possible.",
    )

    # --- workflow -------------------------------------------------------
    state = fields.Selection(
        [
            ('draft', "Draft"),
            ('in_progress', "In Progress"),
            ('ops_closed', "OK for Billing"),
            ('done', "Closed"),
            ('imported', "Imported"),
            ('cancel', "Cancelled"),
        ],
        default='draft', required=True, tracking=True, index=True,
        help="Imported: brought over from the legacy system as a record. "
             "No work or billing happens on it unless the billing agent "
             "asks to reopen it and an Head of Service Operations approves.",
    )

    # --- reopening an imported file -------------------------------------
    reopen_request_state = fields.Selection(
        [
            ('none', "Not requested"),
            ('requested', "Awaiting Head of Service Operations"),
            ('approved', "Approved"),
            ('refused', "Refused"),
        ],
        default='none', required=True, tracking=True, copy=False,
        string="Reopening Request")
    reopen_request_reason_id = fields.Many2one(
        'logistics.reopen.reason', string="Reopening Reason", copy=False,
        help="From the list under Configuration -> Reopening Reasons "
             "(owner 16/10/2026). Required to request the reopening of "
             "an imported file.")
    reopen_request_reason = fields.Text(
        string="Why reopen this imported file", copy=False,
        help="What remains to be done or billed on a file the legacy system "
             "considered live, and why it should be worked in Odoo.")
    reopen_requested_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    reopen_approved_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    reopen_request_date = fields.Datetime(readonly=True, copy=False)

    # --- document checklist ---------------------------------------------
    document_ids = fields.One2many(
        'logistics.file.document', 'file_id', string="Document Checklist",
    )
    missing_mandatory_count = fields.Integer(
        compute='_compute_document_status', store=True,
        string="Missing Mandatory Documents",
    )
    documents_complete = fields.Boolean(
        compute='_compute_document_status', store=True,
        string="Documentation Complete",
    )

    # --- waiver (start work without full documentation) -----------------
    # A Customer Service Agent opens the file; the Head of Customer
    # Service approves it before any work starts (owner spec 02/10/2026).
    # Same shape as the document waiver below, because it is the same
    # kind of thing: a request, a signature, a reason on record.
    opening_state = fields.Selection(
        [
            ('none', "Not requested"),
            ('requested', "Awaiting the Head of Customer Service"),
            ('approved', "Approved"),
            ('refused', "Refused"),
        ],
        default='none', required=True, tracking=True, copy=False,
        string="Opening Approval")
    opening_requested_by_id = fields.Many2one(
        'res.users', readonly=True, copy=False, string="Opening Requested By")
    opening_approved_by_id = fields.Many2one(
        'res.users', readonly=True, copy=False, string="Opening Approved By")
    opening_date = fields.Datetime(readonly=True, copy=False)
    opening_note = fields.Text(
        string="Opening Note", copy=False,
        help="Why the opening was refused, or anything the head wants on "
             "record when approving it.")
    waiver_state = fields.Selection(
        [
            ('none', "Not requested"),
            ('requested', "Awaiting approval"),
            ('approved', "Approved"),
            ('refused', "Refused"),
        ],
        default='none', required=True, tracking=True, string="Waiver",
        copy=False,
    )
    waiver_reason = fields.Text(
        string="Waiver Justification", copy=False,
        help="Why work should begin before all mandatory documents are in.",
    )
    waiver_requested_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    waiver_approved_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    waiver_date = fields.Datetime(readonly=True, copy=False)
    waiver_requested_date = fields.Datetime(readonly=True, copy=False)

    can_start = fields.Boolean(compute='_compute_can_start')

    # --- out-of-pocket expenses & billing -------------------------------
    expense_ids = fields.One2many('logistics.expense', 'file_id', string="Expenses")
    expense_count = fields.Integer(compute='_compute_expense_count')
    # Transport is quoted before it is keyed (owner 27/10/2026), and the
    # file says at its creation whether Elimelec performs it at all: if
    # so, the logistics agent is handed the quotation as a task the
    # moment work starts.
    transport_by_company = fields.Selection(
        [('yes', "Yes - Elimelec transports"),
         ('no', "No - the client arranges it")],
        string="Transport by Elimelec", tracking=True, copy=False,
        help="Whether the company performs the transport of the goods. "
             "Yes puts the transport quotation on the logistics agents' "
             "My Tasks as soon as work starts on the file.")
    transport_request_ids = fields.One2many(
        'logistics.transport.request', 'file_id',
        string="Transport Quotations")
    transport_request_count = fields.Integer(
        compute='_compute_transport_request_count')

    @api.depends('transport_request_ids')
    def _compute_transport_request_count(self):
        for file in self:
            file.transport_request_count = len(
                file.transport_request_ids.filtered(
                    lambda r: r.state != 'cancel'))
    oop_total = fields.Monetary(
        compute='_compute_oop_total', store=True,
        string="Out-of-Pocket Total", currency_field='currency_id',
        help="Direct expenses settled plus advances justified — the amount "
             "sitting on the out-of-pocket account for this file.",
    )
    currency_id = fields.Many2one(related='company_id.currency_id')
    commission_rate = fields.Float(
        related='service_type_id.commission_rate', string="Commission Rate (%)")
    # the commission keyed by hand on the billing screen (owner 26/10/2026)
    billing_commission_manual = fields.Boolean(
        string="Commission Keyed by Hand", readonly=True, copy=False)
    billing_commission_manual_amount = fields.Monetary(
        string="Commission Keyed", readonly=True, copy=False,
        currency_field='currency_id')
    billing_commission_rate = fields.Float(
        string="Billed Commission Rate (%)", digits=(6, 3), readonly=True,
        help="The rate the billing agent actually used, kept once the file "
             "is billed. Zero means the service type's own rate was used.")
    billing_commission_skipped = fields.Boolean(
        string="Commission not billed", readonly=True, copy=False,
        help="Ticked on the billing screen: the commission is left off "
             "the invoice and nothing is booked for it (owner 16/10/2026). "
             "Kept across a recharge review.")
    billing_split = fields.Boolean(
        string="Split the bill", readonly=True, copy=False,
        help="Chosen on the billing screen: two invoices, the biller "
             "deciding which lines go on which (owner 24/10/2026). Kept "
             "across a recharge review so Resume Billing issues what was "
             "asked for.")
    # The second invoice of a split bill may be addressed to ANOTHER
    # client (owner 24/10/2026): some of the file's components are billed
    # to somebody else, as a new invoice in the same series.
    billing_second_partner_id = fields.Many2one(
        'res.partner', string="Invoice B Billed To", readonly=True, copy=False,
        help="The client the second invoice of a split bill is addressed "
             "to. Empty: the file's own client.")
    billing_commission_side = fields.Selection(
        PARAM_SIDES, string="Commission On", readonly=True, copy=False,
        default='services')
    billing_customs_fee_side = fields.Selection(
        PARAM_SIDES, string="Customs Fee On", readonly=True, copy=False,
        default='services')
    billing_file_fee_side = fields.Selection(
        PARAM_SIDES, string="File Fee On", readonly=True, copy=False,
        default='services')
    commission_amount = fields.Monetary(
        compute='_compute_fee_amounts', store=True, currency_field='currency_id',
        string="Commission (on OOP)")
    customs_fee_amount = fields.Monetary(
        string="Customs Service Fee", currency_field='currency_id', tracking=True,
        help="Keyed by the billing agent from the customs declaration.")
    unjustified_advance_summary = fields.Text(
        compute='_compute_unjustified_advance_summary', compute_sudo=True,
        string="Unjustified Advances",
        help="One line per settled staff advance still waiting for its "
             "documents: reference, holder, amount.")
    unjustified_advance_total = fields.Monetary(
        compute='_compute_unjustified_advance_total', store=True,
        currency_field='currency_id', string="Unjustified Staff Advances",
        help="Advanced to staff and settled, but not yet justified with "
             "supporting documents — still on 421101 against the holder. "
             "This is NOT billable and blocks the file until justified or "
             "waived.")
    advance_waiver_state = fields.Selection(
        [
            ('none', "Not requested"),
            ('requested', "Awaiting approval"),
            ('approved', "Approved"),
            ('refused', "Refused"),
        ],
        default='none', required=True, tracking=True, copy=False,
        string="Unjustified Advance Waiver")
    advance_waiver_reason = fields.Text(
        string="Advance Waiver Explanation", copy=False,
        help="Why this file should be billed while a staff advance is still "
             "unsupported, and how the advance will be recovered.")
    advance_waiver_requested_by_id = fields.Many2one(
        'res.users', readonly=True, copy=False)
    advance_waiver_approved_by_id = fields.Many2one(
        'res.users', readonly=True, copy=False)
    advance_waiver_date = fields.Datetime(readonly=True, copy=False)
    advance_waiver_requested_date = fields.Datetime(readonly=True, copy=False)
    # --- recharging the client at other than cost -----------------------
    advance_had_amount = fields.Monetary(
        string="Advance HAD/DAU", currency_field='currency_id', readonly=True,
        help="Already advanced by the client against the customs fee. Set "
             "on the billing screen and deducted on the invoice.")
    advance_had_vat_amount = fields.Monetary(
        string="Advance VAT on HAD/DAU", currency_field='currency_id',
        readonly=True)
    advance_other_amount = fields.Monetary(
        string="Other Advances", currency_field='currency_id', readonly=True)
    invoice_balance_due = fields.Monetary(
        compute='_compute_invoice_balance_due', compute_sudo=True, currency_field='currency_id',
        string="Balance Due")

    recharge_amount = fields.Monetary(
        string="Recharge to the Client", currency_field='currency_id',
        tracking=True, copy=False,
        help="What the client is actually charged for disbursements. Left at "
             "zero the invoice recharges at cost; any other figure is an "
             "adjustment and has to be approved before the invoice is raised.")
    recharge_variance = fields.Monetary(
        compute='_compute_recharge_variance', store=True,
        currency_field='currency_id', string="Adjustment vs Cost",
        help="Positive: the client is charged more than was disbursed. "
             "Negative: the company is absorbing part of the cost.")
    recharge_reason = fields.Text(
        string="Why the recharge differs from cost", copy=False)
    recharge_state = fields.Selection(
        [
            ('none', "At cost"),
            ('requested', "Awaiting Head of Service Operations"),
            ('ops_approved', "Awaiting General Manager"),
            ('approved', "Approved"),
            ('refused', "Refused"),
        ],
        default='none', required=True, tracking=True, copy=False,
        string="Recharge Adjustment")
    recharge_ops_approved_by_id = fields.Many2one(
        'res.users', readonly=True, copy=False, string="Operations Approval")
    recharge_gm_approved_by_id = fields.Many2one(
        'res.users', readonly=True, copy=False, string="General Manager Approval")
    recharge_approved_date = fields.Datetime(readonly=True, copy=False)
    recharge_requested_date = fields.Datetime(readonly=True, copy=False)
    invoice_id = fields.Many2one(
        'account.move', string="Client Invoice", readonly=True, copy=False,
        ondelete='restrict')
    invoice_state = fields.Selection(related='invoice_id.state', string="Invoice Status")
    # A split bill (owner 07/09/2026): the disbursements on one invoice, the
    # services on another. `invoice_id` is then the SERVICES invoice and
    # this is the other one; unsplit, it stays empty. Everything that asks
    # "is the file billed?" reads invoice_id, so a split file answers the
    # same way as a plain one.
    debours_invoice_id = fields.Many2one(
        'account.move', string="Disbursements Invoice", readonly=True,
        copy=False, ondelete='restrict',
        help="Set only when the bill was split: the invoice carrying the "
             "out-of-pocket expenses alone, without VAT. The commission and "
             "fees are then on the Client Invoice.")
    debours_invoice_state = fields.Selection(
        related='debours_invoice_id.state',
        string="Disbursements Invoice Status")
    invoice_ids = fields.One2many(
        'account.move', 'logistics_file_id', string="Client Invoices",
        domain=[('move_type', 'in', ('out_invoice', 'out_refund'))])
    invoice_count = fields.Integer(compute='_compute_invoice_count', compute_sudo=True)
    # Billing done in the legacy system: draft invoices that can never be
    # posted, flagged is_legacy on account.move. Totals here read the Teese
    # figures, so the file shows revenue and disbursements side by side.
    legacy_invoice_count = fields.Integer(compute='_compute_legacy_billing', compute_sudo=True)
    legacy_billed_total = fields.Monetary(
        compute='_compute_legacy_billing', compute_sudo=True, currency_field='currency_id',
        string="Imported Billing (Teese TTC)")
    legacy_outstanding_total = fields.Monetary(
        compute='_compute_legacy_billing', compute_sudo=True, currency_field='currency_id',
        string="Imported Outstanding at Export")
    legacy_expense_total = fields.Monetary(
        compute='_compute_legacy_billing', compute_sudo=True, currency_field='currency_id',
        string="Imported Disbursements (Teese)",
        help="Advances the legacy system disbursed on this file, excluding "
             "reversals. Not posted here; shown so that what was spent and "
             "what was billed can be read together.")
    file_fee_amount = fields.Monetary(
        string="Frais de dossier", currency_field='currency_id', copy=False,
        help="The file-opening fee charged to the client. Keyed at "
             "billing, freely, and credited to its own revenue account "
             "(owner spec 15/09/2026).")
    partner_disclosure = fields.Selection(
        related='partner_id.clearance_disclosure', string="Client Account",
        help="A non-declarable client's entries are ticked Non Declarable "
             "in the general ledger and carry a second, sequential number "
             "in addition to the ordinary one.")
    reopen_count = fields.Integer(readonly=True, copy=False)
    # Every reopening is a row (owner 16/10/2026): the reason chosen from
    # the list, who approved it, where the file went. The LAST reason is
    # kept on the file for the list, its filter and its group-by.
    reopening_ids = fields.One2many(
        'logistics.file.reopening', 'file_id', string="Reopenings")
    last_reopen_reason_id = fields.Many2one(
        'logistics.reopen.reason', compute='_compute_last_reopen_reason',
        store=True, string="Last Reopening Reason")

    # Where the file actually sits, and with whom (owner spec 14/09/2026).
    # Shown at the top of the file so that it can be chased without
    # anybody opening it up: the state says "In Progress" while what is
    # really happening is that Finance has not keyed a settlement since
    # Tuesday, and the state cannot say so.
    # Customer Service sees on the draft what the opening will refuse,
    # before they click (owner 14/10/2026).
    client_missing_details = fields.Char(
        compute='_compute_client_missing_details', compute_sudo=True,
        string="Customer Record Missing",
        help="The client details the invoice prints and the customer "
             "record does not yet carry. Empty when the record is complete.")
    stage_owner = fields.Char(
        compute='_compute_stage', compute_sudo=True, string="Sitting With")
    stage_detail = fields.Char(
        compute='_compute_stage', compute_sudo=True, string="Waiting For")

    _name_company_uniq = models.Constraint(
        'UNIQUE(name, company_id)',
        "A clearance file with this reference already exists.",
    )

    # =====================================================================
    # Computes
    # =====================================================================
    @api.depends('document_ids.is_mandatory', 'document_ids.received')
    def _compute_document_status(self):
        for file in self:
            missing = file.document_ids.filtered(
                lambda d: d.is_mandatory and not d.received
            )
            file.missing_mandatory_count = len(missing)
            file.documents_complete = not missing

    # expense_count and oop_total are deliberately computed by two separate
    # methods. One method feeding both would mix a stored field with a
    # non-stored one, and Odoo 19 warns on every registry load that reading
    # the cheap counter can trigger a recompute-and-write of the total.
    @api.depends('expense_ids')
    def _compute_expense_count(self):
        counts = dict(self.env['logistics.expense']._read_group(
            domain=[('file_id', 'in', self.ids)],
            groupby=['file_id'],
            aggregates=['__count'],
        ))
        for file in self:
            file.expense_count = counts.get(file, 0)

    @api.depends('expense_ids.state', 'expense_ids.amount',
                 'expense_ids.payment_mode', 'expense_ids.is_legacy',
                 'expense_ids.justification_required')
    def _compute_oop_total(self):
        # Legacy expenses were billed in the old system and carry no posting
        # here: they never feed a new invoice.
        for file in self:
            file.oop_total = sum(
                e.amount for e in file.expense_ids
                if not e.is_legacy and e._is_engaged())

    # compute_sudo on every figure read off the invoices: an Operations,
    # Customer Service or Transit agent has no accounting rights, so a
    # compute that touches account.move as that user raises AccessError -
    # and the file form could not be opened by the people who work it
    # (found by the browser test, 07/09/2026). The figures are facts of
    # the file; the ledger itself stays behind its own groups.
    @api.depends('invoice_ids')
    def _compute_invoice_count(self):
        for file in self:
            file.invoice_count = len(file.invoice_ids)

    @api.depends('invoice_ids.is_legacy', 'invoice_ids.legacy_amount_total',
                 'invoice_ids.legacy_amount_residual',
                 'expense_ids.is_legacy', 'expense_ids.amount', 'expense_ids.state')
    def _compute_legacy_billing(self):
        for file in self:
            invs = file.invoice_ids.filtered('is_legacy')
            file.legacy_invoice_count = len(invs)
            file.legacy_billed_total = sum(invs.mapped('legacy_amount_total'))
            file.legacy_outstanding_total = sum(invs.mapped('legacy_amount_residual'))
            file.legacy_expense_total = sum(
                e.amount for e in file.expense_ids
                if e.is_legacy and e.state != 'cancel')

    @api.depends('expense_ids.state', 'expense_ids.amount',
                 'expense_ids.payment_mode',
                 'expense_ids.justification_required')
    def _compute_unjustified_advance_total(self):
        # A non-justifiable advance is never unjustified: there is no
        # document to wait for, so it holds nothing up (owner 15/09/2026).
        for file in self:
            file.unjustified_advance_total = sum(
                e.amount for e in file.expense_ids
                if not e.is_legacy
                and e.payment_mode == 'advance'
                and e.justification_required
                and e.state in UNJUSTIFIED_ADVANCE_STATES)

    @api.depends('recharge_amount', 'oop_total')
    def _compute_recharge_variance(self):
        for file in self:
            file.recharge_variance = (
                file.recharge_amount - file.oop_total
                if file.recharge_amount else 0.0)

    # Set by the application as the work moves on, never typed (owner
    # 28/10/2026, role audit item 10): a write that carries one from
    # outside the module's own code is refused - clearance_guard.py.
    WORKFLOW_FIELDS = (
        'state', 'opening_state', 'opening_requested_by_id',
        'opening_approved_by_id', 'waiver_state', 'waiver_requested_by_id',
        'waiver_approved_by_id', 'advance_waiver_state',
        'advance_waiver_requested_by_id', 'advance_waiver_approved_by_id',
        'recharge_state', 'recharge_ops_approved_by_id',
        'recharge_gm_approved_by_id', 'reopen_request_state',
        'invoice_id', 'debours_invoice_id', 'is_locked', 'billing_round',
        'date_started', 'date_ops_closed')
    # What the file was opened on (owner 28/10/2026, item 13): once it is
    # opened, Customer Service and Billing amend these, nobody else.
    OPENING_FIELDS = (
        'partner_id', 'service_type_id', 'bl_awb_ref', 'client_reference',
        'supplier_name', 'goods_description', 'port_id', 'shipment_type',
        'incoterm_id', 'customs_regime', 'not_containerised',
        'container_count', 'container_type', 'package_count', 'weight_kg',
        'cargo_value', 'cargo_value_currency_id', 'importer_name',
        'transport_by_company')
    OPENING_GROUPS = ('elite_clearance.group_clearance_customer_service',
                      'elite_clearance.group_clearance_billing')

    # The approvals the current user may give on the file, as
    # ",kind,kind," - the buttons read it (owner 28/10/2026, item 22): a
    # named approver sees the button, a group member a list leaves out
    # does not.
    FILE_APPROVALS = ('file_open', 'waiver', 'recharge_ops', 'recharge_gm',
                      'reopen_imported', 'advance_waiver', 'ops_close',
                      'reopen')
    clearance_approvals = fields.Char(compute='_compute_clearance_approvals')

    @api.depends('company_id')
    @api.depends_context('uid')
    def _compute_clearance_approvals(self):
        for file in self:
            company = file.company_id or self.env.company
            file.clearance_approvals = ",%s," % ",".join(
                kind for kind in self.FILE_APPROVALS
                if company._clearance_may(kind))

    can_edit_opening = fields.Boolean(
        compute='_compute_can_edit_opening',
        help="Whether the current user may still amend what the file was "
             "opened on: anybody in draft, Customer Service and Billing "
             "afterwards.")

    @api.depends('state')
    @api.depends_context('uid')
    def _compute_can_edit_opening(self):
        allowed = self._clearance_may_amend_opening()
        for file in self:
            file.can_edit_opening = file.state == 'draft' or allowed

    def _clearance_may_amend_opening(self):
        user = self.env.user
        return (is_system(self.env)
                or user.has_group('elite_clearance.group_clearance_admin')
                or any(user.has_group(g) for g in self.OPENING_GROUPS))

    def _clearance_guard_opening(self, vals):
        touched = [f for f in self.OPENING_FIELDS if f in vals]
        if not touched or self._clearance_may_amend_opening() \
                or called_by_workflow():
            return
        opened = self.filtered(lambda f: f.state != 'draft')
        changed = [
            name for name in touched
            if any((self._fields[name].convert_to_cache(vals[name], f) or False)
                   != (self._fields[name].convert_to_cache(f[name], f) or False)
                   for f in opened)]
        if changed:
            raise UserError(self.env._(
                "%(files)s is opened: what it was opened on (%(fields)s) is "
                "amended by Customer Service or Billing only.",
                files=", ".join(opened.mapped('name')),
                fields=", ".join(self._fields[f].string for f in changed)))

    def write(self, vals):
        guard_workflow(self, vals, self.WORKFLOW_FIELDS)
        self._clearance_guard_opening(vals)
        # Only a figure that actually MOVES is a new request. Re-writing the
        # same number - which the billing screen does every time it saves -
        # must not tear up an approval that was given for exactly it.
        resync = self.browse()
        if 'recharge_amount' in vals and not self.env.context.get(
                'clearance_recharge_sync'):
            proposed = vals['recharge_amount'] or 0.0
            resync = self.filtered(
                lambda f: f.currency_id.compare_amounts(
                    f.recharge_amount, proposed))
        res = super().write(vals)
        for file in resync:
            file._sync_recharge_state()
        if not self.env.context.get('clearance_no_notify'):
            for file in self:
                file._notify_landed(vals)
        return res

    def _notify_landed(self, vals):
        """Tell whoever the file has just landed on.

        Read off the write rather than bolted on to each action, for the
        same reason as on the expense: the actions are many and the
        queues are few.
        """
        self.ensure_one()
        Task = self.env['clearance.task']
        if vals.get('state') == 'ops_closed':
            Task._notify_assignment('billing', self,
                                    detail=self.env._("OK for billing"))
        if vals.get('state') == 'in_progress' and self.reopen_count:
            Task._notify_assignment('ops_close', self,
                                    detail=self.env._("Reopened for work"))
        # Elimelec transports (owner 27/10/2026): the logistics agents are
        # handed the quotation the moment work starts, or the moment the
        # answer becomes yes on a file already in progress
        if (self.transport_by_company == 'yes'
                and self.state == 'in_progress'
                and (vals.get('state') == 'in_progress'
                     or vals.get('transport_by_company') == 'yes')
                and not self.transport_request_ids.filtered(
                    lambda r: r.state != 'cancel')):
            Task._notify_assignment('transport_quote', self,
                                    detail=self.env._(
                                        "Transport to quote: %s",
                                        self.goods_description or ""))
        if vals.get('opening_state') == 'requested':
            Task._notify_assignment('file_open', self,
                                    detail=self.env._("New file to approve"))
        if vals.get('waiver_state') == 'requested':
            Task._notify_assignment('doc_waiver', self,
                                    detail=self.env._("Document waiver"))
        if vals.get('advance_waiver_state') == 'requested':
            Task._notify_assignment('advance_waiver', self,
                                    detail=self.env._("Advance waiver"))
        if vals.get('reopen_request_state') == 'requested':
            Task._notify_assignment('reopen_imported', self,
                                    detail=self.env._("Reopening requested"))
        if vals.get('recharge_state') == 'requested':
            Task._notify_assignment('recharge_ops', self,
                                    detail=self.env._("Recharge adjustment"))
        if vals.get('recharge_state') == 'ops_approved':
            Task._notify_assignment('recharge_gm', self,
                                    detail=self.env._("Recharge below cost"))

    def _sync_recharge_state(self):
        """Changing the figure IS the request.

        The first version made this a button, and a button nobody presses is
        a control that does not exist: the owner adjusted 50,000 to 45,000
        and nothing happened. Editing the recharge now puts the file into
        approval by itself, and any approval already given is torn up,
        because it was given for a different number.
        """
        self.ensure_one()
        variance = (self.recharge_amount - self.oop_total
                    if self.recharge_amount else 0.0)
        # A total at cost with lines off it is still a recharge to approve
        # (owner 10/10/2026) - unless the lines' differences add up to
        # ZERO (owner 24/10/2026): an amount moved from one item to
        # another charges the client exactly what was disbursed.
        target = ('none' if self.currency_id.is_zero(variance)
                  and not self._recharge_needs_approval() else 'requested')
        if self.recharge_state == target and target == 'none':
            return
        self.with_context(clearance_recharge_sync=True).write({
            'recharge_state': target,
            'recharge_requested_date': (
                fields.Datetime.now() if target == 'requested' else False),
            'recharge_ops_approved_by_id': False,
            'recharge_gm_approved_by_id': False,
            'recharge_approved_date': False,
        })
        if target == 'requested':
            self.message_post(body=self.env._(
                "Recharge set to %(amount)s against a cost of %(cost)s "
                "(%(variance)s). It needs approval before this file can be "
                "billed, and any approval already given has lapsed.",
                amount=self.recharge_amount, cost=self.oop_total,
                variance=variance))
        else:
            self.message_post(body=self.env._(
                "Recharge back at cost; no approval needed."))

    def _recharge_lines(self):
        """The billable disbursements carrying a recharge figure."""
        self.ensure_one()
        return self._billable_expenses().filtered(
            lambda e: e.recharge_amount
            and e.currency_id.compare_amounts(e.recharge_amount, e.amount))

    def _recharge_lines_differ(self):
        """Is any disbursement charged at other than its cost?"""
        return bool(self._recharge_lines())

    def _recharge_lines_net(self):
        """What the line-level differences add up to."""
        self.ensure_one()
        return sum(e.recharge_amount - e.amount for e in self._recharge_lines())

    def _recharge_needs_approval(self):
        """Lines off cost whose differences do NOT cancel out.

        Owner 24/10/2026: when the variances sum to zero - an amount
        negated on one item and added to another - the client is charged
        exactly what was disbursed and nobody needs to approve it. Any
        other difference is still approved line by line (10/10/2026).
        """
        self.ensure_one()
        return (self._recharge_lines_differ()
                and not self.currency_id.is_zero(self._recharge_lines_net()))

    def _recharge_below_cost(self):
        """Does the company absorb a difference anywhere - on the total,
        or on any one line? Either way the General Manager signs."""
        self.ensure_one()
        if self.recharge_variance < 0:
            return True
        return any(e.recharge_amount < e.amount for e in self._recharge_lines())

    def _recharge_total(self):
        """What the invoice actually recharges: cost, unless an adjustment
        has been approved."""
        self.ensure_one()
        if self.recharge_state == 'approved' and self.recharge_amount:
            return self.recharge_amount
        return self.oop_total

    @api.depends('oop_total', 'service_type_id.commission_rate')
    def _compute_fee_amounts(self):
        for file in self:
            file.commission_amount = file.currency_id.round(
                file.oop_total * (file.service_type_id.commission_rate or 0.0) / 100.0)

    @api.depends('invoice_ids.amount_total', 'invoice_ids.state',
                 'invoice_ids.move_type', 'invoice_ids.clearance_voided',
                 'advance_had_amount', 'advance_had_vat_amount',
                 'advance_other_amount')
    def _compute_invoice_balance_due(self):
        """What the client still owes once their advances come off.

        Over every document the file has taken - one invoice, the two of a
        split bill, several if it was billed as costs came in - and less
        every credit note raised since.
        """
        for file in self:
            total = sum(
                move.amount_total if move.move_type == 'out_invoice'
                else -move.amount_total
                for move in file._client_invoices())
            file.invoice_balance_due = total - (
                file.advance_had_amount + file.advance_had_vat_amount
                + file.advance_other_amount)

    def _bill_sides(self):
        """The invoice(s) the current billing issued, cancelled or not:
        one, or the two halves of a split bill - disbursements first."""
        self.ensure_one()
        return (self.debours_invoice_id | self.invoice_id).filtered(
            lambda move: not move.is_legacy)

    def _client_invoices(self):
        """Every clearance document on the file that still stands.

        A file may be billed more than once (owner 13/09/2026), so this is
        not "the bill" but everything the client has been sent and not had
        reversed: the invoices, and the credit notes that reduced them.
        """
        self.ensure_one()
        return self.invoice_ids.filtered(
            lambda move: not move.is_legacy and move._clearance_stands())

    def _standing_half(self):
        """The one live half of a split bill whose other half was
        cancelled - the only case in which billing issues a single side
        again, leaving the standing one (posted or not) untouched."""
        self.ensure_one()
        if not self.billing_split:
            return self.env['account.move']
        live = self._bill_sides().filtered(
            lambda move: move._clearance_stands())
        return live if len(live) == 1 else self.env['account.move']

    # The buttons, the My Tasks queue and the actions all read these two,
    # so a split bill answers "billed?" and "posted?" as ONE bill: a
    # cancelled half means not billed and not posted. compute_sudo: the
    # form is opened by agents with no accounting rights.
    bill_stands = fields.Boolean(
        compute='_compute_invoice_gates', compute_sudo=True,
        help="Every invoice of the LAST bill is live (draft or posted): "
             "there is nothing left to issue of it.")
    invoices_posted = fields.Boolean(
        compute='_compute_invoice_gates', compute_sudo=True,
        help="Every invoice the file has taken is posted - both halves of "
             "a split bill, and every credit note raised since.")
    has_billable = fields.Boolean(
        compute='_compute_invoice_gates', compute_sudo=True,
        string="Something to bill",
        help="There is work on this file that has not been invoiced: a "
             "disbursement nobody has recharged yet, a half of a split "
             "bill that was cancelled, or no bill at all. This is what "
             "puts the file in the Billing queue.")

    @api.depends('invoice_id.state', 'invoice_id.clearance_voided',
                 'debours_invoice_id.state',
                 'debours_invoice_id.clearance_voided', 'billing_split',
                 'invoice_ids.state', 'invoice_ids.move_type',
                 'invoice_ids.clearance_voided', 'expense_ids.state',
                 'expense_ids.payment_mode', 'expense_ids.is_billed')
    def _compute_invoice_gates(self):
        for file in self:
            sides = file._bill_sides()
            live = sides.filtered(lambda move: move._clearance_stands())
            whole = len(sides) == (2 if file.billing_split else 1)
            stands = (bool(file.invoice_id) and whole
                      and len(live) == len(sides))
            file.bill_stands = stands
            # Posted means EVERY document on the file, not only the last
            # bill: a file billed twice is complete when both are posted.
            # And the last bill has to be whole first - half a split bill
            # posted while the other half is cancelled is not a bill.
            standing = file._client_invoices()
            file.invoices_posted = (
                stands and bool(standing)
                and all(move.state == 'posted' for move in standing))
            # Partial billing (owner 13/09/2026): the file goes back in the
            # queue whenever something on it is unbilled, not only when it
            # has never been billed.
            file.has_billable = (not file.bill_stands
                                 or bool(file._billable_expenses()))

    @api.depends('documents_complete', 'waiver_state')
    def _compute_can_start(self):
        for file in self:
            file.can_start = file.documents_complete or file.waiver_state == 'approved'

    # =====================================================================
    # Where it sits, and with whom
    # =====================================================================
    @api.depends('document_ids.received', 'document_ids.date_received',
                 'document_ids.is_mandatory', 'document_ids.document_type_id',
                 'expense_ids.manifesting_date', 'expense_ids.date_settled',
                 'expense_ids.delivery_date', 'expense_ids.vendor_id',
                 'expense_ids.state', 'expense_ids.needs_manifesting_date',
                 'service_type_id.transit_start_rule',
                 'service_type_id.transit_end_rule')
    def _compute_turnaround_dates(self):
        for file in self:
            docs = file.document_ids
            invoice = docs.filtered(
                lambda d: d.received and d.date_received
                and d.document_type_id.code == 'INV')
            file.commercial_invoice_received = (
                min(invoice.mapped('date_received')) if invoice else False)
            mandatory = docs.filtered('is_mandatory')
            file.documents_received_on = (
                max(mandatory.mapped('date_received'))
                if mandatory and all(d.received and d.date_received
                                     for d in mandatory) else False)
            manifest = file.expense_ids.filtered(
                lambda e: e.needs_manifesting_date and e.state != 'cancel')
            dated = manifest.filtered('manifesting_date')
            file.manifesting_date = (
                max(dated.mapped('manifesting_date')) if dated else False)
            paid = manifest.filtered('date_settled')
            file.manifesting_paid_on = (
                max(paid.mapped('date_settled')) if paid else False)
            delivered = file.expense_ids.filtered(
                lambda e: e.delivery_date and e.state != 'cancel')
            file.delivery_date = (
                max(delivered.mapped('delivery_date')) if delivered else False)
            file.transit_start, file.transit_end = file._transit_window()

    @api.depends('not_containerised', 'container_count', 'weight_kg',
                 'company_id.clearance_tonnes_per_container')
    def _compute_equivalent_container_count(self):
        for file in self:
            if not file.not_containerised:
                file.equivalent_container_count = file.container_count
                continue
            tonnes = file.company_id.clearance_tonnes_per_container
            if tonnes <= 0 or file.weight_kg <= 0:
                file.equivalent_container_count = 1
                continue
            # nearest whole number, halves up - not Python's round(),
            # which sends 2.5 to 2
            count = int((file.weight_kg / 1000.0) / tonnes + 0.5)
            file.equivalent_container_count = max(count, 1)

    def _transit_window(self):
        """(start, end) per the service type's rule; False where the
        rule is empty or the dates are not in yet."""
        self.ensure_one()
        service = self.service_type_id
        manifest = (fields.Datetime.to_datetime(self.manifesting_date)
                    if self.manifesting_date else False)
        docs = self.documents_received_on
        start = False
        if service.transit_start_rule == 'documents':
            start = docs
        elif service.transit_start_rule == 'manifesting':
            start = manifest
        elif service.transit_start_rule == 'later':
            start = max(manifest, docs) if manifest and docs else False
        end = False
        if service.transit_end_rule == 'vendor_paid':
            end = self.manifesting_paid_on
        elif service.transit_end_rule == 'delivery':
            end = (fields.Datetime.to_datetime(self.delivery_date)
                   if self.delivery_date else False)
        return start, end

    @api.depends('commercial_invoice_received', 'delivery_date',
                 'transit_start', 'transit_end')
    def _compute_turnaround_days(self):
        for file in self:
            start, end = file.commercial_invoice_received, file.delivery_date
            file.overall_turnaround_days = (
                (fields.Datetime.to_datetime(end) - start).total_seconds()
                / 86400.0) if start and end else 0.0
            file.transit_days = (
                (file.transit_end - file.transit_start).total_seconds()
                / 86400.0) if file.transit_start and file.transit_end else 0.0

    @api.depends('reopening_ids.reason_id', 'reopening_ids.date')
    def _compute_last_reopen_reason(self):
        for file in self:
            last = file.reopening_ids.sorted(
                lambda r: (r.date, r.id), reverse=True)[:1]
            file.last_reopen_reason_id = last.reason_id

    def _log_reopening(self, reason, note, target):
        """One row per reopening, written under sudo: the approver has
        no right of their own on the log, and the log is not theirs to
        edit afterwards."""
        self.ensure_one()
        self.env['logistics.file.reopening'].sudo().create({
            'file_id': self.id,
            'reason_id': reason.id,
            'note': note or False,
            'target_state': target,
            'from_state': self.state,
            'user_id': self.env.user.id,
        })

    @api.depends('partner_id', 'partner_id.clearance_invoice_name',
                 'partner_id.street', 'partner_id.email', 'partner_id.vat',
                 'partner_id.company_registry', 'legacy_id')
    def _compute_client_missing_details(self):
        for file in self:
            missing = [] if file.legacy_id else file._client_missing_details()
            file.client_missing_details = ", ".join(missing) or False

    @api.depends('state', 'user_id', 'create_uid', 'waiver_state',
                 'advance_waiver_state', 'reopen_request_state',
                 'recharge_state', 'expense_ids.state',
                 'expense_ids.payment_mode', 'expense_ids.is_legacy',
                 'expense_ids.employee_id', 'expense_ids.journal_id',
                 'has_billable', 'invoices_posted')
    def _compute_stage(self):
        for file in self:
            owner, detail = file._stage()
            file.stage_owner = owner
            file.stage_detail = detail

    def _stage(self):
        """(who is holding the file, what they are holding it for).

        Reads the first thing actually BLOCKING, which is not always what
        the state says - a file reads "In Progress" while the only thing
        outstanding is a settlement Finance has not keyed - because the
        point of it is to be chased, and you cannot chase a state.
        """
        self.ensure_one()
        if self.state == 'cancel':
            return self.env._("Nobody"), self.env._("Cancelled.")
        if self.state == 'imported':
            return self.env._("Nobody"), self.env._(
                "Imported from the legacy system and kept as a record.")
        if self.state == 'done':
            return self.env._("Nobody"), self.env._(
                "Closed. An Head of Service Operations can reopen it for more "
                "billing, a credit note or any other adjustment.")
        if self.state == 'draft':
            if self.opening_state == 'requested':
                return self.env._("Head of Customer Service"), self.env._(
                    "A new file is waiting for approval.")
            if self.waiver_state == 'requested':
                return self.env._("Head of Customer Service"), self.env._(
                    "A document waiver is waiting to be signed; signing "
                    "it starts the work.")
            if self.opening_state == 'refused':
                return (self.create_uid.name or self.env._("Customer Service"),
                        self.env._("Opening refused: %s",
                                   self.opening_note or ""))
            return (self.create_uid.name or self.env._("Customer Service"),
                    self.env._("Being opened by Customer Service. Nobody "
                               "outside Customer Service sees it until the "
                               "Head of Customer Service approves it, which "
                               "starts the work."))
        blocking = self._stage_blocked_by_expense()
        if blocking:
            return blocking
        if self.reopen_request_state == 'requested':
            return self.env._("Head of Service Operations"), self.env._(
                "A request to reopen an imported file is waiting.")
        if self.advance_waiver_state == 'requested':
            return self.env._("Head of Service Operations"), self.env._(
                "A waiver for unjustified staff advances is waiting.")
        if self.state == 'ops_closed':
            if self.recharge_state == 'requested':
                return self.env._("Head of Service Operations"), self.env._(
                    "A recharge other than at cost is waiting for approval.")
            if self.recharge_state == 'ops_approved':
                return self.env._("General Manager"), self.env._(
                    "A recharge BELOW cost is waiting for approval.")
            if self.has_billable:
                return self.env._("Billing"), self.env._(
                    "OK for billing. The invoice has not been issued yet.")
            if not self.invoices_posted:
                return self.env._("Billing"), self.env._(
                    "The invoice is issued, not yet confirmed. The file "
                    "can be closed.")
            return self.env._("Billing"), self.env._(
                "Billed and confirmed. The file can be closed.")
        return (self.user_id.name or self.env._("Operations"),
                self.env._("Work in progress."))

    def _stage_blocked_by_expense(self):
        """The first disbursement step that is waiting on somebody, or None.

        In the order the money moves, so the answer is the step that is
        actually next and not merely one of several open at once.
        """
        self.ensure_one()
        live = self.expense_ids.filtered(lambda e: not e.is_legacy)

        def waiting(state):
            return live.filtered(lambda e: e.state == state)

        def head_of(rows):
            teams = set(rows.mapped('originating_team')) - {False}
            labels = dict(rows._fields['originating_team'].selection)
            return (self.env._("Head of %s", labels[teams.pop()])
                    if len(teams) == 1 else self.env._("Head of Service"))

        rows = waiting('submitted')
        if rows:
            return (head_of(rows),
                    self.env._("%s disbursement(s) to approve.", len(rows)))
        rows = waiting('approved')
        if rows:
            return (self.env._("Finance"),
                    self.env._("%s disbursement(s) waiting for a payment "
                               "method and a journal.", len(rows)))
        rows = waiting('settlement_submitted')
        if rows:
            return (self.env._("Head of Service Finance"),
                    self.env._("%s settlement(s) to sign.", len(rows)))
        rows = waiting('settlement_approved')
        if rows:
            cash = rows.filtered(lambda e: e.journal_id.type == 'cash')
            if len(cash) == len(rows):
                who = self.env._("Cashier")
            elif not cash:
                who = self.env._("Treasury")
            else:
                who = self.env._("Cashier / Treasury")
            return who, self.env._("%s disbursement(s) to pay out.", len(rows))
        rows = waiting('cancel_requested')
        if rows:
            return (self.env._("Finance"),
                    self.env._("%s cancellation(s) to execute.", len(rows)))
        rows = waiting('justification_submitted')
        if rows:
            # the head of the service that keyed it (owner 27/10/2026)
            return (head_of(rows),
                    self.env._("%s advance justification(s) to accept.",
                               len(rows)))
        rows = waiting('justification_ops_approved')
        if rows:
            return (self.env._("Head of Service Finance"),
                    self.env._("%s advance justification(s) to sign.",
                               len(rows)))
        held = live.filtered(lambda e: e.state == 'settled'
                             and e.payment_mode == 'advance'
                             and e.justification_required)
        if held and self.advance_waiver_state != 'approved':
            names = ", ".join(sorted(set(held.mapped('employee_id.name'))))
            return (names or self.env._("The advance holder"),
                    self.env._("%s cash advance(s) to justify.", len(held)))
        return None

    # =====================================================================
    # Onchange
    # =====================================================================
    @api.onchange('service_type_id')
    def _onchange_service_type_id(self):
        """Populate the checklist as soon as the service type is chosen.

        Guarded so that changing the service type on a live file never
        silently discards a document already ticked as received — in that
        case the user presses "Reload Checklist" instead.
        """
        if not self.service_type_id:
            return
        if self.document_ids.filtered('received'):
            return {'warning': {
                'title': self.env._("Checklist not regenerated"),
                'message': self.env._(
                    "Some documents are already marked as received. Use the "
                    "Reload Checklist button to merge the new service type's "
                    "requirements without losing them."
                ),
            }}
        commands = [fields.Command.clear()]
        for template in self.service_type_id.document_ids:
            commands.append(fields.Command.create({
                'document_type_id': template.document_type_id.id,
                'is_mandatory': template.is_mandatory,
                'sequence': template.sequence,
            }))
        self.document_ids = commands

    # =====================================================================
    # CRUD
    # =====================================================================
    @api.model
    def _next_reference(self, kind, service_type, company, partner=None):
        """Structured references per service type, yearly:
        files:   2026IM0009  = %(year)s + type code + 4-digit sequence
        billing: EL26IM0001  = EL + %(y)s + type code + 4-digit sequence
        The sequence per (kind, type, company) is created on first use and
        resets each year; ir.sequence guarantees no duplicates.

        ONE series for everybody (owner 27/10/2026, evening, revising the
        morning): a non-declarable client's documents take the same
        number as the others' - their posted entries carry a SECOND,
        sequential number on top, see `non_declarable.py`. `partner` is
        accepted for the callers and no longer chooses anything.
        """
        return self._get_reference_sequence(
            kind, service_type, company).next_by_id()

    @api.model
    def _get_reference_sequence(self, kind, service_type, company, declarable=True):
        """The ir.sequence behind a (kind, service type, company) reference,
        created on first use. Exposed so the legacy import can advance it
        past the numbers already taken in the old system."""
        code = (service_type.code or 'XX').upper()
        seq_code = 'logistics.%s.%s' % (kind, code)
        Seq = self.env['ir.sequence'].sudo()
        seq = Seq.search([('code', '=', seq_code),
                          ('company_id', 'in', [company.id, False])], limit=1)
        if not seq:
            if kind == 'billing':
                prefix = 'EL%%(y)s%s' % code
            elif kind == 'credit':
                prefix = 'AV%%(y)s%s' % code
            else:
                prefix = '%%(year)s%s' % code
            seq = Seq.create({
                'name': "Clearance %s %s" % (kind, code),
                'code': seq_code,
                'prefix': prefix,
                'padding': 4,
                'company_id': company.id,
                'use_date_range': True,
            })
        return seq

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # a file starts as a draft, whoever creates it from outside
            # the module's own code (owner 28/10/2026, item 10)
            keyed = {k: v for k, v in vals.items()
                     if k in self.WORKFLOW_FIELDS and v
                     and not (k == 'state' and v == 'draft')
                     and not (k in ('opening_state', 'waiver_state',
                                    'advance_waiver_state', 'recharge_state',
                                    'reopen_request_state') and v == 'none')}
            guard_workflow(self.browse(), keyed, self.WORKFLOW_FIELDS)
            if vals.get('name', "New") == "New" and vals.get('service_type_id'):
                company = self.env['res.company'].browse(
                    vals.get('company_id') or self.env.company.id)
                service_type = self.env['logistics.service.type'].browse(
                    vals['service_type_id'])
                partner = self.env['res.partner'].browse(
                    vals.get('partner_id')) or None
                vals['name'] = self._next_reference(
                    'file', service_type, company, partner=partner)
        files = super().create(vals_list)
        skip_checklist = self.env.context.get('skip_checklist')
        for file in files:
            if not file.document_ids and file.service_type_id and not skip_checklist:
                file._build_checklist()
            if not file.analytic_account_id:
                file._create_analytic_account()
        return files

    def unlink(self):
        for file in self:
            if file.state not in ('draft', 'cancel'):
                raise UserError(self.env._(
                    "File %s cannot be deleted once work has started. "
                    "Cancel it instead.", file.name,
                ))
        return super().unlink()

    # =====================================================================
    # Helpers
    # =====================================================================
    def _create_analytic_account(self):
        """One analytic account per file, under the Clearance Files plan."""
        self.ensure_one()
        plan = self.env.ref(
            'elite_clearance.analytic_plan_clearance', raise_if_not_found=False,
        )
        if not plan:
            return
        # The name IS the label: the file number once, then the client's
        # three-letter slug, so every tag in the analytic distribution reads
        # the same width - 2026AI0072 - CTC. account.analytic.account's
        # display_name is overridden for this plan to use it verbatim
        # instead of Odoo's "[code] name - full client name".
        slug = self.partner_id._clearance_ensure_slug()
        label = "%s - %s" % (self.name, slug) if slug else self.name
        # sudo(): the analytic account is a technical record the system owns,
        # not something the ops agent is choosing to create. Without this, a
        # clearance user without the Analytic Accounting group cannot open a
        # file at all.
        self.analytic_account_id = self.env['account.analytic.account'].sudo().create({
            'name': label,
            'code': self.name,
            'plan_id': plan.id,
            'partner_id': self.partner_id.id,
            'company_id': self.company_id.id,
        })

    def _build_checklist(self):
        """(Re)generate checklist lines from the service type template.

        Lines already ticked as received are preserved.
        """
        DocLine = self.env['logistics.file.document']
        for file in self:
            existing = {d.document_type_id.id: d for d in file.document_ids}
            keep = DocLine.browse()
            new_vals = []
            for template in file.service_type_id.document_ids:
                line = existing.get(template.document_type_id.id)
                if line:
                    line.is_mandatory = template.is_mandatory
                    keep |= line
                else:
                    new_vals.append({
                        'file_id': file.id,
                        'document_type_id': template.document_type_id.id,
                        'is_mandatory': template.is_mandatory,
                        'sequence': template.sequence,
                    })
            # Drop lines no longer in the template, unless already received.
            # sudo: the template decides, not the person reloading - a
            # checklist line is never deleted by hand (owner 28/10/2026)
            stale = file.document_ids - keep
            stale.filtered(lambda d: not d.received).sudo().unlink()
            if new_vals:
                DocLine.create(new_vals)

    def _check_manager(self):
        for file in self:
            file.company_id._clearance_check_approver('waiver')

    def _unjustified_advances(self):
        """The settled staff advances still waiting for their documents -
        what `unjustified_advance_total` adds up."""
        self.ensure_one()
        return self.expense_ids.filtered(
            lambda e: not e.is_legacy and e.payment_mode == 'advance'
            and e.justification_required
            and e.state in UNJUSTIFIED_ADVANCE_STATES)

    def _unjustified_advance_lines(self):
        """One line per unjustified advance: reference, holder, amount
        (owner 24/10/2026: list them, not just the total)."""
        self.ensure_one()
        places = self.currency_id.decimal_places or 0
        return [
            "%s - %s - %s %s" % (
                e.name, e.employee_id.name or "-",
                "{:,.{p}f}".format(e.amount, p=places).replace(",", " "),
                self.currency_id.name or "")
            for e in self._unjustified_advances()]

    @api.depends('expense_ids.state', 'expense_ids.amount',
                 'expense_ids.payment_mode', 'expense_ids.employee_id',
                 'expense_ids.justification_required')
    def _compute_unjustified_advance_summary(self):
        for file in self:
            lines = file._unjustified_advance_lines()
            file.unjustified_advance_summary = (
                "\n".join("- %s" % line for line in lines) if lines else False)

    def _check_advances_billable(self):
        """Only engaged disbursements are billable.

        Anything still on 421101 is a staff debt with no supporting document
        behind it. Billing it would recharge the client for money we cannot
        evidence, so the file stops here unless an Head of Service Operations signs
        for it in writing.
        """
        self.ensure_one()
        if not self.unjustified_advance_total:
            return
        if self.advance_waiver_state == 'approved':
            return
        # Every advance named, with its holder and its amount (owner
        # 24/10/2026): the person refused has to know WHICH documents to
        # chase, not only how much is outstanding.
        raise UserError(self.env._(
            "%(name)s carries %(amount)s advanced to staff that is still "
            "unjustified on 421101:%(gap)s  - %(lines)s%(gap)sJustify each "
            "with its supporting documents, or obtain an Head of Service "
            "Operations's waiver.",
            name=self.name, amount=self.unjustified_advance_total,
            gap=chr(10) * 2,
            lines=(chr(10) + "  - ").join(self._unjustified_advance_lines())))

    # =====================================================================
    # Actions
    # =====================================================================
    def action_reload_checklist(self):
        self._build_checklist()
        return True

    def _check_no_transport_in_flight(self, what):
        """A transport quotation still on its way through the signatures
        holds the file (owner 28/10/2026): the General Manager's signature
        creates disbursements, and a closed file refuses them."""
        self.ensure_one()
        flying = self.sudo().transport_request_ids.filtered(
            lambda r: r.state not in ('approved', 'cancel'))
        if flying:
            raise UserError(self.env._(
                "%(file)s cannot be %(what)s while transport quotation "
                "%(refs)s is in progress. Have it approved, or cancel it, "
                "first.", file=self.name, what=what,
                refs=", ".join(flying.mapped('name'))))

    def _check_ready_to_work(self):
        """What Start Work demands of the file itself: a regime and the
        cargo figures. Checked when the agent ASKS, so the head is never
        handed a file that cannot start."""
        self.ensure_one()
        if not self.customs_regime:
            raise UserError(self.env._(
                "Work cannot start on %s until its customs regime is "
                "chosen.", self.name))
        self._check_cargo_described()
        # whether Elimelec transports (owner 27/10/2026): asked of the
        # agent who opens the file, not left for later
        if not self.transport_by_company and not self.legacy_id:
            raise UserError(self.env._(
                "Say whether Elimelec performs the transport on %s "
                "(Transport by Elimelec: yes or no) before requesting its "
                "opening.", self.name))
        # The customer record is NOT asked for here any more (owner,
        # 21/10/2026): an incomplete record never stops a file from
        # opening, it stops the invoice - _check_client_billable().

    def _client_missing_details(self, partner=None):
        """The client details the invoice prints and the record lacks -
        the file's client, or the other client a split bill names."""
        self.ensure_one()
        partner = (partner or self.partner_id).sudo()
        return [label for name, label in self.CLIENT_ESSENTIALS
                if not partner[name]]

    def _check_client_complete(self):
        """Refuse while the customer record is incomplete.

        Written on 14/10/2026 as the opening gate; since 21/10/2026
        (owner) it is called by NOTHING at the opening - an incomplete
        record never stops a file from opening, it stops the invoice.
        Kept for callers that want the check on demand. Teese history is
        exempt, as everywhere.
        """
        self.ensure_one()
        if self.legacy_id or trusted_flag(self.env, 'legacy_import'):
            return
        missing = self._client_missing_details()
        if missing:
            raise UserError(self.env._(
                "%(name)s cannot be opened until the customer record of "
                "%(client)s is complete - the invoice prints every one of "
                "these:%(gap)s  - %(missing)s%(gap)sCustomer Service "
                "completes the customer record (Clearance -> Configuration "
                "-> Customers), then asks for the opening again.",
                name=self.name, client=self.partner_id.display_name,
                gap=chr(10) * 2,
                missing=(chr(10) + "  - ").join(missing)))

    def action_request_opening(self):
        """The agent asks the Head of Customer Service to approve the file.

        The head's approval starts the work (owner, 01/10/2026), so a
        file with a mandatory document missing is not sent this way: it
        asks for a waiver instead, and the head's signature on THAT is
        what starts it.
        """
        self._check_customer_service()
        for file in self:
            if file.state != 'draft':
                raise UserError(self.env._(
                    "%s is no longer in draft.", file.name))
            if file.opening_state == 'approved':
                raise UserError(self.env._(
                    "The opening of %s is already approved.", file.name))
            file._check_ready_to_work()
            if not file.documents_complete:
                raise UserError(self.env._(
                    "%(name)s is missing %(count)s mandatory document(s). "
                    "Receive them, or request a waiver - the Head of "
                    "Customer Service's signature on the waiver is what "
                    "starts the work.",
                    name=file.name, count=file.missing_mandatory_count))
            file.write({
                'opening_state': 'requested',
                'opening_requested_by_id': self.env.user.id,
                'opening_date': fields.Datetime.now(),
            })
            file.message_post(body=self.env._(
                "Opening sent to the Head of Customer Service for approval."))
        return True

    def _check_not_own_request(self, requester, what):
        """Nobody approves what they asked for (owner 28/10/2026, role
        audit item 18)."""
        if not signs_own(self.env) and requester and requester == self.env.user:
            raise UserError(self.env._(
                "You asked for %(what)s on %(file)s: somebody else "
                "approves it.", what=what, file=self.name))

    def action_approve_opening(self):
        """The head's signature starts the work, in the same breath: if
        the file cannot start, the approval is refused with the reason
        and nothing is written."""
        for file in self:
            file.company_id._clearance_check_approver('file_open')
            file._check_not_own_request(file.opening_requested_by_id,
                                        self.env._("the opening"))
            if file.opening_state != 'requested':
                raise UserError(self.env._(
                    "No opening is awaiting approval on %s.", file.name))
            file._mark_opening_approved()
            file.action_start_work()
            file.message_post(body=self.env._(
                "Opening approved by %s. Work has started.",
                self.env.user.name))
        return True

    def _mark_opening_approved(self):
        self.write({
            'opening_state': 'approved',
            'opening_approved_by_id': self.env.user.id,
            'opening_date': fields.Datetime.now(),
        })

    def action_refuse_opening(self):
        for file in self:
            file.company_id._clearance_check_approver('file_open')
            if file.opening_state != 'requested':
                raise UserError(self.env._(
                    "No opening is awaiting approval on %s.", file.name))
            # the reason given in the Refuse dialog IS the opening note
            reason = file._clearance_rejection_reason()
            if reason and not file.opening_note:
                file.opening_note = reason
            if not file.opening_note:
                raise UserError(self.env._(
                    "Say why the opening of %s is refused, in the Opening "
                    "Note.", file.name))
            file.write({
                'opening_state': 'refused',
                'opening_approved_by_id': self.env.user.id,
                'opening_date': fields.Datetime.now(),
            })
            file._clearance_post_rejection(
                self.env._("Opening refused by %s.", self.env.user.name),
                requesters=file.opening_requested_by_id,
                reason=file.opening_note)
        return True

    def _check_customer_service(self):
        """A draft is Customer Service's (owner 28/10/2026, role audit
        item 20): only they edit it, cancel it and ask for its opening."""
        user = self.env.user
        if not (is_system(self.env) or user.has_group(CS_GROUP)
                or user.has_group('elite_clearance.group_clearance_admin')):
            raise UserError(self.env._(
                "A file in draft is Customer Service's: they complete it "
                "and request its opening."))

    def action_request_waiver(self):
        self.filtered(lambda f: f.state == 'draft')._check_customer_service()
        for file in self:
            if file.documents_complete:
                raise UserError(self.env._(
                    "File %s already has complete documentation — no waiver "
                    "is needed.", file.name,
                ))
            if not file.waiver_reason:
                raise UserError(self.env._(
                    "Give a justification before requesting a waiver on %s.",
                    file.name,
                ))
            if file.state == 'draft':
                # the head's signature will start the work: make sure it can
                file._check_ready_to_work()
            file.write({
                'waiver_state': 'requested',
                'waiver_requested_date': fields.Datetime.now(),
                'waiver_requested_by_id': self.env.user.id,
            })
            file.message_post(body=self.env._(
                "Documentation waiver requested: %s", file.waiver_reason,
            ))
        return True

    def action_approve_waiver(self):
        """The Head of Customer Service signs the waiver, and that
        signature is the opening's approval too: work starts at once
        (owner, 01/10/2026)."""
        self._check_manager()
        for file in self:
            if file.waiver_state != 'requested':
                raise UserError(self.env._(
                    "No waiver is awaiting approval on %s.", file.name,
                ))
            file._check_not_own_request(file.waiver_requested_by_id,
                                        self.env._("the waiver"))
            file.write({
                'waiver_state': 'approved',
                'waiver_approved_by_id': self.env.user.id,
                'waiver_date': fields.Datetime.now(),
            })
            if file.state == 'draft':
                file._mark_opening_approved()
                file.action_start_work()
                file.message_post(body=self.env._(
                    "Documentation waiver approved by %s. Work has started.",
                    self.env.user.name))
            else:
                file.message_post(body=self.env._(
                    "Documentation waiver approved."))
        return True

    def action_refuse_waiver(self):
        self._check_manager()
        for file in self:
            if file.waiver_state != 'requested':
                raise UserError(self.env._(
                    "No waiver is awaiting approval on %s.", file.name,
                ))
            file.write({
                'waiver_state': 'refused',
                'waiver_approved_by_id': self.env.user.id,
                'waiver_date': fields.Datetime.now(),
            })
            file._clearance_post_rejection(
                self.env._("Documentation waiver refused."),
                requesters=file.waiver_requested_by_id)
        return True

    def action_request_advance_waiver(self):
        for file in self:
            if not file.unjustified_advance_total:
                raise UserError(self.env._(
                    "%s has no unjustified staff advance — nothing to waive.",
                    file.name))
            if not file.advance_waiver_reason:
                raise UserError(self.env._(
                    "Explain why %s should be billed with an unsupported "
                    "staff advance, and how the advance will be recovered.",
                    file.name))
            file.write({'advance_waiver_state': 'requested',
                        'advance_waiver_requested_date':
                            fields.Datetime.now(),
                        'advance_waiver_requested_by_id': self.env.user.id})
            file.message_post(body=self.env._(
                "Waiver requested for %(amount)s of unjustified staff "
                "advances: %(reason)s",
                amount=file.unjustified_advance_total,
                reason=file.advance_waiver_reason))
        return True

    def action_approve_advance_waiver(self):
        for file in self:
            file.company_id._clearance_check_approver('advance_waiver')
            if file.advance_waiver_state != 'requested':
                raise UserError(self.env._(
                    "No unjustified-advance waiver is awaiting approval on "
                    "%s.", file.name))
            file._check_not_own_request(file.advance_waiver_requested_by_id,
                                        self.env._("the advance waiver"))
            # nor waives an advance they approved, keyed or hold (item 18)
            advances = file.sudo()._unjustified_advances()
            if not signs_own(self.env) and self.env.user in (
                    advances.mapped('approved_by_id') | advances.mapped('create_uid')
                    | advances.mapped('employee_id.user_id')):
                raise UserError(self.env._(
                    "You approved, requested or hold one of the advances "
                    "on %s: another Head of Service Operations waives "
                    "them.", file.name))
            file.write({'advance_waiver_state': 'approved',
                        'advance_waiver_approved_by_id': self.env.user.id,
                        'advance_waiver_date': fields.Datetime.now()})
            # Spelled out because it is the point of the whole control: the
            # waiver releases the FILE, never the money.
            file.message_post(body=self.env._(
                "Unjustified-advance waiver approved. %(amount)s stays on "
                "421101 against the holder and is NOT recharged to the "
                "client; it remains recoverable from the staff member.",
                amount=file.unjustified_advance_total))
        return True

    def action_refuse_advance_waiver(self):
        for file in self:
            file.company_id._clearance_check_approver('advance_waiver')
            if file.advance_waiver_state != 'requested':
                raise UserError(self.env._(
                    "No unjustified-advance waiver is awaiting approval on "
                    "%s.", file.name))
            file.write({'advance_waiver_state': 'refused',
                        'advance_waiver_approved_by_id': self.env.user.id,
                        'advance_waiver_date': fields.Datetime.now()})
            file._clearance_post_rejection(self.env._(
                "Unjustified-advance waiver refused: the advance must be "
                "justified with supporting documents before billing."),
                requesters=file.advance_waiver_requested_by_id)
        return True

    # --- reopening an imported file -------------------------------------
    def action_request_reopen_imported(self):
        """The billing agent asks for an imported file to be worked again."""
        for file in self:
            file.company_id._clearance_check_approver('billing')
            if file.state != 'imported':
                raise UserError(self.env._(
                    "%s is not an imported file.", file.name))
            if not file.reopen_request_reason_id:
                raise UserError(self.env._(
                    "Choose the reopening reason for %s from the list "
                    "before requesting it.", file.name))
            if not file.reopen_request_reason:
                raise UserError(self.env._(
                    "Say why %s should be reopened before requesting it.",
                    file.name))
            file.write({'reopen_request_state': 'requested',
                        'reopen_requested_by_id': self.env.user.id})
            file.message_post(body=self.env._(
                "Reopening requested: %s", file.reopen_request_reason))
        return True

    def action_approve_reopen_imported(self):
        """The Head of Service Operations, after review, releases it into the workflow."""
        for file in self:
            file.company_id._clearance_check_approver('reopen_imported')
            if file.reopen_request_state != 'requested':
                raise UserError(self.env._(
                    "No reopening request is awaiting approval on %s.", file.name))
            file._log_reopening(file.reopen_request_reason_id,
                                file.reopen_request_reason, 'in_progress')
            file.write({'reopen_request_state': 'approved',
                        'reopen_approved_by_id': self.env.user.id,
                        'reopen_request_date': fields.Datetime.now(),
                        'state': 'in_progress',
                        'date_closed': False})
            file.message_post(body=self.env._(
                "Imported file reopened by %s: it is now in progress and "
                "follows the normal workflow.", self.env.user.name))
        return True

    def action_refuse_reopen_imported(self):
        for file in self:
            file.company_id._clearance_check_approver('reopen_imported')
            if file.reopen_request_state != 'requested':
                raise UserError(self.env._(
                    "No reopening request is awaiting approval on %s.", file.name))
            file.write({'reopen_request_state': 'refused',
                        'reopen_approved_by_id': self.env.user.id,
                        'reopen_request_date': fields.Datetime.now()})
            file._clearance_post_rejection(self.env._(
                "Reopening refused: the file stays an imported record."),
                requesters=file.reopen_requested_by_id)
        return True

    # What the printed invoice cannot do without. Checked when the file is
    # OPENED rather than discovered when it is billed, which is the owner's
    # instruction of 06/09/2026: a bill that cannot render is found too
    # late. Everything here appears on the face of the document.
    INVOICE_ESSENTIALS = [
        ('bl_awb_ref', "N° BL / N° LTA"),
        ('goods_description', "Produits (the goods being cleared)"),
        ('cargo_value', "Valeur RVC"),
    ]
    # Everything the invoice's shipment boxes print, demanded before the
    # file is BILLED (owner 24/10/2026: "all the information required on
    # top left of the invoice are mandatory prior to billing"). The three
    # above are demanded at the opening as well; these are offered on the
    # billing screen for a file opened without them.
    BILLING_ESSENTIALS = INVOICE_ESSENTIALS + [
        ('client_reference', "Reference"),
        ('supplier_name', "Fournisseur (the supplier)"),
        ('package_count', "Nombre de colis (packages)"),
        ('weight_kg', "Poids (weight in kg)"),
    ]
    # The e-mail address is NOT on this list (owner, 21/10/2026): it is
    # useful, it is not a condition of opening a file or billing it.
    CLIENT_ESSENTIALS = [
        ('clearance_invoice_name', "full name, as it must print on the invoice"),
        ('street', "postal address"),
        ('vat', "Tax ID (NIU)"),
        ('company_registry', "Company ID (RC)"),
    ]

    @api.constrains('bl_awb_ref', 'goods_description', 'cargo_value', 'state')
    def _check_invoice_essentials(self):
        """What the SHIPMENT must carry before work begins.

        The CLIENT's own details are checked at billing instead, not here:
        Teese carried only a name for its 190 customers, so demanding an
        address and a Tax ID up front would have blocked Operations from
        opening a file for any existing client until somebody else
        completed their record. Owner's decision 06/09/2026. The billing
        agent is the one who needs those details and the one who can get
        them, so that is where they are asked for.

        Reported as ONE list rather than one field at a time: being told
        twice in a row that something else is missing is how people learn
        to resent a form.
        """
        for file in self:
            if (file.legacy_id or file.state == 'imported'
                    or trusted_flag(self.env, 'legacy_import')):
                continue                    # Teese history, exempt
            missing = [label for name, label in self.INVOICE_ESSENTIALS
                       if not file[name]]
            if not missing:
                continue
            # Worded for the moment it fires: opening the file, or - for
            # one opened before the rule - completing it on the billing
            # screen.
            if file.state == 'ops_closed':
                message = self.env._(
                    "%(name)s cannot be invoiced until these are recorded "
                    "- the client's invoice prints every one "
                    "of them:%(gap)s  - %(missing)s")
            else:
                message = self.env._(
                    "%(name)s cannot be opened until these are recorded - "
                    "the client's invoice prints every one "
                    "of them:%(gap)s  - %(missing)s")
            raise ValidationError(message % {
                'gap': chr(10) * 2,
                'name': file.name or "The file",
                'missing': (chr(10) + "  - ").join(missing)})

    @api.onchange('not_containerised')
    def _onchange_not_containerised(self):
        """Cargo that is not in a container has no container count and no
        container type; leaving old figures behind would print them on the
        invoice."""
        for file in self:
            if file.not_containerised:
                file.container_count = 0
                file.container_type = False

    @api.constrains('customs_regime', 'state')
    def _check_customs_regime(self):
        """Mandatory to open a file and to work it.

        Imported files are exempt: they are Teese history, and inventing a
        regime for them would be worse than leaving it blank.
        """
        for file in self:
            if (file.legacy_id or file.state == 'imported'
                    or trusted_flag(self.env, 'legacy_import')):
                continue        # Teese history, in whatever state
            if not file.customs_regime:
                raise ValidationError(self.env._(
                    "Choose the customs regime for %s (IM4, IM5, IM7, IM8 "
                    "or IM9) before saving it.", file.name or "the file"))

    def action_start_work(self):
        for file in self:
            if file.state != 'draft':
                raise UserError(self.env._(
                    "File %s is not in draft.", file.name,
                ))
            if not file.customs_regime:
                raise UserError(self.env._(
                    "Work cannot start on %s until its customs regime is "
                    "chosen.", file.name))
            # Skipped under su, like the originating-team gate on the
            # expense: hooks, the importer and the test superuser are not
            # people. Every real user waits for the head's signature.
            if not self.env.su and file.opening_state != 'approved':
                raise UserError(self.env._(
                    "Work cannot start on %s until the Head of Customer "
                    "Service has approved its opening.", file.name))
            file._check_cargo_described()
            if not file.can_start:
                raise UserError(self.env._(
                    "Work cannot start on %(name)s: %(count)s mandatory "
                    "document(s) are still missing and no waiver has been "
                    "approved.",
                    name=file.name, count=file.missing_mandatory_count,
                ))
            file.write({'state': 'in_progress',
                        'date_started': fields.Datetime.now()})
        return True

    # The web client treats 0 as a filled-in value, so `required` on a
    # number never stops anybody: Packages, Weight and Containers would
    # have been mandatory in appearance only (found by review,
    # 08/09/2026). They are checked here instead, at the gate the module
    # already uses for "the file is not ready to be worked".
    CARGO_FIGURES = [
        ('package_count', "Packages"),
        ('weight_kg', "Weight (kg)"),
    ]

    def _check_cargo_described(self):
        self.ensure_one()
        if self.legacy_id or trusted_flag(self.env, 'legacy_import'):
            return                      # Teese history, exempt
        missing = [label for name, label in self.CARGO_FIGURES
                   if not self[name]]
        if not self.not_containerised and not self.container_count:
            missing.append("Containers (or tick Not Containerised)")
        if missing:
            raise UserError(self.env._(
                "Work cannot start on %(name)s until the cargo is "
                "described:%(gap)s  - %(missing)s",
                name=self.name, gap=chr(10) * 2,
                missing=(chr(10) + "  - ").join(missing)))

    def action_close_operations(self):
        """Operations are finished: no further expenses can be captured.

        Two gates, in order: an Head of Service Operations is closing it, and every
        expense is final (an unjustified staff advance being the one
        waivable exception).

        The customs fee used to be a third gate here. It is a BILLING
        parameter and now lives in the billing screen, where the billing
        agent sets it - so Operations no longer has to key a figure it does
        not own in order to hand the file on.
        """
        for file in self:
            # Closing is the Head of Service Operations's decision, not the agent's.
            file.company_id._clearance_check_approver('ops_close')
            if file.state != 'in_progress':
                raise UserError(self.env._(
                    "Only a file in progress can be closed for operations "
                    "(%s).", file.name))
            pending = file.expense_ids.filtered(
                lambda e: not e.is_final
                and not (e.payment_mode == 'advance'
                         and e.state in UNJUSTIFIED_ADVANCE_STATES))
            if pending:
                raise UserError(self.env._(
                    "%(name)s still has %(count)s expense(s) not settled or "
                    "justified: %(refs)s.",
                    name=file.name, count=len(pending),
                    refs=", ".join(pending.mapped('name'))))
            file._check_no_transport_in_flight(self.env._("closed for operations"))
            # A settled-but-unjustified advance is handled separately: it is
            # waivable, where a half-processed expense is simply unfinished.
            file._check_advances_billable()
            # Cash is evidenced by the SIGNED voucher (owner 10/10/2026):
            # printed at Disburse / Pay, signed by whoever took the cash,
            # uploaded by the Cashier. su-exempt like the other evidence
            # gates - fixtures and the importer are not cashiers.
            unsigned = file.expense_ids._unsigned_cash_vouchers()
            if unsigned and not self.env.su:
                raise UserError(self.env._(
                    "%(name)s cannot be closed for operations: the cash "
                    "paid out for %(refs)s has not been signed for. The "
                    "person who collected it presses Sign Off Cash Received "
                    "on the disbursement (or the Cashier uploads the signed "
                    "voucher).",
                    name=file.name, refs=", ".join(unsigned.mapped('name'))))
            file.write({'state': 'ops_closed',
                        'date_ops_closed': fields.Datetime.now()})
        return True

    # --- recharge adjustment --------------------------------------------
    def _check_recharge_documented(self):
        """Below cost the company absorbs the difference, so the file has
        to say why, in writing.

        A supporting document is welcome and is NOT required: owner's
        decision 05/09/2026. The explanation is the control; demanding an
        attachment as well only taught people to upload anything.
        """
        self.ensure_one()
        if not self._recharge_below_cost():
            return
        if not self.recharge_reason:
            raise UserError(self.env._(
                "Recharging BELOW what was disbursed - %(amount)s on the "
                "total, or on any one line - has to be explained in writing "
                "before anyone can approve it (%(file)s).",
                amount=abs(self.recharge_variance), file=self.name))

    def action_approve_recharge_ops(self):
        """Operations signs every adjustment. Below cost it is not enough."""
        for file in self:
            file.company_id._clearance_check_approver('recharge_ops')
            if file.recharge_state != 'requested':
                raise UserError(self.env._(
                    "No recharge adjustment is awaiting Operations on %s.",
                    file.name))
            file._check_recharge_documented()
            below = file._recharge_below_cost()
            file.write({
                'recharge_state': 'ops_approved' if below else 'approved',
                'recharge_ops_approved_by_id': self.env.user.id,
                'recharge_approved_date': fields.Datetime.now(),
            })
            file.message_post(body=self.env._(
                "Recharge adjustment approved by Operations.%s",
                self.env._(" It is below cost, so the General Manager must "
                           "approve it as well.") if below else ""))
        return True

    def action_approve_recharge_gm(self):
        """Only a below-cost recharge reaches here: the company is absorbing
        the difference, so the General Manager signs it too."""
        for file in self:
            file.company_id._clearance_check_approver('recharge_gm')
            if file.recharge_state != 'ops_approved':
                raise UserError(self.env._(
                    "No below-cost recharge is awaiting the General Manager "
                    "on %s.", file.name))
            file._check_recharge_documented()
            file.write({
                'recharge_state': 'approved',
                'recharge_gm_approved_by_id': self.env.user.id,
                'recharge_approved_date': fields.Datetime.now(),
            })
            file.message_post(body=self.env._(
                "Below-cost recharge approved by the General Manager: "
                "%(amount)s against a cost of %(cost)s.",
                amount=file.recharge_amount, cost=file.oop_total))
        return True

    def action_refuse_recharge(self):
        for file in self:
            # whoever's signature it awaits refuses it: Operations on a
            # request, the General Manager on an undercharge Operations
            # has passed (owner 28/10/2026)
            file.company_id._clearance_check_approver(
                'recharge_gm' if file.recharge_state == 'ops_approved'
                else 'recharge_ops')
            if file.recharge_state not in ('requested', 'ops_approved'):
                raise UserError(self.env._(
                    "No recharge adjustment is awaiting approval on %s.",
                    file.name))
            # Refused means AT COST: the figures go, on the file and on
            # every line, or the screen would propose them again and the
            # biller could never get past the refusal.
            file.with_context(clearance_recharge_sync=True).write({
                'recharge_state': 'refused', 'recharge_amount': 0.0})
            file._billable_expenses().filtered('recharge_amount').sudo().write(
                {'recharge_amount': 0.0})
            file._clearance_post_rejection(self.env._(
                "Recharge adjustment refused: the invoice bills at cost."),
                requesters=file._clearance_users('billing'))
        return True

    # =====================================================================
    # Billing
    # =====================================================================
    def _billable_expenses(self):
        """The disbursements this file may recharge.

        Engaged means paid direct, or advanced and since justified. Legacy
        rows were billed in the old system and never appear here - and
        neither does anything already recharged on an invoice that stands,
        which is what makes a file billable a second time without billing
        the same cost twice (owner 13/09/2026).
        """
        self.ensure_one()
        # a refund or a reversal (negative) is never charged to the client
        # (owner 26/10/2026): it reduces the file's débours instead
        return self.expense_ids.filtered(
            lambda e: not e.is_legacy and not e.is_billed and e.amount > 0
            and e._is_engaged())

    def _billing_debours_lines(self):
        """What the billing screen proposes for the disbursement section."""
        self.ensure_one()
        return [
            {'name': "%s — %s" % (expense.category_id.name, expense.description),
             'print_name': expense._billing_print_name(),
             'amount': expense.amount,
             'charged': expense.recharge_amount or expense.amount,
             'unit': expense.unit_label or "Par dossier",
             'expense_id': expense.id,
             'side': expense.billing_side or 'debours'}
            for expense in self._billable_expenses()
        ]

    def _billing_service_lines(self):
        """What it proposes for the service section: the commission on
        disbursements, and the customs fee keyed from the declaration."""
        self.ensure_one()
        fee = self.company_id.clearance_fee_account_id
        services = []
        if self.commission_amount and not self.billing_commission_skipped:
            services.append({
                # The rate is the company's business, not the client's
                # (owner 10/10/2026): the line says what it is, never the
                # percentage behind it.
                'name': self.env._("Commission sur débours"),
                'amount': self.commission_amount,
                'account_id': (
                    self.company_id.clearance_commission_account_id or fee).id,
                'kind': 'commission',
                'side': self.billing_commission_side or 'services',
            })
        if self.customs_fee_amount:
            services.append({
                # the label alone (owner 26/10/2026): the declaration
                # reference is on the file, not on the client's line
                'name': self.env._("Honoraires Agréés en Douane"),
                'amount': self.customs_fee_amount,
                'account_id': (
                    self.company_id.clearance_service_fee_account_id or fee).id,
                'kind': 'customs_fee',
                'side': self.billing_customs_fee_side or 'services',
            })
        if self.file_fee_amount:
            services.append({
                'name': self.env._("Frais de dossier"),
                'amount': self.file_fee_amount,
                'account_id': (
                    self.company_id.clearance_file_fee_account_id or fee).id,
                'kind': 'file_fee',
                'side': self.billing_file_fee_side or 'services',
            })
        return services

    invoice_issued_draft = fields.Boolean(
        compute='_compute_invoice_issued_draft', compute_sudo=True,
        string="Issued invoice to confirm",
        help="An invoice of this file is issued under its number and not "
             "yet confirmed: the billing agent may still amend it.")

    @api.depends('invoice_id.state', 'invoice_id.name', 'invoice_id.is_legacy',
                 'debours_invoice_id.state', 'debours_invoice_id.name')
    def _compute_invoice_issued_draft(self):
        for file in self:
            file.invoice_issued_draft = bool(file._client_invoices().filtered(
                lambda m: m.move_type == 'out_invoice')._clearance_issued())

    def _check_no_urgent_lines(self):
        """No bill while a Débours urgent line stands (owner 26/10/2026):
        the requester converts each to its proper category first."""
        for file in self:
            urgent = file.expense_ids.filtered(
                lambda e: not e.is_legacy and e.state != 'cancel'
                and e.category_id.is_urgent)
            if urgent:
                raise UserError(self.env._(
                    "%(file)s cannot be billed while Débours urgent lines "
                    "stand on it (%(refs)s). Convert each to its proper "
                    "category first.",
                    file=file.name, refs=", ".join(urgent.mapped('name'))))

    def action_amend_issued_invoice(self):
        """The billing screen on an issued, unconfirmed invoice: the
        amounts may change, the number may not (owner 26/10/2026)."""
        self.ensure_one()
        self.company_id._clearance_check_approver('billing')
        if not self.invoice_issued_draft:
            raise UserError(self.env._(
                "%s has no issued invoice to amend.", self.name))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Amend — %s", self.name),
            'res_model': 'logistics.billing.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'active_id': self.id, 'default_file_id': self.id,
                        'default_amend': True},
        }

    def action_open_billing(self):
        """The Billing button on a file that is OK for billing."""
        self.ensure_one()
        self.company_id._clearance_check_approver('billing')
        if self.state != 'ops_closed':
            raise UserError(self.env._(
                "%s is not OK for billing yet.", self.name))
        if not self.has_billable:
            raise UserError(self.env._(
                "Everything billable on %s has already been invoiced.",
                self.name))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Billing — %s", self.name),
            'res_model': 'logistics.billing.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'active_id': self.id, 'default_file_id': self.id},
        }

    def action_open_billing_review(self):
        """The billing screen, read-only, for whoever approves a recharge.

        An adjustment is approved where its impact shows - disbursed, to
        recharge and variance side by side, with the biller's comment on
        each line (owner 10/10/2026) - not from a figure on the file form.
        The screen's Approve and Refuse buttons call the file's own
        checkpoints, so who may sign is unchanged.
        """
        self.ensure_one()
        if self.recharge_state not in ('requested', 'ops_approved'):
            raise UserError(self.env._(
                "No recharge adjustment is awaiting approval on %s.",
                self.name))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Recharge review — %s", self.name),
            'res_model': 'logistics.billing.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'active_id': self.id, 'default_file_id': self.id,
                        'clearance_billing_review': True},
        }

    def _check_client_billable(self, partner=None):
        """The client block on the invoice cannot be printed blank.

        Asked here rather than at file creation: this is the moment the
        detail is genuinely needed, and the billing agent is the person
        who can obtain it. The billing screen shows the same four fields
        and a button to the customer record. Checked for the file's
        client and, on a split bill, for the other client an invoice is
        addressed to (owner 24/10/2026).
        """
        self.ensure_one()
        partner = partner or self.partner_id
        missing = self._client_missing_details(partner)
        if missing:
            # A RedirectWarning: the dialog carries a button straight to
            # the customer record (owner, 21/10/2026), so whoever is
            # refused is one click from the screen that fixes it.
            raise RedirectWarning(
                self.env._(
                    "%(client)s cannot be invoiced until these are on "
                    "record - the invoice prints every one of them:%(gap)s"
                    "  - %(missing)s%(gap)sCustomer Service completes the "
                    "customer record.",
                    client=partner.display_name,
                    gap=chr(10) * 2,
                    missing=(chr(10) + "  - ").join(missing)),
                self._customer_record_action(partner),
                self.env._("Open the Customer Record"))

    def _customer_record_action(self, partner=None):
        """The customer's own form, as an action."""
        self.ensure_one()
        partner = partner or self.partner_id
        partner = partner.commercial_partner_id or partner
        return {
            'type': 'ir.actions.act_window',
            'name': partner.display_name,
            'res_model': 'res.partner',
            'res_id': partner.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }

    def action_open_customer_record(self):
        """The button beside the banner: the customer record."""
        return self._customer_record_action()

    def _shipment_missing_details(self):
        """What the invoice's shipment boxes print and this file lacks."""
        self.ensure_one()
        missing = [label for name, label in self.BILLING_ESSENTIALS
                   if not self[name]]
        if not self.not_containerised and not (
                self.container_count and self.container_type):
            missing.append("Nombre et type de TC (containers), or tick "
                           "Not Containerised")
        return missing

    def _check_shipment_billable(self):
        """The shipment boxes on the invoice cannot be printed blank.

        Every file opened since the rule exists carries most of these; one
        opened before it, or reopened from Teese, may not. The billing
        screen offers every field so they can be completed on the spot
        (owner 24/10/2026: the whole of the top-left block is mandatory
        before a bill is issued).
        """
        self.ensure_one()
        missing = self._shipment_missing_details()
        if missing:
            raise UserError(self.env._(
                "%(name)s cannot be invoiced until these are on record - "
                "the invoice prints every one of them:%(gap)s  - %(missing)s"
                "%(gap)sYou can fill them in on the billing screen.",
                name=self.name,
                gap=chr(10) * 2,
                missing=(chr(10) + "  - ").join(missing)))

    def _create_client_invoice(self, debours, services, split=False,
                               second_partner=None, amend=None):
        """Build the client invoice from explicit lines - or two of them.

        `amend` (owner 26/10/2026): the issued, unconfirmed invoice(s)
        whose lines are REPLACED by what the screen now carries; the
        number stays. The controls are the same as for a new bill.

        `debours` are recharged AT COST so the out-of-pocket account clears
        in full; anything the client is charged above or below that is one
        further line in its own P&L account. `services` are the fee lines,
        which unlike disbursements keep their default taxes.

        `split` (owner 07/09/2026) issues two invoices. Since 24/10/2026
        the biller decides which lines go on which: every line carries a
        `side` ('services' = invoice A, the file's invoice_id; 'debours'
        = invoice B, its debours_invoice_id), the defaults being what the
        split always did - the disbursements on B, the fees on A. Invoice
        B may be addressed to ANOTHER client (`second_partner`), as a new
        invoice in the same series. Each document prints as the usual
        one, the VAT row and the advance rows following what it carries.
        Returns the invoice, or the pair (B first).
        """
        self.ensure_one()
        self._check_client_billable()
        self._check_shipment_billable()
        self._check_no_urgent_lines()
        self.company_id._clearance_check_approver('billing')
        amend = amend or self.env['account.move']
        if self.state != 'ops_closed':
            raise UserError(self.env._(
                "Close %s for operations before billing it.", self.name))
        if not self.has_billable and not amend:
            raise UserError(self.env._(
                "Everything billable on %(file)s has been invoiced "
                "(%(inv)s). Reopen the file to add a disbursement, or "
                "credit a line on an invoice that stands - what is "
                "credited becomes billable again.",
                file=self.name,
                inv=", ".join(move.name or "in draft"
                              for move in self._client_invoices())))
        # What the file was already carrying, so the chatter can say that
        # this is a further bill and not the bill.
        earlier = self._client_invoices().filtered(
            lambda move: move.move_type == 'out_invoice')
        # One half of a split bill was cancelled and the other stands: only
        # the missing half is issued again, and everything still unbilled
        # goes on it. The standing one - posted, perhaps - keeps its number
        # and its lines.
        standing = self._standing_half()
        if amend:
            # the half not being amended stands if it is confirmed
            standing = (self._client_invoices().filtered(
                lambda m: m.move_type == 'out_invoice' and m.state == 'posted')
                - amend)[:1]
        reissue = False
        if standing:
            reissue = ('services' if standing.clearance_invoice_kind == 'debours'
                       else 'debours')
            split = True
        if split:
            second_partner = (second_partner or self.billing_second_partner_id
                              or self.partner_id)
            if second_partner != self.partner_id:
                self._check_client_billable(second_partner)
        else:
            second_partner = self.partner_id
        if self.recharge_state in ('requested', 'ops_approved'):
            raise UserError(self.env._(
                "The recharge adjustment on %s is still awaiting approval.",
                self.name))
        if self.recharge_state != 'approved' and self._recharge_needs_approval():
            raise UserError(self.env._(
                "%s charges at least one disbursement at other than its "
                "cost and nobody has approved it. Send it for review from "
                "the billing screen first.", self.name))
        # Re-checked here and not only at ops-close: a file can be reopened,
        # expenses added, and closed again through the wizard.
        self._check_advances_billable()
        oop_account = self.company_id.clearance_oop_account_id
        fee_account = self.company_id.clearance_fee_account_id
        if not oop_account or not fee_account:
            raise UserError(self.env._(
                "Configure the Engaged Disbursements (47xx) and Fee Income "
                "accounts under Clearance → Configuration → Settings first."))
        journal = self.company_id.clearance_sale_journal_id
        if not journal:
            journal = self.env['account.journal'].search(
                [('type', '=', 'sale'), ('company_id', '=', self.company_id.id)],
                limit=1)
        if not journal:
            raise UserError(self.env._(
                "Company %s has no sales journal to invoice from.",
                self.company_id.name))
        analytic = ({str(self.analytic_account_id.id): 100}
                    if self.analytic_account_id else False)

        def debours_commands(side_debours):
            """The disbursement block of one document: the lines at cost,
            and the difference the client is charged as one further
            line in its own account."""
            commands = []
            if side_debours:
                commands.append(fields.Command.create({
                    'display_type': 'line_section',
                    'name': self.env._("Out-of-pocket expenses recharged at cost"),
                }))
            for line in side_debours:
                commands.append(fields.Command.create({
                    'name': line['name'],
                    'quantity': 1.0,
                    'price_unit': line['amount'],
                    'account_id': oop_account.id,
                    # Disbursements are recharged at cost and carry no tax:
                    # they are the client's own liability paid on their
                    # behalf. The fee lines deliberately keep the taxes.
                    'tax_ids': [fields.Command.clear()],
                    'clearance_category': 'debours',
                    # The DIFFERENCE between what this one cost and what
                    # the client is charged. The document prints
                    # price_subtotal + this, so correcting the line on a
                    # draft invoice moves the printed figure with it, and
                    # the block still ties to the invoice total. Storing
                    # the absolute charge froze it (review, 08/09/2026).
                    'clearance_adjustment': (line.get('charged', line['amount'])
                                             - line['amount']),
                    'clearance_unit': line.get('unit') or "Par dossier",
                    'clearance_print_name': line.get('print_name') or False,
                    'analytic_distribution': analytic,
                }))
            # 47xx clears in full whatever the client is charged; the
            # difference is the company's own gain or loss and lands in
            # its own account. Read off the lines being billed NOW rather
            # than off the file's totals: a file may be billed more than
            # once (owner 13/09/2026), and the second invoice knows
            # nothing of the first one's figures.
            #
            # The file-level recharge still decides it when this document
            # covers the whole file, because then the two ARE the same
            # figure - and that is the only figure a bill raised without
            # the billing screen carries: action_create_invoice reads
            # recharge_amount off the file, which is what the Operations
            # and General Manager approved.
            adjustment = sum(line.get('charged', line['amount']) - line['amount']
                             for line in side_debours)
            engaged_now = sum(line['amount'] for line in side_debours)
            if (self.currency_id.is_zero(adjustment) and side_debours
                    and not self.currency_id.compare_amounts(engaged_now,
                                                             self.oop_total)):
                adjustment = self._recharge_total() - self.oop_total
            if not self.currency_id.is_zero(adjustment):
                if adjustment < 0:
                    variance_account = (
                        self.company_id.clearance_oop_undercharge_account_id)
                    missing = "Disbursement Undercharge"
                else:
                    variance_account = (
                        self.company_id.clearance_oop_overcharge_account_id)
                    missing = "Disbursement Overcharge"
                if not variance_account:
                    raise UserError(self.env._(
                        "Configure the %s account under Clearance → "
                        "Configuration → Settings before billing an adjusted "
                        "recharge.", missing))
                # Accounting only, and neutrally worded. The client is told
                # what they are charged, never what it cost us and never
                # that we discounted it: the printed débours lines carry
                # the charged figures and add up to the same total, so
                # this line is left off OUR document (owner spec,
                # 08/09/2026) - and its label is innocuous for the routes
                # we do not control, a credit note through Odoo's own
                # template above all.
                commands.append(fields.Command.create({
                    'name': self.env._("Ajustement sur débours"),
                    'quantity': 1.0,
                    'price_unit': adjustment,
                    'account_id': variance_account.id,
                    'tax_ids': [fields.Command.clear()],
                    'clearance_category': 'adjustment',
                    'analytic_distribution': analytic,
                }))
            return commands

        def service_commands(side_services, partner):
            """The service block of one document, with VAT for the
            client it is addressed to."""
            commands = []
            if side_services:
                commands.append(fields.Command.create({
                    'display_type': 'line_section',
                    'name': self.env._("Service fees"),
                }))
            # VAT applies to what the company sells - its commission and
            # its fees - and never to disbursements, which are the
            # client's own liability settled on their behalf. The tax is
            # named in Settings rather than inherited from whichever
            # account a line lands on, so the invoice does not change
            # meaning when an account does.
            service_taxes = self.company_id._clearance_service_taxes(partner)
            taxable = [line for line in side_services
                       if not line.get('is_handling')]
            if (taxable and not service_taxes
                    and not partner.commercial_partner_id.clearance_vat_exempt):
                raise UserError(self.env._(
                    "No VAT is configured, so %(client)s would be billed "
                    "without it. Set VAT on Service Fees under Clearance -> "
                    "Configuration -> Settings, or the Default Sales Tax in "
                    "the Accounting settings - or, if this client does not "
                    "pay VAT, tick Exempt from VAT on the customer.",
                    client=partner.display_name))
            for line in side_services:
                if line.get('is_handling'):
                    # Handling (owner's brief, 20/10/2026): printed with
                    # the services, but not revenue and never incurred -
                    # credited to the customer's own receivable (or the
                    # Handling account), no VAT, and matched against the
                    # invoice's receivable debit when it posts.
                    handling_account = (
                        self.company_id._clearance_handling_account(partner))
                    if not handling_account:
                        raise UserError(self.env._(
                            "%s has no receivable account, so the Handling "
                            "cannot be credited to it. Set one on the "
                            "customer, or a Handling account under Clearance "
                            "-> Configuration -> Settings.",
                            partner.display_name))
                    commands.append(fields.Command.create({
                        'name': line['name'],
                        'quantity': 1.0,
                        'price_unit': line['amount'],
                        'account_id': handling_account.id,
                        'tax_ids': [fields.Command.clear()],
                        # a product line, whatever the account: Odoo would
                        # otherwise read the receivable and make it a term
                        # line
                        'display_type': 'product',
                        'is_handling': True,
                        'clearance_category': 'prestation',
                        'clearance_unit': line.get('unit') or "Par dossier",
                        'clearance_service_kind': 'handling',
                        'clearance_print_name': line['name'],
                        'analytic_distribution': analytic,
                    }))
                    continue
                commands.append(fields.Command.create({
                    'name': line['name'],
                    'quantity': 1.0,
                    'price_unit': line['amount'],
                    'account_id': line.get('account_id') or fee_account.id,
                    'tax_ids': [fields.Command.set(service_taxes.ids)],
                    'clearance_category': 'prestation',
                    'clearance_unit': line.get('unit') or "Par dossier",
                    'clearance_service_kind': line.get('kind') or 'other',
                    'analytic_distribution': analytic,
                }))
            return commands

        def new_invoice(lines, kind, partner):
            if amend:
                # the issued draft of that side keeps its number; its
                # lines are replaced (owner 26/10/2026)
                target = amend.filtered(
                    lambda m: m.clearance_invoice_kind == kind)[:1]
                if not target and kind in ('full', 'services'):
                    target = amend.filtered(
                        lambda m: m.clearance_invoice_kind in ('full', 'services'))[:1]
                if target:
                    target.sudo().with_context(clearance_unlock=True).write({
                        'partner_id': partner.id,
                        'clearance_invoice_kind': kind,
                        'invoice_line_ids': [fields.Command.clear()] + lines,
                    })
                    return target
            return self.env['account.move'].create({
                'move_type': 'out_invoice',
                'journal_id': journal.id,
                'logistics_file_id': self.id,
                'clearance_invoice_kind': kind,
                # The billing reference is imposed rather than taken from
                # the journal sequence: Elite Advisors numbers invoices per
                # service type (EL26IM0001). A split bill takes two numbers,
                # one after the other. The number is the invoice's from
                # the moment it is ISSUED (owner 24/10/2026); confirming
                # it later keeps it.
                'name': self._next_reference('billing', self.service_type_id,
                                             self.company_id,
                                             partner=partner),
                'partner_id': partner.id,
                'invoice_origin': self.name,
                'ref': self.name,
                'invoice_line_ids': lines,
            })

        side_labels = dict(BILL_SIDES)
        if split:
            partners = {'services': self.partner_id, 'debours': second_partner}
            issue = [side for side in ('debours', 'services')
                     if not reissue or reissue == side]
            by_side = {}
            for side in issue:
                # the missing half of a split bill takes EVERYTHING still
                # unbilled, whatever side the screen put it on
                by_side[side] = (
                    [l for l in debours
                     if reissue or (l.get('side') or 'debours') == side],
                    [l for l in services
                     if reissue or (l.get('side') or 'services') == side])
            empty = [side for side in issue
                     if not by_side[side][0] and not by_side[side][1]]
            if empty:
                raise UserError(self.env._(
                    "Nothing on %(side)s of the split bill on %(file)s: put "
                    "at least one line on each invoice, or untick 'Split "
                    "the bill' to issue one invoice.",
                    side=side_labels[empty[0]], file=self.name))
            vals = {'billing_split': True,
                    'billing_second_partner_id': (
                        second_partner.id
                        if second_partner != self.partner_id else False)}
            invoices = self.env['account.move']
            for side in issue:
                partner = partners[side]
                lines = (debours_commands(by_side[side][0])
                         + service_commands(by_side[side][1], partner))
                invoice = new_invoice(lines, side, partner)
                vals['debours_invoice_id' if side == 'debours'
                     else 'invoice_id'] = invoice.id
                invoices |= invoice
            # the module's own write: a billed file is locked to everybody
            # else (owner 20/10/2026), and amending is billing's own act
            self.sudo().with_context(clearance_unlock=True).write(vals)
        else:
            invoice = new_invoice(
                debours_commands(debours)
                + service_commands(services, self.partner_id),
                'full', self.partner_id)
            self.sudo().with_context(clearance_unlock=True).write({
                'invoice_id': invoice.id,
                'debours_invoice_id': False,
                'billing_split': False,
                'billing_second_partner_id': False})
            invoices = invoice
        if amend:
            # a draft the amended bill no longer has (a split made whole,
            # for instance) is cancelled; its number is spent
            leftover = amend - invoices
            if leftover:
                leftover.sudo().with_context(clearance_unlock=True).button_cancel()
        self._link_billed_expenses(invoices, debours)
        self.sudo().with_context(clearance_unlock=True).write(
            {'date_billed': fields.Datetime.now()})
        self.message_post(body=self.env._(
            "Invoice%(s)s %(verb)s (%(names)s): disbursements %(oop)s "
            "recharged at %(charged)s, services %(fees)s.",
            s="s" if len(invoices) > 1 else "",
            verb=self.env._("amended") if amend else self.env._("issued"),
            names=", ".join(
                "%s to %s" % (move.name, move.partner_id.display_name)
                if move.partner_id != self.partner_id else move.name
                for move in invoices),
            oop=sum(line['amount'] for line in debours),
            charged=sum(line.get('charged', line['amount'])
                        for line in debours),
            fees=sum(line['amount'] for line in services)))
        if earlier and not reissue and not amend:
            self.message_post(body=self.env._(
                "A further bill on this file. Already issued and untouched: "
                "%(earlier)s. Only what had not been recharged yet is on "
                "this one.",
                earlier=", ".join(earlier.mapped('name'))))
        if reissue:
            self.message_post(body=self.env._(
                "Only %(side)s of the split bill was issued again; "
                "%(standing)s stands.",
                side=side_labels[reissue], standing=standing.name))
        if self.unjustified_advance_total:
            self.message_post(body=self.env._(
                "Billed under an approved waiver: %(amount)s of staff "
                "advances was NOT invoiced and stays on 421101 against the "
                "holder, to recover separately.",
                amount=self.unjustified_advance_total))
        # the issued invoice now waits for its confirmation: the other
        # Billing Agents are told (owner 27/10/2026)
        Task = self.env['clearance.task']
        for invoice in invoices:
            Task._notify_if_queued('invoice_confirm', invoice,
                                   detail=invoice.name)
        return invoices

    def _standing_debours_charged(self):
        """What the standing half of a split bill recharged in
        disbursements: the base of a commission issued on the other half.
        Zero when the standing half carries the commission itself."""
        self.ensure_one()
        standing = self._standing_half()
        if not standing:
            return 0.0
        lines = standing.invoice_line_ids
        if lines.filtered(lambda l: l.clearance_service_kind == 'commission'
                          and not l.clearance_credited):
            return 0.0
        debours = lines.filtered(lambda l: l.clearance_category == 'debours'
                                 and not l.clearance_credited)
        return (sum(debours.mapped('price_subtotal'))
                + sum(debours.mapped('clearance_adjustment')))

    def _client_advances_in_the_ledger(self):
        """What the client has put up on this file, read off the ledger.

        Advances are NOT recorded at billing (owner spec 19/09/2026):
        Accounting books them, debit bank and credit the client's own
        account, tagged with this file's analytic. Billing reads them
        back from there, so there is one record of the money and it is
        the one the accountant keeps.

        Invoices and credit notes are excluded by their move type: an
        invoice debits the receivable, but a credit note credits it, and
        without that exclusion every credit note would read as an advance.
        """
        self.ensure_one()
        analytic = self.analytic_account_id
        if not analytic:
            return 0.0
        lines = self.env['account.move.line'].sudo().search([
            ('parent_state', '=', 'posted'),
            ('move_id.move_type', '=', 'entry'),
            ('account_id.account_type', '=', 'asset_receivable'),
            ('credit', '>', 0.0),
            ('analytic_distribution', 'in', [analytic.id]),
        ])
        return sum(lines.mapped('credit'))

    def action_request_transport(self):
        """A transport cost is quoted first (owner 27/10/2026): open a
        new request on this file."""
        self.ensure_one()
        self.env['logistics.transport.request']._check_logistics()
        if self.state != 'in_progress':
            raise UserError(self.env._(
                "Transport is quoted on a file that is in progress. "
                "%s is not.", self.name))
        # what the file already knows about the cargo, as the object
        cargo = self.goods_description or ""
        if not self.not_containerised and self.container_count:
            cargo = "%s x %s - %s" % (
                self.container_count, self.container_type or "TC", cargo)
        transport = self.env['logistics.expense.category'].search(
            [('is_transport', '=', True),
             '|', ('company_id', '=', False),
             ('company_id', '=', self.company_id.id)],
            order='sequence, id', limit=1)
        context = dict(self.env.context, default_file_id=self.id)
        context.setdefault('default_object_description', cargo or False)
        if transport:
            context.setdefault('default_category_id', transport.id)
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Transport Quotations — %s", self.name),
            'res_model': 'logistics.transport.request',
            'view_mode': 'form',
            'target': 'current',
            'context': context,
        }

    def action_open_transport_requests(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Transport Quotations — %s", self.name),
            'res_model': 'logistics.transport.request',
            'view_mode': 'list,form',
            'domain': [('file_id', '=', self.id)],
            'context': {'default_file_id': self.id},
        }

    def action_add_expense(self):
        """Key a disbursement and submit it, in one press.

        A wizard and not the list's own dialog: a row keyed in an x2many
        dialog has no database id until the file is saved, so a Submit
        button there would have nothing to submit (owner 19/09/2026).
        """
        self.ensure_one()
        if self.state != 'in_progress':
            raise UserError(self.env._(
                "Disbursements are keyed on a file that is in progress. "
                "%s is not.", self.name))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Add a Disbursement — %s", self.name),
            'res_model': 'logistics.expense.capture.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'active_id': self.id, 'default_file_id': self.id},
        }

    def _billed_service_lines(self, kind):
        """The service lines of this kind standing on a live invoice.

        What has already been charged for the commission, or for the
        customs fee, so a second bill on the same file does not propose
        it again (owner 13/09/2026).

        The standing half of a split bill COUNTS (owner 24/10/2026, the
        halves being freely composed): what it carries is billed and
        frozen, and only what is not on it is issued again on the
        missing half.
        """
        self.ensure_one()
        invoices = self._client_invoices().filtered(
            lambda move: move.move_type == 'out_invoice')
        return invoices.invoice_line_ids.filtered(
            lambda line: line.clearance_service_kind == kind
            and not line.clearance_credited)

    def _check_open_for_billing(self):
        """A closed file is not billed, credited or adjusted until it is
        reopened.

        Closing a billed file is the Billing Agent's own decision and
        costs nothing - which is why it is reopening that is controlled
        (owner spec 14/09/2026). A closed file is the record of a
        finished job: it can be opened again at any time, for more
        billing, for a credit note, for any other adjustment, but an
        Head of Service Operations signs for it and the reopening says which way
        the file comes back.
        """
        self.ensure_one()
        if self.state == 'done':
            raise UserError(self.env._(
                "%s is closed. Reopen it first - an Head of Service Operations "
                "approves that, and says whether it comes back for "
                "billing or for more work - and its invoices can then be "
                "credited, cancelled or added to.", self.name))

    def _link_billed_expenses(self, invoices, debours):
        """Point each disbursement at the invoice line that recharged it.

        This is what makes a second bill possible: a disbursement already
        recharged on an invoice that stands is not offered again, and the
        moment that invoice is cancelled or its line credited, it is.

        The lines were created in the order they were passed, so they are
        matched in that order, document by document - a split bill puts
        each disbursement on the side the biller chose (owner 24/10/2026)
        - and the count is checked rather than trusted, because a silent
        mismatch would bill somebody else's disbursement twice.
        """
        self.ensure_one()
        billed = [line for line in debours if line.get('expense_id')]
        if not billed:
            return
        for move in invoices:
            mine = billed if len(invoices) == 1 else [
                line for line in billed
                if (line.get('side') or 'debours') == move.clearance_invoice_kind]
            rows = move.invoice_line_ids.filtered(
                lambda line: line.clearance_category == 'debours')
            if len(rows) != len(mine):
                raise UserError(self.env._(
                    "%(count)s disbursement(s) were billed on %(inv)s but "
                    "%(rows)s line(s) reached it. Nothing was invoiced.",
                    count=len(mine), inv=move.name or self.name, rows=len(rows)))
            for line, row in zip(mine, rows):
                self.env['logistics.expense'].browse(
                    line['expense_id']).billed_line_id = row.id

    def _invoices_action(self, invoices):
        """Open what billing produced: the invoice, or the pair."""
        action = {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'view_mode': 'form',
        }
        if len(invoices) == 1:
            action['res_id'] = invoices.id
        else:
            action.update({
                'name': self.env._("Invoices — %s", self.name),
                'view_mode': 'list,form',
                'domain': [('id', 'in', invoices.ids)],
            })
        return action

    def action_preview_invoice(self):
        """See the document before the client does."""
        self.ensure_one()
        # Credit notes print Odoo's own document, not this one.
        invoices = self._client_invoices().filtered(
            lambda move: move.move_type == 'out_invoice') or self.invoice_id
        if not invoices:
            raise UserError(self.env._(
                "%s has not been billed yet, so there is nothing to "
                "preview.", self.name))
        # config=False deliberately. With it, an admin whose company has
        # no external_report_layout_id gets Odoo's "Configure Document
        # Layout" wizard INSTEAD of the invoice - and this template does
        # not use web.external_layout at all, so that layout has no say in
        # how the page looks. Pressing Preview must show the document.
        return self.env.ref(
            'elite_clearance.action_report_clearance_invoice'
        ).report_action(invoices, config=False)

    def action_create_invoice(self):
        """Bill at the proposed figures, without opening the screen."""
        self.ensure_one()
        invoices = self._create_client_invoice(
            self._billing_debours_lines(), self._billing_service_lines(),
            split=self.billing_split)
        return self._invoices_action(invoices)

    def action_mark_complete(self):
        """Final close: once the bill is ISSUED (owner 24/10/2026).

        The Billing Agent closes the file after the bill has been issued;
        that closes it for billing and for the whole company. Confirming
        the issued invoice - posting it - is Accounting's act and still
        happens on a closed file; withdrawing it is not, and needs the
        file reopened first. Until 24/10/2026 the gate was every invoice
        POSTED and the Head of Customer Service's hand (02/10/2026); the
        head may still close.
        """
        for file in self:
            file.company_id._clearance_check_approver('file_close')
            if file.state != 'ops_closed':
                raise UserError(self.env._(
                    "%s must be closed for operations first.", file.name))
            if not file.bill_stands:
                sides = file._bill_sides()
                states = dict(sides._fields['state'].selection)
                raise UserError(self.env._(
                    "Issue the client invoice(s) on %(file)s before closing "
                    "it - a split bill is closed whole.%(gap)s%(detail)s",
                    file=file.name, gap=chr(10) * 2 if sides else "",
                    detail=chr(10).join(
                        "%s: %s" % (m.name, states.get(m.state, m.state))
                        for m in sides)))
            unbilled = file._billable_expenses()
            if unbilled:
                raise UserError(self.env._(
                    "%(file)s carries %(count)s disbursement(s) that have "
                    "not been billed: %(refs)s. Bill them - or cancel them "
                    "- before the file is complete.",
                    file=file.name, count=len(unbilled),
                    refs=", ".join(unbilled.mapped('name'))))
            file.write({'state': 'done',
                        'date_closed': fields.Date.context_today(file)})
            file.message_post(body=self.env._(
                "File closed by %s. It can be reopened later - for more "
                "billing, a credit note or any other adjustment - with an "
                "Head of Service Operations's approval.", self.env.user.name))
        return True

    def action_cancel(self):
        for file in self:
            if file.state == 'imported':
                raise UserError(self.env._(
                    "%s is an imported record of work done in the legacy "
                    "system. It is history and cannot be cancelled.",
                    file.name))
            if file.state == 'draft':
                # An empty draft is Customer Service's to throw away.
                file._check_customer_service()
                file.state = 'cancel'
                continue
            file.company_id._clearance_check_approver('waiver')
            posted = file._client_invoices().filtered(
                lambda m: m.state == 'posted' and m.move_type == 'out_invoice')
            if posted:
                raise UserError(self.env._(
                    "%(file)s carries posted invoice %(inv)s. Cancel the "
                    "invoice first - open it and press Cancel Invoice, "
                    "which reverses its entry - then cancel the file.",
                    file=file.name, inv=", ".join(posted.mapped('name'))))
            file._check_no_transport_in_flight(self.env._("cancelled"))
            unfinished = file.expense_ids.filtered(
                lambda e: e.state not in ('draft', 'cancel'))
            if unfinished:
                raise UserError(self.env._(
                    "%(name)s still carries %(count)s live expense(s): "
                    "%(refs)s. Refuse or settle and reverse them first.",
                    name=file.name, count=len(unfinished),
                    refs=", ".join(unfinished.mapped('name'))))
            file.state = 'cancel'
            file.message_post(body=self.env._(
                "File cancelled by %s.", self.env.user.name))
        return True

    def action_reset_to_draft(self):
        for file in self:
            if file.state != 'cancel':
                raise UserError(self.env._(
                    "Only a cancelled file can be reset to draft. A closed "
                    "file is reopened through the approval flow (%s).",
                    file.name))
            # A draft is its author's alone, so resetting somebody else's
            # file would make it vanish from the screen of the person who
            # pressed the button (found by review, 08/09/2026).
            if not self.env.su and file.create_uid != self.env.user \
                    and file.user_id != self.env.user \
                    and not self.env.user.has_group(
                        'elite_clearance.group_clearance_manager'):
                raise UserError(self.env._(
                    "%s was opened by %s. A file goes back to draft - and "
                    "out of everyone else's sight - only at the hand of "
                    "the person who opened it, the person responsible for "
                    "it, or a Manager.",
                    file.name, file.create_uid.name))
        self.write({'state': 'draft', 'date_closed': False})
        return True


class LogisticsFileDocument(models.Model):
    """One checklist line on a clearance file."""

    _name = 'logistics.file.document'
    _description = "Clearance File Document"
    _order = 'sequence, id'
    _rec_name = 'document_type_id'

    file_id = fields.Many2one(
        'logistics.file', required=True, ondelete='cascade', index=True,
    )
    document_type_id = fields.Many2one(
        'logistics.document.type', required=True, ondelete='restrict',
    )
    sequence = fields.Integer(default=10)
    is_mandatory = fields.Boolean(string="Mandatory", default=True)
    received = fields.Boolean(string="Received")
    date_received = fields.Datetime(string="Received On")
    reference = fields.Char(string="Document Ref.")
    note = fields.Char()
    company_id = fields.Many2one(related='file_id.company_id', store=True, index=True)

    _document_per_file_uniq = models.Constraint(
        'UNIQUE(file_id, document_type_id)',
        "This document is already on the file's checklist.",
    )

    def unlink(self):
        # The checklist is the service type's, not the agent's (owner
        # 28/10/2026, item 13): deleting a mandatory line skipped the
        # waiver. Reload Checklist drops what the template no longer has.
        if not is_system(self.env):
            raise UserError(self.env._(
                "A document checklist line cannot be deleted. Mark it "
                "received, or request a waiver for what is missing."))
        return super().unlink()

    @api.onchange('received')
    def _onchange_received(self):
        for line in self:
            if line.received and not line.date_received:
                line.date_received = fields.Datetime.now()
            elif not line.received:
                line.date_received = False

    @api.constrains('received', 'date_received')
    def _check_date_received(self):
        now = fields.Datetime.now()
        for line in self:
            if line.date_received and line.date_received > now:
                raise ValidationError(self.env._(
                    "A document cannot be received in the future (%s).",
                    line.document_type_id.name,
                ))

    # The onchange above only fires while a person edits the form. These two
    # hooks make the stamp reliable on EVERY path — imports, automations, the
    # API, and the list toggle alike.
    # self.env.cr.now() is the TRANSACTION time: constant for everything
    # saved together. Tick five documents and press Save once — all five
    # carry the identical timestamp, to the second.
    @api.model_create_multi
    def create(self, vals_list):
        now = self.env.cr.now().replace(microsecond=0)
        for vals in vals_list:
            if vals.get('received') and not vals.get('date_received'):
                vals['date_received'] = now
        return super().create(vals_list)

    def write(self, vals):
        guard_workflow(self, vals, ('file_id', 'document_type_id', 'is_mandatory'),
                       label=self.env._("Document checklist"))
        if vals.get('received') and 'date_received' not in vals:
            # Stamp only lines that have no timestamp yet; never overwrite a
            # date someone set deliberately (or via the wizard).
            now = self.env.cr.now().replace(microsecond=0)
            undated = self.filtered(lambda l: not l.date_received)
            dated = self - undated
            res = True
            if undated:
                res = super(LogisticsFileDocument, undated).write(
                    dict(vals, date_received=now))
            if dated:
                res = super(LogisticsFileDocument, dated).write(vals) and res
            return res
        if 'received' in vals and not vals['received'] and 'date_received' not in vals:
            vals = dict(vals, date_received=False)
        return super().write(vals)
