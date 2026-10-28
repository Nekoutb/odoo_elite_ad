# -*- coding: utf-8 -*-
"""Owner 28/10/2026, the role audit.

Item 1: "Transport by Elimelec" was asked from 27/10/2026, and every
file already past draft had no answer - so its form would not save and
every button on it did nothing. Those files did not have their
transport quoted here: they read No. A draft is left blank, for
Customer Service to answer before the opening.

Item 20: a file whose work has not started is Customer Service's alone.
The record rules are noupdate, so the two that showed every draft to
every team - and the two of the checklist - are rewritten here.

Item 22: whoever a company names in an approver list carries the
Named Approver marker group, which shows them the approval buttons."""
from odoo import SUPERUSER_ID, api

RULES = {
    'rule_logistics_file_team_sees_every_file': "[('state', '!=', 'draft')]",
    'rule_logistics_file_manager_sees_all': "[('state', '!=', 'draft')]",
    'rule_logistics_file_document_team': "[('file_id.state', '!=', 'draft')]",
    'rule_logistics_file_document_manager': "[('file_id.state', '!=', 'draft')]",
}


def migrate(cr, version):
    cr.execute("""
        UPDATE logistics_file
           SET transport_by_company = 'no'
         WHERE transport_by_company IS NULL
           AND state != 'draft'
    """)
    for name, domain in RULES.items():
        cr.execute("""
            UPDATE ir_rule r
               SET domain_force = %s
              FROM ir_model_data d
             WHERE d.model = 'ir.rule' AND d.res_id = r.id
               AND d.module = 'elite_clearance' AND d.name = %s
        """, (domain, name))
    api.Environment(cr, SUPERUSER_ID, {})['res.company']._clearance_sync_named_approvers()
