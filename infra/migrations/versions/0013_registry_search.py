"""Index bilingual tool metadata and schemas for catalog search."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def install_guard(with_search: bool) -> None:
    excluded = " - 'search_vector'" if with_search else ""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION guard_skill_content() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME = 'skill_versions' AND TG_OP = 'UPDATE' THEN
                IF (to_jsonb(NEW) - 'status'{excluded}) = (to_jsonb(OLD) - 'status'{excluded}) THEN
                    RETURN NEW;
                END IF;
            END IF;
            IF TG_TABLE_NAME = 'skill_permissions' AND TG_OP = 'INSERT' THEN
                IF NOT EXISTS (SELECT 1 FROM skill_versions WHERE id = NEW.version_id) THEN
                    RETURN NEW;
                END IF;
            END IF;
            RAISE EXCEPTION 'Skill package and version content are immutable'
                USING ERRCODE = 'check_violation';
        END
        $$
    """)


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION skill_search_document(doc jsonb) RETURNS tsvector
        LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
            SELECT setweight(to_tsvector('english',
                     regexp_replace(title, '[^A-Za-z0-9]+', ' ', 'g')), 'A')
                || setweight(to_tsvector('russian', regexp_replace(translate(title,
                     'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯё',
                     'абвгдеежзийклмнопрстуфхцчшщъыьэюяе'),
                     '[^А-Яа-я0-9]+', ' ', 'g')), 'A')
                || setweight(to_tsvector('english',
                     regexp_replace(body, '[^A-Za-z0-9]+', ' ', 'g')), 'B')
                || setweight(to_tsvector('russian', regexp_replace(translate(body,
                     'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯё',
                     'абвгдеежзийклмнопрстуфхцчшщъыьэюяе'),
                     '[^А-Яа-я0-9]+', ' ', 'g')), 'B')
            FROM (SELECT concat_ws(' ', doc->>'tool_id', doc->>'machine_name', doc->>'name',
                     doc->>'category', doc->>'tags') AS title,
                 concat_ws(' ', doc->>'description', doc->>'purpose',
                     doc->>'limitations', doc->>'contraindications', doc->>'null_policy',
                     jsonb_path_query_array(doc, '$.examples[*].title')::text,
                     jsonb_path_query_array(doc, '$.examples[*].input.**')::text,
                     jsonb_path_query_array(doc, '$.input_schema.properties.**.description')::text,
                     jsonb_path_query_array(doc, '$.output_schema.properties.**.description')::text,
                     (SELECT string_agg(key, ' ') FROM jsonb_object_keys(
                        coalesce(doc->'input_schema'->'properties', '{}'::jsonb)) AS key)
                 ) AS body) AS terms
        $$
    """)
    op.add_column(
        "skill_versions",
        sa.Column(
            "search_vector",
            TSVECTOR(),
            sa.Computed("skill_search_document(manifest)", persisted=True),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_skill_versions_search", "skill_versions", ["search_vector"], postgresql_using="gin"
    )
    install_guard(with_search=True)


def downgrade() -> None:
    op.drop_index("ix_skill_versions_search", table_name="skill_versions")
    op.drop_column("skill_versions", "search_vector")
    op.execute("DROP FUNCTION skill_search_document(jsonb)")
    install_guard(with_search=False)
