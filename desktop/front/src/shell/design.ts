import type {UiDesign} from '@serafima/ui-sdk';
import {designTokens} from '../ds/tokens';
import Button from './design/Button.vue';
import Field from './design/Field.vue';
import Card from './design/Card.vue';
import Status from './design/Status.vue';
import MenuItem from './design/MenuItem.vue';

export function productDesign(): UiDesign {
  return {tokens: designTokens, components: {Button, Field, Card, Status, MenuItem}};
}
