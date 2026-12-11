(function(global){
  "use strict";

  var fontePublica = "Contribuicoes publicas do Bunda de Urso";
  var fonteImportada = "Bundita de Urso - A base do Bunda de urso";
  var oficial = {cor:"#c0392b", preenchimento:"#ffe08a", rotulo:null};
  var bundita = {cor:"#6d28d9", preenchimento:"#c4b5fd", bundita:true,
                 rotulo:"Bundita de Urso · contribuição pública"};

  function estilo(ponto){
    var nomes = Array.from(new Set((ponto.fontes || []).map(function(f){
      return f && f.nome;
    }).filter(Boolean)));
    if (nomes.length === 1 && nomes[0] === fontePublica) return bundita;
    if (ponto.procedencia === "oficial") return oficial;
    if (ponto.procedencia === "cadastro_proprio" || (nomes.length === 1 && nomes[0] === fonteImportada)){
      return {cor:"#475569", preenchimento:"#cbd5e1", rotulo:"Cadastro importado"};
    }
    if (ponto.procedencia === "colaborativo" || nomes.length){
      var externas = nomes.filter(function(nome){ return nome !== fontePublica; });
      return {cor:"#075985", preenchimento:"#7dd3fc",
              rotulo:externas.length === 1 ? externas[0] : "Fonte externa"};
    }
    return {cor:"#475569", preenchimento:"#cbd5e1", rotulo:"Origem não identificada"};
  }

  function rotuloFonte(fonte){
    if (fonte.nome === fontePublica) return "Contribuição pública do Bundita de Urso";
    return {oficial:"Fonte oficial", comunitaria:"Fonte comunitária externa",
            outra:"Cadastro importado"}[fonte.natureza];
  }

  function nomeFonte(fonte){
    if (fonte.nome === fonteImportada) return "Importação autenticada";
    return fonte.nome || fonte.organizacao || "Fonte não identificada";
  }

  global.RadarMarcadores = {estilo:estilo, rotuloFonte:rotuloFonte, nomeFonte:nomeFonte};
})(window);
