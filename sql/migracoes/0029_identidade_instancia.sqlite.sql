-- +RECRIAR_TABELA
-- A chave textual também deve rejeitar NULL no SQLite. Conserve as FKs
-- dos eventos e dos intercâmbios apontando para o nome definitivo.
PRAGMA legacy_alter_table=ON;
ALTER TABLE TRASEIRO_INSTANCIA RENAME TO TRASEIRO_INSTANCIA_ANTIGA;
CREATE TABLE TRASEIRO_INSTANCIA (
 uuid TEXT PRIMARY KEY NOT NULL,
 api_url TEXT NOT NULL UNIQUE,
 nome TEXT NOT NULL,
 aplicacao TEXT NOT NULL DEFAULT 'Sistema externo',
 estado TEXT NOT NULL DEFAULT 'ativo' CHECK (estado IN ('ativo','inativo','bloqueado','pausado')),
 criado_em TEXT NOT NULL,
 ultimo_contato TEXT,
 ultima_tentativa TEXT,
 falhas INTEGER NOT NULL DEFAULT 0 CHECK (falhas>=0),
 cursor_entrada INTEGER NOT NULL DEFAULT 0 CHECK (cursor_entrada>=0),
 cursor_saida INTEGER NOT NULL DEFAULT 0 CHECK (cursor_saida>=0),
 ultimo_erro TEXT,
 intervalo_segundos INTEGER NOT NULL DEFAULT 300 CHECK (intervalo_segundos>=1),
 lote INTEGER NOT NULL DEFAULT 100 CHECK (lote>=1),
 max_bytes INTEGER NOT NULL DEFAULT 2097152 CHECK (max_bytes>=1024),
 parada_anunciada INTEGER NOT NULL DEFAULT 0 CHECK (parada_anunciada IN (0,1)),
 anuncio_id TEXT,
 pausa_inicio TEXT,
 pausa_fim TEXT,
 ultima_consulta_recebida TEXT
);
INSERT INTO TRASEIRO_INSTANCIA SELECT * FROM TRASEIRO_INSTANCIA_ANTIGA;
DROP TABLE TRASEIRO_INSTANCIA_ANTIGA;
PRAGMA legacy_alter_table=OFF;
