-- Sanity check: semantic product search in BigQuery, the same query the agent runs.
-- Change the text in @q and run it in the console.

DECLARE q STRING DEFAULT 'warm waterproof jacket for a winter city break';

SELECT
  base.product_id,
  p.name,
  p.brand,
  p.retail_price,
  s.units_in_stock,
  ROUND(distance, 4) AS distance
FROM VECTOR_SEARCH(
  TABLE `${PROJECT_ID}.yeyo.product_embeddings`,
  'ml_generate_embedding_result',
  (
    SELECT ml_generate_embedding_result
    FROM ML.GENERATE_EMBEDDING(
      MODEL `${PROJECT_ID}.yeyo.embedding_model`,
      (SELECT q AS content),
      STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_QUERY' AS task_type)
    )
  ),
  top_k => 5,
  distance_type => 'COSINE'
)
JOIN `${PROJECT_ID}.yeyo.products` AS p ON p.product_id = base.product_id
LEFT JOIN `${PROJECT_ID}.yeyo.stock` AS s ON s.product_id = base.product_id
ORDER BY distance;
