/* Destinos de mapas compartilhados pela consulta e pelos detalhes dos radares. */
(function(global){
  "use strict";
  function esc(s){
    return String(s).replace(/[&<>"']/g,function(c){
      return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
    });
  }
  global.RadarMapas = {};
  global.RadarMapas.links = function(latitude, longitude){
    function coordenada(v){
      if (typeof v === "number") return v;
      if (typeof v !== "string") return NaN;
      var s = v.trim().replace(",", ".");
      return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(s) ? Number(s) : NaN;
    }
    var lat = coordenada(latitude), lon = coordenada(longitude);
    if (!isFinite(lat) || !isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) return "";
    var posicao = encodeURIComponent(lat + "," + lon);
    var links = [
      ["https://www.openstreetmap.org/?mlat=" + lat + "&mlon=" + lon + "#map=18/" + lat + "/" + lon, "OpenStreetMap"],
      ["https://www.google.com/maps/search/?api=1&query=" + posicao, "Google Maps"],
      ["https://www.google.com/maps/@?api=1&map_action=map&center=" + posicao + "&zoom=19&basemap=satellite", "Google Satélite"],
      ["https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=" + posicao, "Street View"],
      ["https://www.waze.com/ul?ll=" + posicao + "&zoom=17", "Waze"],
      ["https://maps.apple.com/?ll=" + posicao + "&q=Radar", "Apple Mapas"],
      ["https://www.bing.com/maps?cp=" + lat + "~" + lon + "&lvl=18&style=r", "Bing Mapas"],
      ["https://www.bing.com/maps?cp=" + lat + "~" + lon + "&lvl=18&style=x", "Bing Streetside"],
      ["https://www.mapillary.com/app/?lat=" + lat + "&lng=" + lon + "&z=17", "Mapillary"]
    ];
    return "<span class='links-mapas'>" + links.map(function(link){
      return "<a href='" + esc(link[0]) + "' target='_blank' rel='noopener noreferrer'>" + link[1] + "</a>";
    }).join("") + "</span>";
  };
})(window);
