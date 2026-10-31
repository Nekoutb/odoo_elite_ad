# -*- coding: utf-8 -*-
"""Owner 26/10/2026: the "Débours urgent" category, seeded on an upgraded
database as the hook seeds it on a fresh one."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    from odoo.addons.elite_clearance.hooks import seed_urgent_category
    seed_urgent_category(env)
