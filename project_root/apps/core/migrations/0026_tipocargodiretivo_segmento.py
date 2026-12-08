from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0025_unidade_oferece_cap"),
    ]

    operations = [
        migrations.AddField(
            model_name="tipocargodiretivo",
            name="segmento",
            field=models.CharField(
                choices=[("SUPERIOR", "Ensino Superior"), ("CAP", "CAP")],
                db_index=True,
                default="SUPERIOR",
                help_text="Equipe diretiva do Ensino Superior ou do CAP (educação básica e técnica).",
                max_length=10,
                verbose_name="Equipe",
            ),
        ),
    ]
