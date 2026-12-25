/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { KanbanController } from "@web/views/kanban/kanban_controller";
import { ListController } from "@web/views/list/list_controller";

// Export and Archive have no switch of their own in a view: the server marks the view, the
// Actions menu leaves them out. The server also refuses them, so this is only for a clean menu.
const FLAGS = {
    scidecs_no_export: ["export"],
    scidecs_no_archive: ["archive", "unarchive"],
};

for (const Controller of [FormController, KanbanController, ListController]) {
    // Odoo 18's kanban view has no Actions menu
    if (!Controller.prototype.getStaticActionMenuItems) {
        continue;
    }
    patch(Controller.prototype, {
        getStaticActionMenuItems() {
            const items = super.getStaticActionMenuItems(...arguments);
            const arch = this.env.config?.viewArch;
            for (const [flag, names] of Object.entries(FLAGS)) {
                if (arch?.getAttribute?.(flag)) {
                    for (const name of names) {
                        delete items[name];
                    }
                }
            }
            return items;
        },
    });
}
