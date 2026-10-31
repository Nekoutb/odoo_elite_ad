"""Customer Service maintains the cargo currencies.

A file's Valeur RVC is declared in the supplier's currency, often not
XAF (owner 24/10/2026: "include EURO as an option, also give the user
(customer service agent) possibility to add additional currencies in
settings"). The list is a company field, and writing the company is an
administrator's privilege - which a Customer Service agent deliberately
is not. So this screen offers the list on a page of its own and
`action_apply` writes it under sudo AFTER checking the caller is in
Customer Service (or a Clearance Manager), the way the settings page
does for the General Manager.

The list does not ACTIVATE a currency: Accounting's currencies are a
different decision. The file's field reads the list with active_test
off, so an inactive EUR is offered all the same.
"""

from odoo import api, fields, models
from odoo.exceptions import AccessError

ALLOWED_GROUPS = (
    'elite_clearance.group_clearance_customer_service',
    'elite_clearance.group_clearance_manager',
    'elite_clearance.group_clearance_admin',
)


class ClearanceCargoCurrencyWizard(models.TransientModel):
    _name = 'clearance.cargo.currency.wizard'
    _description = "Cargo Currencies"

    company_id = fields.Many2one(
        'res.company', required=True, readonly=True,
        default=lambda self: self.env.company)
    company_currency_id = fields.Many2one(
        related='company_id.currency_id', string="Company Currency")
    currency_ids = fields.Many2many(
        'res.currency', string="Cargo Currencies",
        context={'active_test': False},
        default=lambda self: self.env.company.clearance_cargo_currency_ids,
        help="Offered for a file's Valeur RVC, besides the company's own "
             "currency. Currencies not active in Accounting are listed "
             "too: adding one here does not activate it there.")

    def _check_allowed(self):
        # env.user, not env.su: a plain user's sudo() must not be a way in
        if not any(self.env.user.has_group(g) for g in ALLOWED_GROUPS):
            raise AccessError(self.env._(
                "Only Customer Service or a Clearance Manager may change "
                "the cargo currencies."))

    def action_apply(self):
        self.ensure_one()
        self._check_allowed()
        chosen = self.currency_ids - self.company_id.currency_id
        self.company_id.sudo().write({
            'clearance_cargo_currency_ids': [(6, 0, chosen.ids)]})
        return {'type': 'ir.actions.act_window_close'}
