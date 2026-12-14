-- Product embeddings for retrieval (RAG) directly in BigQuery.
-- A Vertex AI embedding model runs through a BigQuery remote model, so the
-- catalogue never leaves the warehouse to be indexed somewhere else.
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
      CONCAT(name, '. ', line, ' ', category, '. Colour: ', colour, '. ', material,
             '. Made in ', made_in, '. ', description, ' Price £', CAST(price_gbp AS STRING)) AS content
    FROM `${PROJECT_ID}.yeyo.products`
  ),
  STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_DOCUMENT' AS task_type)
);

SELECT COUNT(*) AS rows_total, COUNTIF(ml_generate_embedding_status != '') AS rows_failed
FROM `${PROJECT_ID}.yeyo.product_embeddings`;
