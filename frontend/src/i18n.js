// ── I18N ─────────────────────────────────────────────────
// UI dictionaries and helpers. To add a language: add an entry to LANGUAGES
// and a dictionary with the same keys to DICTIONARIES. Missing keys fall back
// to English, then to the key itself.

export const LANG_STORAGE_KEY = 'geoagents.lang';
export const FALLBACK_LANG = 'en';

// Shown in the language selector, in this order.
export const LANGUAGES = [
  { code: 'es', label: 'ES', name: 'Español' },
  { code: 'en', label: 'EN', name: 'English' },
];

export const es = {
  'app.tagline': 'Plataforma de agentes GIS',
  'lang.label': 'Idioma',

  'common.loading': 'Cargando…',
  'common.processing': 'Procesando…',
  'common.cancel': 'Cancelar',
  'common.agent': 'Agente',
  'common.selectAgent': '— Selecciona agente —',
  'common.globalDbOption': '— BD global (settings) —',
  'common.showOnMap': 'Ver en el mapa',
  'common.layersCount': '{count} capas',
  'common.unknownError': 'error desconocido',
  'common.agentNoCatalog': 'El agente no tiene catálogo. Usa "Inspeccionar" en su configuración.',

  'login.username': 'Usuario',
  'login.password': 'Contraseña',
  'login.submit': 'Iniciar sesión',
  'login.invalidCredentials': 'Usuario o contraseña incorrectos',
  'login.connectionError': 'Error de conexión',

  'nav.chat': 'Chat',
  'nav.runs': 'Ejecuciones',
  'nav.agents': 'Agentes',
  'nav.tools': 'Herramientas',
  'nav.layers': 'Capas GIS',
  'nav.map': 'Mapa',
  'nav.logout': 'Cerrar sesión',

  'chat.title': 'Chat',
  'chat.empty': 'Escribe tu consulta. El bbox y zoom del mapa se envían automáticamente.',
  'chat.inputPlaceholder': 'Escribe tu consulta… (Enter para enviar)',
  'chat.legendTitle': 'Capas',
  'chat.legendLoading': 'cargando…',
  'chat.clearResult': 'Limpiar resultado',
  'chat.errorCreateRun': 'Error al crear run: {detail}',
  'chat.errorExecute': 'Error al ejecutar: {detail}',
  'chat.runFailed': 'El run falló: {error}',
  'chat.noAgentAnswer': '(Sin respuesta del agente)',
  'chat.noAnswer': '(Sin respuesta)',

  'progress.planning': 'Planificando…',
  'progress.nextStep': 'siguiente paso…',
  'progress.planReady': 'Plan listo{ms} · ejecutando herramientas…',
  'progress.replanning': 'Un paso falló · replanificando…',
  'progress.newPlan': 'Nuevo plan{ms} · ejecutando herramientas…',
  'progress.synthesized': 'Respuesta redactada · preparando el mapa…',
  'progress.runError': 'El run terminó con error',

  'runs.title': 'Ejecuciones',
  'runs.filter': 'Filtrar…',
  'runs.noGoal': '(sin objetivo)',
  'runs.empty': 'Sin ejecuciones',
  'runs.selectPrompt': 'Selecciona una ejecución para ver la traza',
  'runs.execute': 'Ejecutar',
  'runs.showOnMapTitle': 'Resaltar en el mapa los elementos del resultado',
  'runs.answer': 'Respuesta',
  'runs.steps': 'Pasos de ejecución',
  'runs.noSteps': 'Sin pasos',
  'runs.executed': 'Run ejecutado',
  'runs.executeError': 'Error al ejecutar run',

  'agents.title': 'Agentes',
  'agents.new': 'Nuevo agente',
  'agents.edit': 'Editar agente',
  'agents.active': 'Activo',
  'agents.inactive': 'Inactivo',
  'agents.noPrompt': '(sin prompt)',
  'agents.dbSummary': '{dbs} BD · {layers} capas',
  'agents.tools': 'Herramientas',
  'agents.chat': 'Chatear',
  'agents.name': 'Nombre',
  'agents.profile': 'Perfil',
  'agents.allowedTools': 'Herramientas permitidas',
  'agents.toolsNone': 'Ninguna',
  'agents.toolsAll': 'Todas',
  'agents.groupAll': 'todas',
  'agents.groupNone': 'ninguna',
  'agents.saveChanges': 'Guardar cambios',
  'agents.create': 'Crear agente',
  'agents.defaultSystemPrompt': 'Eres un agente espacial analítico.',
  'agents.nameRequired': 'El nombre es requerido',
  'agents.updated': 'Agente actualizado',
  'agents.created': 'Agente creado',
  'agents.saveFirst': 'Guarda el agente primero',
  'agents.confirmDelete': '¿Eliminar agente "{name}"?',
  'agents.deleted': 'Agente eliminado',
  'agents.deleteError': 'Error al eliminar',

  'gis.connections': 'Conexiones GIS',
  'gis.addDb': 'Añadir BD',
  'gis.connectionTitle': 'Conexión {n}',
  'gis.connectionTitleDefault': 'Conexión {n} (principal)',
  'gis.default': 'principal',
  'gis.port': 'Puerto',
  'gis.database': 'Base de datos',
  'gis.schema': 'Esquema',
  'gis.user': 'Usuario',
  'gis.password': 'Contraseña',
  'gis.passwordSaved': '•••••• (guardada; escribe para cambiarla)',
  'gis.hostPlaceholder': 'servidor.example.com',
  'gis.dbPlaceholder': 'mi_bd_gis',
  'gis.noSsl': 'sin SSL',
  'gis.noConnections': 'Sin conexiones GIS — usa el fallback de settings',

  'catalog.title': 'Catálogo de capas GIS',
  'catalog.updatedAt': 'Actualizado: {date}',
  'catalog.inspect': 'Inspeccionar',
  'catalog.inspecting': 'Inspeccionando…',
  'catalog.noConnections': 'Sin conexiones configuradas, usa las capas globales del sistema.',
  'catalog.updated': 'Catálogo actualizado: {count} capas',
  'catalog.inspectError': 'Error al inspeccionar',

  'tools.title': 'Catálogo de herramientas',
  'tools.search': 'Buscar herramienta…',
  'tools.required': 'Requeridos:',
  'tools.params': 'Parámetros:',
  'tools.hideSchema': 'Ocultar',
  'tools.showSchema': 'Ver schema',

  'layers.search': 'Buscar capa…',
  'layers.noGlobalDb': 'No hay BD global configurada. Selecciona un agente con catálogo.',
  'layers.table': 'Tabla:',
  'layers.fields': 'Campos:',

  'map.title': 'Mapa',
  'map.agentLabel': 'Agente:',
  'map.clear': 'Limpiar',
  'map.fit': 'Ajustar',
  'map.add': 'Añadir',
  'map.geojsonPlaceholder': 'Pega GeoJSON aquí…',
  'map.dbLayers': 'Capas BD',
  'map.globalDbSource': 'BD global (settings)',
  'map.noSource': 'Sin fuente configurada',
  'map.selectAgentWithCatalog': 'Selecciona un agente con catálogo de capas.',
  'map.zoomWarning': 'Acerca el mapa (zoom ≥ {zoom}) para ver las capas',
  'map.invalidJson': 'JSON inválido: {detail}',
  'map.featuresAdded': '{count} features añadidas',
  'map.featuresAddedToMap': '{count} features añadidas al mapa',
  'map.geojsonError': 'Error GeoJSON: {detail}',
  'map.noGeometries': 'El resultado no contiene geometrías visualizables (0 features)',

  'feature.result': 'Resultado',
  'feature.source': 'Origen',
  'feature.neighbor': 'Vecino',
  'feature.connection': 'Conexión',

  'basemap.category.orthophoto': 'ORTOFOTO',
  'basemap.category.spainRegions': 'ESPAÑA CCAA',
  'basemap.category.international': 'INTERNACIONAL',
  'basemap.name.googleSatelliteHybrid': 'Google Satélite Hybrid',
  'basemap.name.googleSatellite': 'Google Satélite',
  'basemap.name.ignCadastre': 'IGN Catastro',
  'basemap.name.ignCadastreBw': 'IGN Catastro B/N',
  'basemap.name.pnoaLatest': 'PNOA Máx. Actualidad',
  'basemap.name.osmStandard': 'OSM General',
  'basemap.name.osmBw': 'OSM B/N',
  'basemap.name.osmWorld': 'OSM Mundo',
  'basemap.name.cadastreInspireBuilding': 'Catastro INSPIRE Building',
  'basemap.name.ignAdminUnits': 'IGN Unidades Adm.',
  'basemap.name.cadastreNavarre': 'Catastro Navarra',
  'basemap.name.cadastreAlava': 'Catastro País Vasco - Álava',
  'basemap.name.cadastreGipuzkoa': 'Catastro País Vasco - Guipúzcoa',
  'basemap.name.cadastrePortugal': 'Catastro Portugal',
  'basemap.name.cadastreFrance': 'Catastro Francia',
  'basemap.name.cadastreGermany': 'Catastro Alemania TopoPlus',
};

export const en = {
  'app.tagline': 'GIS agent platform',
  'lang.label': 'Language',

  'common.loading': 'Loading…',
  'common.processing': 'Working…',
  'common.cancel': 'Cancel',
  'common.agent': 'Agent',
  'common.selectAgent': '— Select an agent —',
  'common.globalDbOption': '— Global DB (settings) —',
  'common.showOnMap': 'Show on map',
  'common.layersCount': '{count} layers',
  'common.unknownError': 'unknown error',
  'common.agentNoCatalog': 'This agent has no catalog yet. Use "Inspect" in its settings.',

  'login.username': 'Username',
  'login.password': 'Password',
  'login.submit': 'Sign in',
  'login.invalidCredentials': 'Incorrect username or password',
  'login.connectionError': 'Connection error',

  'nav.chat': 'Chat',
  'nav.runs': 'Runs',
  'nav.agents': 'Agents',
  'nav.tools': 'Tools',
  'nav.layers': 'GIS layers',
  'nav.map': 'Map',
  'nav.logout': 'Sign out',

  'chat.title': 'Chat',
  'chat.empty': 'Ask a question. The map extent (bbox) and zoom are sent along automatically.',
  'chat.inputPlaceholder': 'Ask a question… (Enter to send)',
  'chat.legendTitle': 'Layers',
  'chat.legendLoading': 'loading…',
  'chat.clearResult': 'Clear result',
  'chat.errorCreateRun': 'Could not create the run: {detail}',
  'chat.errorExecute': 'Could not execute the run: {detail}',
  'chat.runFailed': 'The run failed: {error}',
  'chat.noAgentAnswer': '(No answer from the agent)',
  'chat.noAnswer': '(No answer)',

  'progress.planning': 'Planning…',
  'progress.nextStep': 'next step…',
  'progress.planReady': 'Plan ready{ms} · running tools…',
  'progress.replanning': 'A step failed · replanning…',
  'progress.newPlan': 'New plan{ms} · running tools…',
  'progress.synthesized': 'Answer written · preparing the map…',
  'progress.runError': 'The run ended with an error',

  'runs.title': 'Runs',
  'runs.filter': 'Filter…',
  'runs.noGoal': '(no goal)',
  'runs.empty': 'No runs yet',
  'runs.selectPrompt': 'Select a run to see its trace',
  'runs.execute': 'Execute',
  'runs.showOnMapTitle': 'Highlight the result features on the map',
  'runs.answer': 'Answer',
  'runs.steps': 'Execution steps',
  'runs.noSteps': 'No steps',
  'runs.executed': 'Run finished',
  'runs.executeError': 'Could not execute the run',

  'agents.title': 'Agents',
  'agents.new': 'New agent',
  'agents.edit': 'Edit agent',
  'agents.active': 'Active',
  'agents.inactive': 'Inactive',
  'agents.noPrompt': '(no prompt)',
  'agents.dbSummary': '{dbs} DB · {layers} layers',
  'agents.tools': 'Tools',
  'agents.chat': 'Chat',
  'agents.name': 'Name',
  'agents.profile': 'Profile',
  'agents.allowedTools': 'Allowed tools',
  'agents.toolsNone': 'None',
  'agents.toolsAll': 'All',
  'agents.groupAll': 'all',
  'agents.groupNone': 'none',
  'agents.saveChanges': 'Save changes',
  'agents.create': 'Create agent',
  'agents.defaultSystemPrompt': 'You are an analytical spatial agent.',
  'agents.nameRequired': 'A name is required',
  'agents.updated': 'Agent updated',
  'agents.created': 'Agent created',
  'agents.saveFirst': 'Save the agent first',
  'agents.confirmDelete': 'Delete agent "{name}"?',
  'agents.deleted': 'Agent deleted',
  'agents.deleteError': 'Could not delete the agent',

  'gis.connections': 'GIS connections',
  'gis.addDb': 'Add database',
  'gis.connectionTitle': 'Connection {n}',
  'gis.connectionTitleDefault': 'Connection {n} (default)',
  'gis.default': 'default',
  'gis.port': 'Port',
  'gis.database': 'Database',
  'gis.schema': 'Schema',
  'gis.user': 'User',
  'gis.password': 'Password',
  'gis.passwordSaved': '•••••• (saved; type to change it)',
  'gis.hostPlaceholder': 'server.example.com',
  'gis.dbPlaceholder': 'my_gis_db',
  'gis.noSsl': 'no SSL',
  'gis.noConnections': 'No GIS connections — the server settings are used as a fallback',

  'catalog.title': 'GIS layer catalog',
  'catalog.updatedAt': 'Updated: {date}',
  'catalog.inspect': 'Inspect',
  'catalog.inspecting': 'Inspecting…',
  'catalog.noConnections': 'No connections configured; the system-wide layers are used.',
  'catalog.updated': 'Catalog updated: {count} layers',
  'catalog.inspectError': 'Inspection failed',

  'tools.title': 'Tool catalog',
  'tools.search': 'Search tools…',
  'tools.required': 'Required:',
  'tools.params': 'Parameters:',
  'tools.hideSchema': 'Hide',
  'tools.showSchema': 'Show schema',

  'layers.search': 'Search layers…',
  'layers.noGlobalDb': 'No global database is configured. Select an agent that has a catalog.',
  'layers.table': 'Table:',
  'layers.fields': 'Fields:',

  'map.title': 'Map',
  'map.agentLabel': 'Agent:',
  'map.clear': 'Clear',
  'map.fit': 'Fit',
  'map.add': 'Add',
  'map.geojsonPlaceholder': 'Paste GeoJSON here…',
  'map.dbLayers': 'DB layers',
  'map.globalDbSource': 'Global DB (settings)',
  'map.noSource': 'No source configured',
  'map.selectAgentWithCatalog': 'Select an agent that has a layer catalog.',
  'map.zoomWarning': 'Zoom in (zoom ≥ {zoom}) to see the layers',
  'map.invalidJson': 'Invalid JSON: {detail}',
  'map.featuresAdded': '{count} features added',
  'map.featuresAddedToMap': '{count} features added to the map',
  'map.geojsonError': 'GeoJSON error: {detail}',
  'map.noGeometries': 'The result has no geometries to display (0 features)',

  'feature.result': 'Result',
  'feature.source': 'Source',
  'feature.neighbor': 'Neighbor',
  'feature.connection': 'Connection',

  'basemap.category.orthophoto': 'ORTHOPHOTO',
  'basemap.category.spainRegions': 'SPAIN · REGIONS',
  'basemap.category.international': 'INTERNATIONAL',
  'basemap.name.googleSatelliteHybrid': 'Google Satellite Hybrid',
  'basemap.name.googleSatellite': 'Google Satellite',
  'basemap.name.ignCadastre': 'IGN Cadastre',
  'basemap.name.ignCadastreBw': 'IGN Cadastre B&W',
  'basemap.name.pnoaLatest': 'PNOA Latest Imagery',
  'basemap.name.osmStandard': 'OSM Standard',
  'basemap.name.osmBw': 'OSM B&W',
  'basemap.name.osmWorld': 'OSM World',
  'basemap.name.cadastreInspireBuilding': 'Cadastre INSPIRE Buildings',
  'basemap.name.ignAdminUnits': 'IGN Admin. Units',
  'basemap.name.cadastreNavarre': 'Navarre Cadastre',
  'basemap.name.cadastreAlava': 'Basque Country Cadastre - Álava',
  'basemap.name.cadastreGipuzkoa': 'Basque Country Cadastre - Gipuzkoa',
  'basemap.name.cadastrePortugal': 'Portugal Cadastre',
  'basemap.name.cadastreFrance': 'France Cadastre',
  'basemap.name.cadastreGermany': 'Germany Cadastre TopPlus',
};

export const DICTIONARIES = { es, en };

export function isSupportedLang(code) {
  return Object.prototype.hasOwnProperty.call(DICTIONARIES, code);
}

// Stored choice first, then the browser language, then English.
export function detectLang() {
  try {
    const stored = localStorage.getItem(LANG_STORAGE_KEY);
    if (stored && isSupportedLang(stored)) return stored;
  } catch {}
  const nav = ((typeof navigator !== 'undefined' && navigator.language) || '').toLowerCase();
  const match = Object.keys(DICTIONARIES)
    .find(code => code !== FALLBACK_LANG && nav.startsWith(code));
  return match || FALLBACK_LANG;
}

export function persistLang(code) {
  try { localStorage.setItem(LANG_STORAGE_KEY, code); } catch {}
}

export function applyDocumentLang(code) {
  if (typeof document !== 'undefined') document.documentElement.lang = code;
}

// translate('es', 'map.zoomWarning', { zoom: 13 })
export function translate(lang, key, params) {
  let text = DICTIONARIES[lang]?.[key];
  if (text === undefined) text = DICTIONARIES[FALLBACK_LANG][key];
  if (text === undefined) return key;
  if (!params) return text;
  return text.replace(/\{(\w+)\}/g, (m, name) =>
    Object.prototype.hasOwnProperty.call(params, name) ? String(params[name] ?? '') : m);
}

// Fired on window when the UI language changes (detail: language code), for
// widgets that live outside Alpine such as the basemap switcher.
export const LANG_EVENT = 'geoagents:langchange';
