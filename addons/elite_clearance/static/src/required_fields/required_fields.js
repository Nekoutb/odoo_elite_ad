/** @odoo-module **/
/* Owner 27/10/2026: on a form being keyed, every mandatory field still
 * empty is shown in red, so the agent fills them right the first time.
 * Odoo's own `o_field_empty` is only set in read mode
 * (fieldVisualFeedback: `empty = inEdit ? empty && readonly : empty`),
 * so the class is added here, from the record's data. It was the
 * module's models only at first; the owner wants it across the entire
 * application (27/10/2026, evening), and the people who work it also
 * key customers, invoices and payments on Odoo's own forms - so every
 * form, every model. */
import { patch } from "@web/core/utils/patch";
import { Field } from "@web/views/fields/field";

// Odoo stores an unkeyed Integer, Float or Monetary as 0 and treats it as
// filled in, so `required` never stopped anybody on Packages or Weight
// (the file's own gate does, later). The red mark reads 0 as blank for
// those types: a mandatory figure of nought is not a figure.
const NUMBER_TYPES = new Set(["integer", "float", "monetary"]);

function isBlank(value, type) {
    if (value === false || value === null || value === undefined || value === "") {
        return true;
    }
    if (NUMBER_TYPES.has(type)) {
        return !value;
    }
    if (Array.isArray(value)) {
        return value.length === 0;
    }
    if (typeof value === "object") {
        if ("count" in value) {
            return value.count === 0;
        }
        if ("records" in value) {
            return value.records.length === 0;
        }
    }
    return false;
}

patch(Field.prototype, {
    get classNames() {
        const classNames = super.classNames;
        const record = this.props.record;
        if (
            record &&
            record.isInEdition &&
            classNames.o_required_modifier &&
            !classNames.o_readonly_modifier &&
            isBlank(record.data[this.props.name], record.fields[this.props.name]?.type)
        ) {
            classNames.o_clearance_missing = true;
        }
        return classNames;
    },
});
