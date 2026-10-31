"""Transport quotations (owner spec, 27/10/2026).

A transport cost is not keyed like a port charge: it is QUOTED first.
The agent documents one quotation per transporter - who, what is
carried, to where, for how much, with what payment terms - attaches the
offers and e-mails, retains one, and submits the lot. Three signatures
follow in order: the Head of Service Operations, the Head of Customer
Service, the General Manager. How many quotations are needed depends on
the amount retained, in three tiers the General Manager sets in Settings
(under 150 000: one; 150 000 to 500 000: two; above: three), and every
transporter quoted must be on the approved list in Settings.

Once the General Manager signs, the transporter receives the purchase
order by e-mail - printed like the invoice - and the disbursement(s)
are created on the file, already approved, and land with Finance exactly
as any other approved cost: an advance and a balance when the terms
split the payment, one disbursement when they do not.

A refusal at any stage carries a reason, and the request goes back to
its requester to amend the quotations and submit again.

Owner 28/10/2026: the agent RETAINS nothing. They document as many
offers as they see fit; the Head of Service Operations chooses the
retained quotation as their signature is given, the Head of Customer
Service and the General Manager confirm it, and the order goes to it.
Until then the tier is read off the highest offer.
"""

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .clearance_guard import guard_workflow, is_system, signs_own
from .logistics_expense import TEAMS

# which checkpoint signs at each stage, and which stage follows
STAGES = {
    'submitted': ('transport_ops', 'ops_approved', 'transport_cs'),
    'ops_approved': ('transport_cs', 'cs_approved', 'transport_gm'),
    'cs_approved': ('transport_gm', 'approved', None),
}


def _money(currency, amount):
    """A figure the way the documents show it: space-grouped, to the
    currency's own precision."""
    places = currency.decimal_places or 0
    text = "{:,.{p}f}".format(amount or 0.0, p=places)
    whole, _dot, fraction = text.partition(".")
    whole = whole.replace(",", " ")
    return "%s,%s" % (whole, fraction) if fraction else whole


def _words(currency, amount):
    rounded = int(round(amount or 0.0))
    try:
        from num2words import num2words
        words = num2words(rounded, lang='fr')
    except (ImportError, NotImplementedError):
        words = "{:,}".format(rounded).replace(",", " ")
    return "%s %s" % (words.upper(), currency.name or "")


class LogisticsTransportCondition(models.Model):
    """A payment condition the General Manager has worded once, offered
    on every quotation; the agent may still write their own."""

    _name = 'logistics.transport.condition'
    _description = "Transport Payment Condition"
    _order = 'sequence, id'

    name = fields.Char(required=True)
    text = fields.Text(
        string="Wording", required=True,
        help="Copied on to the quotation when chosen. The agent may edit "
             "it there.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', default=lambda self: self.env.company)


class LogisticsTransportRequest(models.Model):
    _name = 'logistics.transport.request'
    _description = "Transport Quotation Request"
    _inherit = ['mail.thread', 'mail.activity.mixin',
                'clearance.rejection.mixin', 'clearance.documents.mixin']
    _order = 'id desc'

    # NOT translate=True: clearance.task UNIONs this column against plain
    # varchar ones.
    name = fields.Char(
        string="Reference", readonly=True, copy=False, default="/")
    file_id = fields.Many2one(
        'logistics.file', string="Clearance File", required=True,
        ondelete='restrict', index=True,
        domain="[('state', '=', 'in_progress')]")
    partner_id = fields.Many2one(
        related='file_id.partner_id', string="Client", store=True)
    company_id = fields.Many2one(
        related='file_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    category_id = fields.Many2one(
        'logistics.expense.category', string="Expense Category",
        required=True, domain="[('is_transport', '=', True)]",
        help="The transport category the disbursement is keyed under "
             "once the quotation is approved.")
    object_description = fields.Char(
        string="Object Transported", required=True,
        help="What is carried: the containers, the goods, the equipment.")
    # required by the screen and at submission, not by the table: the
    # request is opened from the dialog before it is known (item 24)
    delivery_location = fields.Char(
        string="Delivery Location",
        help="Where it is delivered, as the transporter must know it.")
    requester_id = fields.Many2one(
        'res.users', string="Requested By", readonly=True,
        default=lambda self: self.env.user)
    originating_team = fields.Selection(
        TEAMS, string="Requesting Service", readonly=True, copy=False,
        default=lambda self: self.env['logistics.expense']
        ._team_of_current_user(),
        help="The service of the requester. The disbursement created "
             "once the quotation is approved is keyed under it.")
    date_requested = fields.Date(
        string="Requested On", default=fields.Date.context_today,
        readonly=True)

    quotation_ids = fields.One2many(
        'logistics.transport.quotation', 'request_id', string="Quotations",
        copy=True)
    quotation_count = fields.Integer(compute='_compute_quotation_count')
    selected_quotation_id = fields.Many2one(
        'logistics.transport.quotation', string="Retained Quotation",
        compute='_compute_quotations', store=True,
        help="The offer the approvers retained: chosen by the Head of "
             "Service Operations at their signature, confirmed by the Head "
             "of Customer Service and the General Manager. The purchase "
             "order goes to its transporter and the disbursement is for "
             "its amount.")
    quoted_amount = fields.Monetary(
        string="Highest Offer", currency_field='currency_id',
        compute='_compute_quoted_amount',
        help="The highest quotation documented: the tier - how many "
             "quotations are needed - is read off it until one is "
             "retained.")
    vendor_id = fields.Many2one(
        related='selected_quotation_id.vendor_id', string="Transporter",
        store=True)
    amount_total = fields.Monetary(
        string="Amount Retained", currency_field='currency_id',
        compute='_compute_quotations', store=True,
        help="The total of the retained quotation: transport and the "
             "additional costs it lists.")
    required_quotation_count = fields.Integer(
        string="Quotations Required", compute='_compute_tier',
        help="How many quotations the amount retained calls for, from "
             "the tiers in Settings.")
    tier_label = fields.Char(compute='_compute_tier')
    quotations_ok = fields.Boolean(compute='_compute_tier')

    state = fields.Selection([
        ('draft', "Draft"),
        ('submitted', "Awaiting Head of Service Operations"),
        ('ops_approved', "Awaiting Head of Customer Service"),
        ('cs_approved', "Awaiting General Manager"),
        ('approved', "Approved - Order Sent"),
        ('rejected', "Refused - To Amend"),
        ('cancel', "Cancelled"),
    ], default='draft', required=True, tracking=True, index=True, copy=False)
    ops_approved_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    ops_approved_date = fields.Datetime(readonly=True, copy=False)
    cs_approved_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    cs_approved_date = fields.Datetime(readonly=True, copy=False)
    gm_approved_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    gm_approved_date = fields.Datetime(readonly=True, copy=False)
    rejected_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    rejected_stage = fields.Char(readonly=True, copy=False)
    rejection_reason = fields.Text(readonly=True, copy=False)

    # the purchase order the General Manager's signature issues
    order_name = fields.Char(
        string="Purchase Order N°", readonly=True, copy=False)
    order_date = fields.Date(readonly=True, copy=False)
    order_sent = fields.Boolean(
        string="Order e-mailed", readonly=True, copy=False,
        help="Whether the transporter received the purchase order by "
             "e-mail. Unticked when they have no e-mail address: print it "
             "and hand it over.")
    expense_ids = fields.One2many(
        'logistics.expense', 'transport_request_id',
        string="Disbursements", readonly=True)
    notes = fields.Text()

    _amount_positive = models.Constraint(
        'CHECK(amount_total >= 0)', "A transport amount is positive.")

    # ------------------------------------------------------------------
    # One method per kind of field: a method feeding a stored and a
    # non-stored field together makes the registry warn at every load,
    # and a warning turns the Odoo.sh build yellow.
    @api.depends('quotation_ids.amount_total')
    def _compute_quoted_amount(self):
        for req in self:
            req.quoted_amount = max(req.quotation_ids.mapped('amount_total') or [0.0])

    @api.depends('quotation_ids')
    def _compute_quotation_count(self):
        for req in self:
            req.quotation_count = len(req.quotation_ids)

    @api.depends('quotation_ids.is_selected', 'quotation_ids.amount_total')
    def _compute_quotations(self):
        for req in self:
            selected = req.quotation_ids.filtered('is_selected')[:1]
            req.selected_quotation_id = selected
            req.amount_total = selected.amount_total if selected else 0.0

    @api.depends('amount_total', 'quoted_amount', 'quotation_count',
                 'company_id.clearance_transport_tier1_max',
                 'company_id.clearance_transport_tier2_max',
                 'company_id.clearance_transport_tier1_quotes',
                 'company_id.clearance_transport_tier2_quotes',
                 'company_id.clearance_transport_tier3_quotes')
    def _compute_tier(self):
        for req in self:
            count, label = req.company_id._clearance_transport_tier(
                req.amount_total or req.quoted_amount)
            req.required_quotation_count = count
            req.tier_label = label
            req.quotations_ok = req.quotation_count >= count

    # Set by the signatures, never typed (owner 28/10/2026, role audit
    # item 10) - clearance_guard.py.
    WORKFLOW_FIELDS = (
        'state', 'ops_approved_by_id', 'ops_approved_date',
        'cs_approved_by_id', 'cs_approved_date', 'gm_approved_by_id',
        'gm_approved_date', 'rejected_by_id', 'rejected_stage',
        'rejection_reason', 'order_name', 'order_date', 'order_sent',
        'requester_id', 'originating_team')
    # what the requester may still change
    OPEN_STATES = ('draft', 'rejected')

    # the signatures the current user may give, for the buttons (item 22)
    clearance_approvals = fields.Char(compute='_compute_clearance_approvals')

    @api.depends('company_id', 'requester_id', 'ops_approved_by_id',
                 'cs_approved_by_id')
    @api.depends_context('uid')
    def _compute_clearance_approvals(self):
        user = self.env.user
        for req in self:
            company = req.company_id or self.env.company
            # never offered to whoever asked, or signed already: they
            # would only be refused (owner 28/10/2026)
            mine = not signs_own(self.env) and user in (req.requester_id | req.create_uid
                            | req.ops_approved_by_id | req.cs_approved_by_id)
            req.clearance_approvals = ",%s," % ",".join(
                kind for kind in ('transport_ops', 'transport_cs', 'transport_gm')
                if not mine and company._clearance_may(kind))

    @api.model_create_multi
    def create(self, vals_list):
        self._check_logistics()
        for vals in vals_list:
            keyed = {k: v for k, v in vals.items()
                     if k in self.WORKFLOW_FIELDS and v
                     and k not in ('requester_id', 'originating_team')
                     and not (k == 'state' and v == 'draft')}
            guard_workflow(self.browse(), keyed, self.WORKFLOW_FIELDS)
            if vals.get('name', "/") == "/":
                vals['name'] = self.env['ir.sequence'].next_by_code(
                    'logistics.transport.request') or "/"
        return super().create(vals_list)

    def write(self, vals):
        guard_workflow(self, vals, self.WORKFLOW_FIELDS)
        # what the approvers signed for does not change under them
        # (owner 28/10/2026, item 14)
        if set(vals) - set(self.WORKFLOW_FIELDS) - {
                'message_main_attachment_id', 'activity_ids'}:
            self._clearance_guard_signed()
        return super().write(vals)

    def _clearance_guard_signed(self):
        if is_system(self.env):
            return
        signed = self.filtered(lambda r: r.state not in self.OPEN_STATES)
        if signed:
            raise UserError(self.env._(
                "%s is submitted: its quotations are frozen while the "
                "signatures are given, and after. A refusal sends it back "
                "to be amended.", ", ".join(signed.mapped('name'))))

    def _clearance_guard_documents(self, attachments):
        self.browse(attachments.mapped('res_id')).exists()._clearance_guard_signed()

    # ------------------------------------------------------------------
    # report helpers
    # ------------------------------------------------------------------
    def _clearance_money(self, amount):
        self.ensure_one()
        return _money(self.currency_id, amount)

    def _clearance_amount_in_words(self, amount):
        self.ensure_one()
        return _words(self.currency_id, amount)

    def _clearance_report_lang(self):
        self.ensure_one()
        codes = self.env['res.lang'].sudo().search([]).mapped('code')
        return 'fr_FR' if 'fr_FR' in codes else self.env.user.lang

    # ------------------------------------------------------------------
    # the gate before submission
    # ------------------------------------------------------------------
    def _check_ready(self):
        """Every rule the owner set on 27/10/2026, told at once."""
        for req in self:
            company = req.company_id
            if not (req.delivery_location or "").strip():
                raise UserError(self.env._(
                    "Say where %s is delivered (Delivery Location) before "
                    "submitting it.", req.name))
            if not req.quotation_ids:
                raise UserError(self.env._(
                    "%s carries no quotation. Document at least one "
                    "transporter's offer first.", req.name))
            # a quotation of nothing is not an offer, and does not count
            # towards the tier (owner 28/10/2026, item 14)
            empty = req.quotation_ids.filtered(
                lambda q: q.amount_total <= 0
                or company.currency_id.is_zero(q.amount_total))
            if empty:
                raise UserError(self.env._(
                    "Every quotation carries the transporter's amount: "
                    "%s quote(s) nothing.",
                    ", ".join(empty.mapped('vendor_id.display_name'))))
            approved = company.clearance_transport_vendor_ids
            if not approved:
                raise UserError(self.env._(
                    "No transporter is approved yet. The General Manager "
                    "lists the approved transporters under Clearance -> "
                    "Configuration -> Settings -> Transport."))
            strangers = req.quotation_ids.filtered(
                lambda q: q.vendor_id not in approved).mapped('vendor_id')
            if strangers:
                raise UserError(self.env._(
                    "%(who)s is not on the list of approved transporters. "
                    "Only quotations from approved transporters count; "
                    "ask the General Manager to add them first.",
                    who=", ".join(strangers.mapped('display_name'))))
            if req.quotation_count < req.required_quotation_count:
                raise UserError(self.env._(
                    "An amount of %(amount)s %(cur)s (%(tier)s) calls for "
                    "%(needed)s quotation(s) from approved transporters; "
                    "%(have)s documented.",
                    amount=req._clearance_money(req.amount_total or req.quoted_amount),
                    cur=company.currency_id.name, tier=req.tier_label,
                    needed=req.required_quotation_count,
                    have=req.quotation_count))
            if not self.env.su:
                bare = req.quotation_ids.filtered(
                    lambda q: not q.attachment_ids)
                if bare:
                    raise UserError(self.env._(
                        "Attach the transporter's offer (the quotation, "
                        "the e-mail) on: %s.",
                        ", ".join(bare.mapped('vendor_id.display_name'))))

    @api.model
    def _check_logistics(self):
        """Transport is quoted by the Logistics service - its agents and
        its head - and nobody else (owner 28/10/2026, role audit item
        21): not Finance, not Billing, not the General Manager."""
        user = self.env.user
        if is_system(self.env) or user.has_group(
                'elite_clearance.group_clearance_logistics') or user.has_group(
                'elite_clearance.group_clearance_admin'):
            return
        raise UserError(self.env._(
            "Transport quotations are requested by the Logistics service."))

    def _check_requester(self):
        """Submitting, amending and cancelling are the requester's - or
        the Head of Service Logistics', or the administrator's."""
        if self.env.su:
            return
        user = self.env.user
        if user.has_group('elite_clearance.group_clearance_admin') \
                or user.has_group('base.group_system') \
                or user.has_group('elite_clearance.group_clearance_logistics_manager'):
            return
        for req in self:
            if req.requester_id != user and req.create_uid != user:
                raise UserError(self.env._(
                    "%(req)s was requested by %(who)s; only they, or the "
                    "Head of Service Logistics, may submit, amend or "
                    "cancel it.",
                    req=req.name, who=req.requester_id.name))

    # ------------------------------------------------------------------
    # workflow
    # ------------------------------------------------------------------
    def action_submit(self):
        for req in self:
            if req.state not in ('draft', 'rejected'):
                raise UserError(self.env._(
                    "%s has already been submitted.", req.name))
            req._check_requester()
            req._check_ready()
            req.write({'state': 'submitted', 'rejection_reason': False,
                       'rejected_by_id': False, 'rejected_stage': False})
            req.message_post(body=self.env._(
                "Submitted for approval: %(n)s quotation(s), the highest "
                "%(amount)s %(cur)s. The Head of Service Operations retains "
                "one as they sign.",
                n=req.quotation_count,
                amount=req._clearance_money(req.quoted_amount),
                cur=req.currency_id.name))
            self.env['clearance.task']._notify_assignment(
                'transport_ops', req, detail=req.object_description)
        return True

    def _approve(self, stage):
        kind, next_state, next_kind = STAGES[stage]
        stamp = {
            'submitted': ('ops_approved_by_id', 'ops_approved_date'),
            'ops_approved': ('cs_approved_by_id', 'cs_approved_date'),
            'cs_approved': ('gm_approved_by_id', 'gm_approved_date'),
        }[stage]
        for req in self:
            req.company_id._clearance_check_approver(kind)
            if not req.selected_quotation_id:
                raise UserError(self.env._(
                    "No quotation is retained on %s: the Head of Service "
                    "Operations retains one as they sign.", req.name))
            # three signatures from three people, none of them the
            # requester (owner 28/10/2026, role audit item 18)
            if not signs_own(self.env) and self.env.user in (
                    req.requester_id | req.create_uid | req.ops_approved_by_id
                    | req.cs_approved_by_id):
                raise UserError(self.env._(
                    "You requested %s, or have already signed it: each "
                    "signature is given by somebody else.", req.name))
            if req.state != stage:
                raise UserError(self.env._(
                    "%(req)s is not awaiting this signature (it reads "
                    "%(state)s).", req=req.name,
                    state=dict(req._fields['state'].selection)[req.state]))
            req.write({'state': next_state, stamp[0]: self.env.user.id,
                       stamp[1]: fields.Datetime.now()})
            req.message_post(body=self.env._(
                "Approved by %s.", self.env.user.name))
            if next_kind:
                self.env['clearance.task']._notify_assignment(
                    next_kind, req, detail=req.object_description)
            else:
                req._issue_order()
                req._create_expenses()
        return True

    def action_approve_ops(self):
        """The first signature retains the quotation (owner 28/10/2026).
        One offer is retained by the signature itself; among several the
        Head of Service Operations chooses, in a dialog."""
        self.ensure_one()
        if self.selected_quotation_id or len(self.quotation_ids) == 1:
            return self._retain_and_approve(
                self.selected_quotation_id or self.quotation_ids)
        self._check_signatory('submitted')
        cheapest = self.quotation_ids.sorted('amount_total')[:1]
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Retain a Quotation"),
            'res_model': 'logistics.transport.retain.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_request_id': self.id,
                        'default_quotation_id': cheapest.id},
        }

    def _retain_and_approve(self, quotation):
        """Retain `quotation` and give the first signature."""
        self.ensure_one()
        self._check_signatory('submitted')
        if quotation.request_id != self:
            raise UserError(self.env._(
                "%(q)s is not a quotation of %(req)s.",
                q=quotation.display_name, req=self.name))
        # sudo: the quotations are frozen to everybody once submitted;
        # retaining one is the signature's own act
        self.quotation_ids.sudo().filtered('is_selected').write({'is_selected': False})
        quotation.sudo().write({'is_selected': True})
        self.message_post(body=self.env._(
            "%(who)s retained %(q)s.", who=self.env.user.name,
            q=quotation.display_name))
        return self._approve('submitted')

    def _check_signatory(self, stage):
        """The checks of a signature, asked before the dialog opens."""
        kind = STAGES[stage][0]
        for req in self:
            req.company_id._clearance_check_approver(kind)
            if not signs_own(self.env) and self.env.user in (
                    req.requester_id | req.create_uid | req.ops_approved_by_id
                    | req.cs_approved_by_id):
                raise UserError(self.env._(
                    "You requested %s, or have already signed it: each "
                    "signature is given by somebody else.", req.name))
            if req.state != stage:
                raise UserError(self.env._(
                    "%(req)s is not awaiting this signature (it reads "
                    "%(state)s).", req=req.name,
                    state=dict(req._fields['state'].selection)[req.state]))

    def action_approve_cs(self):
        return self._approve('ops_approved')

    def action_approve_gm(self):
        return self._approve('cs_approved')

    def action_refuse(self):
        """Refused with a reason by whoever's signature it awaits; back
        to the requester to amend."""
        for req in self:
            if req.state not in STAGES:
                raise UserError(self.env._(
                    "%s is not awaiting approval.", req.name))
            kind = STAGES[req.state][0]
            req.company_id._clearance_check_approver(kind)
            stage = dict(req._fields['state'].selection)[req.state]
            reason = req._clearance_rejection_reason()
            # a refusal starts the signatures over: the amended request is
            # signed afresh, by the same heads if need be
            req.write({'state': 'rejected',
                       'rejected_by_id': self.env.user.id,
                       'rejected_stage': stage,
                       'rejection_reason': reason or False,
                       'ops_approved_by_id': False, 'ops_approved_date': False,
                       'cs_approved_by_id': False, 'cs_approved_date': False})
            # the approvers retain again when it comes back
            req.quotation_ids.sudo().filtered('is_selected').write(
                {'is_selected': False})
            req._clearance_post_rejection(
                self.env._("Refused by %s. Amend the quotations and submit "
                           "again.", self.env.user.name),
                requesters=req.requester_id)
            self.env['clearance.task']._notify_assignment(
                'transport_amend', req, users=req.requester_id,
                detail=reason or req.object_description)
        return True

    def action_amend(self):
        """Back to draft so the quotations can be changed and resubmitted."""
        for req in self:
            if req.state != 'rejected':
                raise UserError(self.env._(
                    "%s has not been refused.", req.name))
            req._check_requester()
            req.write({'state': 'draft'})
        return True

    def action_cancel(self):
        for req in self:
            if req.state == 'approved':
                raise UserError(self.env._(
                    "%s is approved and its order sent; cancel the "
                    "disbursements instead.", req.name))
            req._check_requester()
            req.write({'state': 'cancel'})
        return True

    # ------------------------------------------------------------------
    # what the General Manager's signature sets in motion
    # ------------------------------------------------------------------
    def _issue_order(self):
        """Number the purchase order and e-mail it to the transporter,
        printed; posted on the request either way."""
        self.ensure_one()
        vendor = self.vendor_id
        self.write({
            'order_name': self.env['ir.sequence'].next_by_code(
                'logistics.transport.order') or "/",
            'order_date': fields.Date.context_today(self),
        })
        pdf, _kind = self.env['ir.actions.report'].sudo()._render_qweb_pdf(
            'elite_clearance.report_transport_order', self.ids)
        attachment = self.env['ir.attachment'].sudo().create({
            'name': "Bon de commande %s.pdf" % self.order_name.replace('/', '-'),
            'raw': pdf, 'mimetype': 'application/pdf',
            'res_model': self._name, 'res_id': self.id,
            'clearance_kind': 'request',
        })
        template = self.env.ref(
            'elite_clearance.mail_template_transport_order',
            raise_if_not_found=False)
        if vendor.email and template:
            # the composer, as Send Payment Evidence uses it: the template
            # renders, the order is attached, the transporter is the
            # recipient, and the message sits in the chatter
            composer = self.env['mail.compose.message'].with_context(
                default_model=self._name, default_res_ids=self.ids,
                default_composition_mode='comment',
                default_template_id=template.id,
                default_partner_ids=[(6, 0, vendor.ids)],
                default_attachment_ids=[(6, 0, attachment.ids)],
            ).create({})
            composer._action_send_mail()
            self.write({'order_sent': True})
        else:
            self.message_post(
                body=self.env._(
                    "Purchase order %(order)s issued. %(vendor)s has no "
                    "e-mail address: print the order and hand it over.",
                    order=self.order_name, vendor=vendor.display_name),
                attachment_ids=attachment.ids)
        return attachment

    def _create_expenses(self):
        """The disbursement(s) on the file, already approved - the General
        Manager has just signed - so they land with Finance as any other
        approved cost does. Split in two when the terms split the payment.
        """
        self.ensure_one()
        quotation = self.selected_quotation_id
        currency = self.currency_id
        total = quotation.amount_total
        parts = []
        if quotation.payment_scheme == 'advance' and 0 < quotation.advance_percent < 100:
            advance = currency.round(total * quotation.advance_percent / 100.0)
            parts.append((advance, self.env._(
                "advance %(pct)s%%", pct=quotation._percent_text(
                    quotation.advance_percent))))
            parts.append((total - advance, self.env._(
                "balance %(pct)s%% - %(when)s",
                pct=quotation._percent_text(quotation.balance_percent),
                when=(quotation.payment_conditions or "").strip()
                or self.env._("at the end"))))
        else:
            parts.append((total, self.env._("payment in full at the end")))
        requester = self.requester_id or self.create_uid
        Expense = self.env['logistics.expense'].with_user(requester).sudo()
        now = fields.Datetime.now()
        created = self.env['logistics.expense']
        for amount, terms in parts:
            expense = Expense.create({
                'file_id': self.file_id.id,
                'category_id': self.category_id.id,
                'description': "%s - %s - %s (%s)" % (
                    self.object_description, self.delivery_location,
                    quotation.vendor_id.name, terms),
                'amount': amount,
                'vendor_id': quotation.vendor_id.id,
                'date_requested': fields.Date.context_today(self),
                'originating_team': self.originating_team or False,
                'transport_request_id': self.id,
                'transport_quotation_id': quotation.id,
            })
            for att in quotation.attachment_ids.sudo():
                att.copy({'res_model': 'logistics.expense',
                          'res_id': expense.id, 'clearance_kind': 'request'})
            expense.write({
                'state': 'approved', 'date_submitted': now,
                'date_approved': now, 'approved_by_id': self.env.user.id,
            })
            expense._post_accrual()
            expense.message_post(body=self.env._(
                "Created from transport quotation %(q)s (%(req)s), approved "
                "by the General Manager %(who)s; purchase order %(order)s. "
                "With Finance for payment.",
                q=quotation.name, req=self.name, who=self.env.user.name,
                order=self.order_name))
            created |= self.env['logistics.expense'].browse(expense.id)
        self.message_post(body=self.env._(
            "Disbursement(s) created on %(file)s: %(names)s.",
            file=self.file_id.name, names=", ".join(created.mapped('name'))))
        return created

    # ------------------------------------------------------------------
    def action_print_order(self):
        self.ensure_one()
        if not self.order_name:
            raise UserError(self.env._(
                "No purchase order yet: it is issued when the General "
                "Manager approves."))
        return self.env.ref(
            'elite_clearance.action_report_transport_order').report_action(
                self, config=False)

    def action_open_expenses(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Disbursements - %s", self.name),
            'res_model': 'logistics.expense',
            'view_mode': 'list,form',
            'domain': [('transport_request_id', '=', self.id)],
        }


class LogisticsTransportQuotation(models.Model):
    _name = 'logistics.transport.quotation'
    _description = "Transport Quotation"
    _inherit = ['clearance.documents.mixin']
    _order = 'request_id desc, amount_total, id'

    name = fields.Char(
        string="Quotation N°", readonly=True, copy=False, default="/")
    request_id = fields.Many2one(
        'logistics.transport.request', required=True, ondelete='cascade',
        index=True)
    state = fields.Selection(related='request_id.state')
    company_id = fields.Many2one(related='request_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    approved_vendor_ids = fields.Many2many(
        related='company_id.clearance_transport_vendor_ids')
    vendor_id = fields.Many2one(
        'res.partner', string="Transporter", required=True,
        domain="[('id', 'in', approved_vendor_ids)]",
        help="From the approved transporters (Settings -> Transport).")
    vendor_phone = fields.Char(related='vendor_id.phone', string="Telephone")
    vendor_email = fields.Char(related='vendor_id.email', string="E-mail")
    object_description = fields.Char(
        related='request_id.object_description', string="Object Transported")
    delivery_location = fields.Char(
        related='request_id.delivery_location', string="Delivery Location")
    date = fields.Date(
        string="Quotation Date", default=fields.Date.context_today)
    vendor_reference = fields.Char(
        string="Transporter's Reference",
        help="The number or date on the transporter's own offer.")
    transport_amount = fields.Monetary(
        string="Transport", currency_field='currency_id', required=True)
    extra_line_ids = fields.One2many(
        'logistics.transport.quotation.line', 'quotation_id',
        string="Additional Costs", copy=True)
    extra_total = fields.Monetary(
        string="Additional Costs Total", currency_field='currency_id',
        compute='_compute_amounts', store=True)
    amount_total = fields.Monetary(
        string="Quotation Total", currency_field='currency_id',
        compute='_compute_amounts', store=True)
    payment_scheme = fields.Selection([
        ('full', "Payment in full at the end"),
        ('advance', "An advance, the balance later"),
    ], string="Payment Terms", default='full', required=True)
    advance_percent = fields.Float(
        string="Advance (%)", digits=(5, 2),
        help="The share paid before the transport, set freely by the "
             "agent. The balance is the rest.")
    balance_percent = fields.Float(
        string="Balance (%)", digits=(5, 2), compute='_compute_split')
    advance_amount = fields.Monetary(
        currency_field='currency_id', compute='_compute_split')
    balance_amount = fields.Monetary(
        currency_field='currency_id', compute='_compute_split')
    condition_id = fields.Many2one(
        'logistics.transport.condition', string="Standard Condition",
        help="A condition worded in Settings; choosing it fills the text "
             "below, which may still be edited.")
    payment_conditions = fields.Text(
        string="Conditions of Payment",
        help="When the advance and the balance are due: on loading, on "
             "delivery, on presentation of the delivery note...")
    additional_costs_clause = fields.Text(
        string="Additional Costs Clause",
        default=lambda self: self.env.company.clearance_transport_extra_clause,
        help="Printed on the quotation and the order: no additional cost "
             "is incurred without informing the company first.")
    is_selected = fields.Boolean(
        string="Retained", readonly=True, copy=False,
        help="Set by the approvers, never by the agent (owner 28/10/2026): "
             "the Head of Service Operations retains the offer as they "
             "sign, the Head of Customer Service and the General Manager "
             "confirm it.")
    notes = fields.Text()

    @api.depends('transport_amount', 'extra_line_ids.amount')
    def _compute_amounts(self):
        for quotation in self:
            extra = sum(quotation.extra_line_ids.mapped('amount'))
            quotation.extra_total = extra
            quotation.amount_total = (quotation.transport_amount or 0.0) + extra

    @api.depends('amount_total', 'payment_scheme', 'advance_percent')
    def _compute_split(self):
        for quotation in self:
            total = quotation.amount_total
            pct = (quotation.advance_percent
                   if quotation.payment_scheme == 'advance' else 0.0)
            quotation.balance_percent = 100.0 - pct
            currency = quotation.currency_id
            advance = currency.round(total * pct / 100.0) if currency else 0.0
            quotation.advance_amount = advance
            quotation.balance_amount = total - advance

    @api.constrains('advance_percent', 'payment_scheme')
    def _check_advance(self):
        for quotation in self:
            if quotation.payment_scheme == 'advance' and not (
                    0 < quotation.advance_percent < 100):
                raise ValidationError(self.env._(
                    "An advance is a share between 0 and 100 percent of the "
                    "quotation; the balance is the rest."))

    @api.constrains('is_selected', 'request_id')
    def _check_one_selected(self):
        for request in self.mapped('request_id'):
            if len(request.quotation_ids.filtered('is_selected')) > 1:
                raise ValidationError(self.env._(
                    "Only one quotation is retained on %s.", request.name))

    @api.onchange('condition_id')
    def _onchange_condition(self):
        if self.condition_id:
            self.payment_conditions = self.condition_id.text

    def _clearance_guard_retained(self, vals_list):
        if not is_system(self.env) and any(v.get('is_selected') for v in vals_list):
            raise UserError(self.env._(
                "A quotation is retained by the approvers, as they sign - "
                "not when it is entered."))

    @api.model_create_multi
    def create(self, vals_list):
        self._clearance_guard_retained(vals_list)
        Request = self.env['logistics.transport.request']
        Request.browse([v['request_id'] for v in vals_list
                        if v.get('request_id')])._clearance_guard_signed()
        for vals in vals_list:
            if vals.get('name', "/") == "/":
                vals['name'] = self.env['ir.sequence'].next_by_code(
                    'logistics.transport.quotation') or "/"
        return super().create(vals_list)

    def write(self, vals):
        if 'is_selected' in vals:
            self._clearance_guard_retained([vals])
        if set(vals) - {'message_main_attachment_id'}:
            self.mapped('request_id')._clearance_guard_signed()
        return super().write(vals)

    def unlink(self):
        self.mapped('request_id')._clearance_guard_signed()
        return super().unlink()

    def _clearance_guard_documents(self, attachments):
        self.browse(attachments.mapped('res_id')).exists() \
            .mapped('request_id')._clearance_guard_signed()

    @api.depends('vendor_id', 'amount_total')
    def _compute_display_name(self):
        for quotation in self:
            quotation.display_name = "%s - %s (%s %s)" % (
                quotation.name, quotation.vendor_id.name or "?",
                _money(quotation.currency_id, quotation.amount_total),
                quotation.currency_id.name or "")

    @staticmethod
    def _percent_text(value):
        text = "{:.2f}".format(value or 0.0).rstrip('0').rstrip('.')
        return text

    def _clearance_money(self, amount):
        self.ensure_one()
        return _money(self.currency_id, amount)

    def _clearance_amount_in_words(self, amount):
        self.ensure_one()
        return _words(self.currency_id, amount)

    def _clearance_report_lang(self):
        self.ensure_one()
        return self.request_id._clearance_report_lang()

    def action_print(self):
        self.ensure_one()
        return self.env.ref(
            'elite_clearance.action_report_transport_quotation').report_action(
                self, config=False)


class LogisticsTransportQuotationLine(models.Model):
    """An additional cost the transporter quotes beside the transport
    itself: a wait, an escort, a crane."""

    _name = 'logistics.transport.quotation.line'
    _description = "Transport Quotation Additional Cost"
    _order = 'quotation_id, id'

    quotation_id = fields.Many2one(
        'logistics.transport.quotation', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='quotation_id.currency_id')
    name = fields.Char(string="Description", required=True)
    amount = fields.Monetary(currency_field='currency_id', required=True)

    @api.model_create_multi
    def create(self, vals_list):
        self.env['logistics.transport.quotation'].browse(
            [v['quotation_id'] for v in vals_list if v.get('quotation_id')]
        ).mapped('request_id')._clearance_guard_signed()
        return super().create(vals_list)

    def write(self, vals):
        self.mapped('quotation_id.request_id')._clearance_guard_signed()
        return super().write(vals)

    def unlink(self):
        self.mapped('quotation_id.request_id')._clearance_guard_signed()
        return super().unlink()
