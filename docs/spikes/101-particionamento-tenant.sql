-- Spike #101: particionamento por tenant (ADR-027) no MySQL 8.4.
-- Roda num MySQL descartável, sem credencial real:
--   docker run --rm -d --name veriditi-spike101 -p 127.0.0.1:3327:3306 \
--     -e MYSQL_ROOT_PASSWORD=spike -e MYSQL_DATABASE=spike mysql:8.4 --default-time-zone=+00:00
--   docker exec -i veriditi-spike101 mysql -uroot -pspike -t -n --force spike < este-arquivo
-- (--force: os erros esperados 1503/1506/1075 não interrompem o script)
-- Tudo vive no banco descartável `spike`. A saída colada está em 101-particionamento-tenant.md.

SELECT VERSION() AS versao;
SET SESSION cte_max_recursion_depth = 1000000;

-- ---------------------------------------------------------------------------
-- A. HASH(tenant_id) PARTITIONS 8: DDL alvo do credit_ledger (§5.15)
-- ---------------------------------------------------------------------------
DROP TABLE IF EXISTS ledger_hash;
CREATE TABLE ledger_hash (
  tenant_id BIGINT NOT NULL,
  id BIGINT NOT NULL AUTO_INCREMENT,
  actor_user_id BIGINT NOT NULL,
  delta INT NOT NULL,
  reason ENUM('purchase','capture','refund','adjustment') NOT NULL,
  reference_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  balance_after INT NOT NULL,
  provider_payment_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (tenant_id, id),
  KEY ix_ledger_hash_id (id),
  UNIQUE KEY uq_ledger_hash_tenant_reason_ref (tenant_id, reason, reference_id),
  KEY ix_ledger_hash_provider_payment_id (provider_payment_id)
) ENGINE=InnoDB PARTITION BY HASH(tenant_id) PARTITIONS 8;

-- 20 tenants pessoais (1..20) e 4 organizações (10^15 + 1..4); 200 mil linhas
INSERT INTO ledger_hash (tenant_id, actor_user_id, delta, reason, reference_id, balance_after, provider_payment_id)
WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 200000)
SELECT IF(i % 24 < 20, (i % 24) + 1, 1000000000000000 + (i % 24) - 19), 1, 1, 'purchase',
       CONCAT('ref-', i), 1, CONCAT('pix-', i)
FROM n;
ANALYZE TABLE ledger_hash;

SELECT PARTITION_NAME, TABLE_ROWS FROM information_schema.PARTITIONS
WHERE TABLE_SCHEMA = 'spike' AND TABLE_NAME = 'ledger_hash' ORDER BY PARTITION_ORDINAL_POSITION;

SELECT 'A1 tenant_id = const' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE tenant_id = 5 ORDER BY id DESC LIMIT 20;
SELECT 'A2 PK (tenant_id, id)' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE tenant_id = 5 AND id = 28;
SELECT 'A3 UNIQUE (tenant_id, reason, reference_id)' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE tenant_id = 5 AND reason = 'purchase' AND reference_id = 'ref-28';
SELECT 'A4 organizacao (10^15 + 1)' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE tenant_id = 1000000000000001;
SELECT 'A5 IN (1, 2, 3): so as partições dos tenants' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE tenant_id IN (1, 2, 3);
SELECT 'A6 BETWEEN 4 AND 12 (9 valores > 8 partições): sem poda' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE tenant_id BETWEEN 4 AND 12;
SELECT 'A7 sem tenant_id (webhook por provider_payment_id)' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE provider_payment_id = 'pix-150000';
SELECT 'A8 so id (cursor sem tenant): sem poda' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE id = 150000;
SELECT 'A9 tenants 1 e 9 dividem a partição (1 mod 8 = 9 mod 8)' AS caso;
EXPLAIN SELECT * FROM ledger_hash WHERE tenant_id = 1;
EXPLAIN SELECT * FROM ledger_hash WHERE tenant_id = 9;

-- ---------------------------------------------------------------------------
-- B. RANGE por faixa + SUBPARTITION BY HASH
-- ---------------------------------------------------------------------------
DROP TABLE IF EXISTS ledger_range;
CREATE TABLE ledger_range (
  tenant_id BIGINT NOT NULL,
  id BIGINT NOT NULL AUTO_INCREMENT,
  reason ENUM('purchase','capture','refund','adjustment') NOT NULL,
  reference_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  PRIMARY KEY (tenant_id, id),
  KEY ix_ledger_range_id (id),
  UNIQUE KEY uq_ledger_range_tenant_reason_ref (tenant_id, reason, reference_id)
) ENGINE=InnoDB
PARTITION BY RANGE (tenant_id)
SUBPARTITION BY HASH (tenant_id) SUBPARTITIONS 8 (
  PARTITION p_pessoal VALUES LESS THAN (1000000000000000),
  PARTITION p_org VALUES LESS THAN MAXVALUE
);
INSERT INTO ledger_range (tenant_id, reason, reference_id)
WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 20000)
SELECT IF(i % 24 < 20, (i % 24) + 1, 1000000000000000 + (i % 24) - 19), 'purchase', CONCAT('ref-', i) FROM n;

SELECT 'B1 tenant pessoal 5' AS caso;
EXPLAIN SELECT * FROM ledger_range WHERE tenant_id = 5;
SELECT 'B2 organizacao 10^15 + 1' AS caso;
EXPLAIN SELECT * FROM ledger_range WHERE tenant_id = 1000000000000001;
SELECT 'B3 PK' AS caso;
EXPLAIN SELECT * FROM ledger_range WHERE tenant_id = 5 AND id = 28;
SELECT 'B4 UNIQUE' AS caso;
EXPLAIN SELECT * FROM ledger_range WHERE tenant_id = 5 AND reason = 'purchase' AND reference_id = 'ref-28';
SELECT 'B5 duas organizações (10^15+1 e 10^15+9) caem na mesma subpartição? (mod 8: 1 e 1)' AS caso;
EXPLAIN SELECT * FROM ledger_range WHERE tenant_id = 1000000000000009;
SELECT 'B6 teto: partições x subpartições (8192)' AS caso;
SELECT COUNT(*) AS subparticoes FROM information_schema.PARTITIONS WHERE TABLE_SCHEMA = 'spike' AND TABLE_NAME = 'ledger_range';

-- Para uma partição EXCLUSIVA por organização é preciso uma partição RANGE (ou LIST) por organização
DROP TABLE IF EXISTS ledger_list;
CREATE TABLE ledger_list (
  tenant_id BIGINT NOT NULL,
  id BIGINT NOT NULL AUTO_INCREMENT,
  PRIMARY KEY (tenant_id, id),
  KEY ix_ledger_list_id (id)
) ENGINE=InnoDB PARTITION BY LIST (tenant_id) (PARTITION p_t1 VALUES IN (1), PARTITION p_t2 VALUES IN (2));
SELECT 'B7 LIST: INSERT de tenant sem partição' AS caso;
INSERT INTO ledger_list (tenant_id) VALUES (3);
SELECT 'B8 LIST: ADD PARTITION de uma organização (rotina por organização)' AS caso;
ALTER TABLE ledger_list ADD PARTITION (PARTITION p_t3 VALUES IN (3));
INSERT INTO ledger_list (tenant_id) VALUES (3);
EXPLAIN SELECT * FROM ledger_list WHERE tenant_id = 3;
SELECT 'B9 LIST: segunda chamada (idempotência fica por conta da rotina): 1517' AS caso;
ALTER TABLE ledger_list ADD PARTITION (PARTITION p_t3 VALUES IN (3));

-- ---------------------------------------------------------------------------
-- C. Restrições
-- ---------------------------------------------------------------------------
SELECT 'C1 PK sem tenant_id (1503)' AS caso;
CREATE TABLE bad_pk (tenant_id BIGINT NOT NULL, id BIGINT NOT NULL AUTO_INCREMENT, PRIMARY KEY (id))
  ENGINE=InnoDB PARTITION BY HASH(tenant_id) PARTITIONS 8;
SELECT 'C2 UNIQUE sem tenant_id (1503)' AS caso;
CREATE TABLE bad_uq (tenant_id BIGINT NOT NULL, id BIGINT NOT NULL, reference_id VARCHAR(64) NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE KEY uq_ref (reference_id))
  ENGINE=InnoDB PARTITION BY HASH(tenant_id) PARTITIONS 8;
SELECT 'C3 ALTER: UNIQUE sem tenant_id em tabela já particionada (1503)' AS caso;
ALTER TABLE ledger_hash ADD UNIQUE KEY uq_ledger_hash_ref (reference_id);

DROP TABLE IF EXISTS wallets;
CREATE TABLE wallets (tenant_id BIGINT NOT NULL PRIMARY KEY, balance INT NOT NULL DEFAULT 0) ENGINE=InnoDB;
SELECT 'C4 FK de tabela particionada para outra tabela (1506)' AS caso;
ALTER TABLE ledger_hash ADD CONSTRAINT fk_ledger_wallet FOREIGN KEY (tenant_id) REFERENCES wallets (tenant_id);
SELECT 'C5 FK de tabela comum para tabela particionada (1506)' AS caso;
CREATE TABLE child_of_part (tenant_id BIGINT NOT NULL, id BIGINT NOT NULL, ref_id BIGINT NOT NULL,
  PRIMARY KEY (tenant_id, id),
  CONSTRAINT fk_child_ledger FOREIGN KEY (tenant_id, ref_id) REFERENCES ledger_hash (tenant_id, id)) ENGINE=InnoDB;
SELECT 'C6 particionar tabela que ja tem FK (1506)' AS caso;
CREATE TABLE with_fk (tenant_id BIGINT NOT NULL, id BIGINT NOT NULL, PRIMARY KEY (tenant_id, id),
  CONSTRAINT fk_with_wallet FOREIGN KEY (tenant_id) REFERENCES wallets (tenant_id)) ENGINE=InnoDB;
ALTER TABLE with_fk PARTITION BY HASH(tenant_id) PARTITIONS 8;

SELECT 'C7 AUTO_INCREMENT com PK (tenant_id, id) e sem INDEX (id) (1075)' AS caso;
CREATE TABLE bad_ai (tenant_id BIGINT NOT NULL, id BIGINT NOT NULL AUTO_INCREMENT, PRIMARY KEY (tenant_id, id))
  ENGINE=InnoDB PARTITION BY HASH(tenant_id) PARTITIONS 8;
SELECT 'C8 AUTO_INCREMENT global: o contador do INDEX (id) é da tabela inteira, não por tenant' AS caso;
CREATE TABLE ai_demo (tenant_id BIGINT NOT NULL, id BIGINT NOT NULL AUTO_INCREMENT, PRIMARY KEY (tenant_id, id), KEY (id))
  ENGINE=InnoDB PARTITION BY HASH(tenant_id) PARTITIONS 8;
INSERT INTO ai_demo (tenant_id) VALUES (1), (2), (1), (2);
SELECT tenant_id, id FROM ai_demo ORDER BY id;

SELECT 'C9 evidence_files: FK para evidences particionada (1506); sem FK com INDEX (evidence_id)' AS caso;
CREATE TABLE evidences_p (tenant_id BIGINT NOT NULL, id BIGINT NOT NULL AUTO_INCREMENT, PRIMARY KEY (tenant_id, id), KEY (id))
  ENGINE=InnoDB PARTITION BY HASH(tenant_id) PARTITIONS 8;
CREATE TABLE evidence_files_fk (id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, evidence_id BIGINT NOT NULL,
  CONSTRAINT fk_ef_ev FOREIGN KEY (evidence_id) REFERENCES evidences_p (id)) ENGINE=InnoDB;
CREATE TABLE evidence_files_sem_fk (id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY, evidence_id BIGINT NOT NULL,
  sha256 CHAR(64) NOT NULL, KEY ix_ef_evidence_id (evidence_id), KEY ix_ef_sha256 (sha256)) ENGINE=InnoDB;
SELECT 'C10 UNIQUE (capture_id) sozinho em evidences particionada (1503)' AS caso;
ALTER TABLE evidences_p ADD COLUMN capture_id BIGINT NULL;
ALTER TABLE evidences_p ADD UNIQUE KEY uq_evidences_capture_id (capture_id);
ALTER TABLE evidences_p ADD UNIQUE KEY uq_evidences_tenant_capture (tenant_id, capture_id);

-- ---------------------------------------------------------------------------
-- D. Custo de mudar N (200 mil linhas), e o que HASH aceita
-- ---------------------------------------------------------------------------
SELECT 'D1 ADD PARTITION 8 -> 16 (HASH reorganiza todas as linhas)' AS caso;
SET @t0 = NOW(6);
ALTER TABLE ledger_hash ADD PARTITION PARTITIONS 8;
SELECT TIMESTAMPDIFF(MICROSECOND, @t0, NOW(6)) / 1000 AS ms_add_8_para_16;
SELECT COUNT(*) AS particoes FROM information_schema.PARTITIONS WHERE TABLE_SCHEMA = 'spike' AND TABLE_NAME = 'ledger_hash';
SELECT 'D2 COALESCE 16 -> 8' AS caso;
SET @t0 = NOW(6);
ALTER TABLE ledger_hash COALESCE PARTITION 8;
SELECT TIMESTAMPDIFF(MICROSECOND, @t0, NOW(6)) / 1000 AS ms_coalesce_16_para_8;
SELECT 'D3 REORGANIZE PARTITION em HASH (erro esperado)' AS caso;
ALTER TABLE ledger_hash REORGANIZE PARTITION p0, p1 INTO (PARTITION p01);
SELECT 'D4 REBUILD PARTITION p0' AS caso;
SET @t0 = NOW(6);
ALTER TABLE ledger_hash REBUILD PARTITION p0;
SELECT TIMESTAMPDIFF(MICROSECOND, @t0, NOW(6)) / 1000 AS ms_rebuild_p0;
SELECT 'D5 ALGORITHM=INPLACE no ADD PARTITION' AS caso;
ALTER TABLE ledger_hash ALGORITHM=INPLACE, LOCK=NONE, ADD PARTITION PARTITIONS 8;
SELECT 'D5b ALGORITHM=INPLACE sem LOCK' AS caso;
ALTER TABLE ledger_hash ALGORITHM=INPLACE, ADD PARTITION PARTITIONS 8;
SELECT COUNT(*) AS particoes_depois FROM information_schema.PARTITIONS WHERE TABLE_SCHEMA = 'spike' AND TABLE_NAME = 'ledger_hash';
ALTER TABLE ledger_hash COALESCE PARTITION 8;
SELECT 'D6 RANGE+SUBPARTITION: REORGANIZE da faixa pessoal' AS caso;
SET @t0 = NOW(6);
ALTER TABLE ledger_range REORGANIZE PARTITION p_pessoal INTO (
  PARTITION p_pessoal_a VALUES LESS THAN (10), PARTITION p_pessoal_b VALUES LESS THAN (1000000000000000));
SELECT TIMESTAMPDIFF(MICROSECOND, @t0, NOW(6)) / 1000 AS ms_reorganize_range;

-- ---------------------------------------------------------------------------
-- E. Consulta sem tenant_id: custo de varrer as N partições (webhook do PIX)
-- ---------------------------------------------------------------------------
-- 800 mil linhas para o custo aparecer: 1 sonda por partição
INSERT INTO ledger_hash (tenant_id, actor_user_id, delta, reason, reference_id, balance_after, provider_payment_id)
WITH RECURSIVE n (i) AS (SELECT 200001 UNION ALL SELECT i + 1 FROM n WHERE i < 1000000)
SELECT IF(i % 24 < 20, (i % 24) + 1, 1000000000000000 + (i % 24) - 19), 1, 1, 'purchase',
       CONCAT('ref-', i), 1, CONCAT('pix-', i)
FROM n;
ANALYZE TABLE ledger_hash;

SELECT 'E1 EXPLAIN ANALYZE sem tenant: 8 sondas no indice de provider_payment_id' AS caso;
EXPLAIN ANALYZE SELECT * FROM ledger_hash WHERE provider_payment_id = 'pix-777777';
SELECT 'E2 EXPLAIN ANALYZE com tenant (pix-777777 pertence ao tenant 10)' AS caso;
EXPLAIN ANALYZE SELECT * FROM ledger_hash WHERE tenant_id = 10 AND provider_payment_id = 'pix-777777';

-- Mitigação: tabela de roteamento NÃO particionada, 1 sonda
DROP TABLE IF EXISTS payment_provider_refs;
CREATE TABLE payment_provider_refs (
  provider_payment_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
  tenant_id BIGINT NOT NULL
) ENGINE=InnoDB;
INSERT INTO payment_provider_refs SELECT provider_payment_id, tenant_id FROM ledger_hash;
SELECT 'E3 mitigação: rota (provider_payment_id -> tenant_id) numa tabela não particionada' AS caso;
EXPLAIN ANALYZE SELECT tenant_id FROM payment_provider_refs WHERE provider_payment_id = 'pix-777777';

-- Medição de parede: 2000 buscas distintas (via procedimento descartável)
DROP PROCEDURE IF EXISTS bench;
DELIMITER //
CREATE PROCEDURE bench(IN modo INT)
BEGIN
  DECLARE i INT DEFAULT 0;
  DECLARE v BIGINT;
  WHILE i < 2000 DO
    SET i = i + 1;
    IF modo = 0 THEN
      SELECT COUNT(*) INTO v FROM ledger_hash WHERE provider_payment_id = CONCAT('pix-', 100000 + i * 37);
    ELSEIF modo = 1 THEN
      SELECT COUNT(*) INTO v FROM ledger_hash
        WHERE tenant_id = IF((100000 + i * 37) % 24 < 20, (100000 + i * 37) % 24 + 1, 1000000000000000 + (100000 + i * 37) % 24 - 19)
          AND provider_payment_id = CONCAT('pix-', 100000 + i * 37);
    ELSE
      SELECT COUNT(*) INTO v FROM payment_provider_refs WHERE provider_payment_id = CONCAT('pix-', 100000 + i * 37);
    END IF;
  END WHILE;
END//
DELIMITER ;
SELECT 'E4 2000 buscas: sem tenant (8 sondas) x com tenant (1 sonda) x rota' AS caso;
SET @t0 = NOW(6); CALL bench(0); SELECT TIMESTAMPDIFF(MICROSECOND, @t0, NOW(6)) / 1000 AS ms_2000_sem_tenant;
SET @t0 = NOW(6); CALL bench(1); SELECT TIMESTAMPDIFF(MICROSECOND, @t0, NOW(6)) / 1000 AS ms_2000_com_tenant;
SET @t0 = NOW(6); CALL bench(2); SELECT TIMESTAMPDIFF(MICROSECOND, @t0, NOW(6)) / 1000 AS ms_2000_rota;
DROP PROCEDURE bench;

-- ---------------------------------------------------------------------------
-- F. Grants: quem pode o quê
-- ---------------------------------------------------------------------------
CREATE USER IF NOT EXISTS 'spike_svc'@'%' IDENTIFIED BY 'spike-svc';
CREATE USER IF NOT EXISTS 'spike_mig'@'%' IDENTIFIED BY 'spike-mig';
GRANT SELECT, INSERT ON spike.ledger_range TO 'spike_svc'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, INDEX ON spike.* TO 'spike_mig'@'%';
SHOW GRANTS FOR 'spike_svc'@'%';

-- ---------------------------------------------------------------------------
-- H. Migração de uma tabela existente (forma de hoje do credit_ledger) para o alvo, num ALTER só
-- ---------------------------------------------------------------------------
DROP TABLE IF EXISTS legacy_ledger; DROP TABLE IF EXISTS legacy_wallets;
CREATE TABLE legacy_wallets (user_id BIGINT NOT NULL PRIMARY KEY, balance INT NOT NULL DEFAULT 0) ENGINE=InnoDB;
CREATE TABLE legacy_ledger (
  id BIGINT NOT NULL AUTO_INCREMENT, user_id BIGINT NOT NULL, delta INT NOT NULL,
  reason ENUM('purchase','capture','refund','adjustment') NOT NULL,
  reference_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  PRIMARY KEY (id), UNIQUE KEY uq_legacy_reason_ref (reason, reference_id),
  KEY ix_legacy_user_id_id (user_id, id),
  CONSTRAINT fk_legacy_wallet FOREIGN KEY (user_id) REFERENCES legacy_wallets (user_id)
) ENGINE=InnoDB;
GRANT SELECT, INSERT ON spike.legacy_ledger TO 'spike_svc'@'%';
INSERT INTO legacy_wallets SELECT DISTINCT i % 20 + 1, 0 FROM (WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 40) SELECT i FROM n) q;
INSERT INTO legacy_ledger (user_id, delta, reason, reference_id)
WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 200000)
SELECT i % 20 + 1, 1, 'purchase', CONCAT('ref-', i) FROM n;
SELECT 'H1 expand: tenant_id NULL -> backfill = user_id -> NOT NULL' AS caso;
ALTER TABLE legacy_ledger ADD COLUMN tenant_id BIGINT NULL;
UPDATE legacy_ledger SET tenant_id = user_id;
ALTER TABLE legacy_ledger MODIFY tenant_id BIGINT NOT NULL;
SELECT 'H2 contract num ALTER só: tira a FK e troca PK/UNIQUE/índices e particiona' AS caso;
SET @t0 = NOW(6);
ALTER TABLE legacy_ledger
  DROP FOREIGN KEY fk_legacy_wallet,
  DROP PRIMARY KEY, ADD PRIMARY KEY (tenant_id, id), ADD KEY ix_legacy_id (id),
  DROP INDEX uq_legacy_reason_ref, ADD UNIQUE KEY uq_legacy_tenant_reason_ref (tenant_id, reason, reference_id),
  DROP INDEX ix_legacy_user_id_id
  PARTITION BY HASH(tenant_id) PARTITIONS 8;
SELECT TIMESTAMPDIFF(MICROSECOND, @t0, NOW(6)) / 1000 AS ms_altera_200k_linhas;
SELECT 'H3 colunas e chaves depois' AS caso;
SHOW CREATE TABLE legacy_ledger\G
SELECT 'H4 REMOVE PARTITIONING (downgrade)' AS caso;
ALTER TABLE legacy_ledger REMOVE PARTITIONING;
SELECT COUNT(*) AS particoes FROM information_schema.PARTITIONS WHERE TABLE_SCHEMA = 'spike' AND TABLE_NAME = 'legacy_ledger' AND PARTITION_NAME IS NOT NULL;
ALTER TABLE legacy_ledger PARTITION BY HASH(tenant_id) PARTITIONS 8;
