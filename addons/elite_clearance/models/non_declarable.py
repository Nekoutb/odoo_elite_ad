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
- Their documents keep the SAME STRUCTURE of number as everybody's but
  count on their own series, from 0001: see `reference_series.py`.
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


class AccountMove(models.Model):
    _inherit = 'account.move'

    non_declarable = fields.Boolean(
        compute='_compute_non_declarable', store=True,
        string="Non Declarable",
        help="The entry is in a non-declarable journal, or its partner or "
             "its file's customer is non-declarable.")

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


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    non_declarable = fields.Boolean(
        compute='_compute_non_declarable', store=True,
        string="Non Declarable",
        help="Ticked when the entry is in a non-declarable journal, when "
             "the entry's partner or its file's customer is non-declarable, "
             "or when this line's own partner is.")

    @api.depends('move_id.non_declarable',
                 'partner_id.commercial_partner_id.clearance_non_declarable')
    def _compute_non_declarable(self):
        for line in self:
            line.non_declarable = bool(
                line.move_id.non_declarable
                or line.partner_id.commercial_partner_id.clearance_non_declarable)
