import { LANG_EVENT, FALLBACK_LANG, translate } from './i18n.js';

// ── BASEMAP CATALOG ──────────────────────────────────────
// `name` and `bm_category` are either literal labels (brand names) or i18n keys
// (basemap.name.* / basemap.category.*); translate() returns unknown keys as is.
export const BASEMAPS = [
  { name:"ESRI World Imagery",       type:"TMS", bm_url:"https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", bm_max_zoom_native:19, bm_attribution:"&copy; ESRI", bm_category:"ESRI" },
  { name:"Google Maps",              type:"TMS", bm_url:"https://{s}.google.com/vt/lyrs=m&x={x}&y={y}&z={z}", bm_max_zoom_native:18, bm_attribution:"&copy; Google", bm_category:"GOOGLE", subdomains:["mt0","mt1","mt2","mt3"] },
  { name:"basemap.name.googleSatelliteHybrid",   type:"TMS", bm_url:"https://{s}.google.com/vt/lyrs=s,h&x={x}&y={y}&z={z}", bm_max_zoom_native:18, bm_attribution:"&copy; Google", bm_category:"GOOGLE", subdomains:["mt0","mt1","mt2","mt3"] },
  { name:"basemap.name.googleSatellite",          type:"TMS", bm_url:"https://{s}.google.com/vt/lyrs=s&x={x}&y={y}&z={z}", bm_max_zoom_native:18, bm_attribution:"&copy; Google", bm_category:"GOOGLE", subdomains:["mt0","mt1","mt2","mt3"] },
  { name:"CARTO Light",              type:"TMS", bm_url:"https://basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png", bm_max_zoom_native:25, bm_attribution:"&copy; CARTO", bm_category:"CARTO" },
  { name:"CARTO Positron Labels",    type:"TMS", bm_url:"https://basemaps.cartocdn.com/rastertiles/light_all/{z}/{x}/{y}.png", bm_max_zoom_native:18, bm_attribution:"&copy; CARTO", bm_category:"CARTO" },
  { name:"CARTO Positron",           type:"TMS", bm_url:"https://basemaps.cartocdn.com/rastertiles/light_nolabels/{z}/{x}/{y}.png", bm_max_zoom_native:18, bm_attribution:"&copy; CARTO", bm_category:"CARTO" },
  { name:"basemap.name.ignCadastre",             type:"TMS", bm_url:"https://www.ign.es/wmts/ign-base/?Request=GetTile&service=WMTS&layer=IGNBaseTodo&format=image/jpeg&SRS=EPSG:4326&TileMatrixSet=GoogleMapsCompatible&TileMatrix={z}&TileRow={y}&tileCol={x}", bm_max_zoom_native:20, bm_attribution:"&copy; IGN", bm_category:"IGN" },
  { name:"basemap.name.ignCadastreBw",         type:"TMS", bm_url:"https://www.ign.es/wmts/ign-base/?Request=GetTile&service=WMTS&layer=IGNBase-gris&format=image/jpeg&SRS=EPSG:4326&TileMatrixSet=GoogleMapsCompatible&TileMatrix={z}&TileRow={y}&tileCol={x}", bm_max_zoom_native:20, bm_attribution:"&copy; IGN", bm_category:"IGN" },
  { name:"IGN Raster",               type:"WMS", bm_url:"http://www.ign.es/wms-inspire/mapa-raster?", conf_version:"1.3.0", conf_format:"image/png", conf_layers:"mtn_rasterizado", bm_max_zoom_native:18, bm_attribution:"&copy; IGN", bm_category:"IGN" },
  { name:"basemap.name.pnoaLatest",     type:"TMS", bm_url:"http://www.ign.es/wmts/pnoa-ma?&SERVICE=WMTS&REQUEST=GetTile&LAYER=OI.OrthoimageCoverage&FORMAT=image/png&TILEMATRIXSET=GoogleMapsCompatible&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}", bm_max_zoom_native:18, bm_attribution:"&copy; IGN", bm_category:"basemap.category.orthophoto" },
  { name:"basemap.name.osmStandard",              type:"TMS", bm_url:"https://a.tile.openstreetmap.org/{z}/{x}/{y}.png", bm_max_zoom_native:18, bm_attribution:"&copy; OpenStreetMap contributors", bm_category:"OSM" },
  { name:"basemap.name.osmBw",                  type:"TMS", bm_url:"http://tiles.wmflabs.org/bw-mapnik/{z}/{x}/{y}.png", bm_max_zoom_native:18, bm_attribution:"&copy; OpenStreetMap contributors", bm_category:"OSM" },
  { name:"basemap.name.osmWorld",                type:"WMS", bm_url:"http://ows.mundialis.de/services/service?", conf_version:"1.1.1", conf_format:"image/png", conf_layers:"SRTM30-Colored-Hillshade", bm_max_zoom_native:18, bm_attribution:"&copy; OpenStreetMap contributors", bm_category:"OSM" },
  { name:"basemap.name.cadastreInspireBuilding",type:"WMS", bm_url:"http://ovc.catastro.meh.es/cartografia/INSPIRE/spadgcwms.aspx?", conf_version:"1.3.0", conf_format:"image/png", conf_layers:"BU.Building", bm_max_zoom_native:20, bm_attribution:"DGCatastro", bm_category:"INSPIRE" },
  { name:"basemap.name.ignAdminUnits",        type:"WMS", bm_url:"http://ovc.catastro.meh.es/Cartografia/WMS/ServidorWMS.aspx?", conf_version:"1.1.1", conf_format:"image/png", conf_layers:"Catastro", bm_max_zoom_native:18, bm_attribution:"&copy; IGN", bm_category:"IGN" },
  { name:"basemap.name.cadastreNavarre",         type:"WMS", bm_url:"https://inspire.navarra.es/services/CP/wms", conf_version:"1.3.0", conf_format:"image/png", conf_layers:"CP:CadastralParcel", bm_max_zoom_native:18, bm_attribution:"", bm_category:"basemap.category.spainRegions" },
  { name:"basemap.name.cadastreAlava",type:"WMS",bm_url:"https://geo.araba.eus/WMS_INSPIRE_CP", conf_version:"1.3.0", conf_format:"image/png", conf_layers:"CP.CadastralParcel", bm_max_zoom_native:18, bm_attribution:"", bm_category:"basemap.category.spainRegions" },
  { name:"basemap.name.cadastreGipuzkoa",type:"WMS",bm_url:"https://b5m.gipuzkoa.eus/inspire/wms/gipuzkoa_wms", conf_version:"1.3.0", conf_format:"image/png", conf_layers:"cp.CadastralParcel", bm_max_zoom_native:18, bm_attribution:"", bm_category:"basemap.category.spainRegions" },
  { name:"basemap.name.cadastrePortugal",        type:"TMS", bm_url:"https://map.valentim.org/otmpt/{z}/{x}/{y}.png", bm_max_zoom_native:17, bm_attribution:"", bm_category:"basemap.category.international" },
  { name:"basemap.name.cadastreFrance",         type:"WMS", bm_url:"http://mapsref.brgm.fr/wxs/refcom-brgm/refign?VERSION=1.3.0", conf_version:"1.3.0", conf_format:"image/png", conf_layers:"PARVEC_PARCELLE", bm_max_zoom_native:18, bm_attribution:"", bm_category:"basemap.category.international" },
  { name:"basemap.name.cadastreGermany",type:"WMS",bm_url:"https://sgx.geodatenzentrum.de/wms_topplus_open?", conf_version:"1.3.0", conf_format:"image/png", conf_layers:"web", bm_max_zoom_native:18, bm_attribution:"", bm_category:"basemap.category.international" },
  { name:"GeoARBA - Buenos Aires",   type:"WMS", bm_url:"https://geo.arba.gov.ar/geoserver/idera/wms", conf_version:"1.3.0", conf_format:"image/png", conf_layers:"Grupo IDERA", bm_max_zoom_native:20, bm_attribution:"GeoARBA", bm_category:"basemap.category.international" },
];

// Build a MapLibre GL raster source config from basemap
export function buildBasemapSource(bm) {
  if (bm.type === 'WMS') {
    const sep = bm.bm_url.includes('?') ? '' : '?';
    const ver = bm.conf_version || '1.1.1';
    const crsParam = ver === '1.3.0' ? 'CRS=EPSG:3857' : 'SRS=EPSG:3857';
    const url = `${bm.bm_url}${sep}SERVICE=WMS&VERSION=${ver}&REQUEST=GetMap` +
      `&LAYERS=${encodeURIComponent(bm.conf_layers||'')}` +
      `&FORMAT=${encodeURIComponent(bm.conf_format||'image/png')}` +
      `&TRANSPARENT=TRUE&WIDTH=256&HEIGHT=256&${crsParam}&BBOX={bbox-epsg-3857}&STYLES=`;
    return { type: 'raster', tiles: [url], tileSize: 256, maxzoom: bm.bm_max_zoom_native || 18 };
  }
  // TMS — expand subdomains into multiple tile URLs for load balancing
  let tiles;
  const subs = bm.subdomains || (bm.bm_url.includes('{s}') ? ['a','b','c'] : null);
  if (subs) {
    tiles = subs.map(s => bm.bm_url.replace('{s}', s));
  } else {
    tiles = [bm.bm_url];
  }
  return { type: 'raster', tiles, tileSize: 256, maxzoom: bm.bm_max_zoom_native || 18 };
}

// Custom MapLibre GL control: basemap switcher
export class BasemapSwitcherControl {
  constructor(lang) {
    this._currentIndex = 0;
    this._lang = lang || FALLBACK_LANG;
    this._labels = [];   // [element, key] pairs re-rendered on language change
    this._onLangChange = (e) => this.setLanguage(e.detail);
  }

  _tr(key) { return translate(this._lang, key); }

  _renderToggleLabel() {
    this._toggleLabel.textContent = '🗺 ' + this._tr(BASEMAPS[this._currentIndex].name);
  }

  setLanguage(lang) {
    this._lang = lang;
    this._labels.forEach(([el, key]) => { el.textContent = this._tr(key); });
    if (this._toggleLabel) this._renderToggleLabel();
  }

  onAdd(map) {
    this._map = map;
    const wrap = document.createElement('div');
    wrap.className = 'bm-control maplibregl-ctrl';
    // Prevent map interaction propagation
    ['click','dblclick','mousedown','wheel','touchstart'].forEach(ev =>
      wrap.addEventListener(ev, e => e.stopPropagation())
    );

    // Toggle button
    this._toggle = document.createElement('div');
    this._toggle.className = 'bm-toggle';
    this._toggleLabel = document.createElement('span');
    this._renderToggleLabel();
    const arrow = document.createElement('span');
    arrow.textContent = '▾';
    arrow.style.marginLeft = 'auto';
    this._toggle.appendChild(this._toggleLabel);
    this._toggle.appendChild(arrow);
    wrap.appendChild(this._toggle);

    // Panel grouped by category
    this._panel = document.createElement('div');
    this._panel.className = 'bm-panel';
    wrap.appendChild(this._panel);

    const categories = {};
    BASEMAPS.forEach((bm, i) => {
      if (!categories[bm.bm_category]) categories[bm.bm_category] = [];
      categories[bm.bm_category].push({ bm, i });
    });
    for (const [cat, items] of Object.entries(categories)) {
      const catEl = document.createElement('div');
      catEl.className = 'bm-category';
      catEl.textContent = this._tr(cat);
      this._labels.push([catEl, cat]);
      this._panel.appendChild(catEl);
      items.forEach(({ bm, i }) => {
        const item = document.createElement('div');
        item.className = 'bm-item' + (i === 0 ? ' active' : '');
        const dot = document.createElement('span');
        dot.className = 'bm-dot';
        const label = document.createElement('span');
        label.textContent = this._tr(bm.name);
        this._labels.push([label, bm.name]);
        item.appendChild(dot);
        item.appendChild(label);
        item.addEventListener('click', () => this.selectBasemap(i, item));
        this._panel.appendChild(item);
      });
    }

    window.addEventListener(LANG_EVENT, this._onLangChange);

    // Apply initial basemap after style is ready
    this._applyBasemap(0);

    // Toggle panel open/close
    this._toggle.addEventListener('click', () => {
      const open = this._panel.classList.toggle('open');
      arrow.textContent = open ? '▴' : '▾';
    });
    map.on('click', () => {
      this._panel.classList.remove('open');
      arrow.textContent = '▾';
    });

    return wrap;
  }

  onRemove() {
    window.removeEventListener(LANG_EVENT, this._onLangChange);
    this._labels = [];
    this._map = null;
  }

  _applyBasemap(index) {
    if (!this._map) return;
    // Determine first non-basemap layer to insert before (keeps basemap at bottom)
    const existingLayers = this._map.getStyle()?.layers || [];
    const firstDataLayer = existingLayers.find(l => l.id !== 'basemap-layer');

    if (this._map.getLayer('basemap-layer')) try { this._map.removeLayer('basemap-layer'); } catch {}
    if (this._map.getSource('basemap-source')) try { this._map.removeSource('basemap-source'); } catch {}

    this._map.addSource('basemap-source', buildBasemapSource(BASEMAPS[index]));
    this._map.addLayer(
      { id: 'basemap-layer', type: 'raster', source: 'basemap-source' },
      firstDataLayer?.id   // insert before first data layer (or append if none)
    );
  }

  selectBasemap(index, clickedEl) {
    this._currentIndex = index;
    this._applyBasemap(index);
    this._renderToggleLabel();
    this._panel.querySelectorAll('.bm-item').forEach(el => el.classList.remove('active'));
    if (clickedEl) clickedEl.classList.add('active');
    this._panel.classList.remove('open');
  }
}
