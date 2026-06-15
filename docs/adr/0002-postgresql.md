# ADR 0002: PostgreSQL for control-plane persistence

## Status
Accepted

## Decision
Use local PostgreSQL for the control-plane database.

## Default database
`superset_control_plane`

## Default URL
`postgresql+psycopg://postgres:postgres@localhost:5432/superset_control_plane`

## Consequences
- Development matches production more closely than SQLite.
- Local setup requires PostgreSQL credentials in `.env`.
