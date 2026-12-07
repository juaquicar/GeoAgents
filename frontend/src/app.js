import maplibregl from 'maplibre-gl';
import { marked } from 'marked';
import DOMPurify from 'dompurify';
import { BASEMAPS, buildBasemapSource, BasemapSwitcherControl } from './basemaps.js';
import { LANGUAGES, LANG_EVENT, detectLang, isSupportedLang, persistLang, applyDocumentLang, translate } from './i18n.js';

// ── ALPINE APP ───────────────────────────────────────────
export function app() {
  return {
    token: localStorage.getItem('ga_token') || '',
    loginForm: { username: '', password: '' },
    loginError: '', loginLoading: false,
    page: 'chat',
    lang: detectLang(),
    languages: LANGUAGES,

    chat: {
      agentId: '', input: '', messages: [], thinking: false, progressText: '', currentRunId: null,
      mapContext: { zoom: 16, bbox: { west: -3.71, south: 40.41, east: -3.70, north: 40.42 } },
    },

    runs: { list: [], selected: null, trace: [], filter: '', loading: false },
    agents: [],
    agentForm: { open: false, data: {}, inspecting: false },
    // Ajustes del LLM (proveedor, clave, modelo) y su prueba
    llm: {
      loaded: false, data: null,
      form: { provider: 'openai', api_key: '', base_url: '', model: '', effort: '' },
      models: [], modelsLoading: false, modelsError: '',
      testing: false, test: null, testedForm: '', saving: false,
      evaluating: false, evals: null,
    },
    toolsList: [], toolSearch: '',
    layersList: [], layerSearch: '', layersAgentId: '',
    hasGlobalGis: false,

    // Standalone map
    mapInstance: null, mapFeatures: [],
    mapGeoJsonInput: '', mapError: '',
    mapZoom: 13,
    mapBbox: { west: -3.71, south: 40.41, east: -3.70, north: 40.42 },
    map3D: false,
    // Capas BD en pestaña Mapa
    mapAgentId: '',
    mapDbLayers: [],
    mapDbLoading: false,
    mapMvtMinZoom: 13,
    mapLayerPanelOpen: true,

    // Chat map
    chatMapInstance: null, chatMapFeatures: [],
    chatMapLegend: [],
    chatMapFetching: false,
    chatMapZoomWarning: false,
    chatMvtMinZoom: 13,
    _chatMvtAgentId: null,
    chatMap3D: false,

    toast: { show: false, message: '', type: 'info', _timer: null },

    // ── INIT ─────────────────────────────────────────────
    async init() {
      applyDocumentLang(this.lang);
      if (this.token) await this.loadAll();
      this.$watch('page', async (v) => {
        if (v === 'chat') { await this.$nextTick(); this.initChatMap(); }
        if (v === 'map')  { await this.$nextTick(); this.initMap(); }
        if (v === 'runs') this.loadRuns();
        if (v === 'agents') this.loadAgents();
        if (v === 'tools') this.loadTools();
        if (v === 'layers') this.loadLayers();
        if (v === 'llm') this.loadLlm();
      });
      this.$watch('chat.agentId', () => {
        if (this._mapReady(this.chatMapInstance)) this.loadChatBaseLayers();
      });
      if (this.token) { await this.$nextTick(); this.initChatMap(); }
    },

    async loadAll() {
      await Promise.all([this.loadAgents(), this.loadTools(), this.loadLayers()]);
    },

    // ── I18N ─────────────────────────────────────────────
    // Lee this.lang, así que Alpine vuelve a pintar al cambiar de idioma.
    t(key, params) { return translate(this.lang, key, params); },
    setLang(code) {
      if (!isSupportedLang(code) || code === this.lang) return;
      this.lang = code;
      persistLang(code);
      applyDocumentLang(code);
      window.dispatchEvent(new CustomEvent(LANG_EVENT, { detail: code }));
    },

    // ── AUTH ─────────────────────────────────────────────
    async login() {
      this.loginLoading = true; this.loginError = '';
      try {
        const r = await fetch('/api/token/', { method:'POST',
          headers:{'Content-Type':'application/json'}, body:JSON.stringify(this.loginForm) });
        if (!r.ok) { this.loginError = this.t('login.invalidCredentials'); return; }
        const d = await r.json();
        this.token = d.token;
        localStorage.setItem('ga_token', d.token);
        await this.loadAll();
        await this.$nextTick(); this.initChatMap();
        this.setPage('chat');
      } catch(e) { this.loginError = this.t('login.connectionError'); }
      finally { this.loginLoading = false; }
    },
    logout() { this.token = ''; localStorage.removeItem('ga_token'); },

    // ── API ──────────────────────────────────────────────
    authHeaders() { return { 'Authorization':`Token ${this.token}`, 'Content-Type':'application/json' }; },
    async api(method, path, body=null) {
      const opts = { method, headers: this.authHeaders() };
      if (body !== null) opts.body = JSON.stringify(body);
      const r = await fetch(path, opts);
      if (r.status === 401) { this.logout(); throw new Error('Unauthorized'); }
      const text = await r.text();
      try { return { ok:r.ok, status:r.status, data: text ? JSON.parse(text) : null }; }
      catch { return { ok:r.ok, status:r.status, data:text }; }
    },
    showToast(message, type='info') {
      clearTimeout(this.toast._timer);
      this.toast = { show:true, message, type, _timer: setTimeout(() => { this.toast.show=false; }, 4000) };
    },
    setPage(p) { this.page = p; },

    // ── MAP HELPERS ──────────────────────────────────────

    // El mapa admite addSource/addLayer desde su evento 'load'. No se usa
    // isStyleLoaded(): es false mientras se descargan teselas, que con capas
    // vectoriales es casi siempre.
    _mapReady(mapInst) { return !!mapInst && !!mapInst._gaLoaded; },

    // Capas sobre las que se identifica: geometrías reales, no halos ni basemap
    _interactiveLayerIds(mapInst) {
      return (mapInst.getStyle()?.layers || [])
        .filter(l => l.id !== 'basemap-layer' && ['fill','line','circle'].includes(l.type) &&
                     !l.id.endsWith('-glow') && !l.id.endsWith('-halo'))
        .map(l => l.id);
    },

    // Features bajo el cursor con una tolerancia de ±6 px (como en aGIS)
    _featuresAt(mapInst, point) {
      const layers = this._interactiveLayerIds(mapInst);
      if (!layers.length) return [];
      const box = [[point.x - 6, point.y - 6], [point.x + 6, point.y + 6]];
      return mapInst.queryRenderedFeatures(box, { layers });
    },

    // Register delegated click + cursor handlers on a map instance (called once per map)
    _registerMapHandlers(mapInst) {
      mapInst.on('click', (e) => {
        const features = this._featuresAt(mapInst, e.point);
        if (!features.length) return;

        const f = features[0];
        const props = f.properties || {};
        const sourceId = f.layer.source;
        let label = '', color = '#6366f1';

        if (sourceId === 'chat-highlight' || sourceId === 'map-highlight') {
          const ft = props._feature_type || 'result';
          label = { result: this.t('feature.result'), source: this.t('feature.source'),
                    neighbor: this.t('feature.neighbor'), connection: this.t('feature.connection') }[ft] || ft;
          color = this._getHighlightColor(ft);
        } else if (sourceId.startsWith('ui-mvt-src-')) {
          label = sourceId.slice('ui-mvt-src-'.length);
          const legend = mapInst === this.chatMapInstance ? this.chatMapLegend : this.mapDbLayers;
          color = legend.find(l => l.name === label)?.color || '#6366f1';
        } else if (sourceId === 'chat-manual' || sourceId === 'map-manual') {
          label = 'Feature';
        }

        // Los atributos vienen de la BD del cliente: siempre escapados.
        const html = Object.entries(props)
          .filter(([k]) => !k.startsWith('_') && !k.endsWith('_geojson'))
          .slice(0, 15)
          .map(([k,v]) => `<b>${this.escapeHtml(String(k))}:</b> ${this.escapeHtml(String(v ?? ''))}`)
          .join('<br>');

        if (html) {
          new maplibregl.Popup({ maxWidth: '280px' })
            .setLngLat(e.lngLat)
            .setHTML(`<div style="font-size:11px;max-height:200px;overflow:auto">` +
              `<b style="color:${color}">${this.escapeHtml(label)}</b><br>${html}</div>`)
            .addTo(mapInst);
        }
      });

      mapInst.on('mousemove', (e) => {
        mapInst.getCanvas().style.cursor = this._featuresAt(mapInst, e.point).length ? 'pointer' : '';
      });
    },

    _getHighlightColor(featureType) {
      return { result:'#f7ff00', source:'#22c55e', neighbor:'#f97316', connection:'#e2e8f0' }[featureType] || '#f7ff00';
    },

    // ── CAPAS VECTORIALES (MVT) ──────────────────────────
    // El servidor decide qué se pinta y cómo: el "bridge" trae, por capa, la
    // plantilla de teselas y las capas de estilo MapLibre ya construidas.
    // Aquí solo se añaden al mapa.

    // Cabecera de autenticación para las teselas de nuestra API
    _mvtTransformRequest() {
      return (url) => url.startsWith(window.location.origin + '/api/')
        ? { url, headers: { 'Authorization': `Token ${this.token}` } }
        : { url };
    },

    async _fetchMvtBridge(agentId) {
      const r = await this.api('GET', `/api/gis/mvt/bridge/?agent_id=${agentId || 0}`);
      return r.ok ? r.data : null;
    },

    _applyMvtBridge(mapInst, bridge) {
      this._clearMapLayersWithPrefix(mapInst, 'ui-mvt-');
      if (!bridge) return;
      // Debajo de resultados y GeoJSON manual, que deben quedar siempre encima
      const beforeId = (mapInst.getStyle()?.layers || [])
        .find(l => l.id !== 'basemap-layer' && !l.id.startsWith('ui-mvt-'))?.id;
      for (const lyr of (bridge.layers || [])) {
        const sourceId = `ui-mvt-src-${lyr.name}`;
        mapInst.addSource(sourceId, {
          type: 'vector',
          tiles: [window.location.origin + lyr.tile_url_template],
          minzoom: bridge.min_zoom, maxzoom: bridge.max_zoom,
        });
        for (const def of (lyr.style_layers || [])) {
          mapInst.addLayer({ ...def, source: sourceId }, beforeId);
        }
      }
    },

    // Remove all MapLibre layers and sources whose IDs start with prefix
    _clearMapLayersWithPrefix(mapInst, prefix) {
      if (!this._mapReady(mapInst)) return;
      const style = mapInst.getStyle();
      const layerIds = (style.layers || []).map(l => l.id).filter(id => id.startsWith(prefix));
      layerIds.forEach(id => { try { mapInst.removeLayer(id); } catch {} });
      const sourceIds = Object.keys(style.sources || {}).filter(id => id.startsWith(prefix));
      sourceIds.forEach(id => { try { mapInst.removeSource(id); } catch {} });
    },

    // Add GeoJSON source + fill/line/circle layers to a map
    _addGeoJsonLayers(mapInst, sourceId, fc, paintFill, paintLine, paintCircle, layoutOverride) {
      if (mapInst.getSource(sourceId)) {
        mapInst.getSource(sourceId).setData(fc);
        ['fill','line','circle'].forEach(t => {
          const lid = `${sourceId}-${t}`;
          if (mapInst.getLayer(lid) && layoutOverride) {
            try { mapInst.setLayoutProperty(lid, 'visibility', layoutOverride.visibility || 'visible'); } catch {}
          }
        });
        return;
      }
      mapInst.addSource(sourceId, { type: 'geojson', data: fc });
      mapInst.addLayer({ id: `${sourceId}-fill`, type: 'fill', source: sourceId,
        filter: ['match', ['geometry-type'], ['Polygon','MultiPolygon'], true, false],
        paint: paintFill, layout: layoutOverride || {} });
      mapInst.addLayer({ id: `${sourceId}-line`, type: 'line', source: sourceId,
        filter: ['match', ['geometry-type'], ['LineString','MultiLineString','Polygon','MultiPolygon'], true, false],
        paint: paintLine, layout: layoutOverride || {} });
      mapInst.addLayer({ id: `${sourceId}-circle`, type: 'circle', source: sourceId,
        filter: ['match', ['geometry-type'], ['Point','MultiPoint'], true, false],
        paint: paintCircle, layout: layoutOverride || {} });
    },

    // Collect all coordinate pairs from a GeoJSON geometry
    _collectCoords(geometry, coords) {
      if (!geometry) return;
      const t = geometry.type;
      if (t === 'Point') { coords.push(geometry.coordinates); }
      else if (t === 'MultiPoint' || t === 'LineString') { geometry.coordinates.forEach(c => coords.push(c)); }
      else if (t === 'MultiLineString' || t === 'Polygon') { geometry.coordinates.forEach(r => r.forEach(c => coords.push(c))); }
      else if (t === 'MultiPolygon') { geometry.coordinates.forEach(p => p.forEach(r => r.forEach(c => coords.push(c)))); }
      else if (t === 'GeometryCollection') { geometry.geometries.forEach(g => this._collectCoords(g, coords)); }
    },

    // Fit map to an array of GeoJSON features
    _fitToFeatures(mapInst, features, padding, maxZoom) {
      if (!features.length) return;
      try {
        const coords = [];
        features.forEach(f => this._collectCoords(f.geometry, coords));
        if (!coords.length) return;
        const lngs = coords.map(c => c[0]), lats = coords.map(c => c[1]);
        mapInst.fitBounds(
          [[Math.min(...lngs), Math.min(...lats)], [Math.max(...lngs), Math.max(...lats)]],
          { padding: padding || 40, maxZoom: maxZoom || 19, duration: 600 }
        );
      } catch {}
    },

    // Run fn when map style is ready (handles async load)
    _runWhenMapReady(mapInst, fn) {
      if (!mapInst) return;
      if (this._mapReady(mapInst)) { fn(); return; }
      mapInst.once('load', fn);
    },

    // ── CHAT MAP ─────────────────────────────────────────
    initChatMap() {
      if (this.chatMapInstance) { this.chatMapInstance.resize(); return; }
      const el = document.getElementById('chat-map');
      if (!el) return;

      this.chatMapInstance = new maplibregl.Map({
        container: 'chat-map',
        transformRequest: this._mvtTransformRequest(),
        style: { version: 8, sources: {}, layers: [] },
        center: [-3.703, 40.416],
        zoom: 16,
        pitchWithRotate: true,
        attributionControl: false,
      });

      this.chatMapInstance.on('load', () => {
        this.chatMapInstance._gaLoaded = true;
        this.chatMapInstance.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-right');
        this.chatMapInstance.addControl(new BasemapSwitcherControl(this.lang), 'top-right');
        this._registerMapHandlers(this.chatMapInstance);

        const updateCtx = () => {
          const b = this.chatMapInstance.getBounds();
          this.chat.mapContext = {
            zoom: Math.round(this.chatMapInstance.getZoom()),
            bbox: { west: +b.getWest().toFixed(6), south: +b.getSouth().toFixed(6),
                    east: +b.getEast().toFixed(6), north: +b.getNorth().toFixed(6) },
          };
          // Las teselas se piden solas al mover el mapa; solo se actualiza el aviso de zoom
          this._updateChatZoomWarning();
        };
        this.chatMapInstance.on('moveend', updateCtx);
        this.chatMapInstance.on('zoomend', updateCtx);
        updateCtx();
        this.loadChatBaseLayers();
      });
    },

    // Limpia SOLO el highlight de resultado
    clearChatHighlight() {
      this._clearMapLayersWithPrefix(this.chatMapInstance, 'chat-highlight');
    },

    _updateChatZoomWarning() {
      const mapInst = this.chatMapInstance;
      this.chatMapZoomWarning = !!mapInst && this.chatMapLegend.length > 0 &&
        mapInst.getZoom() < this.chatMvtMinZoom;
    },

    // Añade al mapa del chat las capas del catálogo del agente como teselas
    // vectoriales. Se hace una vez por agente, no en cada movimiento del mapa.
    async loadChatBaseLayers() {
      const mapInst = this.chatMapInstance;
      if (!this._mapReady(mapInst)) return;

      const agentId = this.chat.agentId ? parseInt(this.chat.agentId) : null;
      if (agentId === this._chatMvtAgentId) { this._updateChatZoomWarning(); return; }
      this._chatMvtAgentId = agentId;

      this._clearMapLayersWithPrefix(mapInst, 'ui-mvt-');
      this.chatMapLegend = [];
      this.chatMapZoomWarning = false;
      if (!agentId) return;

      this.chatMapFetching = true;
      const bridge = await this._fetchMvtBridge(agentId);
      if (this._chatMvtAgentId !== agentId) return;   // cambió de agente mientras tanto
      this.chatMapFetching = false;
      if (!bridge) { this._chatMvtAgentId = null; return; }

      this._applyMvtBridge(mapInst, bridge);
      this.chatMvtMinZoom = bridge.min_zoom;
      this.chatMapLegend = (bridge.layers || []).map(l => ({ name: l.name, color: l.color }));
      this._updateChatZoomWarning();
    },

    // ── CHAT ─────────────────────────────────────────────
    async sendChat() {
      const goal = this.chat.input.trim();
      if (!goal || !this.chat.agentId || this.chat.thinking) return;
      this.chat.messages.push({ role:'user', content:goal });
      this.chat.input = ''; this.chat.thinking = true; this.chat.progressText = this.t('progress.planning');
      this.scrollChat();

      try {
        const payload = {
          agent: parseInt(this.chat.agentId),
          input_json: { goal, map_context: { ...this.chat.mapContext }, language: this.lang },
        };
        const create = await this.api('POST', '/api/runs/', payload);
        if (!create.ok) {
          this.chat.messages.push({ role:'agent', content: this.t('chat.errorCreateRun', { detail: JSON.stringify(create.data) }) });
          return;
        }
        const runId = create.data.id;
        this.chat.currentRunId = runId;
        const exec = await this._executeRunLive(runId, step => {
          this.chat.progressText = this._progressLabel(step); this.scrollChat();
        });
        if (!exec.ok) {
          this.chat.messages.push({ role:'agent', content: this.t('chat.errorExecute', { detail: JSON.stringify(exec.data) }) });
          return;
        }
        const run = exec.data;
        const answer = run.final_text || run.output_json?.final_text || run.output_json?.answer || run.output_json?.summary
          || (run.status === 'failed' ? this.t('chat.runFailed', { error: run.error || this.t('common.unknownError') }) : this.t('chat.noAgentAnswer'));
        const stepsResp = await this.api('GET', `/api/runs/${runId}/steps/`);
        const steps = stepsResp.ok ? (stepsResp.data?.results || stepsResp.data || []) : [];
        // Lo que se resalta lo decide el backend (capa + ids de los resultados).
        const geoR = await this.api('GET', `/api/runs/${runId}/geojson/`);
        const mapFeatures = geoR.ok ? (geoR.data.features || []) : [];
        const hasMapResult = mapFeatures.length > 0;
        this.chat.messages.push({ role:'agent', content: answer || this.t('chat.noAnswer'), runId, steps: steps.slice(0,10), hasMapResult });
        if (this.page === 'runs') this.loadRuns();
        if (hasMapResult) this.addFinalGeoJsonToMap(mapFeatures, 'chat');
      } catch(e) {
        this.chat.messages.push({ role:'agent', content:`Error: ${e.message}` });
      } finally {
        this.chat.thinking = false; this.chat.progressText = ''; this.scrollChat();
      }
    },

    scrollChat() {
      this.$nextTick(() => { const el = document.getElementById('chat-messages'); if(el) el.scrollTop = el.scrollHeight; });
    },

    async chatShowOnMap(runId) {
      const r = await this.api('GET', `/api/runs/${runId}/geojson/`);
      if (r.ok && r.data.features?.length > 0) {
        this.addFinalGeoJsonToMap(r.data.features, 'chat');
      } else if (!r.ok) {
        this.showToast(this.t('map.geojsonError', { detail: r.data?.error || JSON.stringify(r.data) }), 'error');
      } else {
        this.showToast(this.t('map.noGeometries'), 'error');
      }
    },

    extractAndAddGeoJsonFromSteps(steps, target='map') {
      const features = [];
      for (const step of steps) {
        const data = (step.output_json?.data) || step.output_json || {};
        if (data?.items) {
          for (const item of data.items) {
            for (const key of ['geom_geojson','intersection_geojson','geometry']) {
              if (item[key]) {
                try { features.push({ type:'Feature', geometry: typeof item[key]==='string' ? JSON.parse(item[key]) : item[key], properties:{...item} }); }
                catch {}
              }
            }
          }
        }
      }
      if (features.length > 0) {
        this.addFeaturesToMapTarget(features, target);
        this.showToast(this.t('map.featuresAddedToMap', { count: features.length }));
      }
    },

    addFeaturesToMapTarget(features, target) {
      const mapInst = target === 'chat' ? this.chatMapInstance : this.mapInstance;
      if (!this._mapReady(mapInst)) return;

      const sourceId = target === 'chat' ? 'chat-manual' : 'map-manual';
      const featArr = target === 'chat' ? this.chatMapFeatures : this.mapFeatures;
      featArr.push(...features);

      const fc = { type: 'FeatureCollection', features: featArr };
      const color = '#6366f1';

      this._addGeoJsonLayers(
        mapInst, sourceId, fc,
        { 'fill-color': color, 'fill-opacity': 0.3 },
        { 'line-color': color, 'line-width': 2 },
        { 'circle-color': color, 'circle-radius': 6, 'circle-opacity': 0.8 }
      );
      this._fitToFeatures(mapInst, features, 20, 18);
    },

    // ── RUNS ─────────────────────────────────────────────
    async loadRuns() {
      this.runs.loading = true;
      try {
        const r = await this.api('GET', '/api/runs/?ordering=-created_at&limit=100');
        if (r.ok) this.runs.list = r.data?.results || r.data || [];
      } finally { this.runs.loading = false; }
    },
    get filteredRuns() {
      const q = this.runs.filter.toLowerCase();
      if (!q) return this.runs.list;
      return this.runs.list.filter(r =>
        (r.id+'').includes(q) || (r.status||'').includes(q) || (r.input_json?.goal||'').toLowerCase().includes(q)
      );
    },
    async selectRun(run) {
      this.runs.selected = run; this.runs.trace = [];
      const r = await this.api('GET', `/api/runs/${run.id}/steps/`);
      if (r.ok) this.runs.trace = (r.data?.results || r.data || []).map(s => ({...s, _open:false}));
      const rd = await this.api('GET', `/api/runs/${run.id}/`);
      if (rd.ok) this.runs.selected = rd.data;
    },
    // Lanza el run en segundo plano y sondea su avance hasta que termina.
    // Devuelve la respuesta de GET /api/runs/{id}/ (o la del error).
    async _executeRunLive(runId, onStep) {
      const start = await this.api('POST', `/api/runs/${runId}/execute/?async=true`);
      if (!start.ok) return start;
      let after = 0, failures = 0;
      for (;;) {
        await new Promise(resolve => setTimeout(resolve, 600));
        const p = await this.api('GET', `/api/runs/${runId}/progress/?after=${after}`);
        if (!p.ok) {
          if (++failures >= 5) return p;
          continue;
        }
        failures = 0;
        after = p.data.last_idx;
        if (onStep) (p.data.steps || []).forEach(onStep);
        if (p.data.done) break;
      }
      return await this.api('GET', `/api/runs/${runId}/`);
    },
    // Texto del indicador de progreso tras registrarse un paso.
    _progressLabel(step) {
      const ms = step.latency_ms ? ` (${step.latency_ms} ms)` : '';
      if (step.kind === 'tool') {
        const mark = step.reused ? '↺' : (step.ok ? '✓' : '✗');
        return `${mark} ${step.name}${ms} · ${this.t('progress.nextStep')}`;
      }
      if (step.name === 'run.start') return this.t('progress.planning');
      if (step.name === 'llm.plan') return this.t('progress.planReady', { ms });
      if (step.name === 'llm.replan.request') return this.t('progress.replanning');
      if (step.name === 'llm.replan') return this.t('progress.newPlan', { ms });
      if (step.name === 'llm.synthesize') return this.t('progress.synthesized');
      if (step.kind === 'error') return this.t('progress.runError');
      return this.chat.progressText || this.t('common.processing');
    },
    async executeRun(id) {
      const r = await this._executeRunLive(id);
      if (r.ok) { await this.selectRun(r.data); this.showToast(this.t('runs.executed')); }
      else this.showToast(this.t('runs.executeError'), 'error');
    },
    async showRunOnMap(run) {
      this.setPage('map');
      await this.$nextTick();
      // La primera vez el mapa aún no existe: sin esto no habría dónde pintar.
      this.initMap();
      const doShow = async () => {
        const r = await this.api('GET', `/api/runs/${run.id}/geojson/`);
        if (r.ok && r.data.features?.length > 0) {
          this.addFinalGeoJsonToMap(r.data.features, 'map');
        } else {
          this.extractAndAddGeoJsonFromSteps(this.runs.trace, 'map');
        }
      };
      this._runWhenMapReady(this.mapInstance, doShow);
    },

    // Render features con estilos data-driven por _feature_type
    addFinalGeoJsonToMap(features, target) {
      const mapInst = target === 'chat' ? this.chatMapInstance : this.mapInstance;
      if (!this._mapReady(mapInst)) return;

      const sourceId = target === 'chat' ? 'chat-highlight' : 'map-highlight';
      const featArr  = target === 'chat' ? this.chatMapFeatures : this.mapFeatures;

      // Eliminar highlight anterior sin tocar las capas de fondo
      this._clearMapLayersWithPrefix(mapInst, sourceId);

      // Resaltado al estilo aGIS: cada geometría con su halo debajo.
      // 7 capas: relleno, contorno (halo + trazo), línea (halo + trazo), punto (halo + marca).
      const fc = { type: 'FeatureCollection', features };
      const byType = (result, source, neighbor, connection, fallback) => ['match', ['get', '_feature_type'],
        'result', result, 'source', source, 'neighbor', neighbor, 'connection', connection, fallback];
      const ftColor = byType('#f7ff00', '#22c55e', '#f97316', '#e2e8f0', '#f7ff00');
      const isPolygon = ['match', ['geometry-type'], ['Polygon','MultiPolygon'], true, false];
      const isLine    = ['match', ['geometry-type'], ['LineString','MultiLineString'], true, false];
      const isPoint   = ['match', ['geometry-type'], ['Point','MultiPoint'], true, false];
      const round = { 'line-join': 'round', 'line-cap': 'round' };

      mapInst.addSource(sourceId, { type: 'geojson', data: fc });
      const add = (suffix, type, filter, paint, layout) =>
        mapInst.addLayer({ id: `${sourceId}-${suffix}`, type, source: sourceId, filter, paint, layout: layout || {} });

      add('fill', 'fill', isPolygon,
        { 'fill-color': ftColor, 'fill-opacity': byType(0.36, 0.3, 0.3, 0, 0.36) });
      add('outline-glow', 'line', isPolygon,
        { 'line-color': ftColor, 'line-width': 12, 'line-blur': 6, 'line-opacity': 0.58 }, round);
      add('outline-solid', 'line', isPolygon,
        { 'line-color': ftColor, 'line-width': 3 }, round);
      add('line-glow', 'line', isLine,
        { 'line-color': ftColor, 'line-width': byType(16, 12, 12, 0, 16), 'line-blur': 6,
          'line-opacity': byType(0.58, 0.45, 0.45, 0, 0.58) }, round);
      add('line', 'line', isLine,
        { 'line-color': ftColor, 'line-width': byType(6, 4, 4, 2, 6) }, round);
      add('halo', 'circle', isPoint,
        { 'circle-color': ftColor, 'circle-radius': 16, 'circle-blur': 0.6, 'circle-opacity': 0.5 });
      add('circle', 'circle', isPoint,
        { 'circle-color': ftColor, 'circle-radius': 7,
          'circle-stroke-color': '#1e293b', 'circle-stroke-width': 2 });

      featArr.push(...features);
      this._fitToFeatures(mapInst, features, 40, 19);
    },

    openTrace(runId) {
      const run = this.runs.list.find(r => r.id === runId);
      if (run) { this.selectRun(run); this.setPage('runs'); }
    },

    // ── AGENTS ───────────────────────────────────────────
    async loadAgents() {
      const r = await this.api('GET', '/api/agents/');
      if (r.ok) this.agents = r.data?.results || r.data || [];
    },
    openAgentForm(agent) {
      this.agentForm.data = agent
        ? { ...agent, tool_allowlist: [...(agent.tool_allowlist||[])],
            gis_db_connections: JSON.parse(JSON.stringify(agent.gis_db_connections || [])) }
        : { name:'', system_prompt: this.t('agents.defaultSystemPrompt'),
            profile:'investigate', llm_model:'', is_active:true, tool_allowlist:[], gis_db_connections:[] };
      if (!this.llm.loaded) this.loadLlm();   // modelo global, para el campo de modelo del agente
      this.agentForm.inspecting = false;
      this.agentForm.open = true;
    },
    get allToolNames() { return this.toolsList.map(t => t.name).sort(); },
    toggleTool(name) {
      const list = this.agentForm.data.tool_allowlist || [];
      const idx = list.indexOf(name);
      idx >= 0 ? list.splice(idx,1) : list.push(name);
      this.agentForm.data.tool_allowlist = [...list];
    },
    selectAllTools() { this.agentForm.data.tool_allowlist = [...this.allToolNames]; },
    get toolGroups() {
      const groups = {};
      for (const name of this.allToolNames) {
        const prefix = name.includes('.') ? name.split('.')[0] : 'other';
        if (!groups[prefix]) groups[prefix] = { prefix, tools: [] };
        groups[prefix].tools.push(name);
      }
      return Object.values(groups).sort((a, b) => a.prefix.localeCompare(b.prefix));
    },
    selectGroupTools(tools) {
      const list = new Set(this.agentForm.data.tool_allowlist || []);
      tools.forEach(t => list.add(t));
      this.agentForm.data.tool_allowlist = [...list];
    },
    deselectGroupTools(tools) {
      const set = new Set(tools);
      this.agentForm.data.tool_allowlist = (this.agentForm.data.tool_allowlist || []).filter(t => !set.has(t));
    },
    async saveAgent() {
      const d = this.agentForm.data;
      if (!d.name) { this.showToast(this.t('agents.nameRequired'), 'error'); return; }
      const conns = d.gis_db_connections || [];
      const empty = conns.find(c => c._probe?.ok && this.gisSelectedCount(c) === 0);
      if (empty) { this.showToast(this.t('gis.selectSomeLayer', { alias: empty.alias }), 'error'); return; }
      const payload = { ...d, gis_db_connections: conns.map(c => this._gisConnectionPayload(c)) };
      const r = await this.api(d.id?'PATCH':'POST', d.id?`/api/agents/${d.id}/`:'/api/agents/', payload);
      if (r.ok) {
        // El estado de la prueba (esquemas y selección) sigue en pantalla tras guardar.
        const uiState = Object.fromEntries(conns.map(c => [c.alias, { _probe: c._probe, _sel: c._sel }]));
        Object.assign(this.agentForm.data, r.data);
        (this.agentForm.data.gis_db_connections || []).forEach(c => Object.assign(c, uiState[c.alias] || {}));
        await this.loadAgents();
        if (!d.id) this.agentForm.open = false;
        this.showToast(d.id ? this.t('agents.updated') : this.t('agents.created'));
        if (r.data.inspect_error) this.showToast(`Inspect: ${r.data.inspect_error}`, 'error');
      } else {
        this.showToast(`Error: ${JSON.stringify(r.data)}`,'error');
      }
    },

    // ── GIS connections ──────────────────────────────────
    addGisConnection() {
      if (!this.agentForm.data.gis_db_connections) this.agentForm.data.gis_db_connections = [];
      const isFirst = this.agentForm.data.gis_db_connections.length === 0;
      this.agentForm.data.gis_db_connections.push({
        alias: isFirst ? 'main' : `bd${this.agentForm.data.gis_db_connections.length + 1}`,
        host: '', port: 5432, db_name: '', user: '', password: '',
        schema: 'public', schemas: [], tables: [], sslmode: '', is_default: isFirst,
      });
    },

    // Prueba la conexión y trae sus esquemas y tablas con geometría.
    async testGisConnection(conn) {
      conn._probe = { loading: true };
      let r;
      try {
        r = await this.api('POST', '/api/gis/connections/test/', {
          connection: this._gisConnectionPayload(conn, false),
          agent_id: this.agentForm.data.id || null,
        });
      } catch (e) { conn._probe = { ok: false, error: String(e.message || e) }; return; }
      if (!r.ok || !r.data?.ok) {
        conn._probe = { ok: false, error: r.data?.error || this.t('common.unknownError') };
        return;
      }
      const schemas = r.data.schemas || [];
      const all = schemas.flatMap(sc => sc.tables.map(tb => `${sc.name}.${tb.name}`));
      // Selección inicial: la guardada; si no hay, el esquema de la conexión
      // (o todo, si ese esquema no tiene capas).
      let chosen;
      if ((conn.tables || []).length) chosen = conn.tables.filter(k => all.includes(k));
      else {
        const wanted = (conn.schemas || []).length ? conn.schemas : [conn.schema || 'public'];
        chosen = all.filter(k => wanted.includes(k.split('.')[0]));
        if (!chosen.length && !(conn.schemas || []).length) chosen = all;
      }
      conn._sel = Object.fromEntries(chosen.map(k => [k, true]));
      const open = Object.fromEntries(schemas.map(sc => [sc.name, schemas.length === 1]));
      conn._probe = { ok: true, ...r.data, open };
    },
    gisSchemaKeys(schema) { return schema.tables.map(tb => `${schema.name}.${tb.name}`); },
    gisSchemaSelected(conn, schema) {
      return this.gisSchemaKeys(schema).filter(k => conn._sel?.[k]).length;
    },
    toggleGisSchema(conn, schema) {
      const keys = this.gisSchemaKeys(schema);
      const value = this.gisSchemaSelected(conn, schema) < keys.length;
      conn._sel = { ...(conn._sel || {}), ...Object.fromEntries(keys.map(k => [k, value])) };
    },
    toggleGisTable(conn, key) { conn._sel = { ...(conn._sel || {}), [key]: !conn._sel?.[key] }; },
    setGisSelection(conn, value) {
      const keys = (conn._probe?.schemas || []).flatMap(sc => this.gisSchemaKeys(sc));
      conn._sel = Object.fromEntries(keys.map(k => [k, value]));
    },
    gisSelectedCount(conn) { return Object.values(conn._sel || {}).filter(Boolean).length; },
    // Resumen de lo guardado en una conexión que aún no se ha probado en esta sesión.
    gisSavedSelection(conn) {
      const schemas = (conn.schemas || []).length ? conn.schemas : [conn.schema || 'public'];
      const layers = (conn.tables || []).length
        ? this.t('gis.layersSelected', { count: conn.tables.length })
        : this.t('gis.allLayers');
      return `${schemas.join(', ')} · ${layers}`;
    },
    // Lo que se envía de una conexión: sin el estado del formulario y, si se
    // probó, con los esquemas y capas elegidos. `tables` vacío = todas las
    // capas de esos esquemas (así las tablas nuevas entran solas).
    _gisConnectionPayload(conn, withSelection = true) {
      const out = Object.fromEntries(Object.entries(conn).filter(([k]) => !k.startsWith('_')));
      if (!withSelection || !conn._probe?.ok) return out;
      const schemas = [], tables = [];
      let partial = false;
      for (const sc of conn._probe.schemas || []) {
        const keys = this.gisSchemaKeys(sc);
        const picked = keys.filter(k => conn._sel?.[k]);
        if (!picked.length) continue;
        schemas.push(sc.name);
        tables.push(...picked);
        if (picked.length < keys.length) partial = true;
      }
      out.schemas = schemas;
      out.tables = partial ? tables : [];
      if (schemas.length) out.schema = schemas[0];
      return out;
    },
    geomKindIcon(kind) { return kind === 'line' ? '〰' : kind === 'polygon' ? '▭' : '●'; },
    removeGisConnection(idx) {
      const conns = this.agentForm.data.gis_db_connections;
      const wasDefault = conns[idx]?.is_default;
      conns.splice(idx, 1);
      if (wasDefault && conns.length > 0) conns[0].is_default = true;
    },
    setDefaultGisConnection(idx) {
      const conns = this.agentForm.data.gis_db_connections || [];
      conns.forEach((c, i) => { c.is_default = (i === idx); });
    },
    async inspectAgentGis() {
      const id = this.agentForm.data.id;
      if (!id) { this.showToast(this.t('agents.saveFirst'), 'error'); return; }
      this.agentForm.inspecting = true;
      try {
        const r = await this.api('POST', `/api/agents/${id}/inspect/`);
        if (r.ok) {
          Object.assign(this.agentForm.data, r.data);
          await this.loadAgents();
          this.showToast(this.t('catalog.updated', { count: r.data.gis_layers_count }));
        } else {
          this.showToast(r.data?.error || this.t('catalog.inspectError'), 'error');
        }
      } finally { this.agentForm.inspecting = false; }
    },
    async deleteAgent(agent) {
      if (!confirm(this.t('agents.confirmDelete', { name: agent.name }))) return;
      const r = await this.api('DELETE', `/api/agents/${agent.id}/`);
      if (r.ok || r.status===204) { await this.loadAgents(); this.showToast(this.t('agents.deleted')); }
      else this.showToast(this.t('agents.deleteError'), 'error');
    },

    // ── LLM ──────────────────────────────────────────────
    async loadLlm() {
      const r = await this.api('GET', '/api/llm/settings/');
      if (!r.ok) return;
      this.llm.data = r.data;
      this.llm.form = {
        provider: r.data.provider, api_key: '', base_url: r.data.base_url || '',
        model: r.data.model || '', effort: r.data.effort || '',
      };
      this.llm.models = []; this.llm.modelsError = ''; this.llm.test = null; this.llm.testedForm = '';
      this.llm.evals = null;
      this.llm.loaded = true;
    },
    get llmProvider() {
      return (this.llm.data?.providers || []).find(p => p.id === this.llm.form.provider) || {};
    },
    // Hay clave utilizable sin escribir una: la guardada (mismo proveedor) o la del entorno.
    get llmHasUsableKey() {
      const d = this.llm.data || {};
      return (d.has_api_key && d.provider === this.llm.form.provider) || !!this.llmProvider.has_env_key;
    },
    get llmKeyHint() {
      const d = this.llm.data || {};
      if (d.has_api_key && d.provider === this.llm.form.provider) return this.t('llm.keySaved');
      if (this.llmProvider.has_env_key) return this.t('llm.keyFromEnv', { name: this.llmProvider.key_setting });
      return this.t('llm.keyRequired');
    },
    get llmCanCall() {
      const f = this.llm.form;
      if (!this.llm.data?.can_manage) return false;
      if (this.llmProvider.needs_base_url && !f.base_url.trim()) return false;
      return !!f.api_key.trim() || this.llmHasUsableKey;
    },
    selectLlmProvider(id) {
      if (this.llm.form.provider === id) return;
      const saved = this.llm.data || {};
      const same = saved.provider === id;
      this.llm.form = {
        provider: id, api_key: '', base_url: same ? (saved.base_url || '') : '',
        model: same ? (saved.model || '') : '', effort: same ? (saved.effort || '') : '',
      };
      this.llm.models = []; this.llm.modelsError = ''; this.llm.test = null; this.llm.evals = null;
    },
    async loadLlmModels() {
      this.llm.modelsLoading = true; this.llm.modelsError = '';
      try {
        const r = await this.api('POST', '/api/llm/models/', this.llm.form);
        if (r.ok && r.data?.ok) {
          this.llm.models = r.data.models || [];
          if (!this.llm.models.length) this.llm.modelsError = this.t('llm.noModels');
        } else {
          this.llm.models = [];
          this.llm.modelsError = r.data?.error || r.data?.detail || this.t('common.unknownError');
        }
      } finally { this.llm.modelsLoading = false; }
    },
    async testLlm() {
      this.llm.testing = true; this.llm.test = null;
      const tested = JSON.stringify(this.llm.form);
      try {
        const r = await this.api('POST', '/api/llm/test/', this.llm.form);
        this.llm.test = r.ok ? r.data : { ok: false, error: r.data?.detail || r.data?.error || `HTTP ${r.status}` };
        if (this.llm.test.ok) this.llm.testedForm = tested;
      } catch (e) { this.llm.test = { ok: false, error: String(e.message || e) }; }
      finally { this.llm.testing = false; }
    },
    // Pasa la suite del planner con la configuración del formulario.
    async runLlmEvals() {
      if (!confirm(this.t('llm.evalsConfirm'))) return;
      this.llm.evaluating = true; this.llm.evals = null;
      try {
        const r = await this.api('POST', '/api/llm/evals/', this.llm.form);
        this.llm.evals = r.ok ? r.data : { ok: false, error: r.data?.detail || r.data?.error || `HTTP ${r.status}` };
      } catch (e) { this.llm.evals = { ok: false, error: String(e.message || e) }; }
      finally { this.llm.evaluating = false; }
    },
    async saveLlm() {
      if (this.llm.testedForm !== JSON.stringify(this.llm.form) && !confirm(this.t('llm.saveUntested'))) return;
      this.llm.saving = true;
      try {
        const r = await this.api('PUT', '/api/llm/settings/', this.llm.form);
        if (r.ok) {
          const test = this.llm.test;
          this.llm.data = r.data;
          this.llm.form.api_key = '';
          this.llm.test = test; this.llm.testedForm = JSON.stringify(this.llm.form);
          this.showToast(this.t('llm.saved'));
        } else this.showToast(r.data?.error || r.data?.detail || this.t('common.unknownError'), 'error');
      } finally { this.llm.saving = false; }
    },
    async resetLlm() {
      if (!confirm(this.t('llm.confirmReset'))) return;
      const r = await this.api('DELETE', '/api/llm/settings/');
      if (r.ok) { await this.loadLlm(); this.showToast(this.t('llm.resetDone')); }
    },

    // ── TOOLS ────────────────────────────────────────────
    async loadTools() {
      const r = await this.api('GET', '/api/tools/');
      if (r.ok) this.toolsList = (r.data||[]).map(t => ({...t, _showSchema:false}));
    },
    get filteredTools() {
      const q = this.toolSearch.toLowerCase();
      if (!q) return this.toolsList;
      return this.toolsList.filter(t => t.name.toLowerCase().includes(q)||(t.description||'').toLowerCase().includes(q));
    },

    // ── LAYERS ───────────────────────────────────────────
    async loadLayers() {
      const r = await this.api('GET', '/api/gis/layers/');
      if (r.ok) { this.layersList = r.data || []; this.hasGlobalGis = this.layersList.length > 0; }
    },
    get activeLayersCatalog() {
      if (this.layersAgentId) {
        const agent = this.agents.find(a => a.id == this.layersAgentId);
        return agent ? (agent.gis_layers_catalog || []) : [];
      }
      return this.hasGlobalGis ? this.layersList : [];
    },
    get filteredLayers() {
      const q = this.layerSearch.toLowerCase();
      if (!q) return this.activeLayersCatalog;
      return this.activeLayersCatalog.filter(l => l.name.toLowerCase().includes(q)||(l.table||'').toLowerCase().includes(q));
    },

    // ── MAP (standalone) ─────────────────────────────────
    initMap() {
      if (this.mapInstance) { this.mapInstance.resize(); return; }

      this.mapInstance = new maplibregl.Map({
        container: 'map',
        transformRequest: this._mvtTransformRequest(),
        style: { version: 8, sources: {}, layers: [] },
        center: [-3.703, 40.416],
        zoom: 13,
        pitchWithRotate: true,
        attributionControl: false,
      });

      this.mapInstance.on('load', () => {
        this.mapInstance._gaLoaded = true;
        // Si el contenedor aún no tenía tamaño al crear el mapa (la página
        // se estaba mostrando), el lienzo se queda en 400x300.
        this.mapInstance.resize();
        this.mapInstance.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-right');
        this.mapInstance.addControl(new BasemapSwitcherControl(this.lang), 'top-right');
        this._registerMapHandlers(this.mapInstance);
        this.onMapAgentChange();

        const updateMapCtx = () => {
          const b = this.mapInstance.getBounds();
          this.mapZoom = this.mapInstance.getZoom();
          this.mapBbox = {
            west: +b.getWest().toFixed(6), south: +b.getSouth().toFixed(6),
            east: +b.getEast().toFixed(6), north: +b.getNorth().toFixed(6),
          };
        };
        this.mapInstance.on('moveend', updateMapCtx);
        this.mapInstance.on('zoomend', updateMapCtx);
      });
    },

    // Carga las capas del agente (o del catálogo global) como teselas vectoriales
    async onMapAgentChange() {
      const mapInst = this.mapInstance;
      this.mapDbLayers = [];
      if (!this._mapReady(mapInst)) return;

      const reqId = (this._mapMvtReq = (this._mapMvtReq || 0) + 1);
      this._clearMapLayersWithPrefix(mapInst, 'ui-mvt-');

      const agentId = this.mapAgentId ? parseInt(this.mapAgentId) : 0;
      if (!agentId && !this.hasGlobalGis) return;

      this.mapDbLoading = true;
      const bridge = await this._fetchMvtBridge(agentId);
      if (reqId !== this._mapMvtReq) return;   // cambió de agente mientras tanto
      this.mapDbLoading = false;
      if (!bridge) return;

      this._applyMvtBridge(mapInst, bridge);
      this.mapMvtMinZoom = bridge.min_zoom;
      this.mapDbLayers = (bridge.layers || []).map(l => ({
        name: l.name, color: l.color, visible: true,
        styleIds: (l.style_layers || []).map(d => d.id),
      }));
    },

    toggleMapDbLayerVisibility(layerName) {
      const entry = this.mapDbLayers.find(l => l.name === layerName);
      if (!entry || !this._mapReady(this.mapInstance)) return;
      entry.visible = !entry.visible;
      const vis = entry.visible ? 'visible' : 'none';
      entry.styleIds.forEach(id => {
        if (this.mapInstance.getLayer(id)) {
          try { this.mapInstance.setLayoutProperty(id, 'visibility', vis); } catch {}
        }
      });
    },

    addGeoJsonToMap() {
      this.mapError = '';
      try {
        const geojson = JSON.parse(this.mapGeoJsonInput.trim());
        const features = geojson.type==='FeatureCollection' ? geojson.features :
          geojson.type==='Feature' ? [geojson] : [{type:'Feature',geometry:geojson,properties:{}}];
        this.addFeaturesToMapTarget(features, 'map');
        this.mapGeoJsonInput = '';
        this.showToast(this.t('map.featuresAdded', { count: features.length }));
      } catch(e) { this.mapError = this.t('map.invalidJson', { detail: e.message }); }
    },

    fitMapToFeatures() {
      if (this.mapInstance && this.mapFeatures.length > 0) {
        this._fitToFeatures(this.mapInstance, this.mapFeatures, 20);
      }
    },

    clearMapFeatures() {
      this.mapFeatures = [];
      if (!this._mapReady(this.mapInstance)) return;
      this._clearMapLayersWithPrefix(this.mapInstance, 'map-manual');
      this._clearMapLayersWithPrefix(this.mapInstance, 'map-highlight');
    },

    // ── 3D TOGGLES ───────────────────────────────────────
    toggleChatMap3D() {
      this.chatMap3D = !this.chatMap3D;
      this.chatMapInstance?.easeTo({ pitch: this.chatMap3D ? 45 : 0, duration: 600 });
    },
    toggleMap3D() {
      this.map3D = !this.map3D;
      this.mapInstance?.easeTo({ pitch: this.map3D ? 45 : 0, duration: 600 });
    },

    // ── HELPERS ──────────────────────────────────────────
    formatDate(d) { if(!d)return''; return new Date(d).toLocaleString(this.lang,{dateStyle:'short',timeStyle:'short'}); },
    statusClass(s) {
      return ({pending:'bg-slate-700 text-slate-300',running:'bg-blue-900 text-blue-300',
               completed:'bg-green-900 text-green-300',failed:'bg-red-900 text-red-300'})[s]||'bg-slate-700 text-slate-300';
    },
    stepIcon(kind) { return ({tool:'🔧',plan:'📋',verify:'✅',replan:'🔄',synthesize:'✍️',llm:'🤖'})[kind]||'•'; },
    stepBadgeClass(status) {
      return ({verified:'bg-green-900 text-green-300',refuted:'bg-red-900 text-red-300',
               inconclusive:'bg-amber-900 text-amber-300',not_evaluated:'bg-slate-700 text-slate-400'})[status]||'bg-slate-700 text-slate-400';
    },
    geomKindClass(kind) {
      return ({point:'bg-blue-900 text-blue-300',line:'bg-green-900 text-green-300',
               polygon:'bg-amber-900 text-amber-300',multipolygon:'bg-orange-900 text-orange-300',
               multilinestring:'bg-teal-900 text-teal-300'})[(kind||'').toLowerCase()]||'bg-slate-700 text-slate-400';
    },
    // El texto lo escribe el LLM a partir de datos de la BD: se sanea siempre.
    renderMarkdown(text) {
      if (!text) return '';
      try { return DOMPurify.sanitize(marked.parse(text)); } catch { return this.escapeHtml(text); }
    },
    escapeHtml(text) { const d=document.createElement('div'); d.textContent=text; return d.innerHTML; },
    randomColor() {
      return ['#6366f1','#10b981','#f59e0b','#ef4444','#3b82f6','#8b5cf6','#ec4899'][Math.floor(Math.random()*7)];
    },
  };
}
