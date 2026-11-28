import {createApp} from 'vue';
import '../ds/index.js';
import './window.css';
import Avatar from './Avatar.vue';


createApp(Avatar, {connect: window.connectServer, tauri: window.__TAURI__, draw: simaSvg}).mount('#app');
