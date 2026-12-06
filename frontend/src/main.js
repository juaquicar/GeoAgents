import 'maplibre-gl/dist/maplibre-gl.css';
import './style.css';

import Alpine from 'alpinejs';
import { app } from './app.js';

// El HTML usa x-data="app()": Alpine lo resuelve en el ámbito global.
window.app = app;
window.Alpine = Alpine;
Alpine.start();
