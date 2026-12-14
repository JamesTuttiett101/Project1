-- Semantic product search in BigQuery: the same query the concierge runs.
DECLARE q STRING DEFAULT 'something warm for a winter week in Paris, natural fibres';

SELECT base.product_id, p.name, p.line, p.colour, p.price_gbp, p.made_in, ROUND(distance, 4) AS distance
FROM VECTOR_SEARCH(
  TABLE `${PROJECT_ID}.yeyo.product_embeddings`, 'ml_generate_embedding_result',
  (SELECT ml_generate_embedding_result FROM ML.GENERATE_EMBEDDING(
     MODEL `${PROJECT_ID}.yeyo.embedding_model`, (SELECT q AS content),
     STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_QUERY' AS task_type))),
  top_k => 6, distance_type => 'COSINE')
JOIN `${PROJECT_ID}.yeyo.products` AS p ON p.product_id = base.product_id
ORDER BY distance;
