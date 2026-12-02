"""DDL shared by Alembic revision 20261201_05 and metadata-created test schemas.

Keep this revision-specific DDL immutable once the migration ships.
"""

from sqlalchemy import Connection


def install_prediction_pin_guard(connection: Connection) -> None:
    columns = (
        "selected_model_version",
        "selected_package_id",
        "selected_package_manifest_sha256",
    )
    if connection.dialect.name == "sqlite":
        changed = " OR ".join(f"OLD.{col} IS NOT NEW.{col}" for col in columns)
        connection.exec_driver_sql(
            "CREATE TRIGGER prediction_pin_immutable BEFORE UPDATE ON predictions "
            f"FOR EACH ROW WHEN {changed} BEGIN "
            "SELECT RAISE(ABORT, 'Admitted model selection is immutable.'); END"
        )
    elif connection.dialect.name == "postgresql":
        changed = " OR ".join(
            f"OLD.{col} IS DISTINCT FROM NEW.{col}" for col in columns
        )
        connection.exec_driver_sql(
            "CREATE FUNCTION reject_prediction_pin_update() RETURNS trigger "
            "LANGUAGE plpgsql AS $$ BEGIN "
            "RAISE EXCEPTION 'Admitted model selection is immutable.' "
            "USING ERRCODE = '23514'; END $$"
        )
        connection.exec_driver_sql(
            "CREATE TRIGGER prediction_pin_immutable BEFORE UPDATE ON predictions "
            f"FOR EACH ROW WHEN ({changed}) EXECUTE FUNCTION reject_prediction_pin_update()"
        )
    else:
        raise RuntimeError("Unsupported database for immutable prediction selection.")


def remove_prediction_pin_guard(connection: Connection) -> None:
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(
            "DROP TRIGGER prediction_pin_immutable ON predictions"
        )
        connection.exec_driver_sql("DROP FUNCTION reject_prediction_pin_update()")
    else:
        connection.exec_driver_sql("DROP TRIGGER prediction_pin_immutable")
