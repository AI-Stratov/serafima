import {createApp} from 'vue';
import 'virtual:serafima-tokens.css';
import '../ds/base.css';
import './themes.css';
import './tray.css';
import SettingsWindow from './SettingsWindow.vue';

createApp(SettingsWindow).mount('#app');
