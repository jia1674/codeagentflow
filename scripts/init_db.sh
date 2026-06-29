#!/bin/bash
# scripts/init_db.sh

set -e

echo "Running database migrations..."
cd /app
alembic upgrade head

echo "Database initialized."
