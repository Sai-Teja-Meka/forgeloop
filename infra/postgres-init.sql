-- Runs once on first container init: make pgvector available in the dev database.
CREATE EXTENSION IF NOT EXISTS vector;
