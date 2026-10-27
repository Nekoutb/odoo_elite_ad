# -*- coding: utf-8 -*-
"""Owner 27/10/2026: the Non Declarable column of the general ledger.

- A customer ticked NON DECLARABLE (`res.partner.clearance_non_declarable`,
  in `res_partner.py`): every journal line of every entry linked to them
  - the invoice and its VAT lines, the credit note, the payment, the
  disbursement recognitions, settlements and reversals of their files -
  is ticked "Non Declarable" in the general ledger.
- A journal chosen in Settings as non-declarable (a secondary till, say):
  every line of every entry posted in it is ticked, whoever the partner
  and whatever raised it, clearance or not.
- Their documents take the SAME number as everybody's - the ordinary
  series is not disturbed - and every posted entry ticked Non Declarable
  carries a SECOND, sequential number of its own, across the whole
  ledger, legacy entries included (owner 27/10/2026, evening, revising
  the morning's own-series design). An invoice or credit note on a file
  takes the non-declarable series of its service (EL26NIM001,
  AV26NIM001, see `reference_series.py`); any other entry counts per
  journal (NBNK1/2026/00001). Issued at posting, or the moment an
  entry already posted becomes non-declarable (a customer ticked later,
  a journal chosen in Settings), oldest first; never taken back.
"""
from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    clearance_non_declarable_journal_ids = fields.Many2many(
        'account.journal', 'res_company_clearance_nd_journal_rel',
        'company_id', 'journal_id', string="Non-Declarable Journals",
        help="Every line of every entry posted in these journals is ticked "
             "Non Declarable in the general ledger, whoever the partner and "
             "whatever raised the entry.")

    def write(self, vals):
        res = super().write(vals)
        if 'clearance_non_declarable_journal_ids' in vals:
            # the entries already posted in a journal just chosen take
            # their undeclared number now, oldest first
            self.env['account.move']._clearance_number_pending()
        return res


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def write(self, vals):
        res = super().write(vals)
        if vals.get('clearance_non_declarable'):
            # a customer ticked later: their posted entries take their
            # undeclared number now, oldest first
            self.env['account.move']._clearance_number_pending()
        return res


class AccountMove(models.Model):
    _inherit = 'account.move'

    non_declarable = fields.Boolean(
        compute='_compute_non_declarable', store=True,
        string="Non Declarable",
        help="The entry is in a non-declarable journal, or its partner or "
             "its file's customer is non-declarable.")
    non_declarable_name = fields.Char(
        string="Undeclared N°", copy=False, readonly=True, index=True,
        help="The second, sequential number of an undeclared operation, "
             "in addition to the ordinary number: an invoice or credit "
             "note on a file counts on the non-declarable series of its "
             "service (EL26NIM001), any other entry per journal "
             "(NBNK1/2026/00001). Given when the entry is posted, or when "
             "it becomes non-declarable; never taken back.")

    @api.depends('journal_id', 'company_id.clearance_non_declarable_journal_ids',
                 'partner_id.commercial_partner_id.clearance_non_declarable',
                 'logistics_file_id.partner_id.commercial_partner_id.clearance_non_declarable')
    def _compute_non_declarable(self):
        for move in self:
            partners = (move.partner_id.commercial_partner_id
                        | move.logistics_file_id.partner_id.commercial_partner_id)
            move.non_declarable = bool(
                (move.journal_id
                 and move.journal_id in move.company_id.clearance_non_declarable_journal_ids)
                or any(partners.mapped('clearance_non_declarable')))

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        posted._clearance_number_non_declarable()
        return posted

    @api.model
    def _clearance_number_pending(self):
        """Every posted entry ticked Non Declarable that has no undeclared
        number yet, numbered oldest first: what a tick on a customer or
        a journal brings in, and what the upgrade finds already posted
        (the legacy entries among them)."""
        self.sudo().search([
            ('state', '=', 'posted'), ('non_declarable', '=', True),
            ('non_declarable_name', '=', False)],
            order='date, id')._clearance_number_non_declarable()

    def _clearance_number_non_declarable(self):
        """Give these entries their undeclared number, oldest first, if
        they are posted, non-declarable and still without one."""
        File = self.env['logistics.file'].sudo()
        pending = self.sudo().filtered(
            lambda m: m.state == 'posted' and m.non_declarable
            and not m.non_declarable_name).sorted(lambda m: (m.date, m.id))
        for move in pending:
            file = move.logistics_file_id
            if (file and file.service_type_id
                    and move.move_type in ('out_invoice', 'out_refund')):
                if move.move_type == 'out_refund':
                    kind = 'credit'
                elif ('document_type' in move._fields
                        and move.document_type == 'debit_note'):
                    kind = 'debit'
                else:
                    kind = 'billing'
                sequence = File._get_reference_sequence(
                    kind, file.service_type_id, move.company_id, declarable=False)
            else:
                sequence = self._clearance_nd_journal_sequence(
                    move.journal_id, move.company_id)
            move.non_declarable_name = sequence.with_context(
                ir_sequence_date=move.date).next_by_id()

    @api.model
    def _clearance_nd_journal_sequence(self, journal, company):
        """The undeclared count of a journal, created on first use:
        N + the journal code, the year, five digits, restarting on
        1 January like the document series."""
        Seq = self.env['ir.sequence'].sudo()
        code = 'clearance.nd.journal.%d' % journal.id
        sequence = Seq.search([('code', '=', code)], limit=1)
        if not sequence:
            sequence = Seq.create({
                'name': "Non-declarable %s" % journal.name,
                'code': code,
                'prefix': 'N%s/%%(year)s/' % (journal.code or 'J'),
                'padding': 5,
                'company_id': company.id,
                'use_date_range': True,
            })
        return sequence


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    non_declarable = fields.Boolean(
        compute='_compute_non_declarable', store=True,
        string="Non Declarable",
        help="Ticked when the entry is in a non-declarable journal, when "
             "the entry's partner or its file's customer is non-declarable, "
             "or when this line's own partner is.")

    non_declarable_name = fields.Char(
        related='move_id.non_declarable_name', store=True,
        string="Undeclared N°")

    @api.depends('move_id.non_declarable',
                 'partner_id.commercial_partner_id.clearance_non_declarable')
    def _compute_non_declarable(self):
        for line in self:
            line.non_declarable = bool(
                line.move_id.non_declarable
                or line.partner_id.commercial_partner_id.clearance_non_declarable)
