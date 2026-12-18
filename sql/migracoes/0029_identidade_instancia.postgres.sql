-- A PK já rejeita UUID nulo no PostgreSQL. Serialize os concorrentes
-- da mesma identidade de evento usando o hash da tupla de origem.
CREATE OR REPLACE FUNCTION validar_traseiro_cadastro() RETURNS trigger SET search_path FROM CURRENT AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hash_record_extended(ROW(e.origem,e.tipo,e.chave),0))
  FROM TRASEIRO_EVENTO e WHERE e.seq=NEW.evento_id;
  IF NOT EXISTS (SELECT 1 FROM TRASEIRO_EVENTO WHERE seq=NEW.evento_id AND tipo='radar.v1')
 OR EXISTS (SELECT 1 FROM TRASEIRO_CADASTRO d JOIN TRASEIRO_EVENTO a ON a.seq=d.evento_id
     JOIN TRASEIRO_EVENTO b ON b.seq=NEW.evento_id AND b.origem=a.origem AND b.chave=a.chave
     WHERE d.id<>NEW.id) THEN
    RAISE EXCEPTION 'identidade de evento mesh inválida ou duplicada' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION validar_traseiro_fonte() RETURNS trigger SET search_path FROM CURRENT AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hash_record_extended(ROW(e.origem,e.tipo,e.chave),0))
  FROM TRASEIRO_EVENTO e WHERE e.seq=NEW.evento_id;
  IF NOT EXISTS (SELECT 1 FROM TRASEIRO_EVENTO WHERE seq=NEW.evento_id AND tipo='fonte-coleta.v1')
 OR EXISTS (SELECT 1 FROM TRASEIRO_FONTE d JOIN TRASEIRO_EVENTO a ON a.seq=d.evento_id
     JOIN TRASEIRO_EVENTO b ON b.seq=NEW.evento_id AND b.origem=a.origem AND b.chave=a.chave
     WHERE d.id<>NEW.id) THEN
    RAISE EXCEPTION 'identidade de evento mesh inválida ou duplicada' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;
