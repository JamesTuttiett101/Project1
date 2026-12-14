-- Product embeddings for retrieval (RAG) directly in BigQuery.
-- Uses a Vertex AI embedding model through a BigQuery remote model, so the data
-- never leaves the warehouse to be indexed somewhere else.
-- Placeholders replaced by setup/setup.sh: ${PROJECT_ID}, ${EMBEDDING_ENDPOINT}

CREATE OR REPLACE MODEL `${PROJECT_ID}.yeyo.embedding_model`
  REMOTE WITH CONNECTION `${PROJECT_ID}.us.yeyo_vertex`
  OPTIONS (ENDPOINT = '${EMBEDDING_ENDPOINT}');

CREATE OR REPLACE TABLE `${PROJECT_ID}.yeyo.product_embeddings` AS
SELECT *
FROM ML.GENERATE_EMBEDDING(
  MODEL `${PROJECT_ID}.yeyo.embedding_model`,
  (
    SELECT
      product_id,
      CONCAT(name, '. Brand: ', IFNULL(brand, 'unbranded'), '. Category: ', category,
             '. Department: ', department, '. Price: $', CAST(retail_price AS STRING)) AS content
    FROM `${PROJECT_ID}.yeyo.products`
  ),
  STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_DOCUMENT' AS task_type)
);

-- Check: how many products embedded, and any failures
SELECT
  COUNT(*) AS rows_total,
  COUNTIF(ml_generate_embedding_status != '') AS rows_failed
FROM `${PROJECT_ID}.yeyo.product_embeddings`;
