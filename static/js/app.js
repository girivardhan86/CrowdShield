
  function getColor(pct) {
    const hue = (1 - pct / 100) * 240;
    return `hsl(${hue}, 100%, 50%)`;
  }

  // Create map with better zoom options; explicit min/max zoom and enabled zoom controls
  let map = L.map('map', {
    center: [BASE_LAT, BASE_LON],
    zoom: 14,
    minZoom: 2,
    maxZoom: 30,
    zoomControl: true,
    scrollWheelZoom: true,
    doubleClickZoom: true,
    boxZoom: true,
    touchZoom: true
  });

  // Add tile layer
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '© OpenStreetMap contributors',
      detectRetina: false,
      maxZoom: 19
  }).addTo(map);

  // ensure correct layout for map container
  map.whenReady(()=> {
    setTimeout(()=> map.invalidateSize(), 200);
  });

  let markers = [];
  let routes = [];
  let routeLine = null;
  let bestGateMarker = null;
  let gates = [];

  // load gates from backend and pin them
  fetch('/api/gates').then(r=>r.json()).then(data=>{
    gates = data.gates || [];
    gates.forEach(g => {
      L.marker([g.lat, g.lon], {title: g.name}).addTo(map).bindPopup("🚪 " + g.name);
    });
  }).catch(console.error);

  function updateMap(heatmap){
    // remove previous overlays
    markers.forEach(m=>{ try{ map.removeLayer(m) }catch(e){} });
    routes.forEach(r=>{ try{ map.removeLayer(r) }catch(e){} });
    if(routeLine){ try{ map.removeLayer(routeLine) }catch(e){}; routeLine=null; }
    if(bestGateMarker){ try{ map.removeLayer(bestGateMarker) }catch(e){}; bestGateMarker=null; }
    markers=[]; routes=[];

    heatmap.forEach(cell=>{
      const lat=BASE_LAT + (cell.r * CELL_DEG);
      const lon=BASE_LON + (cell.c * CELL_DEG);
      const pct=Math.min(100,Math.round(((cell.count||0)/MAX_CROWD)*100));
      const color=getColor(pct);
      // scale marker radius a bit so visibility is better
      const radius = 8 + Math.min(20, Math.round(pct/5));
      const circle=L.circleMarker([lat,lon],{radius: radius, color, fillColor:color, fillOpacity:0.7})
                    .bindPopup(`Cell (${cell.r},${cell.c})<br/>Count:${cell.count}<br/>Load:${pct}%`);
      circle.addTo(map);markers.push(circle);
    });

    // Request recommended gate + route from server
    fetch('/api/recommend_gate')
      .then(r=>r.json())
      .then(rec=>{
        if(!rec.ok) return;
        // Put recommended gate marker and route
        if(rec && rec.gate){
          bestGateMarker = L.circleMarker([rec.gate.lat, rec.gate.lon], {radius:12, color:"lime", fillColor:"lime", fillOpacity:0.7})
            .addTo(map)
            .bindPopup(`✅ Recommended: ${rec.gate.name}<br/>Cost: ${rec.path_cost}`);
        }

        if(rec && rec.polyline && rec.polyline.length){
          const latlngs = rec.polyline.map(p => [p.lat, p.lon]);
          routeLine = L.polyline(latlngs, {color:"lime", weight:5}).addTo(map);

          // Fit bounds, but if polyline is single point fallback to setView with an appropriate zoom
          try {
            if(latlngs.length === 1){
              map.setView(latlngs[0], Math.min(map.getMaxZoom(), 16));
            } else {
              map.fitBounds(L.latLngBounds(latlngs), {padding:[20,20], maxZoom:16});
            }
          } catch(e){
            try { map.setView([BASE_LAT, BASE_LON], 14); } catch(err){}
          }
        }

        // ensure map redraw
        setTimeout(()=> map.invalidateSize(), 150);
      })
      .catch(console.error);
  }

  async function refresh(){
     try{
       const h=await fetch('/api/heatmap').then(r=>r.json());
       const a=await fetch('/api/alerts').then(r=>r.json());
       const e=await fetch('/api/emergencies').then(r=>r.json());

       let grid=[...Array(G)].map(()=>Array(G).fill(0));
       h.heatmap.forEach(cell=>grid[cell.r][cell.c]=cell);
       let html='<table><tr><th>r\\\\c</th>'+[...Array(G).keys()].map(c=>'<th>'+c+'</th>').join('')+'</tr>';
       for(let r=0;r<G;r++){
         html+='<tr><th>'+r+'</th>';
         for(let c=0;c<G;c++){
           const cell=grid[r][c]||{count:0};
           const pct=Math.min(100,Math.round(((cell.count||0)/MAX_CROWD)*100));
           const color=getColor(pct);
           html+='<td style="background:'+color+'">'+(cell.count||0)+'<br/>('+pct+'%)</td>';
         }
         html+='</tr>';
       }
       html+='</table>';
       document.getElementById('heat').innerHTML=html;

       updateMap(h.heatmap);
       document.getElementById('alerts').textContent=JSON.stringify(a,null,2);
       document.getElementById('emerg').textContent=JSON.stringify(e,null,2);
     }catch(e){console.error(e);}
     setTimeout(refresh,1500);
  }
  refresh();

  function recomputeRoute(){
    if(routeLine){ try{ map.removeLayer(routeLine); }catch(e){}; routeLine=null; }
    if(bestGateMarker){ try{ map.removeLayer(bestGateMarker); }catch(e){}; bestGateMarker=null; }
    fetch('/api/recommend_gate').then(r=>r.json()).then(rec=>{
      if(!rec.ok) return alert("No route available");
      const latlngs = rec.polyline.map(p => [p.lat, p.lon]);
      if(rec.gate){
        bestGateMarker = L.circleMarker([rec.gate.lat, rec.gate.lon], {radius:12, color:"lime", fillColor:"lime", fillOpacity:0.7})
          .addTo(map).bindPopup(`✅ Recommended: ${rec.gate.name}<br/>Cost: ${rec.path_cost}`).openPopup();
      }
      if(latlngs.length === 1){
        map.setView(latlngs[0], Math.min(map.getMaxZoom(), 16));
      } else {
        routeLine = L.polyline(latlngs, {color:"lime", weight:5}).addTo(map);
        try { map.fitBounds(L.latLngBounds(latlngs), {padding:[20,20], maxZoom:16}); } catch(e){}
      }
      setTimeout(()=> map.invalidateSize(), 150);
    }).catch(err=>{ console.error(err); alert("Failed to compute route"); });
  }

  async function triggerEmergency(type){
    try{
      const res=await fetch('/api/emergency',{ method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({type}) });
      const out=await res.json();
      alert(out.message);
    }catch(err){console.error(err);alert("❌ Failed to trigger emergency");}
  }

  // Upload image
  document.getElementById("uploadForm").onsubmit=async function(e){
    e.preventDefault();
    const formData=new FormData(this);
    const res=await fetch("/upload_image",{method:"POST",body:formData});
    if(res.ok){
      const data=await res.json();
      document.getElementById("uploadResult").innerHTML=
        "<p>✅ People counted: "+data.record.people+"</p>"+
        "<p>Saved at: "+data.record.annotated_image+"</p>";
      loadDataset();
    }else alert("❌ Failed to upload image");
  };

  async function loadDataset(){
    const res=await fetch("/api/dataset");
    const data=await res.json();
    document.getElementById("dataset").textContent=JSON.stringify(data,null,2);
  }
  setInterval(loadDataset,5000);
  loadDataset();

  async function loadLiveRecords(){
    try{
      const res = await fetch("/api/live_records");
      const data = await res.json();
      const tbody = document.querySelector("#liveTable tbody");
      tbody.innerHTML = "";
      (data.records || []).slice(-50).reverse().forEach(r=>{
        const tr = document.createElement("tr");
        tr.innerHTML = `<td>${r.timestamp}</td><td>${r.people}</td><td>${r.fps}</td><td>${r.alerts.length}</td>`;
        tbody.appendChild(tr);
      });
    }catch(err){ console.error("live records load:", err); }
  }
 // setInterval(loadLiveRecords, 5000);
  loadLiveRecords();
    
let liveInterval = null;

function startLive(){
  if(liveInterval) return; // already running
  liveInterval = setInterval(loadLiveRecords, 5000);
  loadLiveRecords(); // fetch immediately once
}

function stopLive(){
  if(liveInterval){
    clearInterval(liveInterval);
    liveInterval = null;
  }
}

async function clearLive(){
  try {
    const res = await fetch("/api/clear_live_records", { method: "POST" });
    const data = await res.json();
    alert(data.message);
    loadLiveRecords();
  } catch(err){ console.error(err); }
}

// Dashboard controls
 document.getElementById('startRecording').addEventListener('click', () => fetch('/start_recording', {method:'POST'}).then(() => alert('Recording Started')));
 document.getElementById('stopRecording').addEventListener('click', () => fetch('/stop_recording', {method:'POST'}).then(() => alert('Recording Stopped')));
 document.getElementById('openRecordings').addEventListener('click', () => window.open('/recordings_list', '_blank'));
 document.getElementById('recommendRoute').addEventListener('click', recomputeRoute);
 document.getElementById('emergencyPolice').addEventListener('click', () => triggerEmergency('police'));
 document.getElementById('emergencyAmbulance').addEventListener('click', () => triggerEmergency('ambulance'));
 document.getElementById('emergencyFireengine').addEventListener('click', () => triggerEmergency('fireengine'));
 document.getElementById('startLive').addEventListener('click', startLive);
 document.getElementById('stopLive').addEventListener('click', stopLive);
 document.getElementById('clearLive').addEventListener('click', clearLive);

// Optional: auto-start when page loads
window.onload = () => {
  startLive();
};
