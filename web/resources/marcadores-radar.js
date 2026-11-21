(function(global){
  "use strict";

  var oficial = {cor:"#c0392b", preenchimento:"#ffe08a", rotulo:null};
  var proprio = {cor:"#6d28d9", preenchimento:"#c4b5fd", rotulo:"Bundita de Urso"};
  var publico = {cor:proprio.cor, preenchimento:proprio.preenchimento,
                 rotulo:"Bundita de Urso · contribuição pública"};

  function estilo(ponto){
    if (ponto.procedencia === "cadastro_proprio") return proprio;
    if (ponto.procedencia === "colaborativo") return publico;

    // Cadastros antigos podiam receber procedencia oficial por padrao.
    // Na consulta consolidada, uma fonte auxiliar do Bundita pode acompanhar um ponto oficial.
    var fontePublica = "Contribuicoes publicas do Bunda de Urso";
    var nomes = (ponto.fontes || []).map(function(f){ return f && f.nome; }).filter(Boolean);
    if (nomes.length && nomes.every(function(nome){
      return nome === fontePublica || nome.indexOf("Bundita de Urso") === 0;
    })){
      return nomes.indexOf(fontePublica) !== -1 ? publico : proprio;
    }

    return oficial;
  }

  global.RadarMarcadores = {estilo:estilo};
})(window);
