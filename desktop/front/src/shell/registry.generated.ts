import type {UiModuleDefinition} from '@serafima/ui-sdk';
import * as module_cabinet_ui from '../../../../plugins/cabinet-ui/src/index';
import * as module_assistant_ui from '../../../../plugins/assistant/frontend/src/index';
import * as module_conversation_fixture_ui from '../../../../plugins/examples/agent-fixtures/frontend/src/index';
import * as module_formatter_ui from '../../../../plugins/examples/formatter/frontend/src/index';
import * as module_layout_ui from '../../../../plugins/layout-ui/src/index';

export const GENERATED_MODULES: ReadonlyArray<UiModuleDefinition> = [
  module_cabinet_ui.default as UiModuleDefinition,
  module_assistant_ui.default as UiModuleDefinition,
  module_conversation_fixture_ui.default as UiModuleDefinition,
  module_formatter_ui.default as UiModuleDefinition,
  module_layout_ui.default as UiModuleDefinition,
];

export const PROFILE_INSTANCE_IDS: readonly string[] = ["assistant_a","fixture_a","formatter_a","layout_a"];

export const PROFILE_ID: string = "product-profile";
