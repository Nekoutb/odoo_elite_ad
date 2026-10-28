from odoo import api, fields, models, tools

from .res_company import APPROVAL_KINDS
from .logistics_expense import HEAD_OF_TEAM, TEAMS

# Every checkpoint in the module, as one queue. The rows are a database
# view over the files and expenses that are actually waiting - nothing is
# stored, nothing can drift out of step with the records themselves.
#
# Each kind names the groups allowed to act on it. `_search` narrows every
# read to the kinds the reader can actually do something about, so the one
# screen shows a different list to each role without a menu per role.

KIND_GROUPS = {
    'expense_approve': (
        'elite_clearance.group_clearance_ops_manager',
        'elite_clearance.group_clearance_customer_service_manager',
        'elite_clearance.group_clearance_transit_manager',
        'elite_clearance.group_clearance_logistics_manager',
        # what a head keyed for their own service (owner 28/10/2026)
        'elite_clearance.group_clearance_manager'),
    'settlement_key': ('elite_clearance.group_clearance_finance',),
    'settlement_approve': ('elite_clearance.group_clearance_finance_manager',),
    'disburse_cash': ('elite_clearance.group_clearance_cashier',),
    'disburse_bank': ('elite_clearance.group_clearance_treasury',),
    # the head of the service that keyed the advance (owner 27/10/2026),
    # narrowed to that head in _search like the approval of the cost
    'justification_approve': (
        'elite_clearance.group_clearance_ops_manager',
        'elite_clearance.group_clearance_customer_service_manager',
        'elite_clearance.group_clearance_transit_manager',
        'elite_clearance.group_clearance_logistics_manager',
        'elite_clearance.group_clearance_manager'),
    # anyone may hold an advance; the row is then narrowed to the one
    # person it stands against, in _search
    'advance_justify': ('elite_clearance.group_clearance_user',),
    # the cash somebody collected and has not signed for (owner
    # 26/10/2026); narrowed to that person in _search
    'cash_signoff': ('elite_clearance.group_clearance_user',),
    'justification_finance': ('elite_clearance.group_clearance_finance_manager',),
    'doc_waiver': ('elite_clearance.group_clearance_customer_service_manager',),
    'advance_waiver': ('elite_clearance.group_clearance_ops_manager',),
    'recharge_ops': ('elite_clearance.group_clearance_ops_manager',),
    'recharge_gm': ('elite_clearance.group_clearance_manager',),
    'reopen_imported': ('elite_clearance.group_clearance_ops_manager',),
    'file_open': ('elite_clearance.group_clearance_customer_service_manager',),
    # the Billing Agent closes the file once its bill is issued (owner
    # 24/10/2026); the Head of Customer Service still may
    'file_close': ('elite_clearance.group_clearance_billing',
                   'elite_clearance.group_clearance_customer_service_manager'),
    'ops_close': ('elite_clearance.group_clearance_ops_manager',),
    # a bank payment the requester asks to cancel (owner 25/10/2026)
    'cancel_execute': ('elite_clearance.group_clearance_finance',),
    'billing': ('elite_clearance.group_clearance_billing',),
    'billing_service': ('elite_clearance.group_clearance_ops_manager',),
    # a Débours urgent is its requester's to convert, document in hand,
    # before the file can be billed (owner 27/10/2026); narrowed to them
    'urgent_convert': ('elite_clearance.group_clearance_user',),
    # an invoice issued from the billing screen and not yet confirmed
    # (owner 27/10/2026)
    'invoice_confirm': ('elite_clearance.group_clearance_billing',),
    # anybody who has keyed a cost on a file is working it; the row is
    # then narrowed to that person, in _search
    'ongoing_file': ('elite_clearance.group_clearance_user',),
    # a transport quotation's three signatures, in order, and the
    # requester's own row when it is refused (owner 27/10/2026)
    'transport_ops': ('elite_clearance.group_clearance_ops_manager',),
    'transport_cs': ('elite_clearance.group_clearance_customer_service_manager',),
    'transport_gm': ('elite_clearance.group_clearance_manager',),
    'transport_amend': ('elite_clearance.group_clearance_user',),
    # a file Elimelec transports for, with no quotation started yet: the
    # logistics agents' to begin (owner 27/10/2026)
    'transport_quote': ('elite_clearance.group_clearance_logistics',),
}

# The checkpoint behind each queue that has one: a company that names
# its approvers in Settings sends the task to those people - and no
# longer to the group the list replaces (owner 28/10/2026, item 22).
TASK_APPROVAL = {
    'expense_approve': 'expense',
    'settlement_approve': 'settlement',
    'disburse_cash': 'cash_disburse',
    'disburse_bank': 'bank_disburse',
    'justification_approve': 'justification',
    'justification_finance': 'justification_finance',
    'doc_waiver': 'waiver',
    'advance_waiver': 'advance_waiver',
    'recharge_ops': 'recharge_ops',
    'recharge_gm': 'recharge_gm',
    'reopen_imported': 'reopen_imported',
    'file_open': 'file_open',
    'file_close': 'file_close',
    'ops_close': 'ops_close',
    'billing': 'billing',
    'billing_service': 'billing_service',
    'transport_ops': 'transport_ops',
    'transport_cs': 'transport_cs',
    'transport_gm': 'transport_gm',
}

# The kinds that are one PERSON's rather than a department's: _search
# shows the row to the user named in holder_user_id and nobody else.
PERSONAL_KINDS = ('advance_justify', 'cash_signoff', 'ongoing_file',
                  'urgent_convert', 'transport_amend')

KINDS = [
    ('expense_approve', "Approve expense"),
    ('settlement_key', "Prepare settlement"),
    ('settlement_approve', "Approve settlement"),
    ('disburse_cash', "Pay from cash"),
    ('disburse_bank', "Pay from bank"),
    ('advance_justify', "Justify your cash advance"),
    ('cash_signoff', "Sign off the cash you collected"),
    ('justification_approve', "Approve justification"),
    ('justification_finance', "Sign a justification"),
    ('doc_waiver', "Approve document waiver"),
    ('advance_waiver', "Approve advance waiver"),
    ('recharge_ops', "Approve recharge (Operations)"),
    ('recharge_gm', "Approve undercharge (General Manager)"),
    ('reopen_imported', "Approve reopening"),
    ('file_open', "Approve a new file"),
    ('file_close', "Close the file"),
    ('ops_close', "Close for operations"),
    ('cancel_execute', "Execute a cancellation"),
    ('billing', "Bill the file"),
    ('billing_service', "Approve a billable service"),
    ('urgent_convert', "Convert a Débours urgent"),
    ('invoice_confirm', "Confirm invoices"),
    ('ongoing_file', "Ongoing files"),
    ('transport_ops', "Approve a transport quotation (Operations)"),
    ('transport_cs', "Approve a transport quotation (Customer Service)"),
    ('transport_gm', "Approve a transport quotation (General Manager)"),
    ('transport_amend', "Amend a refused transport quotation"),
    ('transport_quote', "Start the transport quotation"),
]


class ClearanceTask(models.Model):
    _name = 'clearance.task'
    _description = "Clearance Task"
    _auto = False
    _order = 'date_deadline, id'

    name = fields.Char(readonly=True)
    kind = fields.Selection(KINDS, readonly=True)
    kind_label = fields.Char(
        compute='_compute_kind_label', string="Action Needed",
        help="The kind in words, for screens that cannot render a "
             "selection - the systray bell above all.")
    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    file_id = fields.Many2one('logistics.file', readonly=True)
    originating_team = fields.Selection(
        TEAMS + [('general_manager', "General Manager")],
        readonly=True, string="Requesting Service",
        help="Set only on a disbursement awaiting approval, or an advance "
             "awaiting the acceptance of its justification: the row is "
             "shown to the head of that service alone.")
    holder_user_id = fields.Many2one(
        'res.users', readonly=True, string="Whose",
        help="Set only on a row that is one person's - an advance awaiting "
             "its holder's justification, a file somebody has keyed a cost "
             "on. The row is shown to that person alone.")
    partner_id = fields.Many2one('res.partner', string="Client", readonly=True)
    detail = fields.Char(string="What is waiting", readonly=True)
    amount = fields.Monetary(readonly=True, currency_field='currency_id')
    date_deadline = fields.Date(string="Waiting since", readonly=True)
    # The last time the record behind the row moved - which, for a row in a
    # queue, is when it landed there. The bell lists newest first by it
    # (owner 10/10/2026).
    date_landed = fields.Datetime(string="Landed", readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)

    # ------------------------------------------------------------------
    @property
    def _table_query(self):
        return """
            SELECT * FROM (%s) AS clearance_task_union
        """ % " UNION ALL ".join(self._task_selects())

    @staticmethod
    def _text(column):
        """Read a name column whether it is varchar or jsonb.

        Odoo stores a translate=True Char as jsonb, and this view UNIONs
        name columns from three different tables: the moment one of them
        becomes translated, Postgres refuses the whole query and My Tasks
        dies for everyone. to_jsonb() of a jsonb value is itself, so the
        ->> extracts the English text; to_jsonb() of a varchar is a JSON
        *string*, where ->> returns NULL and the COALESCE falls through to
        the plain value. Both shapes come out as text, which unions.
        """
        return ("COALESCE(to_jsonb({col}) ->> 'en_US', {col}::text)"
                .format(col=column))

    def _task_selects(self):
        # ids are synthetic: kind ordinal * 10^7 + record id, so every row
        # in the union is unique and stable between reads.
        expense = """
            SELECT (%(offset)s * 10000000 + e.id) AS id,
                   %(name_expr)s AS name,
                   '%(kind)s' AS kind,
                   'logistics.expense' AS res_model,
                   e.id AS res_id,
                   e.file_id AS file_id,
                   f.partner_id AS partner_id,
                   e.description AS detail,
                   e.amount AS amount,
                   e.date_requested AS date_deadline,
                   e.company_id AS company_id,
                   c.currency_id AS currency_id,
                   NULL::integer AS holder_user_id,
                   CASE WHEN e.head_keyed THEN 'general_manager'
                        ELSE e.originating_team END AS originating_team,
                   e.write_date AS date_landed
              FROM logistics_expense e
              JOIN logistics_file f ON f.id = e.file_id
              JOIN res_company c ON c.id = e.company_id
             WHERE e.state = '%(state)s' AND %(extra)s
        """
        file_task = """
            SELECT (%(offset)s * 10000000 + f.id) AS id,
                   %(name_expr)s AS name,
                   '%(kind)s' AS kind,
                   'logistics.file' AS res_model,
                   f.id AS res_id,
                   f.id AS file_id,
                   f.partner_id AS partner_id,
                   %(detail)s AS detail,
                   %(amount)s AS amount,
                   f.create_date::date AS date_deadline,
                   f.company_id AS company_id,
                   c.currency_id AS currency_id,
                   NULL::integer AS holder_user_id,
                   NULL::varchar AS originating_team,
                   f.write_date AS date_landed
              FROM logistics_file f
              JOIN res_company c ON c.id = f.company_id
             WHERE %(where)s
        """
        expense = expense.replace('%(name_expr)s', self._text('e.name'))
        file_task = file_task.replace('%(name_expr)s', self._text('f.name'))
        transport = """
            SELECT (%(offset)s * 10000000 + r.id) AS id,
                   r.name::text AS name,
                   '%(kind)s' AS kind,
                   'logistics.transport.request' AS res_model,
                   r.id AS res_id,
                   r.file_id AS file_id,
                   f.partner_id AS partner_id,
                   r.object_description AS detail,
                   r.amount_total AS amount,
                   r.date_requested AS date_deadline,
                   r.company_id AS company_id,
                   c.currency_id AS currency_id,
                   %(holder)s AS holder_user_id,
                   NULL::varchar AS originating_team,
                   r.write_date AS date_landed
              FROM logistics_transport_request r
              JOIN logistics_file f ON f.id = r.file_id
              JOIN res_company c ON c.id = r.company_id
             WHERE r.state = '%(state)s'
        """
        selects = [
            expense % dict(offset=1, kind='expense_approve',
                           state='submitted', extra='TRUE'),
            expense % dict(offset=2, kind='settlement_key',
                           state='approved', extra='TRUE'),
            expense % dict(offset=3, kind='settlement_approve',
                           state='settlement_submitted', extra='TRUE'),
            # the money leaves through the cashier or the treasury
            # depending on the journal, so they are two different queues
            expense % dict(
                offset=4, kind='disburse_cash', state='settlement_approved',
                extra="EXISTS (SELECT 1 FROM account_journal j "
                      "WHERE j.id = e.journal_id AND j.type = 'cash')"),
            expense % dict(
                offset=5, kind='disburse_bank', state='settlement_approved',
                extra="(e.journal_id IS NULL OR EXISTS (SELECT 1 FROM "
                      "account_journal j WHERE j.id = e.journal_id "
                      "AND j.type <> 'cash'))"),
            expense % dict(offset=6, kind='justification_approve',
                           state='justification_submitted', extra='TRUE'),
            file_task % dict(
                offset=7, kind='doc_waiver',
                detail="'Mandatory documents are missing'",
                amount='0.0', where="f.waiver_state = 'requested'"),
            file_task % dict(
                offset=8, kind='advance_waiver',
                detail="'Staff advances are unjustified'",
                amount='f.unjustified_advance_total',
                where="f.advance_waiver_state = 'requested'"),
            file_task % dict(
                offset=9, kind='recharge_ops',
                detail="'Recharge adjustment awaiting Operations'",
                amount='f.recharge_amount',
                where="f.recharge_state = 'requested'"),
            file_task % dict(
                offset=10, kind='recharge_gm',
                detail="'Undercharge awaiting the General Manager'",
                amount='f.recharge_amount',
                where="f.recharge_state = 'ops_approved'"),
            # An advance that has been paid out and not yet justified,
            # shown to the person it stands against (owner 11/09/2026).
            # It is their debt until the receipts are accepted.
            """
            SELECT (15 * 10000000 + e.id) AS id,
                   %s AS name,
                   'advance_justify' AS kind,
                   'logistics.expense' AS res_model,
                   e.id AS res_id,
                   e.file_id AS file_id,
                   f.partner_id AS partner_id,
                   e.description AS detail,
                   e.amount AS amount,
                   e.date_settled::date AS date_deadline,
                   e.company_id AS company_id,
                   c.currency_id AS currency_id,
                   emp.user_id AS holder_user_id,
                   NULL::varchar AS originating_team,
                   e.write_date AS date_landed
              FROM logistics_expense e
              JOIN logistics_file f ON f.id = e.file_id
              JOIN res_company c ON c.id = e.company_id
              JOIN hr_employee emp ON emp.id = e.employee_id
             WHERE e.state = 'settled'
               AND e.payment_mode = 'advance'
               AND COALESCE(e.justification_required, TRUE)
               AND emp.user_id IS NOT NULL
            """ % self._text('e.name'),
            expense % dict(offset=16, kind='justification_finance',
                           state='justification_ops_approved', extra='TRUE'),
            # cash paid out from a till and not yet signed for, shown to
            # the person who collected it (owner 26/10/2026)
            """
            SELECT (20 * 10000000 + e.id) AS id,
                   %s AS name,
                   'cash_signoff' AS kind,
                   'logistics.expense' AS res_model,
                   e.id AS res_id,
                   e.file_id AS file_id,
                   f.partner_id AS partner_id,
                   e.description AS detail,
                   e.amount AS amount,
                   e.date_settled::date AS date_deadline,
                   e.company_id AS company_id,
                   c.currency_id AS currency_id,
                   COALESCE(emp.user_id, e.create_uid) AS holder_user_id,
                   NULL::varchar AS originating_team,
                   e.write_date AS date_landed
              FROM logistics_expense e
              JOIN logistics_file f ON f.id = e.file_id
              JOIN res_company c ON c.id = e.company_id
              JOIN account_journal j ON j.id = e.journal_id AND j.type = 'cash'
              LEFT JOIN hr_employee emp ON emp.id = e.collector_id
             WHERE e.state IN ('settled', 'justification_submitted',
                               'justification_ops_approved', 'justified')
               AND e.settlement_move_id IS NOT NULL
               AND NOT COALESCE(e.is_legacy, FALSE)
               AND e.cash_signoff_date IS NULL
               AND NOT EXISTS (SELECT 1 FROM ir_attachment a
                               WHERE a.res_model = 'logistics.expense'
                                 AND a.res_id = e.id
                                 AND a.clearance_kind = 'signed')
            """ % self._text('e.name'),
            # a paid bank disbursement the requester asks to cancel:
            # Finance reverses it or re-books it (owner 25/10/2026)
            expense % dict(offset=19, kind='cancel_execute',
                           state='cancel_requested', extra='TRUE'),
            file_task % dict(
                offset=11, kind='reopen_imported',
                detail="'Reopening requested for an imported file'",
                amount='0.0', where="f.reopen_request_state = 'requested'"),
            file_task % dict(
                offset=17, kind='file_open',
                detail="'New file awaiting the Head of Customer Service'",
                amount='0.0',
                where="f.state = 'draft' AND f.opening_state = 'requested'"),
            # billed - every document issued, confirmed or not (owner
            # 24/10/2026) - and nothing left to bill: ready to close
            file_task % dict(
                offset=18, kind='file_close',
                detail="'Billed; ready to close'",
                amount='f.oop_total',
                where="f.state = 'ops_closed' AND f.invoice_id IS NOT NULL "
                      "AND NOT EXISTS (SELECT 1 FROM account_move m "
                      "WHERE m.id IN (f.invoice_id, f.debours_invoice_id) "
                      "AND (m.state = 'cancel' "
                      "OR COALESCE(m.clearance_voided, FALSE))) "
                      # ... and nothing left to bill, or Close would refuse
                      "AND NOT EXISTS (SELECT 1 FROM logistics_expense e "
                      "LEFT JOIN account_move_line bl ON bl.id = e.billed_line_id "
                      "LEFT JOIN account_move bm ON bm.id = bl.move_id "
                      "WHERE e.file_id = f.id "
                      "AND NOT COALESCE(e.is_legacy, FALSE) "
                      "AND (e.state = 'justified' OR (e.state = 'settled' "
                      "AND (e.payment_mode <> 'advance' "
                      "OR NOT COALESCE(e.justification_required, TRUE)))) "
                      "AND (e.billed_line_id IS NULL "
                      "OR bm.state = 'cancel' "
                      "OR COALESCE(bm.clearance_voided, FALSE) "
                      "OR COALESCE(bl.clearance_credited, FALSE)))"),
            file_task % dict(
                offset=12, kind='ops_close',
                detail="'Work is done; close for operations'",
                amount='f.oop_total', where="f.state = 'in_progress'"),
            file_task % dict(
                offset=13, kind='billing',
                detail="'OK for billing'", amount='f.oop_total',
                # A cancelled invoice is no invoice: the file is billed
                # again - and a split bill with one half cancelled has that
                # half to issue again. Since 13/09/2026 a file is also here
                # when a disbursement has been incurred that no invoice
                # standing on the file has recharged: costs are billed as
                # they land, not once at the end. This is
                # logistics.file.has_billable, in SQL, because a
                # _table_query model cannot read a computed field.
                where="f.state = 'ops_closed' AND ("
                      "f.invoice_id IS NULL"
                      " OR EXISTS (SELECT 1 FROM account_move m "
                      "WHERE m.id IN (f.invoice_id, f.debours_invoice_id) "
                      "AND (m.state = 'cancel' "
                      "OR COALESCE(m.clearance_voided, FALSE)))"
                      " OR EXISTS (SELECT 1 FROM logistics_expense e "
                      "LEFT JOIN account_move_line bl ON bl.id = e.billed_line_id "
                      "LEFT JOIN account_move bm ON bm.id = bl.move_id "
                      "WHERE e.file_id = f.id "
                      "AND NOT COALESCE(e.is_legacy, FALSE) "
                      "AND (e.state = 'justified' OR (e.state = 'settled' "
                      "AND (e.payment_mode <> 'advance' "
                      "OR NOT COALESCE(e.justification_required, TRUE)))) "
                      "AND (e.billed_line_id IS NULL "
                      "OR bm.state = 'cancel' "
                      "OR COALESCE(bm.clearance_voided, FALSE) "
                      "OR COALESCE(bl.clearance_credited, FALSE))))"),
            # The files this user is working on (owner 10/10/2026): a
            # request for an out-of-pocket cost says "I am on this file",
            # and the file then sits in that person's My Tasks under
            # "Ongoing files" until it is closed for operations. One row
            # per (file, requester), keyed on their FIRST cost on it so
            # the synthetic id is unique; narrowed to the requester in
            # _search, like an advance to its holder.
            """
            SELECT (19 * 10000000 + w.expense_id) AS id,
                   %s AS name,
                   'ongoing_file' AS kind,
                   'logistics.file' AS res_model,
                   f.id AS res_id,
                   f.id AS file_id,
                   f.partner_id AS partner_id,
                   'You have keyed costs on this file' AS detail,
                   f.oop_total AS amount,
                   f.create_date::date AS date_deadline,
                   f.company_id AS company_id,
                   c.currency_id AS currency_id,
                   w.user_id AS holder_user_id,
                   NULL::varchar AS originating_team,
                   f.write_date AS date_landed
              FROM (SELECT e.file_id, e.create_uid AS user_id,
                           MIN(e.id) AS expense_id
                      FROM logistics_expense e
                     WHERE e.state <> 'cancel'
                       AND NOT COALESCE(e.is_legacy, FALSE)
                     GROUP BY e.file_id, e.create_uid) w
              JOIN logistics_file f ON f.id = w.file_id
              JOIN res_company c ON c.id = f.company_id
             WHERE f.state = 'in_progress'
            """ % self._text('f.name'),
            # A Débours urgent stands on the file until its requester
            # converts it to its proper category, document in hand, and
            # the file cannot be billed until then (owner 27/10/2026):
            # the requester's own task, like an advance to justify.
            """
            SELECT (21 * 10000000 + e.id) AS id,
                   %s AS name,
                   'urgent_convert' AS kind,
                   'logistics.expense' AS res_model,
                   e.id AS res_id,
                   e.file_id AS file_id,
                   f.partner_id AS partner_id,
                   e.description AS detail,
                   e.amount AS amount,
                   e.date_requested AS date_deadline,
                   e.company_id AS company_id,
                   c.currency_id AS currency_id,
                   e.create_uid AS holder_user_id,
                   NULL::varchar AS originating_team,
                   e.write_date AS date_landed
              FROM logistics_expense e
              JOIN logistics_file f ON f.id = e.file_id
              JOIN res_company c ON c.id = e.company_id
              JOIN logistics_expense_category cat ON cat.id = e.category_id
             WHERE COALESCE(cat.is_urgent, FALSE)
               AND e.state <> 'cancel'
               AND NOT COALESCE(e.is_legacy, FALSE)
               AND f.state IN ('draft', 'in_progress', 'ops_closed')
            """ % self._text('e.name'),
            # an invoice issued from the billing screen and not yet
            # confirmed (owner 27/10/2026): the Billing Agent's to confirm,
            # which posts it. The same test as account.move._clearance_issued.
            """
            SELECT (22 * 10000000 + m.id) AS id,
                   m.name::text AS name,
                   'invoice_confirm' AS kind,
                   'account.move' AS res_model,
                   m.id AS res_id,
                   m.logistics_file_id AS file_id,
                   m.partner_id AS partner_id,
                   'Issued; confirm to post it' AS detail,
                   m.amount_total AS amount,
                   COALESCE(m.invoice_date, m.create_date::date) AS date_deadline,
                   m.company_id AS company_id,
                   m.currency_id AS currency_id,
                   NULL::integer AS holder_user_id,
                   NULL::varchar AS originating_team,
                   m.write_date AS date_landed
              FROM account_move m
             WHERE m.logistics_file_id IS NOT NULL
               AND m.move_type = 'out_invoice'
               AND m.state = 'draft'
               AND NOT COALESCE(m.is_legacy, FALSE)
               AND m.name IS NOT NULL AND m.name <> '/'
            """,
            # A transport quotation request, on the desk of whichever of the
            # three signatories it awaits - and, refused, back on its
            # requester's (owner 27/10/2026).
            transport % dict(offset=23, kind='transport_ops',
                             state='submitted', holder='NULL::integer'),
            transport % dict(offset=24, kind='transport_cs',
                             state='ops_approved', holder='NULL::integer'),
            transport % dict(offset=25, kind='transport_gm',
                             state='cs_approved', holder='NULL::integer'),
            transport % dict(offset=26, kind='transport_amend',
                             state='rejected', holder='r.requester_id'),
            # a file in progress that Elimelec transports for, with no
            # live quotation request yet (owner 27/10/2026)
            file_task % dict(
                offset=27, kind='transport_quote',
                detail="'Transport to quote: ' || COALESCE(f.goods_description, '')",
                amount='0.0',
                where="""f.state = 'in_progress'
                   AND f.transport_by_company = 'yes'
                   AND NOT EXISTS (SELECT 1 FROM logistics_transport_request r
                                    WHERE r.file_id = f.id AND r.state <> 'cancel')"""),
            # a proposed revenue line, waiting for Operations to allow it
            """
            SELECT (14 * 10000000 + s.id) AS id,
                   COALESCE(to_jsonb(s.name) ->> 'en_US', s.name::text) AS name,
                   'billing_service' AS kind,
                   'logistics.billing.service' AS res_model,
                   s.id AS res_id,
                   NULL::integer AS file_id,
                   NULL::integer AS partner_id,
                   'New billable service awaiting approval' AS detail,
                   s.default_amount AS amount,
                   s.create_date::date AS date_deadline,
                   s.company_id AS company_id,
                   c.currency_id AS currency_id,
                   NULL::integer AS holder_user_id,
                   NULL::varchar AS originating_team,
                   s.write_date AS date_landed
              FROM logistics_billing_service s
              JOIN res_company c ON c.id = s.company_id
             WHERE s.state = 'draft' AND s.active = TRUE
            """,
        ]
        return selects

    # ------------------------------------------------------------------
    # Telling somebody a task has just landed on them
    # ------------------------------------------------------------------
    # Odoo's systray counters refresh when the page does, which is no use
    # to somebody who has had the same screen open for an hour. The row is
    # pushed down the bus the moment it exists, so the bell counts up, a
    # toast offers the record and a short beep says to look (owner spec
    # 14/09/2026).
    @api.depends('kind')
    def _compute_kind_label(self):
        labels = dict(KINDS)
        for task in self:
            task.kind_label = labels.get(task.kind, task.kind)

    @api.model
    def _named_approvers(self, kind, company=None):
        """The users a company's Settings name for this queue, if any."""
        approval = TASK_APPROVAL.get(kind)
        if not approval:
            return self.env['res.users']
        field_name = APPROVAL_KINDS[approval][0]
        return (company or self.env.company).sudo().mapped(field_name)

    def _kind_users(self, kind, company=None):
        """Everybody who could act on this kind of task."""
        named = self._named_approvers(kind, company)
        if named:
            return named.filtered(lambda user: user.active and not user.share)
        groups = self.env['res.groups']
        for xmlid in KIND_GROUPS.get(kind, ()):
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                groups |= group
        if not groups:
            return self.env['res.users']
        domain = [('all_group_ids', 'in', groups.ids), ('share', '=', False),
                  ('active', '=', True)]
        if company:
            domain.append(('company_ids', 'in', company.ids))
        return self.env['res.users'].sudo().search(domain)

    @api.model
    def _notify_assignment(self, kind, record, users=None, detail=None):
        """Push one task to whoever it now belongs to.

        The person who caused it is never told - they have just done it,
        and a beep for your own click teaches people to ignore beeps.
        """
        if not record or self.env.context.get('clearance_no_notify'):
            return
        company = record.company_id if 'company_id' in record._fields else None
        recipients = (users if users is not None
                      else self._kind_users(kind, company))
        recipients = recipients.filtered(
            lambda user: user.active and user != self.env.user)
        if not recipients:
            return
        payload = {
            'kind': kind,
            'title': dict(KINDS).get(kind, kind),
            'name': record.display_name,
            'detail': detail or "",
            'res_model': record._name,
            'res_id': record.id,
        }
        bus = self.env['bus.bus'].sudo()
        for user in recipients:
            bus._sendone(user.partner_id, 'elite_clearance.task', payload)

    @api.model
    def _notify_if_queued(self, kind, record, detail=None):
        """Ring the bell for `kind` if `record` is now actually in that
        queue.

        For the queues no single field opens: a file is ready to close
        once its LAST document is posted, and back to billing once a bill
        is withdrawn - conditions the SQL above already spells out, so it
        is asked rather than repeated here.
        """
        if not record:
            return
        field = 'file_id' if record._name == 'logistics.file' else 'res_id'
        queued = self.sudo().search_count([
            ('kind', '=', kind), (field, '=', record.id),
            ('res_model', '=', record._name)])
        if queued:
            self._notify_assignment(kind, record, detail=detail)

    # ------------------------------------------------------------------
    def _allowed_kinds(self):
        """The kinds this user can actually act on."""
        if self.env.su:
            return [kind for kind, _label in KINDS]
        user = self.env.user
        admin = user.has_group('elite_clearance.group_clearance_admin')
        allowed = []
        for kind, groups in KIND_GROUPS.items():
            named = self._named_approvers(kind)
            if named:
                if admin or user in named:
                    allowed.append(kind)
            elif any(user.has_group(g) for g in groups):
                allowed.append(kind)
        return allowed

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        # This model is a view over other tables, and the ORM has no way to
        # know that: it flushes pending writes for the models a query
        # names, and this query names none of them. Without these flushes a
        # file whose state changed a moment ago is simply missing from the
        # queue - the write is still sitting in the cache while the SQL
        # reads the table underneath it.
        self.env['logistics.file'].flush_model()
        self.env['logistics.expense'].flush_model()
        self.env['logistics.transport.request'].flush_model()
        self.env['logistics.file'].flush_model(['opening_state'])
        self.env['account.journal'].flush_model()
        self.env['logistics.billing.service'].flush_model()
        self.env['account.move'].flush_model([
            'state', 'clearance_voided', 'name', 'move_type',
            'logistics_file_id', 'is_legacy', 'amount_total', 'partner_id',
            'invoice_date'])
        self.env['account.move.line'].flush_model(['clearance_credited'])
        # the urgent category behind a Débours urgent to convert
        self.env['logistics.expense.category'].flush_model(['is_urgent'])
        # the holder's queue joins hr_employee for the user behind it
        self.env['hr.employee'].flush_model(['user_id'])
        # the signed voucher that releases a cash sign-off row
        self.env['ir.attachment'].flush_model(
            ['res_model', 'res_id', 'clearance_kind'])
        # Narrow every read, so the one screen is a different list for each
        # role and nobody sees a queue they cannot act on.
        domain = [('kind', 'in', self._allowed_kinds())] + list(domain or [])
        # An advance to justify is one person's, not a department's: it
        # stands against them until the receipts are accepted. A file
        # somebody is working on is theirs the same way.
        if not self.env.su:
            domain = ['|', ('kind', 'not in', PERSONAL_KINDS),
                      ('holder_user_id', '=', self.env.user.id)] + domain
        # A cost awaiting approval is its own service's head's: the Head
        # of Service Operations sees Operations' costs and nobody else's
        # (owner spec 02/10/2026), and the justification of an advance
        # goes back to the same head (27/10/2026). A cost that belongs to
        # no team is shown to every head, as before.
        if not self.env.su:
            mine = [team for team, group in HEAD_OF_TEAM.items()
                    if self.env.user.has_group(group)]
            if self.env.user.has_group('elite_clearance.group_clearance_manager'):
                mine.append('general_manager')
            # a named approver signs for every service the list covers -
            # but a cost a head keyed stays the General Manager's
            named = [kind for kind in ('expense_approve', 'justification_approve')
                     if self.env.user in self._named_approvers(kind)]
            narrowed = [kind for kind in ('expense_approve', 'justification_approve')
                        if kind not in named]
            if narrowed:
                domain = ['|', ('kind', 'not in', narrowed),
                          '|', ('originating_team', '=', False),
                          ('originating_team', 'in', mine)] + domain
            if named and 'general_manager' not in mine:
                domain = ['|', ('kind', 'not in', named),
                          ('originating_team', '!=', 'general_manager')] + domain
        # ... and never a file this user cannot open: a _table_query model
        # is raw SQL, so the file's own record rules do not reach it, and
        # a draft file would sit in a queue that raises AccessError when
        # clicked (found by review, 08/09/2026).
        if not self.env.su:
            readable = self.env['logistics.file']._search([])
            domain = ['|', ('file_id', '=', False),
                      ('file_id', 'in', readable)] + domain
        return super()._search(domain, offset=offset, limit=limit,
                               order=order, **kwargs)

    # ------------------------------------------------------------------
    def action_open(self):
        """Go straight to the work this task is about (owner 26/10/2026):
        the expense to approve or to prepare the settlement of, the file
        to close, the advance to justify. REVISES 11/09/2026, when a
        queue of several opened as a list so the form's arrows could walk
        it: the owner found the extra list a detour. The recharge review
        still opens the billing screen, where the impact shows.
        """
        self.ensure_one()
        if self.kind in ('recharge_ops', 'recharge_gm'):
            return self.env['logistics.file'].browse(
                self.res_id).action_open_billing_review()
        if self.kind == 'transport_quote':
            # straight to a new request on the file, pre-filled
            return self.env['logistics.file'].browse(
                self.res_id).action_request_transport()
        return {
            'type': 'ir.actions.act_window',
            'name': dict(self._fields['kind'].selection).get(
                self.kind, self.kind),
            'res_model': self.res_model,
            'res_id': self.res_id,
            'view_mode': 'form',
            'target': 'current',
        }
