from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    clearance_oop_account_id = fields.Many2one(
        related='company_id.clearance_oop_account_id', readonly=False)
    clearance_advance_account_id = fields.Many2one(
        related='company_id.clearance_advance_account_id', readonly=False)
    clearance_fee_account_id = fields.Many2one(
        related='company_id.clearance_fee_account_id', readonly=False)
    clearance_misc_journal_id = fields.Many2one(
        related='company_id.clearance_misc_journal_id', readonly=False)
    clearance_sale_journal_id = fields.Many2one(
        related='company_id.clearance_sale_journal_id', readonly=False)
    clearance_receivable_debours_account_id = fields.Many2one(
        related='company_id.clearance_receivable_debours_account_id', readonly=False)
    clearance_receivable_had_account_id = fields.Many2one(
        related='company_id.clearance_receivable_had_account_id', readonly=False)
    clearance_receivable_services_account_id = fields.Many2one(
        related='company_id.clearance_receivable_services_account_id', readonly=False)
    clearance_service_tax_ids = fields.Many2many(
        related='company_id.clearance_service_tax_ids', readonly=False)
    clearance_manifesting_vendor_ids = fields.Many2many(
        related='company_id.clearance_manifesting_vendor_ids', readonly=False)
    clearance_non_declarable_journal_ids = fields.Many2many(
        related='company_id.clearance_non_declarable_journal_ids', readonly=False)
    clearance_invoice_title = fields.Char(
        related='company_id.clearance_invoice_title', readonly=False)
    clearance_letterhead_tagline = fields.Char(
        related='company_id.clearance_letterhead_tagline', readonly=False)
    clearance_cash_voucher_title = fields.Char(
        related='company_id.clearance_cash_voucher_title', readonly=False)
    clearance_invoice_vat_label = fields.Char(
        related='company_id.clearance_invoice_vat_label', readonly=False)
    clearance_invoice_payment_terms = fields.Char(
        related='company_id.clearance_invoice_payment_terms', readonly=False)
    clearance_invoice_complaint_days = fields.Integer(
        related='company_id.clearance_invoice_complaint_days', readonly=False)
    clearance_tonnes_per_container = fields.Float(
        related='company_id.clearance_tonnes_per_container', readonly=False)
    clearance_cargo_currency_ids = fields.Many2many(
        related='company_id.clearance_cargo_currency_ids', readonly=False)
    clearance_invoice_bank_ids = fields.Many2many(
        related='company_id.clearance_invoice_bank_ids', readonly=False)
    clearance_waiver_approver_ids = fields.Many2many(
        related='company_id.clearance_waiver_approver_ids', readonly=False)
    clearance_expense_approver_ids = fields.Many2many(
        related='company_id.clearance_expense_approver_ids', readonly=False)
    clearance_finance_approver_ids = fields.Many2many(
        related='company_id.clearance_finance_approver_ids', readonly=False)
    clearance_billing_approver_ids = fields.Many2many(
        related='company_id.clearance_billing_approver_ids', readonly=False)
    clearance_billing_service_approver_ids = fields.Many2many(
        related='company_id.clearance_billing_service_approver_ids',
        readonly=False)
    clearance_settlement_approver_ids = fields.Many2many(
        related='company_id.clearance_settlement_approver_ids', readonly=False)
    clearance_ops_close_approver_ids = fields.Many2many(
        related='company_id.clearance_ops_close_approver_ids', readonly=False)
    clearance_reopen_approver_ids = fields.Many2many(
        related='company_id.clearance_reopen_approver_ids', readonly=False)
    clearance_sage_confirm_approver_ids = fields.Many2many(
        related='company_id.clearance_sage_confirm_approver_ids', readonly=False)
    clearance_legacy_oop_account_id = fields.Many2one(
        related='company_id.clearance_legacy_oop_account_id', readonly=False)
    clearance_oop_gain_account_id = fields.Many2one(
        related='company_id.clearance_oop_gain_account_id', readonly=False)
    clearance_migration_suspense_account_id = fields.Many2one(
        related='company_id.clearance_migration_suspense_account_id', readonly=False)
    clearance_oop_loss_account_id = fields.Many2one(
        related='company_id.clearance_oop_loss_account_id', readonly=False)
    clearance_vat_account_id = fields.Many2one(
        related='company_id.clearance_vat_account_id', readonly=False)
    clearance_file_open_approver_ids = fields.Many2many(
        related='company_id.clearance_file_open_approver_ids', readonly=False)
    clearance_file_close_approver_ids = fields.Many2many(
        related='company_id.clearance_file_close_approver_ids', readonly=False)
    clearance_oop_undercharge_account_id = fields.Many2one(
        related='company_id.clearance_oop_undercharge_account_id', readonly=False)
    clearance_oop_overcharge_account_id = fields.Many2one(
        related='company_id.clearance_oop_overcharge_account_id', readonly=False)
    clearance_commission_account_id = fields.Many2one(
        related='company_id.clearance_commission_account_id', readonly=False)
    clearance_service_fee_account_id = fields.Many2one(
        related='company_id.clearance_service_fee_account_id', readonly=False)
    clearance_file_fee_account_id = fields.Many2one(
        related='company_id.clearance_file_fee_account_id', readonly=False)
    clearance_credit_note_title = fields.Char(
        related='company_id.clearance_credit_note_title', readonly=False)
    clearance_oop_payable_account_id = fields.Many2one(
        related='company_id.clearance_oop_payable_account_id', readonly=False)
    clearance_undisclosed_file_sequence_id = fields.Many2one(
        related='company_id.clearance_undisclosed_file_sequence_id',
        readonly=False)
    clearance_undisclosed_invoice_sequence_id = fields.Many2one(
        related='company_id.clearance_undisclosed_invoice_sequence_id',
        readonly=False)
    clearance_justification_approver_ids = fields.Many2many(
        related='company_id.clearance_justification_approver_ids', readonly=False)
    clearance_justification_finance_approver_ids = fields.Many2many(
        related='company_id.clearance_justification_finance_approver_ids',
        readonly=False)
    clearance_recharge_ops_approver_ids = fields.Many2many(
        related='company_id.clearance_recharge_ops_approver_ids', readonly=False)
    clearance_recharge_gm_approver_ids = fields.Many2many(
        related='company_id.clearance_recharge_gm_approver_ids', readonly=False)
    clearance_cashier_approver_ids = fields.Many2many(
        related='company_id.clearance_cashier_approver_ids', readonly=False)
    clearance_treasury_approver_ids = fields.Many2many(
        related='company_id.clearance_treasury_approver_ids', readonly=False)
    clearance_reopen_imported_approver_ids = fields.Many2many(
        related='company_id.clearance_reopen_imported_approver_ids', readonly=False)
    clearance_advance_waiver_approver_ids = fields.Many2many(
        related='company_id.clearance_advance_waiver_approver_ids', readonly=False)
    # transport quotations (owner 27/10/2026)
    clearance_transport_tier1_max = fields.Float(
        related='company_id.clearance_transport_tier1_max', readonly=False)
    clearance_transport_tier2_max = fields.Float(
        related='company_id.clearance_transport_tier2_max', readonly=False)
    clearance_transport_tier1_quotes = fields.Integer(
        related='company_id.clearance_transport_tier1_quotes', readonly=False)
    clearance_transport_tier2_quotes = fields.Integer(
        related='company_id.clearance_transport_tier2_quotes', readonly=False)
    clearance_transport_tier3_quotes = fields.Integer(
        related='company_id.clearance_transport_tier3_quotes', readonly=False)
    clearance_transport_vendor_ids = fields.Many2many(
        related='company_id.clearance_transport_vendor_ids', readonly=False)
    clearance_transport_extra_clause = fields.Text(
        related='company_id.clearance_transport_extra_clause', readonly=False)
    clearance_transport_ops_approver_ids = fields.Many2many(
        related='company_id.clearance_transport_ops_approver_ids', readonly=False)
    clearance_transport_cs_approver_ids = fields.Many2many(
        related='company_id.clearance_transport_cs_approver_ids', readonly=False)
    clearance_transport_gm_approver_ids = fields.Many2many(
        related='company_id.clearance_transport_gm_approver_ids', readonly=False)
