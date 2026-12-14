-- LIVE MOMENT for the Chief Data Officer.
-- Run these during the demo, one block at a time, in the BigQuery console.
-- Ask the agent the same question before and after: the answer changes with no
-- re-indexing job, no pipeline and no data copied out of BigQuery.

-- 1. A new product lands in the catalogue
INSERT INTO `${PROJECT_ID}.yeyo.products`
  (product_id, name, brand, category, department, retail_price, cost, sku)
VALUES
  (900001, 'Aurora Recycled Puffer Jacket, limited edition', 'YeYo Studio',
   'Outerwear & Coats', 'Women', 129.00, 52.00, 'YEYO-AUR-001');

INSERT INTO `${PROJECT_ID}.yeyo.stock` (product_id, units_in_stock, distribution_center_id, updated_at)
VALUES (900001, 40, 1, CURRENT_TIMESTAMP());

-- 2. Its embedding is generated in place, so search can find it straight away
INSERT INTO `${PROJECT_ID}.yeyo.product_embeddings`
SELECT *
FROM ML.GENERATE_EMBEDDING(
  MODEL `${PROJECT_ID}.yeyo.embedding_model`,
  (
    SELECT
      product_id,
      CONCAT(name, '. Brand: ', IFNULL(brand, 'unbranded'), '. Category: ', category,
             '. Department: ', department, '. Price: $', CAST(retail_price AS STRING)) AS content
    FROM `${PROJECT_ID}.yeyo.products`
    WHERE product_id = 900001
  ),
  STRUCT(TRUE AS flatten_json_output, 'RETRIEVAL_DOCUMENT' AS task_type)
);

-- 3. Then it sells out (ask "is the Aurora jacket in stock?" before and after)
UPDATE `${PROJECT_ID}.yeyo.stock`
SET units_in_stock = 0, updated_at = CURRENT_TIMESTAMP()
WHERE product_id = 900001;

-- 4. Reset for the next rehearsal
-- DELETE FROM `${PROJECT_ID}.yeyo.product_embeddings` WHERE product_id = 900001;
-- DELETE FROM `${PROJECT_ID}.yeyo.stock` WHERE product_id = 900001;
-- DELETE FROM `${PROJECT_ID}.yeyo.products` WHERE product_id = 900001;
