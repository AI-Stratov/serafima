
import {defineUiModule} from '@serafima/ui-sdk';
import FormatterCaseForm from './FormatterCaseForm.vue';

const EMPTY = 'ui.empty.v1';

export default defineUiModule({
  ui_api: '1',
  module_id: 'formatter-ui',
  components: {
    FormatterCaseForm: {component: FormatterCaseForm as never, props_contract: EMPTY, slot_ids: []},
  },
  slots: {},
  contexts: {},
  context_requires: {},
  client_declarations: [
    {
      kind: 'ui.query',
      local_id: 'case',
      payload: {service: {contract: 'formatter.case.v1'}, input_schema: {}},
    },
    {
      kind: 'ui.surface',
      local_id: 'case_form',
      payload: {
        title: 'Кейс',
        context_contract: EMPTY,
        presentation: 'route',
        content: {type: 'component', module_id: 'formatter-ui', export_id: 'FormatterCaseForm', props_contract: EMPTY, fallback: null},
        help_ref: null,
      },
    },
  ],
  createInstance: ctx => Promise.resolve({state: {bindings: ctx.bindings}, dispose: () => Promise.resolve()}),
});
