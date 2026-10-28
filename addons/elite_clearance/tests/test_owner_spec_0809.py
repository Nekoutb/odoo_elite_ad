import pathlib

from lxml import etree

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOwnerSpec0809(TransactionCase):
    """The owner's instructions of 08/09/2026, one test per instruction."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.client = env['res.partner'].create({
            'name': "Spec Client", 'is_company': True,
            'street': "BP 1234 Douala", 'email': "client@test.cm",
            'vat': "M000000000001A", 'company_registry': "RC/DLA/2026/B/0001", 'clearance_invoice_name': "Full Legal Name SARL"})
        cls.service = env['logistics.service.type'].create({
            'name': "Spec service", 'code': "T-SPEC"})

        def user(name, group):
            return env['res.users'].create({
                'name': name,
                'login': name.lower().replace(' ', '.') + "@spec.test",
                'group_ids': [(6, 0, [env.ref(
                    'elite_clearance.group_clearance_' + group).id])]})
        # Opening a file is Customer Service's alone since 02/10/2026,
        # so the author of every file in this suite is one of theirs.
        cls.author = user("Spec Author", 'customer_service')
        cls.cs_head = user("Spec CS Head", 'customer_service_manager')
        cls.other = user("Spec Other", 'finance')
        cls.manager = user("Spec Manager", 'manager')

    def _file(self, user=None, **extra):
        vals = {
            'customs_regime': 'im4', 'transport_by_company': 'no', 'partner_id': self.client.id,
            'service_type_id': self.service.id,
            'bl_awb_ref': "MEDUW000100", 'client_reference': "REF-TEST", 'supplier_name': "FOURNISSEUR TEST", 'package_count': 10, 'weight_kg': 500.0, 'not_containerised': True,
            'goods_description': "Marchandises diverses",
            'cargo_value': 1000000.0,
        }
        vals.update(extra)
        model = self.env['logistics.file']
        if user:
            model = model.with_user(user)
        return model.create(vals)

    def _opened(self, file):
        """The author asks and the Head of Customer Service approves -
        and the approval starts the work (owner, 01/10/2026)."""
        file.with_user(self.author).action_request_opening()
        file.with_user(self.cs_head).action_approve_opening()
        return file

    def _form_arch(self, user=None):
        model = self.env['logistics.file']
        if user:
            model = model.with_user(user)
        view = self.env.ref('elite_clearance.logistics_file_view_form')
        return etree.fromstring(model.get_view(view.id)['arch'])

    # -- 1. turnaround targets are hours, and may be fractional ---------
    def test_01_targets_are_fractional_hours(self):
        Target = self.env['clearance.turnaround.target']
        target = Target.search([('step', '=', 'file_start')], limit=1)
        self.assertTrue(target, "a target is seeded for every step")
        self.assertEqual(target.target_hours, 48.0, "two days, in hours")
        target.target_hours = 0.5              # thirty minutes
        self.assertEqual(target.target_hours, 0.5)
        self.assertNotIn('target_days', Target._fields,
                         "days are gone; the allowance is hours")
        self.assertEqual(
            self.env['clearance.turnaround']._fields['target_hours'].type,
            'float', "the view reports the same unit")

    # -- 2. four services, and only four -------------------------------
    def test_02_the_catalogue_is_the_four_services_sold(self):
        Service = self.env['logistics.service.type']
        seeded = Service.search([('code', 'in', ('IM', 'ES', 'AI', 'TR'))])
        self.assertEqual(
            sorted(seeded.mapped('name')),
            ["Aérien (Air Freight)", "Export", "Import Maritime", "Transport"])
        retired = Service.with_context(active_test=False).search(
            [('code', '=', 'BO')])
        self.assertTrue(all(not s.active for s in retired),
                        "Export Bois is retired, not deleted: files point at it")
        self.assertFalse(Service.search([('code', '=', 'BO')]),
                         "and it is off the list a biller picks from")

    # -- 3 + 5. cargo is keyed at creation; a container is optional -----
    def test_03_every_cargo_and_routing_field_is_asked_for(self):
        arch = self._form_arch()
        cargo = arch.xpath("//group[@name='cargo']//field")
        asked = {node.get('name'): node.get('required') for node in cargo}
        for name in ('port_id', 'shipment_type', 'incoterm_id',
                     'package_count', 'weight_kg', 'cargo_value_currency_id',
                     'importer_name'):
            # ... of whoever may amend the opening (owner 28/10/2026)
            self.assertEqual(asked.get(name), "(state == 'draft') and can_edit_opening",
                             "%s must be keyed when the file is opened" % name)
        for name in ('container_count', 'container_type'):
            self.assertEqual(
                asked.get(name),
                "(not not_containerised and state == 'draft') and can_edit_opening",
                "%s is asked for only when there IS a container" % name)
        # the two the invoice prints are demanded for longer, and a
        # constraint backs them - that rule predates this one
        for name in ('customs_regime', 'cargo_value'):
            self.assertEqual(asked.get(name),
                             "(state in ('draft', 'in_progress')) and can_edit_opening")

    def test_05_cargo_that_is_not_in_a_container_says_so(self):
        file = self._file(container_count=2, container_type="40HC")
        arch = self._form_arch()
        for name in ('container_count', 'container_type'):
            node = arch.xpath("//group[@name='cargo']//field[@name='%s']" % name)[0]
            self.assertEqual(node.get('readonly'),
                             "(not_containerised) or not can_edit_opening")
            self.assertEqual(node.get('force_save'), "1",
                             "a readonly value is dropped on save without it")
        file.not_containerised = True
        file._onchange_not_containerised()
        self.assertEqual(file.container_count, 0)
        self.assertFalse(file.container_type,
                         "no container, so no count and no type to print")

    # -- 4. documents are dropped on the area they belong to ------------
    def test_04_the_checklist_area_takes_a_dropped_document(self):
        arch = self._form_arch()
        area = arch.xpath("//div[@class='o_clearance_documents_area']")
        self.assertTrue(area, "the checklist sits in a drop area")
        self.assertTrue(area[0].xpath(".//field[@name='document_ids']"),
                        "the checklist itself is inside it")
        field = area[0].xpath(".//field[@name='attachment_ids']")[0]
        self.assertEqual(field.get('widget'), "clearance_documents")
        self.assertIn("o_clearance_documents_area", field.get('options'))

        # and the server side: a file dropped before the record existed is
        # uploaded against the model with res_id 0, then linked
        dropped = self.env['ir.attachment'].with_user(self.author).create({
            'name': "bill-of-lading.pdf", 'raw': b"%PDF-1.4",
            'res_model': 'logistics.file', 'res_id': 0})
        file = self._file(user=self.author,
                          attachment_ids=[Command.link(dropped.id)])
        self.assertEqual(dropped.res_id, file.id)
        self.assertEqual(file.attachment_ids, dropped)
        # the expense dialog keeps its own dialog-wide drop zone
        capture = self.env.ref(
            'elite_clearance.logistics_expense_view_capture_form').arch
        self.assertIn('widget="clearance_documents"', capture)

    def test_07_an_invoice_issued_before_this_version_prints_unchanged(self):
        """The printed figure is the line plus its adjustment, so a line
        written before this version - adjustment zero - prints exactly
        what it printed then, and correcting a draft line moves the
        printed row with it."""
        line = self.env['account.move.line']
        self.assertIn('clearance_adjustment', line._fields)
        self.assertNotIn('clearance_charged', line._fields,
                         "an absolute figure froze; the difference tracks")
        # the module's own directory, not the working directory: CI runs
        # the server from somewhere else entirely
        here = pathlib.Path(__file__).resolve().parent.parent
        for version in ("19.0.27.0.0", "19.0.28.0.0"):
            source = (here / "migrations" / version
                      / "post-migrate.py").read_text(encoding='utf-8')
            self.assertIn("seed_clearance_master_data", source,
                          "post_init_hook does not run on an upgrade, so "
                          "the master data has to be seeded here too")

    def test_08_a_fresh_database_has_ports_to_open_a_file_against(self):
        """Port is required at creation and offers no create entry, and
        only a Manager may add one - so with none seeded nobody could
        open a file at all."""
        ports = self.env['logistics.port'].search([])
        self.assertTrue(ports, "a file cannot be opened without a port")
        self.assertIn("Douala", ports.mapped('name'))

    def test_09_work_cannot_start_until_the_cargo_is_described(self):
        """required= is inert on a number - the web client counts 0 as
        filled in - so the figures are enforced at Start Work."""
        from odoo.exceptions import UserError
        # The gate is the request now: the agent is told at once, and the
        # head is never handed a file that cannot start.
        file = self._file(user=self.author)
        # the fixture carries the cargo figures since 24/10/2026 (every
        # bill needs them); this test is about a file keyed without them
        file.write({'package_count': 0, 'weight_kg': 0.0,
                    'not_containerised': False})
        with self.assertRaises(UserError) as caught:
            file.with_user(self.author).action_request_opening()
        self.assertIn("Packages", str(caught.exception))
        file.write({'package_count': 12, 'weight_kg': 800.0})
        with self.assertRaises(UserError) as caught:
            file.with_user(self.author).action_request_opening()
        self.assertIn("Containers", str(caught.exception))
        file.not_containerised = True
        self._opened(file)
        self.assertEqual(file.state, 'in_progress')

    def test_10_a_queue_never_lists_a_file_it_cannot_open(self):
        """A _table_query model is raw SQL, so the file's record rules do
        not reach it: the queue narrows itself to the files its reader
        can open. Since 10/10/2026 every clearance team can open every
        file, so the narrowing is exercised with a user of ANOTHER
        company, which the global company rule still keeps out."""
        file = self._file(user=self.author)
        other_company = self.env['res.company'].create({'name': "Elsewhere"})
        stranger = self.env['res.users'].create({
            'name': "Spec Stranger", 'login': "spec.stranger@0809.test",
            'company_id': other_company.id,
            'company_ids': [(6, 0, other_company.ids)],
            'group_ids': [(6, 0, [self.env.ref(
                'elite_clearance.group_clearance_finance').id])]})
        rows = self.env['clearance.turnaround'].with_user(stranger).search(
            [('file_id', '=', file.id)])
        self.assertFalse(rows, "another company sees no step of this file")
        # a draft is Customer Service's alone (owner 28/10/2026)
        self.assertFalse(
            self.env['clearance.turnaround'].with_user(self.other).search(
                [('file_id', '=', file.id)]),
            "Finance does not see the steps of a draft")
        file.write({'package_count': 12, 'weight_kg': 800.0,
                    'not_containerised': True})
        self._opened(file)
        self.assertTrue(
            self.env['clearance.turnaround'].with_user(self.other).search(
                [('file_id', '=', file.id)]),
            "Finance of the same company does, once work has started")
        self.assertFalse(
            self.env['clearance.turnaround'].with_user(stranger).search(
                [('file_id', '=', file.id)]),
            "and another company still does not")

    # -- 6. a file is everybody's from the moment it is opened ----------
    # (owner 10/10/2026, reversing the 08/09/2026 draft-is-the-author's
    # rule: Customer Service opens it, and Operations, Transit and
    # Finance see it under Files at once)
    # Owner 28/10/2026 (role audit, item 20), reversing 10/10 for the
    # draft: before its work starts a file is Customer Service's alone -
    # the General Manager included - and every team's afterwards.
    def test_06_a_draft_file_is_seen_by_every_team(self):
        file = self._file(user=self.author)
        self.assertEqual(file.state, 'draft')
        self.assertEqual(file.create_uid, self.author)

        self.assertTrue(file.with_user(self.author).read(['name']),
                        "its author sees it")
        self.assertTrue(file.with_user(self.cs_head).read(['name']),
                        "the Head of Customer Service sees it")
        for who in (self.manager, self.other):
            self.assertFalse(
                self.env['logistics.file'].with_user(who).search(
                    [('id', '=', file.id)]),
                "%s does not see a draft" % who.name)
        file.write({'package_count': 12, 'weight_kg': 800.0,
                    'not_containerised': True})
        self._opened(file)
        for who in (self.manager, self.other):
            self.assertTrue(file.with_user(who).read(['name']),
                            "%s sees it once work has started" % who.name)
        self.assertFalse(
            self.env.ref('elite_clearance.rule_logistics_file_draft_is_the_authors',
                         raise_if_not_found=False),
            "the old rule is gone from a fresh install")

        file.write({'package_count': 12, 'weight_kg': 800.0,
                    'not_containerised': True})
        self._opened(file)
        self.assertEqual(file.state, 'in_progress',
                         "the head's approval started the work")
        self.assertTrue(
            self.env['logistics.file'].with_user(self.other).search(
                [('id', '=', file.id)]),
            "once work has started it belongs to everyone who works it")
        self.assertTrue(file.with_user(self.other).read(['name']))
