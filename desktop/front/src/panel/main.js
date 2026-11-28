import {createApp} from 'vue';
import '../ds/index.js';
import './window.css';
import Panel from './Panel.vue';

createApp(Panel, {connect: window.connectServer, tauri: window.__TAURI__, markdown: window.renderMarkdown, pictureStore: window.pictureStore}).mount('#app');
