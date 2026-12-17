'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const numero = n => new Intl.NumberFormat('pt-BR').format(n ?? 0);
  const quantidade = v => v == null ? 'Não informado' : numero(v);
  const normalizar = texto => String(texto||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLocaleLowerCase('pt-BR').trim();
  const nomes = {federal:'Federal',estadual:'Estadual / distrital',municipal:'Municipal',nao_classificado:'Sem classificação'};
  const estadosLeitura = {contingencia:'Fonte alternativa em uso',documentado:'Documentação lida',ok:'Leitura OK',sem_mudanca:'Sem alteração',erro:'Erro na leitura',em_andamento:'Em andamento',interrompido:'Leitura interrompida',nunca_coletado:'Nunca lido',sem_dados:'Leitura sem dados'};
  const situacoes = {ativo:'Ativo',inativo:'Inativo',manutencao:'Em manutenção',em_instalacao:'Em instalação',suspenso:'Suspenso',desconhecido:'Não informado'};
  const qualidadePosicao = {oficial:'Oficiais',oficial_imprecisa:'Oficiais, imprecisas',inferida:'Inferidas',estimada:'Estimadas',conflitante:'Divergentes'};
  const data = s => {
    if (!s) return 'Ainda não registrada';
    const d = new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(s) ? s : s+'Z');
    return Number.isNaN(d.getTime()) ? s : d.toLocaleString('pt-BR');
  };
  function el(tag, texto, cls) { const n=document.createElement(tag); if(texto!=null)n.textContent=texto;if(cls)n.className=cls;return n; }
  function link(texto, url, interno=false) {
    if(!interno && !/^https?:\/\//i.test(url||''))return el('span',texto);
    const a=el('a',texto);try {const u=new URL(url,location.href);if(!['http:','https:'].includes(u.protocol))return el('span',texto);a.href=u.href;}catch{return el('span',texto);}
    a.target='_blank';a.rel='noopener noreferrer';return a;
  }
  async function api(rota, params={}) {
    const url=new URL('api.pse',location.href);url.search=new URLSearchParams({rota,...params});
    const abort=new AbortController();const timer=setTimeout(()=>abort.abort(),25000);
    try {
      const r=await fetch(url,{signal:abort.signal,cache:'no-store',headers:{Accept:'application/json'}});
      const doc=await r.json().catch(()=>{
        const falha=new Error('A API devolveu uma resposta inválida (HTTP '+r.status+').');
        falha.status=r.status;
        throw falha;
      });
      if(!r.ok || !doc.sucesso){
        const falha=new Error(doc.erro?.mensagem || 'A consulta falhou (HTTP '+r.status+').');
        falha.status=r.status;
        throw falha;
      }
      return doc.resultado;
    } catch(e) {if(e.name==='AbortError')throw new Error('A consulta demorou demais. Tente atualizar novamente.');throw e;}
    finally{clearTimeout(timer);}
  }
  function erro(id, e) {$(id).hidden=!e;$(id).textContent=e ? 'Não foi possível carregar: '+e.message : '';}
  function totais(d) {
    $('totais').replaceChildren();
    for(const [k,n] of [['total','Total de pontos'],['federal','Federais'],['estadual','Estaduais / distritais'],['municipal','Municipais'],['nao_classificado','Sem classificação'],['municipios_com_pontos','Municípios com pontos'],['coordenadas_oficiais','Coordenadas oficiais'],['coordenadas_inferidas','Coordenadas estimadas'],['sem_coordenadas','Sem coordenadas']]) {
      if(d[k]==null)continue;
      const c=el('div',null,'numero');c.append(el('strong',numero(d[k])),el('span',n));$('totais').append(c);
    }
  }
  function celula(tr, valor, numerica=false) {const td=el('td',valor,numerica?'quantidade':null);tr.append(td);return td;}
  let dadosCobertura, decrescente=false;
  const colunasEstados=[...document.querySelectorAll('#tabela-estados [data-coluna]')];
  const colunasSoma=colunasEstados.slice(2).map(botao=>botao.dataset.coluna);
  const comparaEstado=new Intl.Collator('pt-BR',{sensitivity:'base'});

  function mostrarEstados() {
    if(!dadosCobertura)return;
    const minimo=$('minimo-estado'), maximo=$('maximo-estado');
    const min=minimo.value===''?0:minimo.valueAsNumber;
    const max=maximo.value===''?Infinity:maximo.valueAsNumber;
    const invalido=!minimo.validity.valid||!maximo.validity.valid||min>max;
    $('erro-intervalo').hidden=!invalido;
    $('erro-intervalo').textContent=invalido?'Informe números inteiros a partir de zero e um mínimo menor ou igual ao máximo.':'';
    for(const campo of [minimo,maximo])campo.setAttribute('aria-invalid',String(invalido));
    if(invalido)return;

    const termo=normalizar($('busca-estado').value);
    const campo=$('campo-intervalo').value, ordem=$('ordem-estados').value;
    const usaIntervalo=minimo.value!==''||maximo.value!=='';
    const {estados}=dadosCobertura;
    const sigla=estados.some(e=>normalizar(e.uf)===termo);
    const exibidos=estados.filter(e=>
      (sigla?normalizar(e.uf)===termo:normalizar(e.nome+' '+e.uf).includes(termo)) &&
      (!usaIntervalo||(e[campo]!=null&&e[campo]>=min&&e[campo]<=max)));
    exibidos.sort((a,b)=>{
      if(a[ordem]==null||b[ordem]==null)return (a[ordem]==null)-(b[ordem]==null)||a.numero-b.numero;
      const diferenca=ordem==='nome'?comparaEstado.compare(a.nome,b.nome):a[ordem]-b[ordem];
      return (decrescente?-diferenca:diferenca)||a.numero-b.numero;
    });
    for(const botao of colunasEstados){
      const th=botao.closest('th');
      if(botao.dataset.coluna===ordem)th.setAttribute('aria-sort',decrescente?'descending':'ascending');
      else th.removeAttribute('aria-sort');
    }
    $('sentido-estados').setAttribute('aria-pressed',String(decrescente));

    const linhas=exibidos.map(e=>{
      const tr=el('tr');
      celula(tr,e.numero);
      const th=el('th');
      th.scope='row';
      th.append(link(e.nome+' ('+e.uf+')','status-estado.html?uf='+e.uf,true));
      tr.append(th);
      for(const k of colunasSoma)celula(tr,e[k]==null?'—':numero(e[k]),true);
      return tr;
    });
    $('estados').replaceChildren(...linhas);
    const total=el('tr'), th=el('th','Total das UFs exibidas');
    th.colSpan=2;
    th.scope='row';
    total.append(th);
    for(const k of colunasSoma){
      celula(total,exibidos.some(e=>e[k]==null)?'—':numero(exibidos.reduce((s,e)=>s+e[k],0)),true);
    }
    $('total-estados').replaceChildren(total);
    $('total-estados').hidden=!exibidos.length;
    $('vazio-estados').hidden=exibidos.length>0;
    $('resumo-estados').textContent=numero(exibidos.length)+' de '+numero(estados.length)+' UFs exibidas';
  }

  function configurarFiltrosEstados() {
    for(const botao of colunasEstados){
      const coluna=botao.dataset.coluna, nome=botao.dataset.rotulo||botao.textContent;
      $('ordem-estados').append(new Option(nome,coluna,false,coluna==='nome'));
      if(coluna!=='nome')$('campo-intervalo').append(new Option(nome,coluna,false,coluna==='total'));
      botao.addEventListener('click',()=>{
        decrescente=$('ordem-estados').value===coluna?!decrescente:coluna!=='nome'&&coluna!=='numero';
        $('ordem-estados').value=coluna;
        mostrarEstados();
      });
    }
    $('filtros-estados').addEventListener('submit',e=>e.preventDefault());
    $('filtros-estados').addEventListener('input',mostrarEstados);
    $('sentido-estados').addEventListener('click',()=>{
      decrescente=!decrescente;
      mostrarEstados();
    });
    $('filtros-estados').addEventListener('reset',e=>{
      e.preventDefault();
      for(const [id,valor] of [['busca-estado',''],['minimo-estado',''],['maximo-estado',''],['campo-intervalo','total'],['ordem-estados','nome']])$(id).value=valor;
      decrescente=false;
      mostrarEstados();
      $('busca-estado').focus();
    });
  }

  async function carregarCobertura() {
    erro('erro-cobertura',null);
    try {
      const d=await api('/api/v1/status/estados');
      dadosCobertura=d;
      mostrarEstados();
      for(const id of ['titulo-totais','filtros-estados','quadros-estados'])$(id).hidden=false;
      totais(d.totais);$('criterio').textContent=d.criterio;
      $('sem-uf').hidden=!d.sem_uf.total;$('sem-uf').textContent=numero(d.sem_uf.total)+' ponto(s) já incluído(s) no total nacional, sem UF atribuída na tabela.';
      $('atualizado').textContent='Cobertura consultada em '+data(d.gerado_em)+'.';
    } catch(e){erro('erro-cobertura',e);$('atualizado').textContent='Cobertura não atualizada. Use “Atualizar status” para tentar novamente.';}
  }
  function campos(pares) {
    const dl=el('dl',null,'campos');for(const [nome,valor] of pares){const grupo=el('div');grupo.append(el('dt',nome),el('dd',valor??'Não informado'));dl.append(grupo);}return dl;
  }
  const chaveLeitor = r => r.id != null ? 'recurso:'+r.id : 'conector:'+r.conector+':'+r.fonte+':'+r.recurso;
  const categorias = [
    ['ok','ok','OK','OK',['ok','leitura ok','leituras ok']],
    ['erros','falha','com erro','com erro',['erro','erros','com erro','com erros','falha','falhas']],
    ['pendentes','espera','pendente','pendentes',['pendente','pendentes','atenção']],
    ['desativados','','desativado','desativados',['desativado','desativados','inativo','inativos']],
  ];
  const buscaPorSituacao=new Map(categorias.flatMap(([categoria,,,,termos])=>
    termos.map(termo=>[normalizar(termo),categoria])));
  let filtroStatus=null, haviaFiltro=false, aberturaAntesFiltro=new Map(), siglas=new Set();
  function categoriaLeitor(r) {
    if(!r.ativo)return 'desativados';
    if(['erro','interrompido'].includes(r.estado))return 'erros';
    if(['ok','sem_mudanca'].includes(r.estado)&&r.tipo_coleta!=='documental'&&
        !r.leitura_atrasada&&!r.ultima_tentativa?.linhas_rejeitadas&&!r.erro_relatorio_coleta&&!r.atencao)return 'ok';
    return 'pendentes';
  }
  function aberturas(){return new Map([...$('coletores').querySelectorAll('details[data-chave]')].map(n=>[n.dataset.chave,n.open]));}
  function filtroSelecionado(categoria,grupo) {
    return filtroStatus?.categoria===categoria&&filtroStatus.grupo===grupo;
  }
  function alternarFiltroStatus(categoria,grupo) {
    filtroStatus=filtroSelecionado(categoria,grupo)?null:{categoria,grupo};
    filtrar();
  }
  function criarLeitor(r,local,prefixo){
        const box=el('details',null,'leitor'),s=el('summary'),u=r.ultima_tentativa;
        const documental=r.tipo_coleta==='documental';
        const estado=documental&&r.estado==='sem_mudanca'?'Documentação sem alteração':estadosLeitura[r.estado]||r.estado;
        s.append(el('span',r.recurso+' '),el('span',estado,'selo '+(['erro','interrompido'].includes(r.estado)?'falha':documental?'espera':['ok','sem_mudanca'].includes(r.estado)?'ok':'espera')));
        if(documental)s.append(el('span','Cadastro de radares pendente','selo espera'));
        if(!r.ativo)s.append(el('span','Desativado','selo'));
        if(u?.linhas_rejeitadas>0)s.append(el('span','Com rejeições','selo espera'));
        if(r.leitura_atrasada)s.append(el('span','Leitura atrasada','selo espera'));
        box.append(s);
        box.dataset.leitor=chaveLeitor(r);
        box.dataset.chave=prefixo+'/leitor:'+chaveLeitor(r);
        box.dataset.categoria=categoriaLeitor(r);
        box.dataset.uf=normalizar(local?.uf);
        box.dataset.busca=normalizar([r.fonte,r.recurso,nomes[r.esfera],local?.uf,local?.nome_uf,
          local?.municipio,local?.municipio_ibge,estado,r.estado,r.status_integracao,r.descricao_coleta,
          documental?'cadastro pendente':'',!r.ativo?'desativado':'ativo',
          r.leitura_atrasada?'leitura atrasada':'',u?.linhas_rejeitadas>0?'com rejeições':''].join(' '));
        box._leitor=r;
        box.append(campos([['Esfera da fonte',nomes[r.esfera]||r.esfera],['Local da fonte',[local?.municipio,local?.nome_uf||local?.uf].filter(Boolean).join(' — ')||(r.esfera==='federal'?'Brasil — fonte federal':'Localização não informada')],['Última tentativa',data(u?.iniciada_em)],['Conclusão da tentativa',data(u?.terminada_em)],['Última leitura bem-sucedida',data(r.ultimo_sucesso?.terminada_em)],['Agendamento',!r.ativo?'Desativado':r.agendado?'Automático':'Fora da agenda automática'],['Intervalo entre leituras',r.intervalo_s ? numero(Math.round(r.intervalo_s/60))+' minutos' : 'Não informado'],['Integração',r.status_integracao],['Resposta HTTP',u?.http_status],['Tentativas',u?.tentativas],['Linhas recebidas',u?quantidade(u.linhas_recebidas):null],['Linhas rejeitadas',u?quantidade(u.linhas_rejeitadas):null],['Cadastros criados / alterados',u?quantidade(u.registros_criados)+' / '+quantidade(u.registros_alterados):null]]));
        const ul=el('ul',null,'urls');
        for(const [titulo,url] of [['Página da fonte',r.url_institucional],['Endereço da última tentativa (quando registrado)',r.url_ultima_tentativa],['Recurso cadastrado',r.url_recurso],['Endereço configurado para leitura',r.url_configurada]])if(url){const li=el('li');li.append(el('span',titulo+': '),link(url,url));ul.append(li);}
        box.append(ul);
        if(r.estado==='contingencia')box.append(el('p','A planilha do PNCV está indisponível. Consulte a leitura do DNIT Multas para os equipamentos. A data da última leitura bem-sucedida acima se refere apenas à planilha.','aviso'));
        if(r.descricao_coleta)box.append(el('p',r.descricao_coleta,'aviso'));
        if(documental&&u)box.append(campos([['Registros de documentação aceitos',quantidade(u.linhas_validas)]]));
        if(r.atencao)box.append(el('p','A última leitura requer atenção.','aviso'));
        if(r.erro_relatorio_coleta)box.append(el('p',typeof r.erro_relatorio_coleta==='string'?r.erro_relatorio_coleta:JSON.stringify(r.erro_relatorio_coleta),'erro'));
        if(u?.erro_codigo||u?.erro_detalhe)box.append(el('p',[u.erro_codigo,u.erro_detalhe].filter(Boolean).join(': '),'erro'));
        if(r.erros?.length){box.append(el('h3','Problemas encontrados na última leitura'));const lista=el('ul',null,'lista');for(const e of r.erros)lista.append(el('li',e.codigo_erro+': '+e.descricao+' ('+e.severidade+')'));box.append(lista);}
        return box;
  }
  function grupo(chave,titulo,classe,ordem=0){
    const box=el('details',null,'grupo-leitores '+classe),s=el('summary');
    box.dataset.chave=chave;box.dataset.ordem=ordem;
    const resumo=el('span',null,'resumo-grupo');
    box._total=el('span',null,'selo');
    resumo.append(box._total);
    box._filtros=new Map();
    for(const [categoria,classe,,rotulo] of categorias){
      const botao=el('button',null,['selo','filtro-status-grupo',classe].filter(Boolean).join(' '));
      botao.type='button';
      botao.dataset.filtroStatus=categoria;
      botao.title='Filtrar leitores '+rotulo+' neste grupo';
      botao.addEventListener('click',e=>{
        e.preventDefault();
        e.stopPropagation();
        alternarFiltroStatus(categoria,chave);
      });
      box._filtros.set(categoria,botao);
      resumo.append(botao);
    }
    s.append(el('span',titulo,'titulo-grupo'),resumo);
    box._corpo=el('div',null,'filhos-leitores');box._fontes=new Map();
    box.append(s,box._corpo);return box;
  }
  function anexarFonte(pai,r,local){
    const chave=r.fonte_id!=null?'id:'+r.fonte_id:'nome:'+r.fonte;
    let fonte=pai._fontes.get(chave);
    if(!fonte){
      fonte=grupo(pai.dataset.chave+'/fonte:'+chave,r.fonte||'Fonte não informada','fonte-leitores');
      pai._fontes.set(chave,fonte);pai._corpo.append(fonte);
    }
    fonte._corpo.append(criarLeitor(r,local,fonte.dataset.chave));
  }
  function montarLeitores(d){
    const abertas=aberturas();
    siglas=new Set(d.estados.map(estado=>estado.uf.toLowerCase()));
    const brasil=grupo('federal','Federal — Brasil','territorio-federal');
    const estados=new Map(),municipios=new Map();
    for(const uf of d.estados){
      const estado=grupo('uf:'+uf.uf,'Estadual — '+uf.nome+' ('+uf.uf+')','estado-leitores',1);
      estado.dataset.uf=uf.uf;estados.set(uf.uf,estado);brasil._corpo.append(estado);
    }
    let outras=null;
    const semLocal=new Map();
    for(const r of d.coletores){
      const esfera=r.esfera==='distrital'?'estadual':r.esfera;
      if(esfera==='federal'){anexarFonte(brasil,r,null);continue;}
      if(!['estadual','municipal'].includes(esfera)){
        if(!outras){outras=grupo('outras','Outras fontes / esfera não definida','outras-leitores',3);brasil._corpo.append(outras);}
        anexarFonte(outras,r,null);continue;
      }
      const locais=r.localidades?.length?r.localidades:[{}];
      const vistos=new Set();
      for(const local of locais){
        let pai=estados.get(local.uf);
        if(!pai){
          if(!semLocal.has(esfera)){
            const g=grupo('sem-local:'+esfera,(esfera==='municipal'?'Municipal':'Estadual')+' — localização não informada','sem-local-leitores',2);
            semLocal.set(esfera,g);brasil._corpo.append(g);
          }
          pai=semLocal.get(esfera);
        }else if(esfera==='municipal'){
          const chave=local.uf+':'+(local.municipio_ibge||'sem-municipio');
          if(!municipios.has(chave)){
            const g=grupo('municipio:'+chave,'Municipal — '+(local.municipio||'Município não informado'),'municipio-leitores',1);
            g.dataset.municipio=local.municipio_ibge||'';municipios.set(chave,g);pai._corpo.append(g);
          }
          pai=municipios.get(chave);
        }
        if(!vistos.has(pai.dataset.chave)){anexarFonte(pai,r,local);vistos.add(pai.dataset.chave);}
      }
    }
    for(const estado of estados.values()){
      if(!estado._fontes.size){const p=el('p','Nenhuma fonte estadual/distrital cadastrada.','suave vazio-grupo');p.dataset.ordem=.5;estado._corpo.append(p);}
      if(!estado._corpo.querySelector('.municipio-leitores')){const p=el('p','Nenhuma fonte municipal cadastrada neste estado.','suave vazio-grupo');p.dataset.ordem=2;estado._corpo.append(p);}
    }
    const ordenar=new Intl.Collator('pt-BR',{sensitivity:'base',numeric:true});
    for(const g of [brasil,...brasil.querySelectorAll('.grupo-leitores')]){
      if(g._corpo)g._corpo.replaceChildren(...[...g._corpo.children].sort((a,b)=>Number(a.dataset.ordem||0)-Number(b.dataset.ordem||0)||ordenar.compare(a.querySelector('summary>span')?.textContent||'',b.querySelector('summary>span')?.textContent||'')));
    }
    $('coletores').replaceChildren(brasil);
    for(const n of $('coletores').querySelectorAll('details[data-chave]'))n.open=abertas.has(n.dataset.chave)?abertas.get(n.dataset.chave):n===brasil;
  }
  const estadosAuxiliares={...estadosLeitura,parcial:'Leitura parcial',indisponivel:'Histórico indisponível'};
  const categoriasAuxiliares={
    radar_fixo:'Radar fixo',radar_movel:'Radar móvel',semaforo_com_radar:'Semáforo com radar',
    semaforo_com_camera:'Semáforo com câmera',lombada:'Lombada',
    policia_rodoviaria:'Polícia rodoviária',pedagio:'Pedágio',desconhecido:'Tipo desconhecido',
  };
  function montarAuxiliares(fontes,estados) {
    const lista=$('lista-fontes-auxiliares');
    const abertas=new Set([...lista.querySelectorAll('details[open]')].map(d=>d.dataset.chave));
    const nomesUf=new Map(estados.map(e=>[e.uf,e.nome]));
    const caixas=[];
    for(const fonte of fontes){
      const box=el('details',null,'grupo-leitores fonte-leitores');
      box.dataset.chave='fonte:'+fonte.nome;
      const conteudo=el('div',null,'filhos-leitores');
      if(fonte.nacional){
        const r=fonte.nacional, titulo=el('summary',fonte.nome+' ');
        const estado=r.ativo?(estadosLeitura[r.estado]||r.estado):'Desativado';
        titulo.append(el('span',estado,'selo '+(['erro','interrompido'].includes(r.estado)?'falha':'espera')));
        const papel=fonte.secundaria?'Fonte secundária.':'Fonte complementar.';
        conteudo.append(el('p',papel+' Cruzamento nacional para conferência. As posições não alteram o cadastro oficial.','suave'));
        conteudo.append(campos([
          ['Intervalo de coleta',numero(r.intervalo_s/3600)+' h'],
          ['Última tentativa',data(r.ultima_tentativa?.iniciada_em)],
          ['Última leitura bem-sucedida',data(r.ultimo_sucesso?.terminada_em)],
          ['Posições aceitas na última tentativa',quantidade(r.ultima_tentativa?.linhas_validas)],
        ]));
        conteudo.append(link('Página da fonte',r.url_institucional),document.createTextNode(' · '),link('Recurso consultado',r.url_recurso));
        box.append(titulo,conteudo);
        caixas.push(box);
        continue;
      }
      const falhas=fonte.ufs.filter(uf=>['erro','interrompido','parcial','sem_dados'].includes(uf.estado)).length;
      const titulo=el('summary',fonte.nome+' ');
      titulo.append(el('span',numero(fonte.ufs.length)+' UFs','selo'));
      if(falhas)titulo.append(el('span',numero(falhas)+' com falha ou dados parciais','selo falha'));
      box.append(titulo,conteudo);
      conteudo.append(el('p','Rodízio de uma UF a cada '+numero(fonte.intervalo_segundos/60)+' minutos.','suave'));
      if(fonte.erro)conteudo.append(el('p',fonte.erro,'erro'));
      for(const uf of fonte.ufs){
        const item=el('details',null,'grupo-leitores auxiliar-uf');
        item.dataset.chave=box.dataset.chave+'/'+uf.uf;
        const resumo=el('summary',uf.uf+' · '+(nomesUf.get(uf.uf)||uf.uf)+' ');
        const classe=uf.estado==='ok'?'ok':['erro','interrompido','indisponivel'].includes(uf.estado)?'falha':'espera';
        resumo.append(el('span',estadosAuxiliares[uf.estado]||uf.estado,'selo '+classe));
        const corpo=el('div');
        const tentativa=uf.ultima_tentativa, sucesso=uf.ultimo_sucesso;
        corpo.append(campos([
          ['Última tentativa',data(tentativa?.iniciada_em)],
          ['Última leitura bem-sucedida',data(sucesso?.terminada_em)],
          ['Próxima coleta prevista',uf.proxima_coleta?data(uf.proxima_coleta):'Aguardando o início do rodízio'],
          ['Marcadores na última leitura bem-sucedida',quantidade(sucesso?.total_marcadores)],
        ]));
        if(sucesso?.total_por_tipo){
          corpo.append(campos(Object.entries(sucesso.total_por_tipo).map(([tipo,total])=>
            [categoriasAuxiliares[tipo]||tipo,numero(total)])));
        }
        const urls=el('ul',null,'urls');
        const enderecos=[['Página da fonte',uf.pagina],['Arquivo da última tentativa',tentativa?.url_dados]];
        if(sucesso?.url_dados!==tentativa?.url_dados)enderecos.push(['Último arquivo validado',sucesso?.url_dados]);
        for(const [rotulo,url] of enderecos){
          if(!url)continue;
          const li=el('li');li.append(link(rotulo,url));urls.append(li);
        }
        corpo.append(urls);
        if(tentativa?.erro)corpo.append(el('p',tentativa.erro,'erro'));
        if(tentativa?.total_rejeitados)corpo.append(el('p',numero(tentativa.total_rejeitados)+' marcador(es) rejeitado(s).','aviso'));
        if(uf.historico?.length){
          const historico=el('details');
          historico.dataset.chave=item.dataset.chave+'/historico';
          const ultimas=el('ul',null,'lista');
          for(const leitura of uf.historico){
            ultimas.append(el('li',data(leitura.iniciada_em)+' · '+(estadosAuxiliares[leitura.estado]||leitura.estado)
              +(leitura.erro?' · '+leitura.erro:'')));
          }
          historico.append(el('summary','Histórico de tentativas'),ultimas);
          corpo.append(historico);
        }
        item.append(resumo,corpo);
        conteudo.append(item);
      }
      caixas.push(box);
    }
    lista.replaceChildren(...caixas);
    for(const caixa of lista.querySelectorAll('details'))caixa.open=abertas.has(caixa.dataset.chave);
    $('fontes-auxiliares').hidden=!caixas.length;
  }
  function resumirGrupo(g){
    const leitores=new Set(),fontes=new Set();
    const opcoes=new Map(categorias.map(([categoria])=>[categoria,new Set()]));
    for(const item of g.querySelectorAll('.leitor')){
      const {leitor,categoria}=item.dataset;
      if(item._correspondeBusca)opcoes.get(categoria).add(leitor);
      if(!item.hidden){
        leitores.add(leitor);
        fontes.add(item._leitor.fonte_id??item._leitor.fonte);
      }
    }
    g._total.textContent=numero(fontes.size)+' fonte(s) · '+numero(leitores.size)+' leitor(es)';
    for(const [categoria,,singular,plural] of categorias){
      const botao=g._filtros.get(categoria),n=opcoes.get(categoria).size;
      botao.setAttribute('aria-pressed',String(filtroSelecionado(categoria,g.dataset.chave)));
      botao.hidden=n===0;
      botao.textContent=n?numero(n)+' '+(n===1?singular:plural):'';
    }
    return leitores.size;
  }
  function filtrar() {
    const termo=normalizar($('filtro-leitores').value);
    const situacaoBuscada=buscaPorSituacao.get(termo);
    const grupos=[...$('coletores').querySelectorAll('.grupo-leitores')];
    const escopo=grupos.find(g=>g.dataset.chave===filtroStatus?.grupo);
    if(filtroStatus&&!escopo)filtroStatus=null;
    const ativo=Boolean(termo||filtroStatus);
    if(ativo&&!haviaFiltro)aberturaAntesFiltro=aberturas();
    const visiveis=new Set(),todos=new Set();
    for(const item of $('coletores').querySelectorAll('.leitor')){
      const {leitor,categoria,uf,busca}=item.dataset;
      item._correspondeBusca=situacaoBuscada?categoria===situacaoBuscada:
        siglas.has(termo)?uf===termo:busca.includes(termo);
      todos.add(leitor);
      item.hidden=!(item._correspondeBusca&&
        (!filtroStatus||categoria===filtroStatus.categoria&&escopo.contains(item)));
      if(!item.hidden)visiveis.add(leitor);
    }
    for(const grupo of grupos.reverse()){
      const n=resumirGrupo(grupo);grupo.hidden=ativo&&!n;
      if(ativo&&n)grupo.open=true;
    }
    for(const p of $('coletores').querySelectorAll('.vazio-grupo'))p.hidden=ativo;
    if(!ativo&&haviaFiltro){
      for(const n of $('coletores').querySelectorAll('details[data-chave]'))n.open=aberturaAntesFiltro.get(n.dataset.chave)??n.classList.contains('territorio-federal');
    }
    haviaFiltro=ativo;
    $('filtro-erros').setAttribute('aria-pressed',String(filtroSelecionado('erros','federal')));
    $('limpar-filtros').hidden=!ativo;
    $('sem-leitores').hidden=visiveis.size>0;
    $('sem-leitores').textContent=ativo?'Nenhum leitor corresponde ao filtro.':'Nenhum leitor disponível.';
    $('resumo-leitores').textContent=numero(visiveis.size)+' de '+numero(todos.size)+' leitores exibidos.';
  }
  const diagnostico=new URLSearchParams(location.search).get('diagnostico')==='1';
  async function consultarLeitores() {
    if(diagnostico){
      try{return await api('/api/v1/status/coletores');}
      catch(e){
        if(e.status!==401 && e.status!==403)throw e;
        const aviso=$('acesso-diagnostico');
        aviso.replaceChildren(link('Entre no painel de gestão para abrir o diagnóstico técnico.', 'gestao.html', true));
        aviso.hidden=false;
      }
    }
    return api('/api/v1/status/leituras');
  }
  async function carregarLeitores() {
    erro('erro-leitores',null);
    $('acesso-diagnostico').hidden=true;
    try {
      const d=await consultarLeitores();
      montarLeitores(d);
      montarAuxiliares(d.fontes_auxiliares||[],d.estados);
      $('titulo-fontes-cadastro').textContent=diagnostico&&$('acesso-diagnostico').hidden?'Leitores do cadastro':'Fontes oficiais';
      if(d.erro_agenda||d.erro_relatorio||d.erro_localidades)erro('erro-leitores',new Error([d.erro_agenda?'Agenda: '+d.erro_agenda:null,d.erro_relatorio?'Relatório: '+d.erro_relatorio:null,d.erro_localidades?'Localização das fontes: '+d.erro_localidades:null].filter(Boolean).join('; ')));
      $('total-leitores').textContent=numero(d.total);$('atualizado-leitores').textContent='Histórico consultado em '+data(d.gerado_em)+'. Horários no fuso deste dispositivo.';filtrar();
    } catch(e){
      erro('erro-leitores',e);$('atualizado-leitores').textContent='Histórico não atualizado. Use “Atualizar status” para tentar novamente.';
    }
  }
  let depois=null,carregados=0;
  const uf=new URLSearchParams(location.search).get('uf')?.toUpperCase();
  async function carregarEstado(mais=false) {
    erro('erro-cobertura',null);$('mais').disabled=true;
    try {
      if(!/^[A-Z]{2}$/.test(uf||''))throw new Error('Informe a UF no endereço, por exemplo: status-estado.html?uf=TO.');
      const d=await api('/api/v1/status/estados/'+uf,mais?{limite:100,depois}:{limite:100});
      const e=d.estado;
      if(!mais){
        document.title=e.nome+' — Status Radar Brasil';$('nome-estado').textContent=e.nome+' ('+uf+')';totais(e);$('criterio').textContent=d.criterio;
        const leiturasUf=new URL('status.html#leituras',location.href);
        leiturasUf.searchParams.set('leitores_uf',uf);
        $('leituras-da-uf').href=leiturasUf.href;
        for(const id of ['municipios','organizacoes']){$(id).replaceChildren(...(d[id].length?d[id].map(v=>el('li',v.nome+' — '+numero(v.pontos)+' ponto(s)')):[el('li','Nenhum cadastro informado.') ]));}
        $('fontes').replaceChildren(...(d.fontes.length?d.fontes.map(f=>{const li=el('li');li.append(link(f.nome,f.url_institucional),el('span',' — '+numero(f.pontos)+' ponto(s) · '+(nomes[f.esfera]||f.esfera)));return li;}):[el('li','Nenhuma fonte vinculada.') ]));
        $('pontos').replaceChildren();carregados=0;
      }
      for(const p of d.pontos){
        const tr=el('tr');celula(tr).append(link(p.id,'detalhe.html?id='+p.id,true));celula(tr,nomes[p.esfera]);celula(tr,p.municipio||'Não informado');celula(tr,[p.via,p.km!=null?'km '+p.km:null].filter(Boolean).join(' · ')||'Não informada');celula(tr,situacoes[p.situacao]||p.situacao||'Não informada');
        celula(tr,p.latitude==null||p.longitude==null?'Não cadastradas':qualidadePosicao[p.qualidade_posicao]||'Qualidade não informada');
        const td=celula(tr);td.append(el('div',p.organizacoes.join('; ')||'Responsável não confirmado'),el('small',p.fontes.map(f=>f.nome).join('; '),'suave'));
        if(p.classificacao==='conflitante')td.append(el('div','Esferas divergentes nas fontes.','aviso'));
        $('pontos').append(tr);
      }
      carregados+=d.pontos.length;depois=d.exige_chave?null:d.proximo_depois;$('mais').hidden=depois==null;$('progresso').textContent=numero(carregados)+' de '+numero(e.total)+' ponto(s) exibidos.'+(d.exige_chave?' Para continuar, solicite uma chave de leitura.':'');
      for(const id of ['detalhes-estado','resumos-estado','fontes-estado','radar-estado'])$(id).hidden=false;
      $('atualizado').textContent='Estado consultado em '+data(d.gerado_em)+'.';
    }catch(e){erro('erro-cobertura',e);$('atualizado').textContent='Consulta não concluída. Tente atualizar novamente.';}
    finally{$('mais').disabled=false;}
  }
  const estado=document.body.dataset.pagina==='status-estado';
  async function atualizar() {const b=$('atualizar');b.disabled=true;try{if(estado)await carregarEstado();else await Promise.all([carregarCobertura(),carregarLeitores()]);}finally{b.disabled=false;}}
  $('atualizar').addEventListener('click',atualizar);
  if(estado)$('mais').addEventListener('click',()=>carregarEstado(true));else {
    configurarFiltrosEstados();
    const leitoresUf=new URLSearchParams(location.search).get('leitores_uf')?.toUpperCase();
    if(/^[A-Z]{2}$/.test(leitoresUf||''))$('filtro-leitores').value=leitoresUf;
    const atalhoLeitores=$('atalho-leituras');
    atalhoLeitores.addEventListener('click',()=>{$('leituras').open=true;});
    if(diagnostico){
      const resumo=new URL('status.html',location.href);resumo.hash='leituras';
      $('modo-leitores').href=resumo.href;
      $('modo-leitores').textContent='Voltar ao status público';
    }
    $('filtro-leitores').addEventListener('input',filtrar);
    $('filtro-erros').addEventListener('click',()=>alternarFiltroStatus('erros','federal'));
    $('limpar-filtros').addEventListener('click',()=>{
      const busca=$('filtro-leitores');
      busca.value='';
      filtroStatus=null;
      filtrar();
      busca.focus();
    });
    for(const [id,aberto] of [['expandir-leitores',true],['recolher-leitores',false]])$(id).addEventListener('click',()=>{
      for(const grupo of $('coletores').querySelectorAll('details:not([hidden])'))grupo.open=aberto;
    });
  }
  atualizar();
})();
