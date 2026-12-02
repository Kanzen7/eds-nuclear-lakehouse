-- Fleet and carbon metrics for global and country-level analysis.
CREATE OR REPLACE VIEW gold.vw_fleet_carbon_analytics AS
SELECT
    c.country_iso3,
    c.country_name,
    c.region_name,
    t.vintage_year,
    SUM(f.operational_units) AS total_units,
    SUM(f.operational_capacity_gwe) AS total_capacity_gwe,
    SUM(f.units_over_40_years) AS units_over_40y,
    SUM(f.capacity_at_risk_gwe) AS capacity_at_risk_gwe,
    ROUND(
        (SUM(f.units_over_40_years)::NUMERIC
            / NULLIF(SUM(f.operational_units), 0)) * 100,
        2
    ) AS aging_ratio_pct,
    m.nuclear_share_pct,
    m.fossil_share_pct,
    m.renewable_share_pct,
    m.carbon_intensity_gco2_kwh
FROM gold.fact_nuclear_fleet_status AS f
JOIN gold.dim_country AS c
    ON f.country_key = c.country_key
JOIN gold.dim_time AS t
    ON f.time_key = t.time_key
LEFT JOIN gold.fact_country_carbon_mix AS m
    ON f.country_key = m.country_key
    AND f.time_key = m.time_key
GROUP BY
    c.country_iso3,
    c.country_name,
    c.region_name,
    t.vintage_year,
    m.nuclear_share_pct,
    m.fossil_share_pct,
    m.renewable_share_pct,
    m.carbon_intensity_gco2_kwh;

-- Age buckets support the stacked reactor-aging dashboard chart.
CREATE OR REPLACE VIEW gold.vw_reactor_aging_by_type AS
SELECT
    c.country_iso3,
    c.country_name,
    c.region_name,
    t.vintage_year,
    r.reactor_code,
    SUM(f.operational_units) AS total_units,
    SUM(f.operational_units - f.units_over_30_years) AS units_under_30_years,
    SUM(f.units_over_30_years - f.units_over_40_years) AS units_30_to_40_years,
    SUM(f.units_over_40_years) AS units_over_40_years
FROM gold.fact_nuclear_fleet_status AS f
JOIN gold.dim_country AS c
    ON f.country_key = c.country_key
JOIN gold.dim_reactor_type AS r
    ON f.reactor_type_key = r.reactor_type_key
JOIN gold.dim_time AS t
    ON f.time_key = t.time_key
GROUP BY
    c.country_iso3,
    c.country_name,
    c.region_name,
    t.vintage_year,
    r.reactor_code;

-- Multi-source Bronze lineage manifest exposed safely in Gold under RBAC.
-- View runs with owner privileges so analysts/executives can audit source files
-- without direct SELECT access to the protected bronze schema.
CREATE OR REPLACE VIEW gold.vw_data_lineage_summary AS
SELECT
    'DS-01'::VARCHAR(10) AS dataset_code,
    'WRI Global Power Plant Database (CSV)'::TEXT AS source_name,
    'bronze.raw_wri_plants'::TEXT AS bronze_table,
    source_file,
    batch_id,
    COUNT(*)::BIGINT AS raw_row_count,
    MAX(ingested_at) AS last_ingested_at
FROM bronze.raw_wri_plants
GROUP BY source_file, batch_id
UNION ALL
SELECT
    'DS-02'::VARCHAR(10) AS dataset_code,
    'IAEA RDS-2 Nuclear Power Reactors (PDF)'::TEXT AS source_name,
    'bronze.raw_iaea_reactors'::TEXT AS bronze_table,
    source_file,
    batch_id,
    COUNT(*)::BIGINT AS raw_row_count,
    MAX(ingested_at) AS last_ingested_at
FROM bronze.raw_iaea_reactors
GROUP BY source_file, batch_id
UNION ALL
SELECT
    'DS-03'::VARCHAR(10) AS dataset_code,
    'Ember & OWID Carbon Intensity (CSV)'::TEXT AS source_name,
    'bronze.raw_ember_emissions'::TEXT AS bronze_table,
    source_file,
    batch_id,
    COUNT(*)::BIGINT AS raw_row_count,
    MAX(ingested_at) AS last_ingested_at
FROM bronze.raw_ember_emissions
GROUP BY source_file, batch_id;
