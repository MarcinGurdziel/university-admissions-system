import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('admissions', '0011_contact_facts_6nf')]

    operations = [
        migrations.AddField(
            model_name='notification',
            name='destination',
            field=models.CharField(
                blank=True, max_length=16,
                choices=[('application', 'Zgłoszenie'), ('housing', 'Akademiki'), ('support', 'Kontakt z komisją')],
            ),
        ),
        migrations.AddField(
            model_name='notification',
            name='target_application',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='admissions.application',
            ),
        ),
        migrations.AddField(
            model_name='notification',
            name='target_campaign',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='admissions.campaign',
            ),
        ),
        migrations.CreateModel(
            name='SupportMessage',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('body', models.CharField(max_length=2000)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('candidate', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name='support_thread', to=settings.AUTH_USER_MODEL,
                )),
                ('sender', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name='support_messages', to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={'indexes': [models.Index(fields=['candidate', 'id'], name='support_thread_order')]},
        ),
    ]
