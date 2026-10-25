# -*- coding: utf-8 -*-
"""Owner brief 25/10/2026: vendor accounting on clearance expenses.

Disbursements paid to a vendor before this build carry either a single
entry (Dr débours / Cr the journal, the vendor nowhere) or, on a legacy
file loaded under the previous scheme, the same single entry dated the
payment. From this build every such disbursement flows through the
vendor's 401, the two legs matched. This script brings what is already
posted into that form without touching a balance:

- a paid vendor disbursement with no recognition entry gets one, dated
  its approval (Dr débours, partner = the customer / Cr 401, partner =
  the vendor), and a correction dated its payment (Dr 401 / Cr débours)
  that neutralises the débours leg the old payment entry carried; the
  débours account and the journal are unchanged, 401 nets to nil and
  is matched, only the entry count rises;
- a disbursement whose 401 legs already exist but were never matched
  (the optional two-stage scheme of 01/10/2026, or the round trip in
  one payment entry) has them matched.

record_only lines (paid before the ledger cutoff, in the Sage ledger)
are left exactly as they are.
"""
import logging

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)


def _debours_line(expense, move):
    """The débours debit of an old single-leg payment entry, or empty."""
    debours = expense._oop_accrual_account()
    if not debours:
        return move.line_ids.browse()
    return move.line_ids.filtered(
        lambda l: l.account_id == debours and l.debit > 0)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Expense = env['logistics.expense'].with_context(clearance_unlock=True)
    paid = Expense.search([
        ('settlement_move_id', '!=', False),
        ('settlement_move_id.state', '=', 'posted'),
        ('vendor_id', '!=', False),
        ('payment_mode', '!=', 'advance'),
        ('is_legacy', '=', False),
    ])
    converted = matched = 0
    for exp in paid:
        if getattr(exp, 'accounting', 'post') == 'record_only':
            continue
        payable = exp._vendor_payable_account()
        if not payable:
            continue
        move = exp.settlement_move_id
        try:
            with cr.savepoint():
                if not exp.accrual_move_id:
                    debours = _debours_line(exp, move)
                    if len(debours) != 1:
                        # the two-stage scheme's four-line entry, or a
                        # shape this script does not know: match only
                        exp._reconcile_payable_legs(move)
                        matched += 1
                        continue
                    approved = (fields.Date.to_date(exp.date_approved)
                                if exp.date_approved else move.date)
                    if approved > move.date:
                        approved = move.date
                    recognised = exp._post_accrual(when=approved)
                    if not recognised:
                        continue
                    customer = exp.file_id.partner_id.commercial_partner_id
                    label = exp._ledger_label()
                    correction = env['account.move'].sudo().create({
                        'move_type': 'entry',
                        'journal_id': recognised.journal_id.id,
                        'logistics_file_id': exp.file_id.id,
                        'clearance_entry_type': 'payment',
                        'date': move.date,
                        'ref': "%s · reclassement 401" % exp._entry_ref(),
                        'line_ids': [
                            (0, 0, {'name': label, 'account_id': payable.id,
                                    'partner_id': exp.vendor_id.id,
                                    'debit': exp.amount, 'credit': 0.0,
                                    'analytic_distribution': debours.analytic_distribution}),
                            (0, 0, {'name': label,
                                    'account_id': debours.account_id.id,
                                    'partner_id': customer.id,
                                    'debit': 0.0, 'credit': exp.amount,
                                    'analytic_distribution': debours.analytic_distribution}),
                        ],
                    })
                    correction.action_post()
                    exp._reconcile_payable_legs(recognised, correction)
                    converted += 1
                else:
                    exp._reconcile_payable_legs(exp.accrual_move_id, move)
                    matched += 1
        except Exception as exc:  # noqa: BLE001 - one line never blocks the upgrade
            _logger.warning("401 conversion skipped for %s: %s", exp.name, exc)
    _logger.info("401 two-leg conversion: %s disbursement(s) recognised and "
                 "matched, %s matched only", converted, matched)
