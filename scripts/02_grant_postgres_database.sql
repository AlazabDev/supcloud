-- Executed after database creation by scripts/01_prepare_postgres.sh.
REVOKE ALL ON DATABASE supcloud FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE supcloud TO supcloud;
