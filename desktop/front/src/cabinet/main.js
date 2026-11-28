import {createApp} from 'vue';
import '../ds/index.js';
import './window.css';
import Cabinet from './Cabinet.vue';

createApp(Cabinet, {connect: window.connectServer, tauri: window.__TAURI__}).mount('#app');
