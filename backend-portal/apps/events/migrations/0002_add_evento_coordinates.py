from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0001_initial'),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
            ALTER TABLE evento
            ADD COLUMN IF NOT EXISTS latitud DOUBLE PRECISION,
            ADD COLUMN IF NOT EXISTS longitud DOUBLE PRECISION;
            """,
            reverse_sql="""
            ALTER TABLE evento
            DROP COLUMN IF EXISTS latitud,
            DROP COLUMN IF EXISTS longitud;
            """,
        ),
    ]
