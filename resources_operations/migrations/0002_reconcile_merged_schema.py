from django.db import migrations, models


def reconcile_merged_schema(apps, schema_editor):
    connection = schema_editor.connection
    Resource = apps.get_model("resources_operations", "Resource")
    ResourceAllocation = apps.get_model("resources_operations", "ResourceAllocation")
    Venue = apps.get_model("resources_operations", "Venue")
    existing_tables = set(connection.introspection.table_names())

    for model in (Resource, ResourceAllocation, Venue):
        if model._meta.db_table not in existing_tables:
            schema_editor.create_model(model)
            existing_tables.add(model._meta.db_table)

    venue_table = Venue._meta.db_table
    with connection.cursor() as cursor:
        columns = {
            column.name: column
            for column in connection.introspection.get_table_description(
                cursor,
                venue_table,
            )
        }

    accessibility_column = columns.get("accessibility")
    accessibility_type = (
        str(accessibility_column.type_code).upper()
        if accessibility_column is not None
        else ""
    )
    legacy_accessibility = any(
        token in accessibility_type for token in ("TEXT", "CHAR", "VARCHAR")
    )
    if legacy_accessibility:
        table_name = connection.ops.quote_name(venue_table)
        details_column = connection.ops.quote_name("accessibility_details")
        accessibility_column_name = connection.ops.quote_name("accessibility")
        backup_table = connection.ops.quote_name(
            "resources_operations_legacy_accessibility"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                f"CREATE TEMPORARY TABLE {backup_table} "
                "(venue_id BIGINT PRIMARY KEY, details TEXT)"
            )
            cursor.execute(
                f"INSERT INTO {backup_table} (venue_id, details) "
                f"SELECT id, CAST({accessibility_column_name} AS TEXT) "
                f"FROM {table_name}"
            )
            cursor.execute(
                f"UPDATE {table_name} SET {accessibility_column_name} = "
                f"CASE WHEN LOWER(TRIM(CAST({accessibility_column_name} AS TEXT))) "
                "IN ('1', 'true', 'yes', 'on', 'oui', 'accessible') "
                "THEN 1 ELSE 0 END"
            )

    for field in Venue._meta.local_fields:
        if field.column not in columns:
            schema_editor.add_field(Venue, field)
            with connection.cursor() as cursor:
                columns = {
                    column.name: column
                    for column in connection.introspection.get_table_description(
                        cursor,
                        venue_table,
                    )
                }

    if legacy_accessibility:
        table_name = connection.ops.quote_name(venue_table)
        details_column = connection.ops.quote_name("accessibility_details")
        accessibility_column_name = connection.ops.quote_name("accessibility")
        with connection.cursor() as cursor:
            columns = {
                column.name: column
                for column in connection.introspection.get_table_description(
                    cursor,
                    venue_table,
                )
            }
        accessibility_column = columns["accessibility"]
        accessibility_type = str(accessibility_column.type_code).upper()
        if any(token in accessibility_type for token in ("TEXT", "CHAR", "VARCHAR")):
            old_accessibility = models.TextField(
                blank=True,
                verbose_name="accessibilité",
            )
            old_accessibility.set_attributes_from_name("accessibility")
            old_accessibility.model = Venue
            schema_editor.alter_field(
                Venue,
                old_accessibility,
                Venue._meta.get_field("accessibility"),
            )
        backup_table = connection.ops.quote_name(
            "resources_operations_legacy_accessibility"
        )
        with connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE {table_name} SET {details_column} = "
                f"(SELECT details FROM {backup_table} "
                f"WHERE venue_id = {table_name}.id)"
            )
            cursor.execute(f"DROP TABLE {backup_table}")

    for field_name in ("capacity", "parking_capacity"):
        field = Venue._meta.get_field(field_name)
        with connection.cursor() as cursor:
            column = next(
                item
                for item in connection.introspection.get_table_description(
                    cursor,
                    venue_table,
                )
                if item.name == field.column
            )
        if field.null and not column.null_ok:
            old_field = models.PositiveIntegerField(
                verbose_name=field.verbose_name,
            )
            old_field.set_attributes_from_name(field_name)
            old_field.model = Venue
            schema_editor.alter_field(Venue, old_field, field)

    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, venue_table)
    for constraint in Venue._meta.constraints:
        if constraint.name not in constraints:
            schema_editor.add_constraint(Venue, constraint)


class Migration(migrations.Migration):

    dependencies = [
        ("resources_operations", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            reconcile_merged_schema,
            migrations.RunPython.noop,
        ),
    ]
