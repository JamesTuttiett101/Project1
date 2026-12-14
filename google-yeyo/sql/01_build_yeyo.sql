-- YeYo demo data warehouse
-- Builds a "YeYo" dataset in your project from Google's public thelook_ecommerce
-- dataset (a fictional online clothing retailer). Run once, in the US location.
-- Placeholders: ${PROJECT_ID} is replaced by setup/setup.sh.

CREATE SCHEMA IF NOT EXISTS `${PROJECT_ID}.yeyo`
OPTIONS (location = 'US', description = 'YeYo demo: products, stock, orders, returns');

-- Product catalogue
CREATE OR REPLACE TABLE `${PROJECT_ID}.yeyo.products` AS
SELECT
  id AS product_id,
  name,
  brand,
  category,
  department,
  ROUND(retail_price, 2) AS retail_price,
  ROUND(cost, 2) AS cost,
  sku
FROM `bigquery-public-data.thelook_ecommerce.products`;

-- Live stock position per product (the table the demo updates in real time)
CREATE OR REPLACE TABLE `${PROJECT_ID}.yeyo.stock` AS
SELECT
  product_id,
  COUNTIF(sold_at IS NULL) AS units_in_stock,
  ANY_VALUE(product_distribution_center_id) AS distribution_center_id,
  CURRENT_TIMESTAMP() AS updated_at
FROM `bigquery-public-data.thelook_ecommerce.inventory_items`
GROUP BY product_id;

-- Orders from the last year
CREATE OR REPLACE TABLE `${PROJECT_ID}.yeyo.orders` AS
SELECT order_id, user_id, status, num_of_item, created_at, shipped_at, delivered_at, returned_at
FROM `bigquery-public-data.thelook_ecommerce.orders`
WHERE created_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 365 DAY)
  AND created_at <= CURRENT_TIMESTAMP();

CREATE OR REPLACE TABLE `${PROJECT_ID}.yeyo.order_items` AS
SELECT oi.order_id, oi.product_id, ROUND(oi.sale_price, 2) AS sale_price, oi.status
FROM `bigquery-public-data.thelook_ecommerce.order_items` AS oi
JOIN `${PROJECT_ID}.yeyo.orders` AS o USING (order_id);

-- Tables the agent writes to
CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.yeyo.returns` (
  return_id STRING, order_id INT64, user_id INT64, reason STRING, created_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.yeyo.discounts` (
  code STRING, user_id INT64, percent FLOAT64, reason STRING, created_at TIMESTAMP);

-- Pick a demo customer: someone with a delivered order in the last 90 days
-- and another customer's order, to show the "own orders only" guardrail
CREATE OR REPLACE TABLE `${PROJECT_ID}.yeyo.demo_customer` AS
WITH me AS (
  SELECT user_id, order_id AS delivered_order_id
  FROM `${PROJECT_ID}.yeyo.orders`
  WHERE status = 'Complete'
    AND delivered_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 90 DAY)
  ORDER BY delivered_at DESC
  LIMIT 1
)
SELECT me.user_id, me.delivered_order_id,
  (SELECT MIN(o.order_id) FROM `${PROJECT_ID}.yeyo.orders` o WHERE o.user_id != me.user_id) AS other_customers_order_id
FROM me;

SELECT * FROM `${PROJECT_ID}.yeyo.demo_customer`;
