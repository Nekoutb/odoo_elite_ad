# -*- coding: utf-8 -*-
"""Owner brief 26/10/2026: document reference series, continuing TEESE.

One row per series - a kind (file, invoice, debit note, credit note)
and a service type - under Clearance -> Configuration -> Reference
Series, where the migration team types the LAST reference TEESE used
and the next document created here takes the number after it, with the
series' own padding. The engine stays Odoo's ir.sequence, one per
series, with the year in the prefix (`%(year)s`, `%(y)s`) and a date
range per year: on 1 January the prefix reads the new year and the
counter restarts at 1 by itself.

The rules of the brief: continue from the HIGHEST number, not the
count; respect each series' padding; refuse a last reference below the
highest already in Odoo (migrated documents included); never renumber
a migrated document; the references are system-assigned.
"""
import re

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

KINDS = [
    ('file', "Clearance file"),
    ('billing', "Invoice"),
    ('debit', "Debit note"),
    ('credit', "Credit note"),
]
# the ir.sequence prefix per kind; the year is a placeholder so the
# series rolls over on 1 January without anybody editing it
PREFIX = {
    'file': '%%(year)s%s',
    'billing': 'EL%%(y)s%s',
    'debit': 'EL%%(y)sND%s',
    'credit': 'AV%%(y)s%s',
}
DEFAULT_PADDING = {'file': 4, 'billing': 3, 'debit': 3, 'credit': 3}


class ClearanceReferenceSeries(models.Model):
    _name = 'clearance.reference.series'
    _description = "Reference Series"
    _order = 'kind, code, id'

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company,
        ondelete='cascade')
    kind = fields.Selection(KINDS, required=True, readonly=True)
    service_type_id = fields.Many2one(
        'logistics.service.type', string="Service", required=True,
        readonly=True, ondelete='restrict')
    code = fields.Char(
        related='service_type_id.code', store=True, string="Series")
    sequence_id = fields.Many2one(
        'ir.sequence', required=True, readonly=True, ondelete='restrict')
    prefix = fields.Char(
        compute='_compute_prefix', string="Prefix (this year)",
        help="What the series reads this year. The year is part of it "
             "and moves on 1 January by itself.")
    padding = fields.Integer(
        related='sequence_id.padding', readonly=False, string="Digits",
        help="How many digits the number is written on: 4 for a file "
             "(2026IM0640), 3 for an invoice (EL26IM994), 2 for AV26IA08.")
    last_reference = fields.Char(
        string="Last Reference Used in TEESE",
        help="Type the last reference the old system issued for this "
             "series. The next document created here takes the number "
             "after it. Refused if a higher reference already exists in "
             "Odoo for the series.")
    current_highest = fields.Char(
        compute='_compute_numbers', string="Highest in Odoo",
        help="The highest reference of this series present in Odoo this "
             "year, migrated documents included.")
    next_reference = fields.Char(
        compute='_compute_numbers', string="Next Reference",
        help="What the next document created here will be numbered.")

    _series_uniq = models.Constraint(
        'UNIQUE(company_id, kind, service_type_id)',
        "There is already a series for this document and this service.")

    # ------------------------------------------------------------------
    # what the series reads
    # ------------------------------------------------------------------
    def _year_prefix(self, when=None):
        self.ensure_one()
        seq = self.sequence_id.sudo()
        prefix, _suffix = seq.with_context(
            ir_sequence_date=when or fields.Date.context_today(self)
        )._get_prefix_suffix()
        return prefix

    @api.depends('sequence_id.prefix')
    def _compute_prefix(self):
        for series in self:
            series.prefix = series._year_prefix() if series.sequence_id else ""

    def _reference_exists(self, ref):
        """Is `ref` already the reference of a document of this series?"""
        self.ensure_one()
        if self.kind == 'file':
            Model = self.env['logistics.file'].sudo().with_context(active_test=False)
        else:
            Model = self.env['account.move'].sudo()
        return bool(Model.search_count([
            ('company_id', '=', self.company_id.id),
            ('name', '=ilike', ref)], limit=1))

    def _existing_numbers(self, when=None):
        """The numbers of this series already in Odoo this year, read off
        the documents themselves - migrated ones included - whatever
        case TEESE typed them in."""
        self.ensure_one()
        prefix = self._year_prefix(when)
        if not prefix:
            return []
        pattern = re.compile(r'%s(\d+)' % re.escape(prefix), re.IGNORECASE)
        if self.kind == 'file':
            names = self.env['logistics.file'].sudo().with_context(
                active_test=False).search([
                    ('company_id', '=', self.company_id.id),
                    ('name', '=ilike', prefix + '%')]).mapped('name')
        else:
            move_types = ['out_refund'] if self.kind == 'credit' else ['out_invoice']
            names = self.env['account.move'].sudo().search([
                ('company_id', '=', self.company_id.id),
                ('move_type', 'in', move_types),
                ('name', '=ilike', prefix + '%')]).mapped('name')
        numbers = []
        for name in names:
            match = pattern.fullmatch(name or "")
            if match:
                numbers.append(int(match.group(1)))
        return numbers

    def _current_range(self, when=None):
        """The sequence's date range for the year of `when`, if it has
        one yet; nothing is created here (a reader may not write)."""
        self.ensure_one()
        when = when or fields.Date.context_today(self)
        return self.sequence_id.sudo().date_range_ids.filtered(
            lambda d: d.date_from <= when <= d.date_to)[:1]

    # Read, never cached for long: the PostgreSQL sequence behind the
    # range moves outside the ORM's sight (every document created
    # advances it), so the screen re-reads it on every load and the
    # writes below invalidate it by hand.
    @api.depends('sequence_id.prefix', 'sequence_id.padding',
                 'sequence_id.date_range_ids.number_next',
                 'last_reference')
    def _compute_numbers(self):
        for series in self:
            if not series.sequence_id:
                series.current_highest = series.next_reference = ""
                continue
            prefix = series._year_prefix()
            padding = series.sequence_id.padding
            numbers = series._existing_numbers()
            series.current_highest = (
                "%s%s" % (prefix, str(max(numbers)).zfill(padding))
                if numbers else "")
            rng = series._current_range()
            if rng:
                # the ORM caches the range's actual next number at
                # creation and nothing refreshes it after the PostgreSQL
                # sequence is restarted or advanced: read it afresh
                rng.invalidate_recordset(['number_next_actual'])
            next_number = rng.number_next_actual if rng else 1
            series.next_reference = "%s%s" % (prefix, str(next_number).zfill(padding))

    # ------------------------------------------------------------------
    # the last reference used in TEESE
    # ------------------------------------------------------------------
    def write(self, vals):
        res = super().write(vals)
        if 'last_reference' in vals:
            self._apply_last_reference()
        return res

    def _apply_last_reference(self):
        for series in self.filtered('last_reference'):
            ref = series.last_reference.strip().upper()
            prefix = series._year_prefix()
            match = re.fullmatch(r'%s(\d+)' % re.escape(prefix), ref, re.IGNORECASE)
            if not match:
                raise UserError(self.env._(
                    "%(ref)s is not a reference of the %(series)s series: it "
                    "reads %(prefix)s and a number, e.g. %(example)s.",
                    ref=series.last_reference, series=series.display_name,
                    prefix=prefix,
                    example="%s%s" % (prefix, "1".zfill(series.sequence_id.padding))))
            last = int(match.group(1))
            numbers = series._existing_numbers()
            highest = max(numbers, default=0)
            if last < highest:
                raise ValidationError(self.env._(
                    "%(highest)s already exists in Odoo, so the %(series)s "
                    "series cannot restart below it. Key %(highest)s or a "
                    "later reference.",
                    highest="%s%s" % (prefix, str(highest).zfill(
                        series.sequence_id.padding)),
                    series=series.display_name))
            if ref != series.last_reference:
                super(ClearanceReferenceSeries, series).write(
                    {'last_reference': ref})
            today = fields.Date.context_today(series)
            series._set_next_number(today.year, last + 1)

    def _set_next_number(self, year, number):
        """The year's date range of the sequence, pointed at `number`.
        Create, THEN write: ir.sequence.date_range.create() seeds the
        PostgreSQL sequence from number_next_actual and ignores a
        number_next passed at creation; only write() restarts it."""
        self.ensure_one()
        sequence = self.sequence_id.sudo()
        date_from, date_to = "%s-01-01" % year, "%s-12-31" % year
        rng = sequence.date_range_ids.filtered(
            lambda d: str(d.date_from) == date_from and str(d.date_to) == date_to)
        if not rng:
            rng = self.env['ir.sequence.date_range'].sudo().create({
                'sequence_id': sequence.id,
                'date_from': date_from, 'date_to': date_to})
        rng.write({'number_next': number})
        self.invalidate_recordset(['current_highest', 'next_reference'])

    # ------------------------------------------------------------------
    # the rows and their sequences
    # ------------------------------------------------------------------
    @api.model
    def _get_or_create(self, kind, service_type, company):
        series = self.sudo().search([
            ('company_id', '=', company.id), ('kind', '=', kind),
            ('service_type_id', '=', service_type.id)], limit=1)
        if series:
            return series
        code = (service_type.code or 'XX').upper()
        seq_code = 'logistics.%s.%s' % (kind, code)
        Seq = self.env['ir.sequence'].sudo()
        sequence = Seq.search([('code', '=', seq_code),
                               ('company_id', 'in', [company.id, False])], limit=1)
        if not sequence:
            sequence = Seq.create({
                'name': "Clearance %s %s" % (kind, code),
                'code': seq_code,
                'prefix': PREFIX[kind] % code,
                'padding': DEFAULT_PADDING[kind],
                'company_id': company.id,
                'use_date_range': True,
            })
        return self.sudo().create({
            'company_id': company.id, 'kind': kind,
            'service_type_id': service_type.id, 'sequence_id': sequence.id})

    def action_generate_missing(self):
        """A row for every service and every kind of document."""
        company = self.env.company
        services = self.env['logistics.service.type'].search(
            [('company_id', 'in', [company.id, False])])
        for service in services:
            for kind, _label in KINDS:
                self._get_or_create(kind, service, company)
        return True

    @api.depends('kind', 'code')
    def _compute_display_name(self):
        labels = dict(KINDS)
        for series in self:
            series.display_name = "%s %s" % (labels.get(series.kind, series.kind),
                                             series.code or "")


class LogisticsFile(models.Model):
    _inherit = 'logistics.file'

    @api.model
    def _next_reference(self, kind, service_type, company, partner=None):
        """The next free reference of the series. A reference already
        taken in Odoo - a document loaded from TEESE under that number
        before the series was pointed past it - is never handed out
        again (owner 26/10/2026: a new file was refused as a
        duplicate): the series skips to the highest number present
        plus one and tries again."""
        ref = super()._next_reference(kind, service_type, company,
                                      partner=partner)
        if (partner and partner.clearance_disclosure == 'undisclosed'
                and kind in self.UNDISCLOSED_SEQUENCE):
            return ref
        series = self.env['clearance.reference.series']._get_or_create(
            kind, service_type, company)
        when = self.env.context.get('ir_sequence_date')
        when = fields.Date.to_date(when) if when else fields.Date.context_today(self)
        for _attempt in range(3):
            if not series._reference_exists(ref):
                return ref
            highest = max(series._existing_numbers(when=when), default=0)
            series._set_next_number(when.year, highest + 1)
            ref = series.sequence_id.sudo().with_context(
                ir_sequence_date=when).next_by_id()
        raise UserError(self.env._(
            "The %(series)s series cannot find a free reference after "
            "%(ref)s. Set it under Configuration -> Reference Series.",
            series=series.display_name, ref=ref))

    @api.model
    def _get_reference_sequence(self, kind, service_type, company):
        """The series row owns the sequence now (owner 26/10/2026): the
        settings screen, the legacy importer and the numbering of new
        documents all read the same one."""
        series = self.env['clearance.reference.series']._get_or_create(
            kind, service_type, company)
        # a number is about to be taken: what the screen shows moves
        series.invalidate_recordset(['current_highest', 'next_reference'])
        return series.sequence_id


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model_create_multi
    def create(self, vals_list):
        # a debit note raised in Odoo on a file takes the ND series
        if not self.env.context.get('clearance_migration'):
            for vals in vals_list:
                if (vals.get('document_type') == 'debit_note'
                        and vals.get('move_type') == 'out_invoice'
                        and vals.get('logistics_file_id')
                        and vals.get('name', '/') in (False, '/')):
                    file = self.env['logistics.file'].browse(vals['logistics_file_id'])
                    company = self.env['res.company'].browse(
                        vals.get('company_id') or file.company_id.id)
                    vals['name'] = self.env['logistics.file']._next_reference(
                        'debit', file.service_type_id, company)
        return super().create(vals_list)
