# -*- coding: utf-8 -*-
"""Owner 27/10/2026, evening: the undeclared operations carry a second,
sequential number across the whole ledger, legacy entries included.
Every posted entry already ticked Non Declarable takes its number now,
oldest first; and the non-declarable FILE series of the morning build
goes - a file has one number for everybody."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['account.move']._clearance_number_pending()
    env['clearance.reference.series'].search([
        ('kind', '=', 'file'), ('declarable', '=', False)]).unlink()
