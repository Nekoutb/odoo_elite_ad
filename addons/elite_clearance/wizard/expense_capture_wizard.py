from odoo import api, fields, models
from odoo.exceptions import UserError


class LogisticsExpenseCaptureWizard(models.TransientModel):
    """Key a disbursement and submit it, in one press.

    The owner's rule of 19/09/2026: the dialog offers **Submit** and
    **Submit & Add New**, and nothing else. Keying a cost and then saving
    the file and then finding the row again and pressing Submit is three
    acts for one intention, and the middle one exists only because of how
    the screen was built.

    It is a wizard rather than the file's own list-in-a-dialog because a
    row keyed in an x2many dialog HAS NO DATABASE ID until the parent
    form is saved - Odoo's dialog saves it into the parent's list in
    memory - so a button there cannot submit anything. A transient record
    exists the moment it is created, which is what lets one press do the
    whole thing.
    """

    _name = 'logistics.expense.capture.wizard'
    _inherit = ['clearance.documents.mixin']
    _description = "Capture a Disbursement"

    file_id = fields.Many2one(
        'logistics.file', string="Clearance File", required=True, readonly=True)
    currency_id = fields.Many2one(related='file_id.currency_id')
    category_id = fields.Many2one(
        'logistics.expense.category', string="Category", required=True)
    # Required by the view, not the field (owner 28/10/2026, item 24): a
    # transport cost goes on to its quotations without an amount - the
    # quotations are where the amount comes from.
    description = fields.Char(
        string="Additional Comments",
        help="Anything the category does not already say about this "
             "disbursement.")
    amount = fields.Monetary(
        string="Amount", currency_field='currency_id')
    date_requested = fields.Date(
        string="Requested On", required=True,
        default=fields.Date.context_today)
    # Owner 02/10/2026: the requester says where the money should leave
    # from and who collects it - a supplier OR a member of staff. Finance
    # may change all of it once the head has approved.
    journal_id = fields.Many2one(
        'account.journal', string="Payment Channel",
        domain="[('type', 'in', ('cash', 'bank'))]", check_company=True,
        help="A till, a bank, Mobile Money or Maviance. Finance may change it.")
    vendor_id = fields.Many2one(
        'res.partner', string="Supplier / Third Party",
        help="Who is paid - customs, a terminal, a shipping line, a "
             "transporter. Leave empty if a member of staff collects the "
             "money instead.")
    # Owner 13/10/2026: an advance stands against the REQUESTER - the
    # holder is not chosen, it is whoever keys it. Who walks to the till
    # for the cash is a separate, administrative question, asked of every
    # disbursement and answered "me" unless the requester says otherwise.
    is_advance = fields.Boolean(
        string="Staff Advance to Me",
        help="No supplier: the money is advanced to you against 421101 "
             "and you justify it with the receipts. Leave unticked when a "
             "supplier is paid.")
    employee_id = fields.Many2one(
        'hr.employee', string="Advance Holder (accountable)", readonly=True,
        default=lambda self: self.env.user.employee_id.id,
        help="The requester: the advance stands against them whoever "
             "collects the cash.")
    needs_manifesting_date = fields.Boolean(
        compute='_compute_needs_manifesting_date')
    manifesting_date = fields.Date(
        string="Manifesting Date",
        help="Asked for when the third party is a manifesting vendor "
             "(Settings -> Manifesting Vendors), before the amount: it "
             "starts the transit time of an Import Maritime file.")
    collector_id = fields.Many2one(
        'hr.employee', string="Cash Collected By",
        default=lambda self: self.env.user.employee_id.id,
        help="Who comes to the till for the money - you, unless you name "
             "somebody else. Administrative only: the requester stays "
             "accountable.")
    company_id = fields.Many2one(related='file_id.company_id')
    # a transport cost is quoted first (owner 27/10/2026): the dialog
    # sends the agent to the Transport Quotations screen instead
    is_transport = fields.Boolean(related='category_id.is_transport')
    # Owner 27/10/2026: the dialog names who is asking and for which
    # service, because the service decides which head approves the cost
    # and, later, the justification of the advance. The service is fixed
    # for an agent of one service and chosen by somebody of several - or
    # by an administrator, who belongs to none.
    requester_id = fields.Many2one(
        'res.users', string="Requested By", readonly=True,
        default=lambda self: self.env.user.id)
    requester_role = fields.Char(
        string="Role", compute='_compute_requester_role')
    originating_team = fields.Selection(
        selection=lambda self: self.env['logistics.expense']
        ._fields['originating_team'].selection,
        string="Requesting Service",
        default=lambda self: self.env['logistics.expense']
        ._team_of_current_user(),
        help="The service asking for the money. Its head approves the "
             "cost, and accepts the receipts of an advance.")
    team_is_fixed = fields.Boolean(compute='_compute_requester_role')

    @api.depends('requester_id', 'originating_team')
    def _compute_requester_role(self):
        Expense = self.env['logistics.expense']
        for wizard in self:
            user = wizard.requester_id or self.env.user
            wizard.team_is_fixed = len(Expense._teams_of_user(user)) == 1
            wizard.requester_role = Expense._role_label(
                user, wizard.originating_team)

    @api.model
    def default_get(self, field_names):
        vals = super().default_get(field_names)
        file = self.env['logistics.file'].browse(
            vals.get('file_id') or self.env.context.get('active_id'))
        if file:
            vals['file_id'] = file.id
        return vals

    # ------------------------------------------------------------------
    @api.depends('vendor_id', 'company_id.clearance_manifesting_vendor_ids')
    def _compute_needs_manifesting_date(self):
        for wizard in self:
            wizard.needs_manifesting_date = bool(
                wizard.vendor_id and wizard.vendor_id
                in wizard.company_id.clearance_manifesting_vendor_ids)

    def _capture(self):
        """Create the disbursement, move the documents on to it, submit."""
        self.ensure_one()
        if self.needs_manifesting_date and not self.manifesting_date:
            raise UserError(self.env._(
                "%s is a manifesting vendor: enter the manifesting date "
                "before the amount.", self.vendor_id.display_name))
        if not (self.description or "").strip():
            raise UserError(self.env._(
                "Say what the disbursement is for, in Additional Comments."))
        if self.currency_id.is_zero(self.amount):
            raise UserError(self.env._(
                "A disbursement of nothing is not a disbursement. Key "
                "what was actually paid - or a negative amount for a "
                "refund."))
        if self.vendor_id and self.is_advance:
            raise UserError(self.env._(
                "A supplier is paid OR the money is advanced to you, not "
                "both. Clear one of them."))
        holder = self.env['hr.employee']
        if self.is_advance:
            holder = self.employee_id or self.env.user.employee_id
            if not holder:
                raise UserError(self.env._(
                    "An advance stands against the requester, and you have "
                    "no employee record for it to stand against. Ask the "
                    "administrator to create one, then key the advance."))
        if self.is_transport and not self.is_advance:
            raise UserError(self.env._(
                "A transport cost is quoted first: press Continue to "
                "Transport Quotations, document the transporters' offers "
                "and submit them. The disbursement is created once the "
                "General Manager approves. (A staff advance for a transport "
                "is still keyed here.)"))
        teams = self.env['logistics.expense']._teams_of_current_user()
        if teams and self.originating_team not in teams:
            raise UserError(self.env._(
                "You key costs for your own service. Choose one of yours."))
        expense = self.env['logistics.expense'].create({
            'originating_team': self.originating_team,
            'file_id': self.file_id.id,
            'category_id': self.category_id.id,
            'description': self.description,
            'amount': self.amount,
            'date_requested': self.date_requested,
            'journal_id': self.journal_id.id,
            'vendor_id': self.vendor_id.id,
            'manifesting_date': self.manifesting_date,
            'employee_id': holder.id,
            'collector_id': self.collector_id.id,
        })
        # The receipts were dropped on the wizard, so they are pointing at
        # a transient record that is about to be swept away. Re-point them
        # at the disbursement through its own inverse, which is what
        # stamps the arrival date and keeps one set of documents.
        dropped = self.attachment_ids
        if dropped:
            expense.attachment_ids = dropped
        expense.action_submit()
        return expense

    def action_submit_close(self):
        self._capture()
        return {'type': 'ir.actions.act_window_close'}

    def action_submit_new(self):
        """Submit this one and open a fresh dialog for the next."""
        self.ensure_one()
        file = self.file_id
        self._capture()
        return file.action_add_expense()

    def action_open_transport(self):
        """The transport category was chosen: on to the quotations, with
        what was already typed (owner 27/10/2026) - and the documents
        dropped on the dialog and the service chosen, which were lost
        until 28/10/2026 (role audit item 24). The request is created
        here, in draft, so they have somewhere to go; the agent reviews
        them there, adds the delivery location and the quotations."""
        self.ensure_one()
        Request = self.env['logistics.transport.request']
        Request._check_logistics()
        context = self.file_id.action_request_transport()['context']
        vals = {
            'file_id': self.file_id.id,
            'category_id': self.category_id.id,
            'object_description': (self.description
                                   or context.get('default_object_description')
                                   or self.category_id.name),
        }
        if self.originating_team:
            vals['originating_team'] = self.originating_team
        request = Request.create(vals)
        dropped = self.attachment_ids
        if dropped:
            request.attachment_ids = dropped
        return {
            'type': 'ir.actions.act_window',
            'name': request.name,
            'res_model': request._name,
            'res_id': request.id,
            'view_mode': 'form',
            'target': 'current',
        }
