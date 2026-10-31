/** @odoo-module **/
// My Tasks: a click anywhere on a row goes straight to the work the row
// is about (owner 26/10/2026) - the expense to approve, the settlement
// to prepare, the file to close - instead of opening the task row's own
// form. The Open button does the same; the row is just the bigger target.
import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";

export class ClearanceTaskListController extends ListController {
    async openRecord(record) {
        const action = await this.orm.call("clearance.task", "action_open", [[record.resId]]);
        if (action) {
            await this.actionService.doAction(action);
        }
    }
}

registry.category("views").add("clearance_task_list", {
    ...listView,
    Controller: ClearanceTaskListController,
});
