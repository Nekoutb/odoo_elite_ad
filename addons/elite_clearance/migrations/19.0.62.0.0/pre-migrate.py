# -*- coding: utf-8 -*-
"""Owner 27/10/2026: the "undisclosed" account becomes the Non Declarable
tick. The old column is read before the field turns into a computed one."""


def migrate(cr, version):
    cr.execute("ALTER TABLE res_partner ADD COLUMN IF NOT EXISTS "
               "clearance_non_declarable boolean")
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'res_partner' AND column_name = 'clearance_disclosure'
    """)
    if cr.fetchone():
        cr.execute("""
            UPDATE res_partner
               SET clearance_non_declarable = (clearance_disclosure = 'undisclosed')
             WHERE clearance_disclosure IS NOT NULL
        """)
