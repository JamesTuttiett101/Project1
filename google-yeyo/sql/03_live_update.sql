-- LIVE MOMENT for the Chief Data Officer (the live page runs these from buttons).
-- Ask the concierge the same question before and after: the answer changes with
-- no re-indexing job, no pipeline and no data copied out of BigQuery.

-- 1. A limited run lands in the catalogue
INSERT INTO `${PROJECT_ID}.yeyo.products`
  (product_id, name, line, category, colour, price_gbp, material, mill, made_in,
   traceability_pct, co2_kg, water_l, care, sizes, description, new_in)
VALUES
  (1029, 'Aurora Recycled Puffer, limited run', 'Women', 'Outerwear', 'Glacier Blue', 365,
   'Recycled nylon shell, recycled down fill (750 fill power)',
   'Recycled nylon from post-industrial waste, Taiwan', 'Lithuania', 97, 23.6, 600,
   'Machine wash cold, tumble dry low with dryer balls.', 'XS,S,M,L',
   'A limited run of 40 puffers in glacier blue, with a longer, cocooning cut and a hood. Rated to about -15°C.',
   TRUE);

INSERT INTO `${PROJECT_ID}.yeyo.stock` (product_id, size, units, updated_at)
VALUES (1029, 'XS', 8, CURRENT_TIMESTAMP()), (1029, 'S', 12, CURRENT_TIMESTAMP()),
       (1029, 'M', 12, CURRENT_TIMESTAMP()), (1029, 'L', 8, CURRENT_TIMESTAMP());

-- 2. Its embedding is generated in place, so the concierge can find it straight away
INSERT INTO `${PROJECT_ID}.yeyo.product_embeddings`
SELECT *
FROM ML.GENERATE_EMBEDDING(
  MODEL `${PROJECT_ID}.yeyo.embedding_model`,
  (
    SELECT product_id,
      CONCAT(name, '. ', line, ' ', category, '. Colour: ', colour, '. ', material,
             '. Made in ', made_in, '. ', description, ' Price £', CAST(price_gbp AS STRING)) AS content
    FROM `${PROJECT_ID}.yeyo.products` WHERE product_id = 1029
  ),
  STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_DOCUMENT' AS task_type)
);

-- 3. Size S sells out (ask "is the Aurora puffer available in a small?" before and after)
UPDATE `${PROJECT_ID}.yeyo.stock` SET units = 0, updated_at = CURRENT_TIMESTAMP()
WHERE product_id = 1029 AND size = 'S';

-- 4. Reset for the next rehearsal
-- DELETE FROM `${PROJECT_ID}.yeyo.product_embeddings` WHERE product_id = 1029;
-- DELETE FROM `${PROJECT_ID}.yeyo.stock` WHERE product_id = 1029;
-- DELETE FROM `${PROJECT_ID}.yeyo.products` WHERE product_id = 1029;
