"""The floor layout is fixed by the brief (5x5, A1 = transfer point), so it is
created by a migration rather than the seed command: every database has it."""
from django.db import migrations

COLUMNS = "ABCDE"


def create_grid(apps, schema_editor):
    Location = apps.get_model("warehouse", "Location")
    for row in range(1, 6):
        for column in COLUMNS:
            code = f"{column}{row}"
            Location.objects.get_or_create(
                code=code,
                defaults={
                    "column": column,
                    "row": row,
                    "kind": "transfer" if code == "A1" else "storage",
                },
            )


class Migration(migrations.Migration):
    dependencies = [("warehouse", "0001_initial")]
    operations = [migrations.RunPython(create_grid, migrations.RunPython.noop)]
