# -*- coding: utf-8 -*-
"""What only the application itself may do (owner, 28/10/2026 - role
audit, items 10 and 11).

The screens grey a workflow field and hide a button from the wrong
role, but a greyed field is a courtesy: anybody with a login can still
send `write({'state': 'approved'})` over RPC, or call a button with a
context key that switches a control off. Two rules close that:

* A WORKFLOW FIELD - a status, an approval stamp, a posted entry - is
  written only by the module's own code: the buttons, which run their
  own checks first. A write that arrives straight from outside (the
  RPC `write`, `create` or `web_save` of a client) and carries one is
  refused. "The module's own code" is read off the call stack: a frame
  in this addon, outside its tests, that is not itself a create or a
  write. RPC can set any context key; it cannot put a frame on the
  stack.
* A SWITCH in the context (`clearance_migration`, `clearance_unlock`,
  `clearance_reassign`, `legacy_import`) is honoured for the system
  only: under sudo - which the module's own code uses when it sets one
  - or for an Odoo administrator, who runs the migration loads. Sent by
  anybody else it is ignored.
"""
import os
import sys

from odoo.exceptions import UserError

_ADDON = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TESTS = os.path.join(_ADDON, 'tests') + os.sep
# the frames that pass a value on rather than decide to write it
_RELAYS = frozenset((
    'write', 'create', '_create', '_write', 'web_save', 'web_create',
    'load', 'copy', 'copy_data', 'onchange', 'unlink', 'new',
    'guard_workflow', 'called_by_workflow',
    # Odoo's own invoice buttons, overridden in this addon (item 12)
    'button_cancel', 'button_draft', 'action_reverse',
))
# The models' own guard helpers are relays too, recognised by their
# `_clearance_guard` prefix in called_by_workflow(): a helper that
# write() calls is not a decision to write.


def is_system(env):
    """The system itself: sudo, or an Odoo administrator."""
    return env.su or env.user._is_system()


def signs_own(env):
    """Whoever may approve what they asked for themselves: the system, and
    the Clearance Administrator, who validates everything in Clearance
    without restriction (owner 28/10/2026, revising item 18's "never")."""
    return env.su or env.user.has_group('elite_clearance.group_clearance_admin')


def trusted_flag(env, key):
    """A context switch, honoured only when the system set it."""
    return bool(env.context.get(key)) and is_system(env)


def called_by_workflow():
    """True when the write was decided by this addon's own code - a
    button, a wizard, a hook - rather than sent straight from outside."""
    frame = sys._getframe(1)
    while frame is not None:
        code = frame.f_code
        path = code.co_filename
        if (path.startswith(_ADDON) and not path.startswith(_TESTS)
                and code.co_name not in _RELAYS
                and not code.co_name.startswith(
                    ('_inverse', '_onchange', '_clearance_guard'))):
            return True
        frame = frame.f_back
    return False


def guard_workflow(records, vals, protected, label=None):
    """Refuse a write of a workflow field sent from outside the module.

    `protected` is the set of field names; only those present in `vals`
    whose value actually changes count, because the web client sends
    back what it was shown.
    """
    env = records.env
    touched = [f for f in protected if f in vals]
    if not touched or is_system(env) or called_by_workflow():
        return
    if records:
        changed = []
        for name in touched:
            field = records._fields[name]
            if field.type in ('one2many', 'many2many'):
                changed.append(name)
                continue
            for record in records:
                new = field.convert_to_cache(vals[name], record)
                old = field.convert_to_cache(record[name], record)
                if (old or False) != (new or False):
                    changed.append(name)
                    break
        touched = changed
    if not touched:
        return
    raise UserError(env._(
        "%(what)s: %(fields)s is set by the application as the work "
        "moves on - by its buttons, after their checks - and cannot be "
        "written directly.",
        what=label or records._description,
        fields=", ".join(records._fields[f].string for f in touched)))
