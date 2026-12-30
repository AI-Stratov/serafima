import {createApp} from 'vue';
import 'virtual:serafima-tokens.css';
import '../ds/base.css';
import './themes.css';
import './tray.css';
import TrayPopover from './TrayPopover.vue';

createApp(TrayPopover).mount('#app');
