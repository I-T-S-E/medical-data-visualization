-- =====================================================================
-- 003_model_registry.sql
-- 任务(6) 模型版本与评估指标
-- 适用：MySQL 8.x，数据库 medicalinfo
-- 说明：幂等脚本（IF NOT EXISTS），可重复执行。
--       与 docs/design.md 6.5、docs/uml/er.puml 保持一致。
-- =====================================================================

SET NAMES utf8mb4;

-- ---------------------------------------------------------------------
-- 1. 模型版本表
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_versions (
  id BIGINT NOT NULL AUTO_INCREMENT,
  model_name VARCHAR(64) NOT NULL COMMENT '模型标识 bert/textcnn/baseline/ensemble',
  version VARCHAR(32) NOT NULL COMMENT '版本号，如 v20261124-130000',
  path VARCHAR(255) NOT NULL COMMENT '模型文件路径',
  is_online TINYINT NOT NULL DEFAULT 0 COMMENT '是否为线上模型 0/1（同名仅一条=1）',
  macro_f1 DECIMAL(6,4) NULL COMMENT '宏平均 F1',
  accuracy DECIMAL(6,4) NULL COMMENT '准确率',
  trained_at DATETIME NULL COMMENT '训练完成时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '注册时间',
  PRIMARY KEY (id),
  UNIQUE KEY uk_model_ver (model_name, version),
  KEY idx_model_name (model_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型版本';

-- ---------------------------------------------------------------------
-- 2. 模型指标表（一个版本多条指标）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_metrics (
  id BIGINT NOT NULL AUTO_INCREMENT,
  model_version_id BIGINT NOT NULL COMMENT '关联 model_versions.id',
  metric_key VARCHAR(64) NOT NULL COMMENT '指标名 accuracy/macro_f1/cv_macro_f1/...',
  metric_value DECIMAL(10,4) NULL COMMENT '指标数值',
  detail_json JSON NULL COMMENT '明细（各类别P/R/F1、混淆矩阵、训练曲线等）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_mv (model_version_id),
  CONSTRAINT fk_metrics_mv FOREIGN KEY (model_version_id)
    REFERENCES model_versions (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='模型评估指标';

-- ---------------------------------------------------------------------
-- 3. 验证
-- ---------------------------------------------------------------------
SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = DATABASE()
  AND TABLE_NAME IN ('model_versions', 'model_metrics')
ORDER BY TABLE_NAME, ORDINAL_POSITION;

-- =====================================================================
-- 回滚
-- ---------------------------------------------------------------------
-- DROP TABLE IF EXISTS model_metrics;
-- DROP TABLE IF EXISTS model_versions;
-- =====================================================================
