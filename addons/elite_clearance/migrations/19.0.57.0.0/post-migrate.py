# -*- coding: utf-8 -*-
"""Owner spec 24/10/2026: the cargo currencies.

The hook seeds EUR and USD as cargo currencies on a fresh database; an
upgraded one gets them here. A company whose list Customer Service has
already filled is left alone."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    from odoo.addons.elite_clearance.hooks import seed_cargo_currencies
    seed_cargo_currencies(env)
