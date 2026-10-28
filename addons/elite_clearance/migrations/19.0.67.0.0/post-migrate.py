# -*- coding: utf-8 -*-
"""Owner 28/10/2026 (role audit, item 1): "Transport by Elimelec" was
asked from 27/10/2026, and every file already past draft had no answer -
so its form would not save and every button on it did nothing. Those
files did not have their transport quoted here: they read No. A draft
is left blank, for Customer Service to answer before the opening."""


def migrate(cr, version):
    cr.execute("""
        UPDATE logistics_file
           SET transport_by_company = 'no'
         WHERE transport_by_company IS NULL
           AND state != 'draft'
    """)
