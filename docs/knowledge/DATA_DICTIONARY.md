# Analytical data dictionary

Existing SQL: domain_records (validated JSON by agent/store), stores (ID/name), session_state (principal/session hash + TTL), request_receipts, signed_rag_manifest.

The analytical observation view preserves raw imported values and exposes date, store_id, store_location, sku_id, style_code, style_name, category, gender, color, size, unit_price_inr, opening_stock, units_sold, closing_stock, reorder_point, vendor_lead_time_days and stockout_risk_flag when provided.

Normalization adds department, apparel_family, normalized_category, normalized_location, date dimensions and calendar context. Unknown attributes remain null; no guessed suppliers, product names, prices, dates or external competitors. Human-friendly option labels may describe recorded attributes without claiming they are original product names.

Revenue = observed units * observed price; not inferred net revenue. Sell-through is a labelled proxy. Missing dates are not zero sales. Stockout-constrained sales are not unconstrained demand. Legacy observations remain read-only and compatible.

Derived import dimensions: `date_dimension` (ISO business date), weekday (Monday=0), month, quarter, year, configured `season_key`, and `price_band` (under INR 1,000; INR 1,000â€“1,999.99; INR 2,000+). These are descriptive bins, not economic market positioning. Unknown source attributes remain null. Product 360 includes scoped observed prices, daily units, inventory snapshots, performance and unit ranks; ranking scope and tie handling are exposed.

Diagnostic peer averages exclude the selected SKU and retain authorized store/period/variant scope. They report mean known units per observed product/store/day with sample counts; missing peers stay null.

## Phase 3

Phase 3 source columns, null counts and workbook SHA-256 identities: docs/phase3/DATA_AUDIT.json. Sales revenue uses source net_amount_inr (discounted), competitor metrics are synthetic estimates. Employee optional ratings remain null. Dates/tenure are source snapshot observations, not live HR status. New indexed SQL facts retain raw payloads. No individual employee sales attribution.

Implemented tables: poc_imports (domain/hash/report), poc_stores (source store metadata), retail_products (SKU/attributes), sales_transactions (transaction/order/store/SKU/day/category/channel/quantity/net_paise/source payload), competitor_sales (week/store/category/competitor/estimated units/revenue_paise), employees (internal ID/store/normalized search_name/payload), store_staffing (store/source counts). Employee -> Store -> Staffing links store context; reporting manager uses supplied manager ID/name, never guessed. Retail monetary sums use integer paise. HR optional numerical cells normalize to numbers; recorded tenure and ratings remain source observations. Headcount and active headcount reconcile against employee rows. Source price rounding tolerance is INR 0.50 per transaction; recorded net_amount_inr is authoritative.

## Four-module planning and isolated analysis

`business_records`: globally unique record ID, kind, store ID, source (`operational`, `simulated`, `copied-unverified`), positive revision, validated JSON data and timestamps. `business_links`: same-store/source parent relations and task dependencies. `business_history`: immutable revision/actor/reason/timestamp/snapshot. `business_receipts`: actor/operation/digest/response for idempotence. `business_schema`: explicit migration versions. Pipeline stage keys are ordered descriptive values with fixed enquiry/won boundaries and a separate lost exit; used stage definitions are retained.

`case_reports`: immutable report ID (input/actor/version hash), actor, case kind, creation time, result and declarations. Raw CSV text is not stored, but result IDs and quoted review excerpts can be private. Olist money is BRL centavos, delivery durations are elapsed source-local days, and lateness compares arrival and promised calendar dates. Review topic counts are distinct eligible order counts within late/on-time cohorts; language-hint counts are review counts. Topic counts can overlap and must not be summed into unique customers or complaints. Missing dates/text and undetermined language remain explicitly unknown.

Replenishment results are transient, simulated units: closing ledger stock, predicted recorded sales, declared safety buffer, scheduled inbound within lead-plus-review days, suggested units and projected end-of-day units. The closing date is yesterday in Asia/Kolkata. Source hashes and receipt cutoff document the snapshot; no measured service-level guarantee or actual purchase is implied.


### Supplied shopper analytics

Shopper customer_id is a supplied stable retail identity, never derived from anonymous sales or business account IDs. event_id is unique; order_id identifies one aggregated positive sale and its linked refunds in a single declared store/currency/source. occurred_on is the business event date; known_on is ingestion availability. amount_minor is a positive integer in the declared currency minor units. Refunds net monetary value but do not change purchase recency/frequency. Versioned RFM assignments preserve null recency for no in-window purchase. inactive_at_horizon is a behavioral proxy label and remains null without declared complete mature follow-up. Reports are private local artifacts, not additional operational tables. See SHOPPER_SEGMENTS.md for exact bounds and definitions.
