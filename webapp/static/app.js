/* Application volontairement légère : 8 rames, polling REST toutes les 5 secondes. */
const COLORS = {T1:'#ef555b', T2:'#15b785', T3:'#387beb', T4:'#b879e8'};
const EMPTY = {type:'FeatureCollection', features:[]};
const baseStyle = {
  version:8,
  sources:{osm:{type:'raster', tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,attribution:'© OpenStreetMap contributors'}},
  layers:[{id:'base',type:'raster',source:'osm'}]
};
let map = null;
let maplibregl = null;

let allVehicles = EMPTY;
let selectedVehicleId = null;
let lastStationEvent = null;
const STATE_LABELS = {
  MOVING: 'En circulation', DWELLING: 'À l’arrêt en station',
  TURNAROUND: 'Au terminus — en attente'
};
function formatMeters(distance){
  if(distance === null || distance === undefined) return 'Non disponible';
  return `${Math.round(Number(distance))} m`;
}

let refreshInProgress = false;
const listEl = document.getElementById('vehicle-list');
const detailsEl = document.getElementById('details-body');
const filterEl = document.getElementById('line-filter');

async function getJSON(path){
  const response = await fetch(path,{cache:'no-store'});
  if(!response.ok) throw new Error(`${path} : HTTP ${response.status}`);
  return response.json();
}
function lineColor(line){return COLORS[line]||'#aeb4be';}
function visibleFeatures(features){
  return features.filter(f=>filterEl.value==='ALL'||f.properties.line_id===filterEl.value);
}
function filterForMap(){
  return filterEl.value==='ALL' ? null : ['==',['get','line_id'], filterEl.value];
}
function applyFilter(){
  if(!map || !map.isStyleLoaded()) { updateSidebar(); return; }
  for(const id of ['line-track','stops','rames','rames-border']){
    if(map.getLayer(id)) map.setFilter(id,filterForMap());
  }
  updateSidebar();
}
function textNode(tag,value){
  const el=document.createElement(tag); el.textContent=String(value); return el;
}
function updateSidebar(){
  listEl.replaceChildren();
  const visible=visibleFeatures(allVehicles.features);
  document.getElementById('vehicle-count').textContent=visible.length;
  if(!visible.length){listEl.append(textNode('p','Aucune rame visible.'));return;}
  for(const f of visible){
    const p=f.properties;
    const button=document.createElement('button');
    button.className='vehicle'+(selectedVehicleId===p.vehicle_id?' active':'');
    const left=document.createElement('div');
    const title=textNode('div',`${p.line_id} · ${p.vehicle_id}`); title.className='name';
    title.style.borderLeft=`4px solid ${lineColor(p.line_id)}`; title.style.paddingLeft='8px';
    const subtitle=textNode('div',p.stale?'Données GPS anciennes':(STATE_LABELS[p.status]||p.status));subtitle.className='meta';
    left.append(title,subtitle);
    const right=textNode('div',`${Number(p.speed_kmh).toFixed(1)} km/h`);
    right.className='speed'+(p.stale?' stale':'');
    button.append(left,right);
    button.addEventListener('click',()=>selectVehicle(p.vehicle_id));
    listEl.append(button);
  }
  if(selectedVehicleId){
    const selected=allVehicles.features.find(f=>f.properties.vehicle_id===selectedVehicleId);
    if(selected) showDetails(selected.properties);
  }
}
function showDetails(p){
  detailsEl.replaceChildren();
  const table=document.createElement('table');
  const vals=[
    ['Rame',p.vehicle_id], ['Ligne',p.line_id],
    ['Direction OSM',p.osm_relation_id],
    ['État',STATE_LABELS[p.status]||p.status], ['Vitesse',`${Number(p.speed_kmh).toFixed(1)} km/h`],
    ['Observé le',new Date(p.observed_at).toLocaleString('fr-FR')],
    ['Fraîcheur',p.stale?'GPS ancien':`${Number(p.age_seconds).toFixed(0)} s`],
    ['Position',p.at_station?(p.station_display||'À une station'):'Entre deux stations'],
    ['Dernière station',p.previous_station||'Départ / indisponible'],
    ['Prochaine station',p.next_station||(p.status==='TURNAROUND'?'Terminus atteint':'Non disponible')],
    ['Distance restante',formatMeters(p.distance_to_next_m)],
    ['Chaînage simulé',formatMeters(p.distance_along_m)],
    ['Dernier passage enregistré',lastStationEvent?.vehicle_id===p.vehicle_id
       ? `${lastStationEvent.event_type==='ARRIVAL'?'Arrivée':'Départ'} · ${lastStationEvent.station_display} · ${new Date(lastStationEvent.occurred_at).toLocaleTimeString('fr-FR')}`
       : 'Aucun événement disponible'],
    ['ETA IA','À entraîner et évaluer'],
    ['Source','Simulation GPS']
  ];
  for(const [k,v] of vals){
    const tr=document.createElement('tr');
    tr.append(textNode('td',k),textNode('td',v));table.append(tr);
  }
  detailsEl.append(table);
}
async function refreshLastStationEvent(vehicleId){
  if(!vehicleId) return;
  try{
    const params=new URLSearchParams({vehicle_id:vehicleId,limit:'1'});
    const events=await getJSON(`/api/station-events?${params}`);
    if(selectedVehicleId!==vehicleId) return;
    lastStationEvent=events.length?events[0]:null;
    const selected=allVehicles.features.find(f=>f.properties.vehicle_id===vehicleId);
    if(selected) showDetails(selected.properties);
  }catch(err){
    console.warn('Historique de station indisponible',err);
  }
}
function selectVehicle(vehicleId){
  selectedVehicleId=vehicleId;
  lastStationEvent=null;
  refreshLastStationEvent(vehicleId);
  const vehicle=allVehicles.features.find(f=>f.properties.vehicle_id===vehicleId);
  if(!vehicle) return;
  if(map) map.easeTo({center:vehicle.geometry.coordinates,zoom:14,duration:450});
  updateSidebar();
}
function fitRoutes(collection){
  if(!collection.features.length) return;
  const bounds=new maplibregl.LngLatBounds();
  for(const f of collection.features){
    if(f.geometry.type==='LineString'){
      for(const p of f.geometry.coordinates) bounds.extend(p);
    }
  }
  if(!bounds.isEmpty()) map.fitBounds(bounds,{padding:55,duration:850,maxZoom:13});
}
async function loadStaticGeography(){
  const [routes,stations]=await Promise.all([getJSON('/api/routes'),getJSON('/api/stations')]);
  map.addSource('routes',{type:'geojson',data:routes});
  map.addLayer({id:'line-track',type:'line',source:'routes',paint:{
    'line-color':['match',['get','line_id'],'T1',COLORS.T1,'T2',COLORS.T2,'T3',COLORS.T3,'T4',COLORS.T4,'#777'],
    'line-width':4,'line-opacity':0.88
  }});
  map.addSource('stations',{type:'geojson',data:stations});
  map.addLayer({id:'stops',type:'circle',source:'stations',minzoom:12.8,paint:{
    'circle-radius':3.5,'circle-color':'#fafafa','circle-stroke-color':'#1a3551','circle-stroke-width':1.3
  }});
  map.addSource('vehicles',{type:'geojson',data:EMPTY});
  map.addLayer({id:'rames-border',type:'circle',source:'vehicles',paint:{
    'circle-radius':12,'circle-color':'#ffffff','circle-opacity':0.9
  }});
  map.addLayer({id:'rames',type:'circle',source:'vehicles',paint:{
    'circle-radius':8,
    'circle-color':['case',['get','stale'],'#7b8796',['match',['get','line_id'],'T1',COLORS.T1,'T2',COLORS.T2,'T3',COLORS.T3,'T4',COLORS.T4,'#ccc']],
    'circle-stroke-color':'#203047','circle-stroke-width':1.2
  }});
  map.on('click','rames',event=>{
    const f=event.features?.[0]; if(f) selectVehicle(f.properties.vehicle_id);
  });
  map.on('click','stops',event=>{
    const f=event.features?.[0];if(!f)return;
    new maplibregl.Popup().setLngLat(f.geometry.coordinates)
      .setText(`${f.properties.label} · ${f.properties.line_id}`).addTo(map);
  });
  map.on('mouseenter','rames',()=>map.getCanvas().style.cursor='pointer');
  map.on('mouseleave','rames',()=>map.getCanvas().style.cursor='');
  fitRoutes(routes);
  applyFilter();
}
async function refreshVehicles(){
  if(refreshInProgress)return;
  refreshInProgress=true;
  try{
    const data=await getJSON('/api/vehicles');
    allVehicles=data;
    if(map?.getSource('vehicles')) map.getSource('vehicles').setData(data);
    updateSidebar();
    if(selectedVehicleId) refreshLastStationEvent(selectedVehicleId);
    const count=data.features.filter(f=>!f.properties.stale).length;
    document.getElementById('connection-status').textContent=
      `API accessible · ${count}/${data.features.length} rames avec GPS récent`;
  }catch(err){
    document.getElementById('connection-status').textContent=`Erreur API : ${err.message}`;
  }finally{refreshInProgress=false;}
}
// Le flux GPS doit fonctionner même si le fond de carte OSM est lent ou indisponible.
filterEl.addEventListener('change',applyFilter);
refreshVehicles();
setInterval(refreshVehicles,5000);

// Initialiser MapLibre séparément, pour éviter de bloquer la liste GPS.
(async function startMap(){
  try {
    maplibregl = await import('/static/vendor/maplibre-gl.mjs');
    maplibregl.setWorkerUrl('/static/vendor/maplibre-gl-worker.mjs');
    map = new maplibregl.Map({
      container:'map', style:baseStyle, center:[-7.62,33.58], zoom:11.6
    });
    map.addControl(new maplibregl.NavigationControl(), 'top-right');
    map.on('error', e => console.error('Erreur MapLibre / tuiles:', e.error || e));
    // style.load permet de poser les couches sans attendre toutes les tuiles raster.
    map.on('style.load', async () => {
      try {
        await loadStaticGeography();
        if(map.getSource('vehicles')) map.getSource('vehicles').setData(allVehicles);
      } catch (err) {
        console.error('Erreur de chargement des parcours / stations:', err);
        document.getElementById('map').setAttribute('title', `Erreur géographie : ${err.message}`);
      }
    });
  } catch (err) {
    console.error('Erreur initialisation MapLibre:', err);
    document.getElementById('map').textContent =
      'Carte indisponible. Vérifiez la console du navigateur ; les positions restent consultables à gauche.';
  }
})();
