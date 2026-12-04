#!/bin/sh
# Creates the dedicated integration-test database (POSTGRES_TEST_DB) on first
# container initialisation. Integration tests DROP and recreate all tables in it.
# Note: docker-entrypoint-initdb.d scripts only run when the data volume is empty.
set -eu

if [ -n "${POSTGRES_TEST_DB:-}" ]; then
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    -c "CREATE DATABASE \"${POSTGRES_TEST_DB}\" OWNER \"${POSTGRES_USER}\""
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_TEST_DB" \
    -c "CREATE EXTENSION IF NOT EXISTS vector"
fi
