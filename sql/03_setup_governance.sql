-- Create group roles only when missing. Login accounts and passwords are
-- managed separately and should be granted membership in these roles.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_data_engineer') THEN
        EXECUTE 'CREATE ROLE role_data_engineer NOLOGIN';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_policy_analyst') THEN
        EXECUTE 'CREATE ROLE role_policy_analyst NOLOGIN';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'role_executive') THEN
        EXECUTE 'CREATE ROLE role_executive NOLOGIN';
    END IF;
END;
$$;

-- Grant database CONNECT to all RBAC group roles for the current database.
DO $$
BEGIN
    EXECUTE format(
        'GRANT CONNECT ON DATABASE %I TO role_data_engineer, role_policy_analyst, role_executive',
        current_database()
    );
END;
$$;

-- Remove inherited PUBLIC access to the medallion schemas.
REVOKE ALL PRIVILEGES ON SCHEMA bronze, silver, gold FROM PUBLIC;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA bronze, silver, gold FROM PUBLIC;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA bronze, silver, gold FROM PUBLIC;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA bronze, silver, gold FROM PUBLIC;

-- Data engineer: full schema and object access across all zones.
GRANT ALL PRIVILEGES ON SCHEMA bronze, silver, gold TO role_data_engineer;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA bronze, silver, gold
    TO role_data_engineer;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA bronze, silver, gold
    TO role_data_engineer;
GRANT ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA bronze, silver, gold
    TO role_data_engineer;
ALTER DEFAULT PRIVILEGES IN SCHEMA bronze, silver, gold
    GRANT ALL PRIVILEGES ON TABLES TO role_data_engineer;
ALTER DEFAULT PRIVILEGES IN SCHEMA bronze, silver, gold
    GRANT ALL PRIVILEGES ON SEQUENCES TO role_data_engineer;
ALTER DEFAULT PRIVILEGES IN SCHEMA bronze, silver, gold
    GRANT ALL PRIVILEGES ON FUNCTIONS TO role_data_engineer;

-- Policy analyst: no Bronze access; read-only Silver and Gold access.
REVOKE ALL PRIVILEGES ON SCHEMA bronze FROM role_policy_analyst;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA bronze FROM role_policy_analyst;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA bronze FROM role_policy_analyst;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA bronze FROM role_policy_analyst;
REVOKE ALL PRIVILEGES ON SCHEMA silver, gold FROM role_policy_analyst;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA silver, gold FROM role_policy_analyst;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA silver, gold FROM role_policy_analyst;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA silver, gold FROM role_policy_analyst;
GRANT USAGE ON SCHEMA silver, gold TO role_policy_analyst;
GRANT SELECT ON ALL TABLES IN SCHEMA silver, gold TO role_policy_analyst;
ALTER DEFAULT PRIVILEGES IN SCHEMA silver, gold
    GRANT SELECT ON TABLES TO role_policy_analyst;

-- Executive: Gold read-only plus the DQ audit log; no other Silver access.
REVOKE ALL PRIVILEGES ON SCHEMA bronze, silver, gold FROM role_executive;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA bronze, silver, gold
    FROM role_executive;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA bronze, silver, gold
    FROM role_executive;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA bronze, silver, gold
    FROM role_executive;
GRANT USAGE ON SCHEMA silver, gold TO role_executive;
GRANT SELECT ON ALL TABLES IN SCHEMA gold TO role_executive;
GRANT SELECT ON TABLE gold.vw_data_lineage_summary TO role_policy_analyst, role_executive;
GRANT SELECT ON TABLE silver.audit_dq_log TO role_executive;
ALTER DEFAULT PRIVILEGES IN SCHEMA gold
    GRANT SELECT ON TABLES TO role_executive;
