/** @odoo-module **/
/* Owner 27/10/2026: on a clearance form being keyed, every mandatory
 * field still empty is shown in red, so the agent fills them right the
 * first time. Odoo's own `o_field_empty` is only set in read mode
 * (fieldVisualFeedback: `empty = inEdit ? empty && readonly : empty`),
 * so the class is added here, from the record's data, for the module's
 * models only. */
import { patch } from "@web/core/utils/patch";
import { Field } from "@web/views/fields/field";

const CLEARANCE_MODELS = /^(logistics|clearance)\./;

function isBlank(value) {
    if (value === false || value === null || value === undefined || value === "") {
        return true;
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
            CLEARANCE_MODELS.test(record.resModel) &&
            record.isInEdition &&
            classNames.o_required_modifier &&
            !classNames.o_readonly_modifier &&
            isBlank(record.data[this.props.name])
        ) {
            classNames.o_clearance_missing = true;
        }
        return classNames;
    },
});
