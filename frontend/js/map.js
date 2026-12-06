const GAP_COLOR = { OK: '#16a34a', Watch: '#f59e0b', Critical: '#ef4444' };

// Bangladesh bounding box: [south-west, north-east]
const BD_BOUNDS = [[20.4, 87.9], [26.8, 92.8]];

function initMap(id) {
  const m = L.map(id, {
    center: [23.7, 90.4],        // roughly the middle of Bangladesh
    zoom: 7,
    minZoom: 6,                  // can't zoom out to the whole world
    maxBounds: BD_BOUNDS,        // can't pan away from Bangladesh
    maxBoundsViscosity: 1.0      // hard edge, no elastic drag outside
  });
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '© OpenStreetMap contributors',
    maxZoom: 19,
    noWrap: true                 // no repeated world copies
  }).addTo(m);
  m.fitBounds(BD_BOUNDS);        // start with the whole country in view
  return m;
}

function drawZones(layer, zones) {
  layer.clearLayers();
  zones.forEach(z => L.circleMarker([z.Latitude, z.Longitude], {
    radius: 8 + z.Gap_Score / 8, color: GAP_COLOR[z.Alert_Level], weight: 2, fillOpacity: .45
  }).bindPopup(`<b>${z.Zone_Name}</b><br>Gap score: ${z.Gap_Score}<br>Shelter: ${z.Shelter_Occupancy}/${z.Shelter_Capacity}<br>Open reports: ${z.Open_Reports}`).addTo(layer));
}